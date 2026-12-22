"""Cache disque des réponses Lexis (lex360/disk_cache.py) et repli sur copie périmée.

Entièrement hors ligne : `CurlCffiTransport._call` est remplacé par un scénario (résultats
HTTP ou exceptions) ; le reste du transport (contrôle des statuts, JSON, cache) est réel.
Le cache est pointé vers un répertoire temporaire (jamais ~/.lex360).
"""

import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time

import pytest
from click.testing import CliRunner

from lex360 import cli, disk_cache
from lex360.exceptions import (
    CertificateError,
    GraphTimeoutError,
    IncompleteResponseError,
    LexisHangError,
    NetworkError,
    NotFoundError,
    ServerError,
    TokenRejectedError,
    technical_details,
)
from lex360.transport import CurlCffiTransport
from tests.conftest import _b64
from tests.fake_lexis import sse_stream

DAY = 86400

DECISION = "/api/document/records/JP_KODCASS-0519779_0KRH"
DOCTRINE = "/api/document/records/EN_KEJC-238100_0KR8"
CODE_ART = "/api/document/records/LG_SLD-LEGIARTI000032041571_0WJN"
META_DEC = "/api/document/metadata/JP_KODCASS-0519779_0KRH"
LINKS = "/api/navigation/links/JP_KODCASS-0519779_0KRH"
SEARCH = "/api/recherche//search"
AGG = "/api/recherche//aggregate"

HTML = "<html><head></head><body><p>Attendu que la Cour…</p></body></html>"
SSE = sse_stream(HTML)
META_JSON = '{"document": {"title": "Cass. soc., 28 juin 2024"}}'
LINKS_JSON = '[{"title": "Décisions liées", "links": []}]'
SEARCH_JSON = '{"data": {"total": 0, "hits": []}}'


def jwt(sub="user-a", account="acc-1", exp=None):
    payload = {"sub": sub, "accountUniqueId": account, "exp": exp or time.time() + 3600}
    return f"{_b64({'alg': 'none'})}.{_b64(payload)}.c2ln"


@pytest.fixture
def cache(tmp_path, monkeypatch):
    """Cache actif dans un répertoire temporaire neuf."""
    monkeypatch.delenv(disk_cache.ENV_DISABLE, raising=False)
    monkeypatch.delenv(disk_cache.ENV_MAX_MB, raising=False)
    path = tmp_path / "lexdir" / "cache.sqlite3"
    monkeypatch.setattr(disk_cache, "CACHE_PATH", path)
    disk_cache.reset_state()
    yield path
    disk_cache.reset_state()


@pytest.fixture
def clock(monkeypatch):
    """Horloge du cache contrôlée : clock.advance(secondes)."""
    class Clock:
        now = time.time()

        def advance(self, s):
            self.now += s

    c = Clock()
    monkeypatch.setattr(disk_cache, "_now", lambda: c.now)
    return c


def res(body, status=200):
    return {"status": status, "body": body, "content": body.encode(), "method": "GET",
            "headers": {}}


class Scripted(CurlCffiTransport):
    """Transport dont `_call` rejoue un scénario : dict résultat HTTP ou exception."""

    def __init__(self, *script, token=None):
        super().__init__()
        self.script = list(script)
        self.calls = []
        self._session = object()
        self._token = token or jwt()

    def push(self, *steps):
        self.script.extend(steps)

    def _call(self, method, url, path, **kw):
        self.calls.append((method, path))
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        return step


def get(t, path):
    return t.get_text(path) if path.startswith("/api/document/records/") else t.get(path)


# ── classification, TTL ──

class TestKinds:
    @pytest.mark.parametrize("method,path,kind", [
        ("GET", DECISION, "decision"),
        ("GET", "/api/document/records/JU_KODCA-0001_0KRH", "decision"),
        ("GET", "/api/document/records/JK_KJ-0001", "decision"),
        ("GET", META_DEC, "decision"),
        ("GET", DOCTRINE, "doctrine"),
        ("GET", "/api/document/records/PS_KPRE-1234", "doctrine"),
        ("GET", "/api/navigation/generate-toc/EN_KEJC-238100_0KR8", "doctrine"),
        ("GET", CODE_ART, "legis"),
        ("GET", "/api/document/records/XX_INCONNU", "legis"),
        ("GET", "/api/navigation/codes/SLD-LEGITEXT000006070721", "legis"),
        ("GET", LINKS, "graph"),
        ("POST", "/api/navigation/time-line", "graph"),
        ("POST", AGG, "graph"),
        ("POST", SEARCH, "search"),
        ("POST", "/api/document/records/JP_X/pdf", None),
        ("GET", "/api/autre/chose", None),
    ])
    def test_kind_for(self, method, path, kind):
        assert disk_cache.kind_for(method, path) == kind

    def test_ttl_table(self):
        k = disk_cache.KINDS
        assert k["decision"].ttl == 30 * DAY
        assert k["doctrine"].ttl == 7 * DAY
        assert k["legis"].ttl == 1 * DAY
        assert k["graph"].ttl == 1 * DAY
        assert k["search"].ttl == 600
        assert k["decision"].keep == 90 * DAY
        assert not k["search"].stale_ok
        assert all(k[n].stale_ok for n in ("decision", "doctrine", "legis", "graph"))

    def test_override_for_internal_searches(self):
        with disk_cache.kind_override("legis"):
            assert disk_cache.kind_for("POST", SEARCH) == "legis"
        assert disk_cache.kind_for("POST", SEARCH) == "search"


# ── fraîcheur ──

class TestFreshness:
    def test_second_read_is_a_hit(self, cache):
        t = Scripted(res(SSE))
        assert t.get_text(DECISION) == SSE
        assert t.get_text(DECISION) == SSE
        assert len(t.calls) == 1
        c = disk_cache.stats()["counters"]
        assert c["hit"] == 1 and c["store"] == 1

    def test_json_hit_returns_equal_value(self, cache):
        t = Scripted(res(META_JSON))
        assert t.get(META_DEC) == json.loads(META_JSON)
        assert t.get(META_DEC) == json.loads(META_JSON)
        assert len(t.calls) == 1

    @pytest.mark.parametrize("path,body,ttl", [
        (DECISION, SSE, 30 * DAY),
        (DOCTRINE, SSE, 7 * DAY),
        (CODE_ART, SSE, 1 * DAY),
        (LINKS, "[]", 1 * DAY),
    ])
    def test_ttl_per_type(self, cache, clock, path, body, ttl):
        t = Scripted(res(body), res(body))
        get(t, path)
        clock.advance(ttl - 60)
        get(t, path)
        assert len(t.calls) == 1  # encore frais
        clock.advance(120)
        get(t, path)
        assert len(t.calls) == 2  # périmé : Lexis interrogé, copie renouvelée

    def test_search_ttl_10_minutes(self, cache, clock):
        body = {"q": "bail", "to": str(int(time.time() * 1000))}
        t = Scripted(res(SEARCH_JSON), res(SEARCH_JSON))
        t.post(SEARCH, body)
        clock.advance(540)
        t.post(SEARCH, dict(body, to=str(int(time.time() * 1000) + 540_000)))
        assert len(t.calls) == 1  # « to » proche de maintenant : même clé
        clock.advance(120)
        t.post(SEARCH, body)
        assert len(t.calls) == 2

    def test_explicit_old_date_bound_is_part_of_key(self):
        a = disk_cache.make_key("x", "POST", SEARCH, None, {"q": "a", "to": "1000"})
        b = disk_cache.make_key("x", "POST", SEARCH, None, {"q": "a", "to": "2000"})
        assert a != b


# ── jamais d'erreur ni de réponse partielle en cache ──

TOC = "/api/navigation/generate-toc/EN_KEJC-238100_0KR8"
TREE = "/api/navigation/codes/SLD-LEGITEXT000006070721"
INCOMPLETE_STREAMS = {
    "sans contenu": "id: x\nevent: DOCVIEW\ndata: {\"links\": []}\n\n",
    "coupé en route": "id: x\nevent: DOCVIEW\ndata: <html><body><p>Attendu que la Cour",
    "page HTML": "<!DOCTYPE html>\n<html>\n<body>\n<h1>Maintenance</h1>\n</body>\n</html>",
    "vide": "",
}


class TestNeverCached:
    @pytest.mark.parametrize("bad,exc", [
        (res('{"m": "x"}', 404), NotFoundError),
        (res('{"m": "x"}', 500), ServerError),
        (res('{"m": "x"}', 401), TokenRejectedError),
        (res("pas du json", 200), Exception),
    ])
    def test_errors_not_stored(self, cache, bad, exc):
        t = Scripted(bad, res(META_JSON))
        with pytest.raises(exc):
            t.get(META_DEC)
        assert t.get(META_DEC) == json.loads(META_JSON)
        assert len(t.calls) == 2
        assert disk_cache.stats()["counters"].get("store") == 1

    @pytest.mark.parametrize("partial", INCOMPLETE_STREAMS.values(), ids=INCOMPLETE_STREAMS)
    def test_incomplete_document_not_stored(self, cache, partial):
        t = Scripted(res(partial), res(SSE))
        with pytest.raises(IncompleteResponseError) as error:
            t.get_text(DECISION)
        assert "Attendu que" not in technical_details(error.value)  # jamais le texte de la décision
        assert disk_cache.stats()["entries"] == 0
        assert t.get_text(DECISION) == SSE

    @pytest.mark.parametrize("path", [META_DEC, LINKS, TOC, TREE])
    @pytest.mark.parametrize("body", ['{"error": "indisponible"}', '{"message": "Internal error"}', "null", '"non"'])
    def test_error_sent_with_status_200(self, cache, path, body):
        t = Scripted(res(body))
        with pytest.raises(IncompleteResponseError):
            t.get(path)
        assert disk_cache.stats()["entries"] == 0

    @pytest.mark.parametrize("path, body", [
        (META_DEC, '{"ok": 1}'), (LINKS, '{"links": []}'), (TREE, '{"root": []}'), (TOC, "{}")])
    def test_unexpected_shape_is_returned_but_not_stored(self, cache, path, body):
        t = Scripted(res(body), res(body))
        assert t.get(path) == t.get(path) == json.loads(body)
        assert len(t.calls) == 2 and disk_cache.stats()["entries"] == 0

    @pytest.mark.parametrize("body", ['{"data": null}', '{"error": "timeout"}'])
    def test_search_without_results_section_is_a_failure(self, cache, body):
        """Sinon l'agent lirait « Aucun résultat »."""
        with pytest.raises(IncompleteResponseError):
            Scripted(res(body)).post(SEARCH, {"q": "bail"})

    def test_validation_applies_without_cache(self, cache, monkeypatch):
        monkeypatch.setenv(disk_cache.ENV_DISABLE, "1")
        with pytest.raises(IncompleteResponseError):
            Scripted(res('{"error": "indisponible"}')).get(META_DEC)

    @pytest.mark.parametrize("path, bad, good", [
        (DECISION, INCOMPLETE_STREAMS["coupé en route"], SSE), (META_DEC, '{"error": "x"}', META_JSON)])
    def test_bad_copy_from_an_older_version_is_replaced(self, cache, path, bad, good):
        t = Scripted(res(good))
        key = disk_cache.make_key(disk_cache.account_id(t._token), "GET", path)
        assert disk_cache.store(key, "decision", bad)
        get(t, path)
        assert len(t.calls) == 1 and disk_cache.lookup(key).text == good

    def test_exports_not_cached(self, cache):
        assert disk_cache.kind_for("POST", "/api/document/records/JP_X/docx") is None


# ── repli sur copie périmée ──

FAILURES = [
    LexisHangError(4, 24.5, ["no_byte"] * 4),
    NetworkError("réseau"),
    CertificateError("/tmp/ca.pem"),
    ServerError("HTTP 503", status_code=503),
    GraphTimeoutError(body="api-graph Gateway Timeout"),
]


class TestStale:
    @pytest.mark.parametrize("exc", FAILURES, ids=lambda e: type(e).__name__)
    def test_stale_served_on_lexis_failure(self, cache, clock, exc):
        t = Scripted(res(LINKS_JSON), exc)
        t.get(LINKS)
        clock.advance(2 * DAY)  # périmé (graph : 1 jour), encore conservé (30 jours)
        with disk_cache.track_stale() as served:
            assert t.get(LINKS) == json.loads(LINKS_JSON)
        assert len(served) == 1
        assert disk_cache.stats()["counters"]["stale"] == 1

    def test_stale_served_on_bodyless_document(self, cache, clock):
        t = Scripted(res(SSE), res("id: x\ndata: {}\n"))
        t.get_text(DECISION)
        clock.advance(31 * DAY)
        with disk_cache.track_stale() as served:
            assert t.get_text(DECISION) == SSE
        assert served

    @pytest.mark.parametrize("exc", [
        TokenRejectedError("refusé", status_code=401),
        NotFoundError("absent"),
    ], ids=lambda e: type(e).__name__)
    def test_no_stale_for_non_lexis_errors(self, cache, clock, exc):
        t = Scripted(res(SSE), exc)
        t.get_text(DECISION)
        clock.advance(31 * DAY)
        with pytest.raises(type(exc)):
            t.get_text(DECISION)

    def test_no_stale_for_searches(self, cache, clock):
        t = Scripted(res(SEARCH_JSON), LexisHangError(3, 10.0, []))
        t.post(SEARCH, {"q": "bail"})
        clock.advance(601)
        with pytest.raises(LexisHangError):
            t.post(SEARCH, {"q": "bail"})

    def test_no_stale_beyond_keep(self, cache, clock):
        t = Scripted(res(SSE), res(SSE), NetworkError("réseau"))
        t.get_text(DECISION)
        clock.advance(91 * DAY)
        t.get_text(CODE_ART)  # une écriture purge les entrées dont la conservation a expiré
        with pytest.raises(NetworkError):
            t.get_text(DECISION)

    def test_note_text(self):
        ts = time.mktime((2026, 12, 12, 10, 0, 0, 0, 0, -1))
        assert disk_cache.stale_note([ts]) == (
            "⚠ Anomalie : Lexis 360 ne répond pas : version en cache du 12/12/2026 "
            "(peut ne pas refléter les dernières modifications).")
        assert disk_cache.stale_note([]) == ""


# ── clé, compte, confidentialité ──

class TestKeyAndPrivacy:
    def test_key_independent_of_token(self, cache):
        t1, t2 = jwt(exp=time.time() + 100), jwt(exp=time.time() + 9999)
        assert t1 != t2
        assert disk_cache.account_id(t1) == disk_cache.account_id(t2)
        a = Scripted(res(SSE), token=t1)
        a.get_text(DECISION)
        b = Scripted(token=t2)  # nouveau jeton, même utilisateur : copie partagée
        assert b.get_text(DECISION) == SSE
        assert b.calls == []

    def test_other_account_does_not_share(self, cache):
        assert disk_cache.account_id(jwt(sub="a")) != disk_cache.account_id(jwt(sub="b"))
        Scripted(res(SSE), token=jwt(sub="a")).get_text(DECISION)
        other = Scripted(res(SSE), token=jwt(sub="b"))
        other.get_text(DECISION)
        assert len(other.calls) == 1

    def test_token_never_stored(self, cache):
        tok = jwt(sub="secret-user")
        Scripted(res(SSE), token=tok).get_text(DECISION)
        disk_cache.reset_state()
        raw = b"".join(p.read_bytes() for p in cache.parent.iterdir() if p.is_file())
        for needle in (tok, tok.split(".")[1], "secret-user", "JP_KODCASS"):
            assert needle.encode() not in raw

    def test_unreadable_token_is_anon(self):
        assert disk_cache.account_id(None) == "anon"
        assert disk_cache.account_id("pas-un-jwt") == "anon"

    @pytest.mark.skipif(os.name == "nt", reason="droits POSIX (ACL sous Windows)")
    def test_permissions(self, cache):
        Scripted(res(SSE)).get_text(DECISION)
        assert stat.S_IMODE(cache.stat().st_mode) == 0o600
        assert stat.S_IMODE(cache.parent.stat().st_mode) == 0o700
        for suffix in ("-wal", "-shm"):
            p = cache.with_name(cache.name + suffix)
            if p.exists():
                assert stat.S_IMODE(p.stat().st_mode) & 0o077 == 0


# ── bornes, robustesse ──

class TestRobustness:
    def test_lru_size_bound(self, cache, monkeypatch):
        monkeypatch.setenv(disk_cache.ENV_MAX_MB, "1")
        limit = disk_cache.max_bytes()
        keep = "k-keep"
        disk_cache.store(keep, "decision", os.urandom(50_000).hex())
        for i in range(40):
            disk_cache.store(f"k{i}", "decision", os.urandom(50_000).hex())  # ~50 Ko compressés
            assert disk_cache.lookup(keep) is not None  # lu à chaque tour : le plus récent
        s = disk_cache.stats()
        assert s["bytes"] <= limit
        assert s["counters"]["evicted"] > 0
        assert disk_cache.lookup("k0") is None  # le moins récemment lu est parti
        assert disk_cache.lookup(keep) is not None

    def test_corrupt_db_is_recreated(self, cache):
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_bytes(b"ceci n'est pas une base SQLite" * 100)
        t = Scripted(res(SSE))
        assert t.get_text(DECISION) == SSE
        assert t.get_text(DECISION) == SSE
        assert len(t.calls) == 1

    def test_corruption_while_open(self, cache):
        assert disk_cache.store("a", "decision", "x")
        disk_cache.reset_state()
        cache.write_bytes(b"\0garbage" * 1000)
        for suffix in ("-wal", "-shm"):
            cache.with_name(cache.name + suffix).unlink(missing_ok=True)
        assert disk_cache.lookup("a") is None
        assert disk_cache.store("b", "decision", "y")
        assert disk_cache.lookup("b").text == "y"

    def test_damaged_entry_is_the_only_one_lost(self, cache):
        disk_cache.store("a", "decision", "x")
        disk_cache.store("b", "decision", "y")
        disk_cache._connection().execute("UPDATE entries SET body = ? WHERE key = 'a'", (b"abime",))
        assert disk_cache.lookup("a") is None
        assert disk_cache.lookup("b").text == "y"  # le cache reste utilisable
        assert disk_cache.stats()["entries"] == 1

    def test_copy_is_served_while_another_process_writes(self, cache):
        disk_cache.store("a", "decision", "x")
        disk_cache._connection().execute("PRAGMA busy_timeout=20")
        other = sqlite3.connect(cache, isolation_level=None)
        other.execute("BEGIN IMMEDIATE")
        try:
            assert disk_cache.lookup("a").text == "x"
        finally:
            other.execute("ROLLBACK")
            other.close()

    def test_unusable_location_degrades_silently(self, tmp_path, monkeypatch):
        monkeypatch.delenv(disk_cache.ENV_DISABLE, raising=False)
        blocker = tmp_path / "fichier"
        blocker.write_text("x")
        monkeypatch.setattr(disk_cache, "CACHE_PATH", blocker / "sous" / "cache.sqlite3")
        disk_cache.reset_state()
        try:
            t = Scripted(res(SSE), res(SSE))
            assert t.get_text(DECISION) == SSE
            assert t.get_text(DECISION) == SSE
            assert len(t.calls) == 2
        finally:
            disk_cache.reset_state()

    def test_opt_out(self, cache, monkeypatch):
        monkeypatch.setenv(disk_cache.ENV_DISABLE, "1")
        t = Scripted(res(SSE), res(SSE))
        t.get_text(DECISION)
        t.get_text(DECISION)
        assert len(t.calls) == 2
        assert not cache.exists()

    def test_concurrent_threads(self, cache):
        errors = []

        def worker(n):
            try:
                for i in range(40):
                    key = f"k{(n * 7 + i) % 20}"
                    disk_cache.store(key, "doctrine", f"v-{key}")
                    e = disk_cache.lookup(key)
                    assert e is None or e.text == f"v-{key}"
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert errors == []
        assert disk_cache.stats()["entries"] == 20

    def test_concurrent_transports(self, cache):
        """8 threads lisent les mêmes documents : chaque contenu reste intact."""
        paths = [f"/api/document/records/JP_DOC{i}" for i in range(4)]
        bodies = {p: sse_stream(HTML.replace("Cour", p)) for p in paths}
        errors = []

        class Multi(Scripted):
            def _call(self, method, url, path, **kw):
                return res(bodies[path])

        def worker():
            t = Multi()
            try:
                for _ in range(10):
                    for p in paths:
                        assert t.get_text(p) == bodies[p]
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert errors == []

    def test_second_process_shares_file(self, cache):
        disk_cache.store("local", "decision", "ici")
        code = (
            "import sys, pathlib\n"
            "from lex360 import disk_cache\n"
            "disk_cache.CACHE_PATH = pathlib.Path(sys.argv[1])\n"
            "assert disk_cache.lookup('local').text == 'ici'\n"
            "assert disk_cache.store('remote', 'decision', 'là-bas')\n"
        )
        env = {k: v for k, v in os.environ.items() if k != disk_cache.ENV_DISABLE}
        subprocess.run([sys.executable, "-c", code, str(cache)], check=True, env=env, timeout=60)
        assert disk_cache.lookup("remote").text == "là-bas"


class TestNeverCut:
    """Une copie est rendue en entier ou pas du tout."""

    def test_eviction_removes_whole_entries(self, cache, clock, monkeypatch):
        monkeypatch.setenv(disk_cache.ENV_MAX_MB, "1")
        bodies = {f"k{i}": f"« {i} — œuvre » {os.urandom(50_000).hex()} fin n° {i}" for i in range(40)}
        for key, text in bodies.items():
            clock.advance(1)
            assert disk_cache.store(key, "decision", text)
        found = {key: entry.text for key in bodies if (entry := disk_cache.lookup(key))}
        assert 0 < len(found) < len(bodies)
        assert found == {key: bodies[key] for key in list(bodies)[-len(found):]}  # les plus récentes, à l'octet près
        rows = disk_cache._connection().execute("SELECT key, size, length(body) FROM entries").fetchall()
        assert {row[0] for row in rows} == set(found)
        assert all(size == length + disk_cache._ENTRY_OVERHEAD for _, size, length in rows)

    def test_error_during_the_write(self, cache, monkeypatch):
        """La réponse est rendue ; après redémarrage, la copie manque, au lieu d'être partielle."""
        real = disk_cache._bump

        def broken(conn, name):
            if name == "store":  # l'entrée est déjà insérée, la transaction reste ouverte
                assert conn.in_transaction and conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 1
                raise OSError("disque plein")
            real(conn, name)

        t = Scripted(res(SSE), res(SSE))
        monkeypatch.setattr(disk_cache, "_bump", broken)
        assert t.get_text(DECISION) == SSE
        monkeypatch.setattr(disk_cache, "_bump", real)
        disk_cache.reset_state()
        assert disk_cache.stats()["entries"] == 0
        assert t.get_text(DECISION) == t.get_text(DECISION) == SSE
        assert len(t.calls) == 2 and disk_cache.stats()["entries"] == 1

    @pytest.mark.parametrize("key", ["nouveau", "ancien"])
    def test_process_killed_during_the_write(self, cache, key):
        """Plusieurs Mo : SQLite a déjà écrit des pages sur le disque quand le processus meurt."""
        old = "texte ancien " * 1000
        assert disk_cache.store("ancien", "decision", old)
        disk_cache.reset_state()
        code = (
            "import os, pathlib, sys\n"
            "from lex360 import disk_cache\n"
            "disk_cache.CACHE_PATH = pathlib.Path(sys.argv[1])\n"
            "wal = pathlib.Path(sys.argv[1] + '-wal')\n"
            "def die(conn, name):\n"
            "    os._exit(9 if wal.stat().st_size > 1_000_000 else 1)\n"
            "disk_cache._bump = die\n"
            "disk_cache.store(sys.argv[2], 'decision', os.urandom(6_000_000).hex())\n"
        )
        env = {k: v for k, v in os.environ.items() if k not in (disk_cache.ENV_DISABLE, disk_cache.ENV_MAX_MB)}
        assert subprocess.run([sys.executable, "-c", code, str(cache), key], env=env, timeout=60).returncode == 9
        assert disk_cache.lookup("nouveau") is None
        assert disk_cache.lookup("ancien").text == old
        assert disk_cache.store(key, "decision", "suite") and disk_cache.lookup(key).text == "suite"


# ── CLI ──

class TestCli:
    def test_diagnostic_shows_cache_and_purges(self, cache, monkeypatch, tmp_path):
        from lex360 import request_log
        monkeypatch.setattr(request_log, "LOG_PATH", tmp_path / "requests.jsonl")
        t = Scripted(res(SSE), res(LINKS_JSON))
        t.get_text(DECISION)
        t.get_text(DECISION)
        t.get(LINKS)
        runner = CliRunner()
        out = runner.invoke(cli.main, ["diagnostic", "--hors-ligne"]).output
        assert "## Cache disque" in out
        assert ": 2 entrées, " in out
        assert "décisions 1 (1 à jour)" in out and "liens et citations 1 (1 à jour)" in out
        assert "des lectures servies par le cache (1/" in out
        out = runner.invoke(cli.main, ["diagnostic", "--vider-cache"]).output
        assert "Cache vidé : 2 entrées supprimées (" in out
        assert disk_cache.stats()["entries"] == 0

    def test_diagnostic_without_cache_file(self, cache):
        out = CliRunner().invoke(cli.main, ["diagnostic", "--hors-ligne"]).output
        assert "vide (aucun fichier)" in out
