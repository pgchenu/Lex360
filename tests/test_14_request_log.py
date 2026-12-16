"""Journal local des requêtes (lex360.request_log) : borné, sans donnée personnelle, diagnostic.

Entièrement hors réseau : le chemin du journal est redirigé vers un répertoire temporaire
(fixture `log_path`) et la session curl_cffi est remplacée par un faux.
"""

import json
import os
import stat
import threading

import pytest
from click.testing import CliRunner

from lex360 import __version__
from lex360 import request_log as rl
from lex360.cli import main as cli_main
from lex360.exceptions import Lex360Error
from lex360.transport_curl import CurlCffiTransport

SECRET_DOC = "DOC_SECRET_123ABC"
SECRET_QUERY = "affaire Dupont 22-84.760 résiliation bail commercial"
SECRET_PARAM = "secret-param-987"
SECRET_TOKEN = "TOKEN_SECRET_XYZ"


@pytest.fixture
def log_path(tmp_path, monkeypatch):
    """Journal actif, redirigé vers un fichier temporaire."""
    monkeypatch.delenv(rl.ENV_DISABLE, raising=False)
    path = tmp_path / "requests.jsonl"
    monkeypatch.setattr(rl, "LOG_PATH", path)
    return path


@pytest.mark.skipif(os.name == "nt", reason="droits POSIX (ACL sous Windows)")
def test_log_is_private_and_old_log_restricted(log_path):
    log_path.parent.chmod(0o755)
    log_path.write_text("", encoding="utf-8")
    log_path.chmod(0o644)  # journal d'une version antérieure
    rl.append(_record())
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(log_path.parent.stat().st_mode) == 0o700
    for _ in range(rl.MAX_ENTRIES + 1):  # réécriture : toujours 0600
        rl.append(_record())
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
    assert len(rl.read_entries()) <= rl.KEEP_ENTRIES + 1


def _record(policy="light", outcome="ok", status=200, duration=0.2, attempts=None, nbytes=100):
    return rl.build_record(
        policy=policy, method="GET", outcome=outcome, status=status,
        duration=duration, attempt_list=attempts if attempts is not None else [[duration, None, None]],
        nbytes=nbytes)


# ──────────────────────────────────────────────
# Construction de l'entrée
# ──────────────────────────────────────────────


def test_build_record_fields():
    rec = rl.build_record(policy="document", method="get", outcome="ok", status=200,
                          duration=1.23456, attempt_list=[[0.5, 28, "no_byte"], [0.73, None, None]],
                          nbytes=2048, ts="2026-12-15T10:00:00Z")
    assert rec == {
        "ts": "2026-12-15T10:00:00Z",
        "policy": "document",
        "method": "GET",
        "outcome": "ok",
        "status": 200,
        "duration": 1.23,
        "attempts": 2,
        "attempt_list": [[0.5, 28, "no_byte"], [0.73, None, None]],
        "bytes": 2048,
        "version": __version__,
        "platform": rl.sys.platform,
    }
    line = json.dumps(rec)
    assert set(json.loads(line)) == {"ts", "policy", "method", "outcome", "status", "duration",
                                     "attempts", "attempt_list", "bytes", "version", "platform"}


def test_build_record_ts_is_utc_second_precision():
    rec = rl.build_record(policy="light", method="GET", outcome="ok", status=None,
                          duration=0, attempt_list=[], nbytes=0)
    assert len(rec["ts"]) == 20 and rec["ts"].endswith("Z") and rec["ts"][10] == "T"


# ──────────────────────────────────────────────
# Confidentialité : aucune donnée de la requête dans le journal
# ──────────────────────────────────────────────


class _Resp:
    def __init__(self, status=200, text="{}"):
        self.status_code = status
        self.text = text
        self.headers = {}
        self.content = text.encode()


class _FakeSession:
    def get(self, url, **kw):
        return _Resp()

    def post(self, url, **kw):
        return _Resp()

    def close(self):
        pass


def _fake_transport():
    t = CurlCffiTransport()
    t._session_factory = lambda: _FakeSession()
    t.start(SECRET_TOKEN)
    return t


def test_privacy_no_url_id_query_body_or_token_in_log(log_path):
    t = _fake_transport()
    t.get(f"/api/document/metadata/{SECRET_DOC}", params={"q": SECRET_PARAM})
    t.post("/api/recherche", body={"query": SECRET_QUERY, "filtre": SECRET_DOC})
    raw = log_path.read_text(encoding="utf-8")
    for secret in (SECRET_DOC, SECRET_QUERY, SECRET_PARAM, SECRET_TOKEN,
                   "api/recherche", "api/document", "lexis360intelligence.fr", "query", "Bearer"):
        assert secret not in raw, f"fuite dans le journal : {secret}"
    entries = rl.read_entries(log_path)
    assert len(entries) == 2
    assert {e["policy"] for e in entries} == {"light", "search"}
    assert all(e["outcome"] == "ok" and e["status"] == 200 for e in entries)


class _CurlErr(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


@pytest.mark.parametrize("errors, outcome", [
    # Expiration puis refus de connexion : l'issue est celle de la DERNIÈRE tentative.
    ([(28, "Operation timed out after 6000 milliseconds with 0 bytes received"),
      (7, "Failed to connect to host")], "curl_7"),
    ([(7, "Failed to connect to host"),
      (28, "Operation timed out after 6000 milliseconds with 0 bytes received")], "no_byte"),
])
def test_failure_outcome_is_the_last_attempt(log_path, monkeypatch, errors, outcome):
    from lex360 import transport_curl

    monkeypatch.setattr(transport_curl, "_sleep", lambda s: None)
    queue = list(errors)

    class _Failing(_FakeSession):
        def get(self, url, **kw):
            code, msg = queue.pop(0) if queue else (7, "Failed to connect to host")
            raise _CurlErr(code, msg)

    t = CurlCffiTransport()
    t._session_factory = lambda: _Failing()
    t.start(SECRET_TOKEN)
    monkeypatch.setattr(transport_curl, "max_attempts", lambda: len(errors))
    with pytest.raises(Lex360Error):
        t.get("/api/document/metadata/X")
    (entry,) = rl.read_entries(log_path)
    assert entry["attempts"] == len(errors)
    assert entry["outcome"] == outcome and entry["status"] is None


# ──────────────────────────────────────────────
# Anneau borné
# ──────────────────────────────────────────────


def test_bound_on_entry_count(log_path):
    for i in range(rl.MAX_ENTRIES):
        rl.append(_record(policy="p", duration=i * 0.01))
    assert len(rl.read_entries(log_path)) == rl.MAX_ENTRIES  # au plafond : rien n'est tronqué
    for i in range(rl.MAX_ENTRIES, rl.MAX_ENTRIES + 10):
        rl.append(_record(policy="p", duration=i * 0.01))
    entries = rl.read_entries(log_path)
    # au-delà du plafond, réécriture en ne gardant que les KEEP_ENTRIES dernières entrées ;
    # l'anneau oscille ensuite entre KEEP_ENTRIES et MAX_ENTRIES, jamais au-dessus
    assert rl.KEEP_ENTRIES <= len(entries) <= rl.MAX_ENTRIES
    assert entries[-1]["duration"] == pytest.approx((rl.MAX_ENTRIES + 9) * 0.01, abs=0.01)


def test_bound_on_size(log_path):
    # 450 entrées de ~610 octets : > 256 Ko mais < 500 entrées, c'est la taille qui tranche ;
    # 400 entrées tiennent sous les 256 Ko
    pad = "x" * 400
    for _ in range(450):
        rec = _record()
        rec["pad"] = pad
        rl.append(rec)
    assert log_path.stat().st_size <= rl.MAX_BYTES
    entries = rl.read_entries(log_path)
    assert len(entries) < 450  # la taille a déclenché la réécriture avant la limite de 500 entrées
    assert rl.KEEP_ENTRIES <= len(entries) <= rl.MAX_ENTRIES


def test_many_writes_respect_both_bounds(log_path):
    for i in range(1200):
        rl.append(_record(policy=f"p{i % 3}", duration=0.01 * (i % 7)))
    entries = rl.read_entries(log_path)
    assert rl.KEEP_ENTRIES <= len(entries) <= rl.MAX_ENTRIES
    assert log_path.stat().st_size <= rl.MAX_BYTES
    assert all(isinstance(e, dict) for e in entries)


def test_malformed_lines_are_skipped(log_path):
    good = json.dumps(_record(policy="light"))
    log_path.write_text("\n".join([
        good, "{pas du json", "", "[1, 2]", '"texte"', json.dumps(_record(policy="search")),
    ]) + "\n", encoding="utf-8")
    entries = rl.read_entries(log_path)
    assert [e["policy"] for e in entries] == ["light", "search"]


def test_missing_log_reads_as_empty(tmp_path):
    assert rl.read_entries(tmp_path / "absent.jsonl") == []


# ──────────────────────────────────────────────
# Désactivation et silence
# ──────────────────────────────────────────────


@pytest.mark.parametrize("value, off", [("1", True), ("true", True), ("oui", True), ("0", False), ("", False)])
def test_opt_out_env(monkeypatch, tmp_path, value, off):
    monkeypatch.setenv(rl.ENV_DISABLE, value)
    assert rl.disabled() is off


def test_opt_out_writes_nothing(log_path, monkeypatch):
    monkeypatch.setenv(rl.ENV_DISABLE, "1")
    rl.append(_record())
    assert not log_path.exists()
    t = _fake_transport()
    t.get("/api/whoami")
    assert not log_path.exists()


def test_logging_never_raises_and_request_still_works(log_path, monkeypatch, tmp_path):
    blocker = tmp_path / "fichier"
    blocker.write_text("x")
    monkeypatch.setattr(rl, "LOG_PATH", blocker / "requests.jsonl")  # parent = fichier
    rl.append(_record())  # ne lève rien
    t = _fake_transport()
    assert t.get("/api/whoami") == {}  # la requête réussit malgré tout


# ──────────────────────────────────────────────
# Concurrence
# ──────────────────────────────────────────────


def test_concurrent_threads_produce_only_valid_lines(log_path):
    def worker(k):
        for i in range(25):
            rl.append(_record(policy=f"p{k}", duration=0.01 * i))

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    lines = [line for line in log_path.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 200  # sous le plafond : aucune perte
    policies = set()
    for line in lines:
        rec = json.loads(line)  # toute ligne est un JSON valide
        assert rec["outcome"] == "ok"
        policies.add(rec["policy"])
    assert policies == {f"p{k}" for k in range(8)}


# ──────────────────────────────────────────────
# Diagnostic (CLI)
# ──────────────────────────────────────────────


@pytest.fixture
def synthetic_log(log_path):
    rl.append(_record(policy="search", outcome="ok", status=200, duration=0.2))
    rl.append(_record(policy="search", outcome="ok", status=200, duration=0.4))
    rl.append(_record(policy="document", outcome="http_5xx", status=500, duration=3.0,
                      attempts=[[3.0, None, None]]))
    rl.append(_record(policy="document", outcome="no_byte", status=None, duration=6.0,
                      attempts=[[3.0, 28, "no_byte"], [3.0, 28, "no_byte"]], nbytes=0))
    return log_path


def test_summarize_aggregates(synthetic_log):
    s = rl.summarize(rl.read_entries(synthetic_log))
    assert s["count"] == 4 and s["first"] <= s["last"]
    search, document = s["policies"]["search"], s["policies"]["document"]
    assert search["count"] == 2 and search["success_rate"] == 1.0
    assert search["p50"] == 0.2 and search["max"] == 0.4 and search["retry_share"] == 0.0
    assert document["count"] == 2 and document["success_rate"] == 0.0
    assert document["p50"] == 3.0 and document["max"] == 6.0
    assert document["retry_share"] == 0.5  # 1 des 2 entrées a nécessité une nouvelle tentative
    assert document["failures"] == {"http_5xx (500)": 1, "no_byte": 1}
    assert s["versions"] == [__version__]


def test_diagnostic_command_output(synthetic_log):
    out = CliRunner().invoke(cli_main, ["diagnostic", "--hors-ligne"]).output
    assert "## Journal des requêtes" in out
    assert "- 4 requête(s)" in out
    assert "| recherche | 2 | 100% | 0.20 s | 0.40 s | 0.40 s | 0% | — |" in out
    assert "| contenu | 2 | 0% | 3.00 s | 6.00 s | 6.00 s | 50% | HTTP 500 ×1, aucun octet reçu" in out
    assert f"Lex360 {__version__}" in out and "Certificats : certifi" in out


def test_diagnostic_empty_log(log_path):
    out = CliRunner().invoke(cli_main, ["diagnostic", "--hors-ligne"]).output
    assert "Aucune requête enregistrée" in out


def test_diagnostic_effacer(synthetic_log):
    result = CliRunner().invoke(cli_main, ["diagnostic", "--effacer"])
    assert result.exit_code == 0
    assert "Journal effacé : 4 entrée(s)" in result.output
    assert not synthetic_log.exists()
