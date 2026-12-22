"""Appels d'outils concurrents (hors réseau) : exécution en threads, limiteur, sûreté entre threads."""

import asyncio
import inspect
import threading
import time
from typing import ClassVar

import anyio
import pytest
from curl_cffi.requests import Session
from mcp.server.fastmcp.tools import Tool

from lex360 import mcp_server
from lex360 import update_check as uc
from lex360.auth import TokenManager
from lex360.legis import fetch
from lex360.transport_curl import CurlCffiTransport
from tests.conftest import TIME_SLACK, make_jwt, sse_stream, stub_client

TOOLS = mcp_server.mcp._tool_manager._tools
SLOW = 0.5


@pytest.fixture
def no_update(monkeypatch):
    monkeypatch.setenv(uc.ENV_DISABLE, "1")


@pytest.fixture
def slow_decision(monkeypatch, no_update):
    """lire_decision dont le corps dort SLOW s ; compte les exécutions simultanées."""
    state = {"now": 0, "max": 0, "threads": set()}
    lock = threading.Lock()

    def impl(client, doc_id):
        with lock:
            state["now"] += 1
            state["max"] = max(state["max"], state["now"])
            state["threads"].add(threading.get_ident())
        time.sleep(state.get("sleep", SLOW))
        with lock:
            state["now"] -= 1
        return f"décision {doc_id}"

    monkeypatch.setattr(mcp_server, "_get_client", lambda: stub_client())
    monkeypatch.setattr(mcp_server, "_lire_decision_impl", impl)
    return state


def _text(result) -> str:
    content = result[0] if isinstance(result, tuple) else result
    return "".join(getattr(c, "text", "") for c in content)


async def _call(name, args):
    return _text(await mcp_server.mcp.call_tool(name, args))


# ──────────────────────────────────────────────
# Exécution hors de la boucle d'événements
# ──────────────────────────────────────────────


def test_every_tool_is_registered_async_with_unchanged_schema():
    """Coroutine enregistrée, mais nom, description et schéma = ceux de la fonction synchrone."""
    for name, tool in TOOLS.items():
        assert tool.is_async, name
        assert tool.fn.__name__ == name
        sync = getattr(mcp_server, name)
        assert not inspect.iscoroutinefunction(sync), name  # le nom du module reste synchrone
        ref = Tool.from_function(sync, name=name, description=tool.description)
        assert tool.parameters == ref.parameters, name
        assert tool.output_schema == ref.output_schema, name


def test_two_slow_calls_overlap(slow_decision):
    async def main():
        t0 = time.monotonic()
        out = await asyncio.gather(_call("lire_decision", {"doc_id": "A"}),
                                   _call("lire_decision", {"doc_id": "B"}))
        return out, time.monotonic() - t0

    out, elapsed = asyncio.run(main())
    assert out == ["décision A", "décision B"]
    assert elapsed < SLOW + SLOW * 0.6 * TIME_SLACK, elapsed  # ~0,5 s, pas 1 s
    assert slow_decision["max"] == 2
    assert threading.get_ident() not in slow_decision["threads"]  # jamais dans la boucle


def test_event_loop_stays_responsive_during_a_slow_call(slow_decision):
    async def main():
        task = asyncio.create_task(_call("lire_decision", {"doc_id": "A"}))
        lags = []
        while not task.done():
            t = time.monotonic()
            await asyncio.sleep(0.01)
            lags.append(time.monotonic() - t - 0.01)
        await task
        return lags

    lags = asyncio.run(main())
    # ≤ 50 tours de 10 ms en 0,5 s ; le nombre baisse si asyncio.sleep déborde (runners
    # macOS : +70 ms observés), d'où la borne basse divisée par la marge.
    assert len(lags) >= 20 / TIME_SLACK and max(lags) < 0.1 * TIME_SLACK, (len(lags), max(lags))


def test_limiter_caps_simultaneous_network_calls(slow_decision):
    slow_decision["sleep"] = 0.2
    n = mcp_server.MAX_CONCURRENT_CALLS * 2

    async def main():
        t0 = time.monotonic()
        await asyncio.gather(*(_call("lire_decision", {"doc_id": str(i)}) for i in range(n)))
        return time.monotonic() - t0

    elapsed = asyncio.run(main())
    assert slow_decision["max"] == mcp_server.MAX_CONCURRENT_CALLS
    # deux vagues de 0,2 s (20 ms de tolérance basse : horloge monotone de Windows)
    assert 0.38 <= elapsed < 0.4 + 0.3 * TIME_SLACK, elapsed


def test_local_tools_do_not_queue_behind_lexis(slow_decision):
    """guide et lister_codes répondent pendant que le limiteur est plein."""
    slow_decision["sleep"] = 1.0

    async def main():
        slow = [asyncio.create_task(_call("lire_decision", {"doc_id": str(i)}))
                for i in range(mcp_server.MAX_CONCURRENT_CALLS + 1)]
        await asyncio.sleep(0.1)
        t0 = time.monotonic()
        codes = await _call("lister_codes", {"filtre": "travail"})
        guide = await _call("guide", {})
        dt = time.monotonic() - t0
        await asyncio.gather(*slow)
        return codes, guide, dt

    codes, guide, dt = asyncio.run(main())
    assert "Code du travail" in codes and guide
    assert dt < 0.5 * TIME_SLACK, dt


def test_client_cancellation_lets_the_thread_finish(slow_decision):
    """Annulation : pas d'exception autre que l'annulation, le thread va au bout et libère
    sa place ; l'appel suivant fonctionne."""
    finished = threading.Event()
    impl = mcp_server._lire_decision_impl

    def tracked(client, doc_id):
        try:
            return impl(client, doc_id)
        finally:
            finished.set()

    mcp_server._lire_decision_impl = tracked
    try:
        async def main():
            # Le SDK MCP annule une requête par un CancelScope anyio (notifications/cancelled).
            with anyio.move_on_after(0.1) as scope:
                await _call("lire_decision", {"doc_id": "A"})
            assert scope.cancel_called
            assert finished.is_set()  # l'annulation attend la fin du thread (place gardée)
            assert mcp_server._limiter().borrowed_tokens == 0
            return await _call("lire_decision", {"doc_id": "B"})

        assert asyncio.run(main()) == "décision B"
    finally:
        mcp_server._lire_decision_impl = impl


def test_protocol_ping_parallel_calls_and_cancel(slow_decision, caplog):
    """Par le protocole MCP (session en mémoire) : un ping répond pendant un appel lent, deux
    appels se chevauchent, une annulation du client ne journalise aucune erreur."""
    from mcp import types
    from mcp.shared.memory import create_connected_server_and_client_session

    async def main():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            t0 = time.monotonic()
            slow = asyncio.create_task(session.call_tool("lire_decision", {"doc_id": "A"}))
            await asyncio.sleep(0.05)
            await session.send_ping()
            ping = time.monotonic() - t0
            other = await session.call_tool("lire_decision", {"doc_id": "B"})
            first = await slow
            both = time.monotonic() - t0

            # Annulation : requête envoyée, puis notifications/cancelled.
            req = types.ClientRequest(types.CallToolRequest(
                params=types.CallToolRequestParams(name="lire_decision", arguments={"doc_id": "C"})))
            cancelled = asyncio.create_task(session.send_request(req, types.CallToolResult))
            await asyncio.sleep(0.1)
            await session.send_notification(types.ClientNotification(types.CancelledNotification(
                params=types.CancelledNotificationParams(requestId=session._request_id - 1))))
            with pytest.raises(Exception, match="cancelled"):
                await cancelled
            await asyncio.sleep(SLOW)  # le thread annulé se termine
            after = await session.call_tool("lire_decision", {"doc_id": "D"})
            return ping, both, first, other, after

    caplog.set_level("INFO")
    ping, both, first, other, after = asyncio.run(main())
    assert ping < 0.2 * TIME_SLACK, ping
    assert both < SLOW + SLOW * 0.6 * TIME_SLACK, both
    assert [first.content[0].text, other.content[0].text, after.content[0].text] == \
        ["décision A", "décision B", "décision D"]
    assert not [r for r in caplog.records if r.levelno >= 30], caplog.records


# ──────────────────────────────────────────────
# État partagé entre threads
# ──────────────────────────────────────────────


def test_notice_appended_exactly_once_under_concurrency(monkeypatch, tmp_path):
    monkeypatch.delenv(uc.ENV_DISABLE, raising=False)
    monkeypatch.setattr(uc, "__version__", "0.4.0")
    monkeypatch.setattr(uc, "CACHE_PATH", tmp_path / "update_check.json")
    monkeypatch.setattr(uc, "fetch_latest", lambda *a, **kw: {
        "version": "0.5.0", "url": uc.RELEASES_URL, "published_at": None})
    monkeypatch.setattr(mcp_server, "_get_client", lambda: stub_client())
    monkeypatch.setattr(mcp_server, "_lire_decision_impl",
                        lambda c, d: (time.sleep(0.05), f"décision {d}")[1])
    uc._reset()
    uc.check()
    uc._thread = threading.Thread()  # start() : vérification déjà faite
    try:
        async def main():
            return await asyncio.gather(*(_call("lire_decision", {"doc_id": str(i)}) for i in range(8)))

        outs = asyncio.run(main())
        assert sum("nouvelle version de Lex360" in o for o in outs) == 1
    finally:
        uc._reset()


def test_client_singleton_created_once_under_concurrency(monkeypatch):
    created, refreshed = [], []

    class FakeClient:
        def __init__(self):
            self._started = False
            created.append(self)

        def start(self):
            time.sleep(0.05)  # fenêtre de course élargie
            self._started = True

        def refresh_token(self):
            refreshed.append(1)

    monkeypatch.setattr(mcp_server, "Lex360Client", FakeClient)
    monkeypatch.setattr(mcp_server, "_client", None)
    barrier = threading.Barrier(8)
    got = []

    def worker():
        barrier.wait()
        got.append(mcp_server._get_client())

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert len(created) == 1 and len(got) == 8 and all(c is created[0] for c in got)
    assert len(refreshed) == 7  # les suivants relisent le jeton


def test_token_refresh_never_seen_missing(monkeypatch, tmp_path):
    """Relectures et lectures concurrentes du jeton : jamais de « jeton absent » transitoire."""
    monkeypatch.setenv("LEX_TOKEN", make_jwt(time.time() + 3600))
    tm = TokenManager(tmp_path / "absent.json")
    stop = time.monotonic() + 0.3
    errors = []

    def refresher():
        while time.monotonic() < stop:
            tm.refresh()

    def reader():
        while time.monotonic() < stop:
            try:
                tm.validated_token()
            except Exception as e:  # pragma: no cover - échec du test
                errors.append(e)
                return

    threads = [threading.Thread(target=f) for f in (refresher, refresher, reader, reader)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert not errors, errors[:1]


def test_html_cache_concurrent_fill_and_eviction(monkeypatch):
    html = "<html><body><p>x</p></body></html>"
    c = stub_client(get_text=sse_stream(html))
    monkeypatch.setattr(fetch, "_html_cache", type(fetch._html_cache)())
    errors = []

    def worker(k):
        try:
            for i in range(300):
                assert fetch.fetch_html(c, f"D{(i * 7 + k) % 40}") == html
        except Exception as e:  # pragma: no cover - échec du test
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert not errors, errors[:1]
    assert len(fetch._html_cache) <= fetch._HTML_CACHE_MAX


def test_curl_cffi_session_uses_one_handle_per_thread():
    """Prérequis du partage de la session entre threads : un handle curl par thread."""
    s = Session()
    try:
        assert s._use_thread_local_curl
        mine, other = s.curl, []
        t = threading.Thread(target=lambda: other.append(s.curl))
        t.start()
        t.join(5)
        assert other and other[0] is not mine
    finally:
        s.close()


def test_session_replacement_does_not_break_inflight_request(monkeypatch):
    """Un thread qui remplace la session après un échec ne ferme pas celle qu'un autre
    thread utilise encore ; un seul remplacement pour plusieurs échecs simultanés."""
    release = threading.Event()
    started = threading.Event()
    sessions = []

    class Resp:
        status_code = 200
        content = b'{"ok": true}'
        headers: ClassVar[dict] = {}

    class FakeSession:
        def __init__(self):
            self.closed = False
            sessions.append(self)

        def get(self, url, **kw):
            if "slow" in url:
                started.set()
                assert release.wait(5)
            assert not self.closed
            return Resp()

        def close(self):  # pragma: no cover - ne doit pas arriver
            self.closed = True

    tr = CurlCffiTransport()
    tr._session_factory = FakeSession
    tr.start(make_jwt(None))
    first = tr._session
    out = []
    t = threading.Thread(target=lambda: out.append(tr.get("/api/slow")))
    t.start()
    assert started.wait(5)
    workers = [threading.Thread(target=tr._fresh_session, args=(first,)) for _ in range(4)]
    for w in workers:
        w.start()
    for w in workers:
        w.join(5)
    assert len(sessions) == 2 and tr._session is sessions[1]
    release.set()
    t.join(5)
    assert out == [{"ok": True}] and not first.closed
