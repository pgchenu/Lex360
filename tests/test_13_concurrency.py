"""État partagé entre threads : client, jeton, caches, session curl (appels simultanés des outils :
test_26_mcp_concurrency)."""

import threading
import time

from curl_cffi.requests import Session

from lex360.auth import TokenManager
from lex360.legis import fetch
from lex360.server import session
from lex360.transport import CurlCffiTransport
from tests.conftest import make_jwt, stub_client
from tests.fake_lexis import Resp, sse_stream


def run_threads(*targets) -> None:
    """Lance les fonctions en parallèle, attend leur fin et relaie la première exception."""
    errors = []

    def guarded(target):
        try:
            target()
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=guarded, args=(t,)) for t in targets]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not any(t.is_alive() for t in threads)
    if errors:
        raise errors[0]


def test_client_singleton_created_once(monkeypatch):
    created, refreshed, got = [], [], []
    barrier = threading.Barrier(8)

    class FakeClient:
        def __init__(self):
            self._started = False
            created.append(self)

        def start(self):
            time.sleep(0.05)  # fenêtre de course élargie
            self._started = True

        def refresh_token(self):
            refreshed.append(1)

    monkeypatch.setattr(session, "Lex360Client", FakeClient)
    monkeypatch.setattr(session, "_client", None)

    def worker():
        barrier.wait()
        got.append(session.get_client())

    run_threads(*[worker] * 8)
    assert len(created) == 1 and len(got) == 8 and all(c is created[0] for c in got)
    assert len(refreshed) == 7  # les suivants relisent le jeton


def test_token_refresh_never_seen_missing(monkeypatch, tmp_path):
    """Relectures et lectures concurrentes du jeton : jamais de « jeton absent » transitoire."""
    monkeypatch.setenv("LEX_TOKEN", make_jwt(time.time() + 3600))
    tm = TokenManager(tmp_path / "absent.json")

    def refresher():
        for _ in range(2000):
            tm.refresh()

    def reader():
        for _ in range(2000):
            tm.validated_token()

    run_threads(refresher, refresher, reader, reader)


def test_html_cache_concurrent_fill_and_eviction(monkeypatch):
    html = "<html><body><p>x</p></body></html>"
    c = stub_client(get_text=sse_stream(html))
    monkeypatch.setattr(fetch, "_html_cache", type(fetch._html_cache)())

    def worker(k):
        for i in range(300):
            assert fetch.fetch_html(c, f"D{(i * 7 + k) % 40}") == html

    run_threads(*(lambda k=k: worker(k) for k in range(8)))
    assert len(fetch._html_cache) <= fetch._HTML_CACHE_MAX


def test_curl_cffi_session_uses_one_handle_per_thread():
    """Prérequis du partage de la session entre threads : un handle curl par thread."""
    s = Session()
    try:
        assert s._use_thread_local_curl
        mine, other = s.curl, []
        run_threads(lambda: other.append(s.curl))
        assert other[0] is not mine
    finally:
        s.close()


def test_session_replacement_does_not_break_inflight_request():
    """Un thread qui remplace la session après un échec ne ferme pas celle qu'un autre
    thread utilise encore ; un seul remplacement pour plusieurs échecs simultanés."""
    release, started = threading.Event(), threading.Event()
    sessions, out = [], []

    class FakeSession:
        def __init__(self):
            self.closed = False
            sessions.append(self)

        def get(self, url, **kw):
            started.set()
            assert release.wait(5)
            assert not self.closed
            return Resp(200, '{"ok": true}')

        def close(self):  # pragma: no cover - ne doit pas arriver
            self.closed = True

    tr = CurlCffiTransport()
    tr._session_factory = FakeSession
    tr.start(make_jwt(None))
    first = tr._session

    def replace():
        assert started.wait(5)
        run_threads(*[lambda: tr._fresh_session(first)] * 4)
        assert len(sessions) == 2 and tr._session is sessions[1]
        release.set()

    run_threads(lambda: out.append(tr.get("/api/slow")), replace)
    assert out == [{"ok": True}] and not first.closed
