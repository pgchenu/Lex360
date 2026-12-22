"""Diagnostic (lex360.diagnostic) et signalement (lex360.issue_report), hors réseau.

Le test de connexion est simulé par un faux objet curl ; journal, cache, cache de mise à
jour et fichier de jeton pointent vers des chemins temporaires.
"""

import asyncio
import re
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import certifi
import pytest
from click.testing import CliRunner
from curl_cffi import CurlError, CurlInfo, CurlOpt

from lex360 import (
    __version__,
    diagnostic,
    disk_cache,
    issue_report,
    legis,
    settings,
)
from lex360 import request_log as rl
from lex360 import update_check as uc
from lex360.auth import TokenManager
from lex360.cli import main as cli_main
from lex360.diagnostic import actions, connection_test, facts
from lex360.exceptions import (
    APIError,
    CertificateError,
    ExpiredTokenError,
    GraphTimeoutError,
    LexisHangError,
    NotFoundError,
    ServerError,
    TokenRejectedError,
)
from lex360.mcp_server import mcp
from lex360.server import errors, session
from lex360.server.errors import REPORT_HINT, handle_error
from lex360.server.guide import build_guide
from lex360.server.guide import prompt as guide_prompt
from lex360.server.tooling import MAX_CONCURRENT_CALLS
from tests.conftest import TIME_SLACK, _b64, stub_client

TOOLS = mcp._tool_manager._tools
HOME = str(Path.home())
DOC_ID = "JP_KODCASS-0519779_0KRH"
SECRET_SUB = "sub-tres-secret-42"


def jwt(exp=None, iat=None) -> str:
    payload = {"sub": SECRET_SUB, "accountUniqueId": "ACC-99", "email": "avocat@cabinet.fr"}
    if exp is not None:
        payload["exp"] = exp
    if iat is not None:
        payload["iat"] = iat
    return f"{_b64({'alg': 'RS256'})}.{_b64(payload)}.c2lnbmF0dXJlLXNlY3JldGU"


def fake_curl(status=200, body=b'{"email": "avocat@cabinet.fr", "lastName": "Dupont"}',
              exc=None, calls=None):
    """Faux curl : enregistre les options, écrit `body` ou lève `exc`."""
    class FakeCurl:
        def __init__(self):
            self.opts = {}

        def setopt(self, opt, value):
            self.opts[opt] = value

        def impersonate(self, target, default_headers=True):
            self.opts["impersonate"] = target

        def perform(self):
            if calls is not None:
                calls.append(self.opts)
            if exc is not None:
                raise exc
            self.opts[CurlOpt.WRITEDATA].write(body)

        def getinfo(self, info):
            if info == CurlInfo.RESPONSE_CODE:
                return status
            if info == CurlInfo.HTTP_VERSION:
                return 3
            return 0.05

        def close(self):
            pass
    return FakeCurl


@pytest.fixture
def iso(tmp_path, monkeypatch):
    """Environnement isolé : chemins temporaires, aucune variable de jeton, proxy, certificats."""
    for var in ("LEX_TOKEN", "SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE",
                *facts.PROXY_VARS, "LEX360_TIMEOUT_SCALE", "LEX360_MAX_ATTEMPTS",
                "LEX360_CACHE_MAX_MB", "LEX360_DEBUG"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv(rl.ENV_DISABLE, raising=False)
    monkeypatch.delenv(disk_cache.ENV_DISABLE, raising=False)
    monkeypatch.setattr(rl, "LOG_PATH", tmp_path / "requests.jsonl")
    monkeypatch.setattr(disk_cache, "CACHE_PATH", tmp_path / "cache.sqlite3")
    disk_cache.reset_state()
    monkeypatch.setattr(uc, "CACHE_PATH", tmp_path / "update_check.json")
    monkeypatch.setattr(uc, "_latest", None)
    token_path = tmp_path / "token.json"
    monkeypatch.setattr(TokenManager.__init__, "__defaults__", (token_path,))
    monkeypatch.setattr(actions, "_last_probe", None)
    monkeypatch.setattr(connection_test, "_curl_factory", fake_curl())
    monkeypatch.setattr(errors, "_lexis_failures", 0)
    yield tmp_path
    disk_cache.reset_state()


def _log(policy="document", outcome="ok", status=200, attempts=1, ts=None):
    rl.append(rl.build_record(policy=policy, method="GET", outcome=outcome, status=status,
                              duration=0.3, attempt_list=[[0.3, None, None]] * attempts,
                              nbytes=100, ts=ts))


def _text(result) -> str:
    content = result[0] if isinstance(result, tuple) else result
    return "".join(getattr(c, "text", "") for c in content)


async def _call(name, args):
    return _text(await mcp.call_tool(name, args))


def assert_safe(out: str, token: str | None = None):
    """Aucun secret, aucun chemin personnel, aucun identifiant de document."""
    assert HOME not in out
    assert DOC_ID not in out
    assert SECRET_SUB not in out and "avocat@cabinet.fr" not in out and "Dupont" not in out
    if token:
        for part in token.split("."):
            assert part not in out


# ──────────────────────────────────────────────
# Jeton
# ──────────────────────────────────────────────


class TestToken:
    def test_missing(self, iso):
        d = diagnostic.collect(network=False)
        assert d["token"]["state"] == "missing"
        out = diagnostic.render(d)
        assert "État : ❌ absent" in out and "❌ Aucun jeton Lexis 360" in out

    def test_placeholder(self, iso, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", "${user_config.lex_token}")
        out = diagnostic.run(network=False)
        assert "champ de l'extension vide" in out and "transmet le gabarit brut" in out
        assert "LEX_TOKEN non remplie" in out

    def test_malformed(self, iso, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", "pas-un-jeton du tout")
        out = diagnostic.run(network=False)
        assert "❌ mal formé" in out and "Texte reçu : 20 caractères" in out
        assert "pas-un-jeton" not in out

    def test_expired(self, iso, monkeypatch):
        tok = jwt(exp=time.time() - 2 * 3600 - 60)
        monkeypatch.setenv("LEX_TOKEN", tok)
        out = diagnostic.run(network=False)
        assert "❌ expiré" in out and "Jeton expiré il y a 2 h 01 min" in out
        assert_safe(out, tok)

    def test_expiring(self, iso, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", jwt(exp=time.time() + 1230))
        out = diagnostic.run(network=False)
        assert "⚠️ valide, expire bientôt" in out and "expire dans 20 min" in out

    def test_valid_from_env_with_account_hash(self, iso, monkeypatch):
        tok = jwt(exp=time.time() + 10 * 3600, iat=time.time() - 3600)
        monkeypatch.setenv("LEX_TOKEN", tok)
        out = diagnostic.run(network=False)
        assert "État : ✅ valide" in out
        assert "dans 10 h 00 min" in out or "dans 9 h 59 min" in out
        assert "Source : variable LEX_TOKEN" in out
        acc = disk_cache.account_id(tok)[:8]
        assert f"Compte (condensat) : {acc}" in out
        assert disk_cache.account_id(tok) not in out  # condensat court seulement
        assert_safe(out, tok)

    def test_file_source_without_announcement(self, iso, capsys):
        tok = jwt(exp=time.time() + 3600 * 5)
        TokenManager().save(tok)
        out = diagnostic.run(network=False)
        assert "Source : fichier" in out
        assert capsys.readouterr().err == ""  # pas d'annonce « jeton lu dans … » sur stderr
        assert_safe(out, tok)


# ──────────────────────────────────────────────
# Certificats
# ──────────────────────────────────────────────


def _pem_without_r46(tmp_path) -> Path:
    """Un seul certificat racine de certifi (pas GlobalSign Root R46)."""
    pem = Path(certifi.where()).read_text(encoding="utf-8")  # contient des noms accentués
    blocks = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", pem, re.S)
    path = tmp_path / "old.pem"
    for b in blocks:
        path.write_text(b + "\n", encoding="utf-8")
        n, has, _err = facts._bundle_roots(str(path), path.stat().st_mtime, path.stat().st_size)
        if n == 1 and has is False:
            return path
    raise AssertionError("aucun certificat utilisable")  # pragma: no cover


class TestCertificates:
    def test_certifi_has_r46(self, iso):
        c = facts.cert_info()
        assert c["source"] == "certifi" and c["has_r46"] is True and c["count"] > 50

    def test_outdated_bundle_flagged(self, iso, monkeypatch):
        old = _pem_without_r46(iso)
        monkeypatch.setattr(certifi, "where", lambda: str(old))
        out = diagnostic.run(network=False)
        assert "GlobalSign Root R46 absente ❌" in out
        assert "ne contient pas GlobalSign Root R46 (racine de Lexis 360) : mettez à jour Lex360" in out

    def test_env_bundle_without_r46_is_a_warning(self, iso, monkeypatch):
        monkeypatch.setenv("SSL_CERT_FILE", str(_pem_without_r46(iso)))
        d = diagnostic.collect(network=False)
        assert d["cert"]["source"] == "SSL_CERT_FILE"
        assert any(lvl == "⚠️" and "SSL_CERT_FILE ne contient pas" in t for lvl, t in d["findings"])

    def test_missing_env_bundle_is_reported(self, iso, monkeypatch):
        monkeypatch.setenv("CURL_CA_BUNDLE", "/nulle/part.pem")
        out = diagnostic.run(network=False)
        assert "CURL_CA_BUNDLE désigne un fichier introuvable" in out
        assert "Certificats : certifi" in out


# ──────────────────────────────────────────────
# Test de connexion
# ──────────────────────────────────────────────


class TestProbe:
    def test_ok_with_token_header_and_timings(self, iso, monkeypatch):
        calls = []
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(calls=calls))
        tok = jwt(exp=time.time() + 8 * 3600)
        monkeypatch.setenv("LEX_TOKEN", tok)
        out = diagnostic.run(network=True)
        assert "✅ jeton accepté (HTTP 200, HTTP/2)" in out
        assert "DNS 50 ms" in out and "premier octet 50 ms" in out
        assert calls[0][CurlOpt.HTTPHEADER] == [f"Authorization: Bearer {tok}".encode()]
        assert calls[0][CurlOpt.URL].endswith(b"/api/user/whoami")
        assert calls[0][CurlOpt.TIMEOUT_MS] == 6000
        assert "✅ Aucun problème détecté." in out
        assert_safe(out, tok)

    def test_without_usable_token_unauthenticated(self, iso, monkeypatch):
        calls = []
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(status=401, body=b"", calls=calls))
        monkeypatch.setenv("LEX_TOKEN", jwt(exp=time.time() - 60))  # expiré : pas envoyé
        out = diagnostic.run(network=True)
        assert CurlOpt.HTTPHEADER not in calls[0]
        assert "Lexis 360 joignable (jeton non testé)" in out

    def test_token_rejected(self, iso, monkeypatch):
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(status=401, body=b""))
        monkeypatch.setenv("LEX_TOKEN", jwt(exp=time.time() + 8 * 3600))
        out = diagnostic.run(network=True)
        assert "❌ jeton refusé (HTTP 401" in out
        assert "Lexis 360 refuse le jeton (HTTP 401) alors qu'il n'est pas expiré" in out

    def test_fingerprint_block(self, iso, monkeypatch):
        monkeypatch.setattr(connection_test, "_curl_factory",
                            fake_curl(status=403, body=b"<html>denied</html>"))
        monkeypatch.setenv("LEX_TOKEN", jwt(exp=time.time() + 8 * 3600))
        assert "bloque le client" in diagnostic.run(network=True)

    def test_certificate_error_with_up_to_date_bundle(self, iso, monkeypatch):
        err = CurlError("SSL certificate problem: unable to get local issuer certificate", 60)
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(exc=err))
        out = diagnostic.run(network=True)
        assert "❌ certificat TLS non vérifié (curl 60)" in out
        assert "proxy d'entreprise ou un antivirus" in out

    def test_certificate_error_with_outdated_bundle(self, iso, monkeypatch):
        old = _pem_without_r46(iso)
        monkeypatch.setattr(certifi, "where", lambda: str(old))
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(exc=CurlError("cert", 60)))
        out = diagnostic.run(network=True)
        assert "liste de certificats trop ancienne ; mettez à jour Lex360" in out

    @pytest.mark.parametrize("msg, kind, expected", [
        ("Operation timed out after 6001 milliseconds with 0 bytes received", "no_byte",
         "n'a pas répondu au test"),
        ("Connection timed out after 3001 milliseconds", "connect", "Connexion à Lexis 360 impossible"),
    ])
    def test_timeouts(self, iso, monkeypatch, msg, kind, expected):
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(exc=CurlError(msg, 28)))
        d = diagnostic.collect(network=True)
        assert d["probe"]["outcome"] == "timeout" and d["probe"]["timeout_kind"] == kind
        assert expected in diagnostic.render(d)

    def test_dns_failure_and_proxy_presence(self, iso, monkeypatch):
        monkeypatch.setenv("HTTPS_PROXY", "http://user:motdepasse@proxy.cabinet:3128")
        monkeypatch.setattr(connection_test, "_curl_factory",
                            fake_curl(exc=CurlError("Could not resolve host", 6)))
        out = diagnostic.run(network=True)
        assert "Nom de domaine de Lexis 360 introuvable" in out
        assert "Proxy défini (valeur masquée) : HTTPS_PROXY" in out
        assert "motdepasse" not in out and "proxy.cabinet" not in out

    def test_offline_makes_no_request(self, iso, monkeypatch):
        calls = []
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(calls=calls))
        out = diagnostic.run(network=False)
        assert calls == [] and "Non effectué" in out

    def test_probe_never_raises(self, iso, monkeypatch):
        def boom():
            raise RuntimeError("curl indisponible")
        monkeypatch.setattr(connection_test, "_curl_factory", boom)
        p = connection_test.probe(None)
        assert p["outcome"] == "network" and "curl indisponible" in p["error"]


# ──────────────────────────────────────────────
# Journal, mise à jour, réglages, confidentialité
# ──────────────────────────────────────────────


class TestReport:
    def test_failure_rate_and_retries_findings(self, iso):
        for i in range(10):
            _log("document", "no_byte" if i < 3 else "ok", None if i < 3 else 200)
        for _ in range(5):
            _log("search", attempts=2)
        out = diagnostic.run(network=False)
        assert "Échecs fréquents sur « contenu » ces dernières 24 h : 30% (3/10)" in out
        assert "aucun octet reçu" in out
        assert "souvent dû être relancé pour « recherche »" in out
        assert "| contenu | 10 | 70% |" in out
        assert "- Dernier échec :" in out

    def test_old_entries_outside_24h_window(self, iso):
        for _ in range(5):
            _log("document", "no_byte", None, ts="2026-01-01T10:00:00Z")
        out = diagnostic.run(network=False)
        assert "aucune ces dernières 24 h" in out
        assert "dans le journal : 100% (5/5)" in out

    def test_update_available(self, iso, monkeypatch):
        monkeypatch.delenv(uc.ENV_DISABLE, raising=False)
        monkeypatch.setattr(uc, "_latest", "99.0.0")
        out = diagnostic.run(network=False)
        assert "Mise à jour disponible : Lex360 99.0.0" in out
        assert f"Lex360 {__version__} (dernière publiée : 99.0.0" in out

    def test_knobs_shown_and_flagged(self, iso, monkeypatch):
        monkeypatch.setenv("LEX360_TIMEOUT_SCALE", "0.5")
        out = diagnostic.run(network=False)
        assert "LEX360_TIMEOUT_SCALE=0.5" in out and "délais raccourcis" in out

    def test_desktop_switches_off_are_not_settings(self, iso, monkeypatch):
        """Claude Desktop passe LEX360_NO_*=false (user_config par défaut) : rien à signaler."""
        for var in facts.FLAG_KNOBS:
            monkeypatch.setenv(var, "false")
        assert facts.settings_info()["knobs"] == {}
        monkeypatch.setenv("LEX360_NO_CACHE", "true")
        assert facts.settings_info()["knobs"] == {"LEX360_NO_CACHE": "true"}

    def test_report_is_safe(self, iso, monkeypatch):
        tok = jwt(exp=time.time() + 3600 * 3)
        monkeypatch.setenv("LEX_TOKEN", tok)
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl())
        # Bundle de certificats sous un faux dossier personnel : le test ne dépend pas de
        # l'emplacement du venv (certifi hors de $HOME en CI ou avec UV_PROJECT_ENVIRONMENT).
        fake_home = iso / "home"
        bundle = fake_home / "certs" / "ca.pem"
        bundle.parent.mkdir(parents=True)
        bundle.write_text("", encoding="utf-8")
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
        monkeypatch.setenv("SSL_CERT_FILE", str(bundle))
        _log()
        disk_cache.store(disk_cache.make_key("a", "GET", f"/api/document/records/{DOC_ID}"),
                         "decision", "<body>contenu</body>")
        out = diagnostic.run(network=True)
        assert_safe(out, tok)
        # Chemin abrégé (séparateur du système : « ~\certs\ca.pem » sous Windows).
        assert str(Path("~", "certs", "ca.pem")) in out and str(fake_home) not in out

    def test_never_writes_real_home(self, iso):
        before = sorted(p.name for p in (Path.home() / ".lex360").glob("*")) \
            if (Path.home() / ".lex360").exists() else None
        diagnostic.run(network=True)
        after = sorted(p.name for p in (Path.home() / ".lex360").glob("*")) \
            if (Path.home() / ".lex360").exists() else None
        assert before == after


# ──────────────────────────────────────────────
# Outil MCP et CLI
# ──────────────────────────────────────────────


class TestToolAndCli:
    def test_destructive_params_default_false(self):
        props = TOOLS["diagnostic"].parameters["properties"]
        assert props["test_reseau"]["default"] is True
        assert props["vider_cache"]["default"] is False
        assert props["effacer_journal"]["default"] is False
        assert "explicitement" in TOOLS["diagnostic"].description

    def test_default_call_keeps_data(self, iso):
        _log()
        disk_cache.store("k", "decision", "<body>x</body>")
        out = asyncio.run(_call("diagnostic", {"test_reseau": False}))
        assert "# Diagnostic Lex360" in out
        assert rl.LOG_PATH.exists() and disk_cache.stats()["entries"] == 1

    def test_maintenance_when_asked(self, iso, monkeypatch):
        _log()
        _log()
        disk_cache.store("k", "decision", "<body>x</body>")
        tree =iso / "lex360" / "cache" / "tree_X.json"
        tree.parent.mkdir(parents=True)
        tree.write_text("{}", encoding="utf-8")
        monkeypatch.setattr(settings, "USER_DIR", iso / "lex360")
        out = asyncio.run(_call("diagnostic", {"vider_cache": True, "effacer_journal": True}))
        assert "Journal effacé : 2 entrée(s)" in out and "Cache vidé : 1 entrée(s)" in out
        assert "Arbres de codes supprimés : 1 fichier(s)" in out and not tree.exists()
        assert not rl.LOG_PATH.exists() and disk_cache.stats()["entries"] == 0
        assert_safe(out)

    def test_cli_and_tool_share_implementation(self, monkeypatch):
        seen = []

        def fake_run(**kw):
            seen.append(kw)
            return "RAPPORT-COMMUN"
        monkeypatch.setattr(diagnostic, "run", fake_run)
        assert "RAPPORT-COMMUN" in CliRunner().invoke(cli_main, ["diagnostic"]).output
        assert "RAPPORT-COMMUN" in CliRunner().invoke(cli_main, ["diagnostic", "--hors-ligne"]).output
        assert asyncio.run(_call("diagnostic", {})) == "RAPPORT-COMMUN"
        assert [k["network"] for k in seen] == [True, False, True]
        assert seen[2]["in_flight"] == (0, MAX_CONCURRENT_CALLS)

    def test_no_update_notice_appended(self, iso, monkeypatch):
        monkeypatch.delenv(uc.ENV_DISABLE, raising=False)
        monkeypatch.setattr(uc, "_latest", "99.0.0")
        monkeypatch.setattr(uc, "_shown", False)
        out = asyncio.run(_call("diagnostic", {"test_reseau": False}))
        assert "Mise à jour disponible" in out and "nouvelle version de Lex360" not in out
        assert uc._shown is False

    def test_answers_while_limiter_is_saturated(self, iso, monkeypatch):
        """diagnostic et signaler_probleme répondent pendant que 5 appels Lexis occupent
        les 4 places du limiteur, et voient les appels en cours."""
        monkeypatch.setenv(uc.ENV_DISABLE, "1")
        client = stub_client()
        client.get_document = lambda doc_id, format: (time.sleep(1.0), "ok")[1]
        monkeypatch.setattr(session, "get_client", lambda: client)

        async def main():
            slow = [asyncio.create_task(_call("lire_decision", {"doc_id": str(i)}))
                    for i in range(MAX_CONCURRENT_CALLS + 1)]
            await asyncio.sleep(0.1)
            t0 = time.monotonic()
            diag = await _call("diagnostic", {})
            report = await _call("signaler_probleme", {"description": "lent"})
            dt = time.monotonic() - t0
            await asyncio.gather(*slow)
            return diag, report, dt

        diag, report, dt = asyncio.run(main())
        assert dt < 0.6 * TIME_SLACK, dt
        assert f"appels Lexis en cours : 4/{MAX_CONCURRENT_CALLS}" in diag
        assert "Ouvrir le ticket pré-rempli" in report

    def test_guide_and_instructions_mention_tools(self):
        guide = build_guide()
        assert "`diagnostic`" in guide and "`signaler_probleme`" in guide
        assert "`diagnostic`" in mcp.instructions
        assert "signaler_probleme" in mcp.instructions
        assert "`diagnostic`" in guide_prompt()


# ──────────────────────────────────────────────
# Ligne « diagnostic / signalement » dans les erreurs
# ──────────────────────────────────────────────


class TestErrorHint:
    HINT = REPORT_HINT

    @pytest.mark.parametrize("err", [
        CertificateError("/x.pem"), APIError("Erreur API 418", status_code=418),
        RuntimeError("bug"),
    ], ids=["certificat", "api", "inattendue"])
    def test_immediate_for_deterministic_failures(self, iso, err):
        assert self.HINT in handle_error(err, tool_name="lire_decision")

    def test_from_second_transient_failure(self, iso):
        first = handle_error(LexisHangError(4, 24.5, ["no_byte"]), tool_name="lire_decision")
        second = handle_error(ServerError("HTTP 503", status_code=503), tool_name="lire_decision")
        assert self.HINT not in first and self.HINT in second

    @pytest.mark.parametrize("err", [
        ExpiredTokenError("expiré"), TokenRejectedError("refusé", 401),
        NotFoundError("introuvable"), GraphTimeoutError(permanent=True),
    ], ids=["expire", "refuse", "introuvable", "graphe"])
    def test_never_for_user_fixable_errors(self, iso, err):
        for _ in range(3):
            assert self.HINT not in handle_error(err, tool_name="lire_decision")

    def test_order_error_details_openlegi_hint_notice(self, iso, monkeypatch):
        monkeypatch.delenv(uc.ENV_DISABLE, raising=False)
        monkeypatch.setattr(uc, "_latest", "99.0.0")
        monkeypatch.setattr(uc, "_shown", False)
        monkeypatch.setattr(uc, "_thread", threading.Thread())

        def fail(*a, **kw):
            raise CertificateError("/x.pem").with_context(method="GET", path="/api/x", curl_code=60)
        monkeypatch.setattr(session, "get_client", stub_client)
        monkeypatch.setattr(legis, "read_legal", fail)
        out = asyncio.run(_call("lire_texte_legal", {"code": "Code civil", "article": "1240"}))
        assert (out.index("❌") < out.index("Détails techniques") < out.index("OpenLégi")
                < out.index(self.HINT) < out.index("nouvelle version de Lex360"))


# ──────────────────────────────────────────────
# Signalement (issue GitHub pré-remplie)
# ──────────────────────────────────────────────


def _decode(url: str) -> dict:
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == issue_report.NEW_ISSUE_URL
    return {k: v[0] for k, v in parse_qs(parts.query).items()}


class TestIssueReport:
    def test_url_decodes_to_body(self, iso, monkeypatch):
        tok = jwt(exp=time.time() + 3600)
        monkeypatch.setenv("LEX_TOKEN", tok)
        err = (f"❌ Lexis 360 n'a pas répondu ; 4 tentatives en 24,5 s.\n\nDétails techniques :\n"
               f"Requête : GET /api/document/records/{DOC_ID}\nAuthorization: Bearer {tok}\n"
               f"certificats : {HOME}/Library/x.pem")
        r = issue_report.build("lire_decision bloque à chaque appel", "lire_decision", err)
        q = _decode(r["url"])
        assert q["body"] == r["body"] and q["title"] == r["title"] and q["labels"] == "bug"
        assert r["title"].startswith(f"[{__version__}] lire_decision : Lexis 360 n'a pas répondu")
        body = r["body"]
        assert "lire_decision bloque à chaque appel" in body
        assert "**Outil concerné** : `lire_decision`" in body
        assert "/api/document/records/[id masqué]" in body and "~/Library/x.pem" in body
        assert "### Diagnostic Lex360" in body and "#### Interprétation" in body
        assert "_(à compléter" in body
        assert len(r["url"]) <= issue_report.MAX_URL and not r["detached"]
        assert_safe(body, tok)
        assert_safe(r["url"], tok)

    def test_error_with_code_block_keeps_its_fence(self, iso):
        err = "❌ Erreur\n\nDétails techniques :\n```\nStatut HTTP : 500\n```"
        body = issue_report.build("", "", err, diag="## Interprétation\n")["body"]
        assert "````\n❌ Erreur" in body and "```\n````" in body
        assert "Ce rapport ne contient" not in body

    def test_long_report_is_shortened(self, iso):
        report = diagnostic.run(network=False).replace(
            "## Cache disque", "## Autre\n\n" + "x" * 6000 + "\n\n## Cache disque")
        r = issue_report.build("d", "", "", diag=report)
        assert len(r["url"]) <= issue_report.MAX_URL and not r["detached"]
        assert "(diagnostic raccourci)" in r["body"] and "xxxxxxxx" not in r["body"]
        assert "#### Interprétation" in r["body"]

    def test_huge_inputs_detach_the_report(self, iso):
        huge = "## Interprétation\n\n" + "y" * 9000
        r = issue_report.build("z" * 1900, "rechercher", "e" * 2900, diag=huge)
        assert len(r["url"]) <= issue_report.MAX_URL and r["detached"]
        assert "collez ici le rapport" in r["body"]
        out = issue_report.render(r)
        assert "Rapport de diagnostic à coller dans le ticket" in out and "y" * 9000 in out

    def test_tool_output(self, iso):
        out = asyncio.run(_call("signaler_probleme", {
            "description": "rechercher renvoie une erreur 500", "outil_concerne": "rechercher",
            "message_erreur": "❌ Lexis 360 rencontre un problème temporaire (HTTP 500)."}))
        assert "[Ouvrir le ticket pré-rempli](https://github.com/pgchenu/Lex360/issues/new?" in out
        assert "Rien n'a été envoyé" in out and "compte GitHub" in out
        assert "ne l'ouvrez pas et ne le soumettez pas" in out
        assert "nouvelle version de Lex360" not in out
        assert_safe(out)

    def test_reuses_recent_probe(self, iso, monkeypatch):
        calls = []
        monkeypatch.setattr(connection_test, "_curl_factory", fake_curl(status=401, body=b"", calls=calls))
        diagnostic.run(network=True)
        r = issue_report.build("x")
        assert len(calls) == 1  # pas de nouvelle requête
        assert "test effectué il y a" in r["body"]

    def test_tool_description_forbids_confidential_details(self):
        desc = TOOLS["signaler_probleme"].description
        assert "JAMAIS" in desc and "confidentiel" in desc and "rien n'est envoyé" in desc
