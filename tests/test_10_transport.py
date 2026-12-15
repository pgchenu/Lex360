"""Fiabilité réseau du transport : délais courts, nouvelles tentatives, erreurs nommées.

Entièrement hors ligne : la session curl_cffi est remplacée par un faux scénarisé.
Les délais sont réduits par LEX360_TIMEOUT_SCALE=0.1 (métadonnées : 0,15 s/tentative).
"""

import time

import certifi
import pytest
from curl_cffi.requests.exceptions import CertificateVerifyError, Timeout

from lex360 import mcp_server
from lex360.exceptions import (
    CertificateError, FingerprintBlockedError, GraphTimeoutError, LexisHangError, NetworkError,
    NotFoundError, RateLimitError, ServerError, TokenRejectedError, technical_details,
)
from lex360 import transport_curl
from lex360.transport_curl import CurlCffiTransport, IMPERSONATE

META = "/api/document/metadata/DOC_1"
LINKS = "/api/navigation/links/DOC_1"
GRAPH_500 = '{"message":"api-graph Gateway Timeout"}'


class Resp:
    def __init__(self, status=200, text="{}", headers=None, content=None):
        self.status_code, self.text, self.headers = status, text, headers or {}
        self.content = content if content is not None else text.encode()

    def iter_content(self):
        yield self.content[:3]
        yield self.content[3:]

    def close(self):
        pass


HANG = "hang"


class Fake:
    """Session factice : joue un scénario partagé entre toutes les sessions « neuves »."""

    def __init__(self, script, calls):
        self.script, self.calls = script, calls

    def _do(self, method, url, timeout=None, **kw):
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        self.calls.append((method, url, timeout, time.monotonic()))
        if step is HANG:  # le serveur ignore la requête : le délai curl expire
            t = timeout[1] if isinstance(timeout, tuple) else timeout
            time.sleep(t)
            raise Timeout("Operation timed out after %d milliseconds with 0 bytes received" % (t * 1000), 28)
        if isinstance(step, BaseException):
            raise step
        return step

    def get(self, url, **kw):
        return self._do("get", url, **kw)

    def post(self, url, **kw):
        return self._do("post", url, **kw)

    def close(self):
        pass


@pytest.fixture
def make(monkeypatch):
    monkeypatch.setenv("LEX360_TIMEOUT_SCALE", "0.1")
    monkeypatch.delenv("LEX360_MAX_ATTEMPTS", raising=False)

    def _make(*script):
        calls, sessions = [], []
        t = CurlCffiTransport()
        shared = list(script)

        def _new():
            sessions.append(1)
            return Fake(shared, calls)

        t._session_factory = _new
        t.start("x")
        t.calls, t.sessions = calls, sessions
        return t
    return _make


def ok(body='{"a": 1}'):
    return Resp(200, body)


class TestRetry:
    def test_impersonation_pinned(self):
        assert IMPERSONATE == "chrome152"
        assert CurlCffiTransport()._impersonate == "chrome152"

    def test_hang_then_success_on_fresh_session(self, make):
        t = make(HANG, ok())
        t0 = time.monotonic()
        assert t.get(META) == {"a": 1}
        assert time.monotonic() - t0 < 2  # un seul délai court, pas un temps d'attente réel (marge pour CI chargée)
        assert len(t.calls) == 2
        assert len(t.sessions) == 2  # démarrage + connexion neuve après le délai

    def test_all_hang_raises_named_error_with_attempts(self, make):
        t = make(HANG)
        t0 = time.monotonic()
        with pytest.raises(LexisHangError) as ei:
            t.get(META)
        elapsed = time.monotonic() - t0
        e = ei.value
        assert isinstance(e, NetworkError) and e.attempts == 3 and len(t.calls) == 3
        assert str(e).startswith("Lexis 360 n'a pas répondu (le serveur de Lexis a ignoré la requête, "
                                 "problème connu de leur côté, qui touche aussi leur site web) ; 3 tentatives en ")
        assert str(e).endswith("Réessayez dans quelques secondes.")
        details = technical_details(e)
        assert "Tentatives :" in details and "#1" in details and "#3" in details and "curl 28" in details
        assert elapsed < 8.0 * 0.1 + 0.3

    def test_single_attempt_wording(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_MAX_ATTEMPTS", "1")
        t = make(HANG)
        with pytest.raises(LexisHangError, match="1 tentative en"):
            t.get(META)
        assert len(t.calls) == 1

    def test_budget_is_bounded(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_MAX_ATTEMPTS", "6")
        t = make(HANG)
        t0 = time.monotonic()
        with pytest.raises(LexisHangError):
            t.get(META)
        # budget léger 8 s × 0,1 = 0,8 s, plus une marge pour les temporisations
        assert time.monotonic() - t0 < 0.8 + 1.5  # marge large : la vraie garantie est len(calls) < 6
        assert len(t.calls) < 6

    def test_502_then_200(self, make):
        t = make(Resp(502, "bad gateway"), ok())
        assert t.get(META) == {"a": 1}
        assert len(t.calls) == 2

    def test_persistent_503_ends_as_server_error(self, make):
        t = make(Resp(503, "x"))
        with pytest.raises(ServerError) as ei:
            t.get(META)
        assert len(t.calls) == 3 and "Tentatives" in technical_details(ei.value)

    def test_generic_500_gateway_timeout_is_retried(self, make):
        t = make(Resp(500, "Gateway Timeout"), ok())
        assert t.get(META) == {"a": 1}

    def test_plain_500_not_retried(self, make):
        t = make(Resp(500, '{"error":"boom"}'))
        with pytest.raises(ServerError):
            t.get(META)
        assert len(t.calls) == 1

    def test_404_not_retried(self, make):
        t = make(Resp(404, ""))
        with pytest.raises(NotFoundError):
            t.get(META)
        assert len(t.calls) == 1

    def test_connect_refused_retried_dns_not(self, make):
        class Refused(OSError):
            code = 7
        t = make(Refused("refused"), ok())
        assert t.get(META) == {"a": 1}
        t = make(OSError("Could not resolve host: x"))
        with pytest.raises(NetworkError, match="Impossible de joindre Lexis 360.*resolve host") as ei:
            t.get(META)
        assert not isinstance(ei.value, LexisHangError) and len(t.calls) == 1

    def test_post_search_retried(self, make):
        t = make(HANG, ok('{"data": 1}'))
        assert t.post("/api/recherche//search", {"q": "x"}) == {"data": 1}
        assert t.calls[1][0] == "post"


class TestStatusClassification:
    def test_401_json_is_token_rejected(self, make):
        t = make(Resp(401, '{"error":"unauthorized"}'))
        with pytest.raises(TokenRejectedError):
            t.get(META)
        assert len(t.calls) == 1

    def test_empty_403_is_token_rejected(self, make):
        with pytest.raises(TokenRejectedError):
            make(Resp(403, "")).get(META)

    def test_403_html_is_fingerprint_block(self, make):
        t = make(Resp(403, "<html><head><title>403 Forbidden</title></head></html>"))
        with pytest.raises(FingerprintBlockedError) as ei:
            t.get(META)
        assert not isinstance(ei.value, TokenRejectedError)
        assert str(ei.value) == ("Lexis 360 a bloqué le client (empreinte navigateur non reconnue) ; "
                                 "ce n'est pas votre jeton. Mettez à jour Lex360.")
        assert len(t.calls) == 1

    def test_403_plain_text_is_fingerprint_block(self, make):
        with pytest.raises(FingerprintBlockedError):
            make(Resp(403, "Forbidden")).get(META)

    def test_links_graph_500_two_attempts_then_graph_timeout(self, make):
        t = make(Resp(500, GRAPH_500))
        with pytest.raises(GraphTimeoutError) as ei:
            t.get(LINKS, {"jp": "false"})
        assert len(t.calls) == 2
        assert isinstance(ei.value, ServerError)
        assert "liens de ce document" in str(ei.value) and "très cité" in str(ei.value)

    def test_graph_500_recovering_on_retry(self, make):
        assert make(Resp(500, GRAPH_500), ok("[]")).get(LINKS) == []

    def test_graph_500_waits_three_seconds_scaled_before_retry(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_TIMEOUT_SCALE", "0.05")  # 3 s -> 0,15 s ; 3,5 s -> 0,175 s
        t = make(Resp(500, GRAPH_500), ok("[]"))
        assert t.get(LINKS, {"jp": "false"}) == []
        gap = t.calls[1][3] - t.calls[0][3]
        assert len(t.calls) == 2
        assert 3.0 * 0.05 <= gap < 3.5 * 0.05 + 0.1  # marge pour une CI chargée

    def test_other_5xx_keep_short_backoff(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_TIMEOUT_SCALE", "1")
        t = make(Resp(503, "x"), ok())
        assert t.get(META) == {"a": 1}
        assert t.calls[1][3] - t.calls[0][3] < 1.0

    def test_graph_500_twice_is_transient_message(self, make):
        t = make(Resp(500, GRAPH_500))
        with pytest.raises(GraphTimeoutError) as ei:
            t.get(LINKS, {"jp": "false"})
        assert len(t.calls) == 2 and ei.value.permanent is False
        assert "n’a pas fini de calculer" in str(ei.value) and "inutile" not in str(ei.value)
        assert "Gateway Timeout" in technical_details(ei.value)

    def test_links_attempt_deadline_is_8_seconds(self, make):
        assert (transport_curl.POLICY_LINKS.attempt, transport_curl.POLICY_LINKS.budget) == (8.0, 14.0)
        t = make(ok("[]"))  # échelle 0,1 du fixture
        t.get(LINKS)
        assert t.calls[0][2] == pytest.approx(0.8)  # 8 s x 0,1
        assert transport_curl.POLICY_LIGHT.attempt == 1.5

    def test_429_large_retry_after_fails_fast(self, make):
        t = make(Resp(429, "", {"retry-after": "30"}))
        with pytest.raises(RateLimitError):
            t.get(META)
        assert len(t.calls) == 1

    def test_429_small_retry_after_honoured_once(self, make):
        t = make(Resp(429, "", {"retry-after": "0.05"}), ok())
        assert t.get(META) == {"a": 1}
        assert t.calls[1][3] - t.calls[0][3] >= 0.05
        t = make(Resp(429, "", {"retry-after": "0.01"}))
        with pytest.raises(RateLimitError):
            t.get(META)
        assert len(t.calls) == 2


class TestStreaming:
    def test_sse_streams_and_retries_on_stall(self, make):
        t = make(HANG, Resp(200, "data: hello"))
        assert t.get_text("/api/document/records/DOC_1") == "data: hello"
        assert len(t.calls) == 2
        # délai sans octet, pas un plafond total : tuple (connexion, blocage)
        assert isinstance(t.calls[0][2], tuple)

    def test_binary_returns_bytes_and_max_two_attempts(self, make):
        t = make(Resp(200, "", content=b"%PDF-1.7 bytes"))
        assert t.post_binary("/api/document/records/DOC_1/pdf", {"filename": "a.pdf"}) == b"%PDF-1.7 bytes"
        t = make(HANG)
        with pytest.raises(LexisHangError, match="2 tentatives"):
            t.post_binary("/api/document/records/DOC_1/pdf", {})


class TestPolicies:
    @pytest.mark.parametrize("method,path,name", [
        ("GET", META, "light"), ("GET", "/api/user/whoami", "light"),
        ("POST", "/api/recherche//search", "search"),
        ("GET", "/api/navigation/generate-toc/X", "toc"),
        ("GET", LINKS + "?jp=true", "links"),
        ("GET", "/api/document/records/X", "document"),
        ("POST", "/api/document/records/X/pdf", "export"),
    ])
    def test_classes(self, method, path, name):
        assert transport_curl.policy_for(method, path).name == name

    def test_env_scale_and_attempts_clamped(self, monkeypatch):
        monkeypatch.setenv("LEX360_TIMEOUT_SCALE", "abc")
        assert transport_curl.timeout_scale() == 1.0
        monkeypatch.setenv("LEX360_MAX_ATTEMPTS", "99")
        assert transport_curl.max_attempts() == 6


class TestCertificates:
    """Régression : curl_cffi 0.17 prenait /private/etc/ssl/cert.pem sur macOS (curl 60)."""

    @pytest.fixture(autouse=True)
    def no_ca_env(self, monkeypatch):
        for var in transport_curl.CA_BUNDLE_ENV_VARS:
            monkeypatch.delenv(var, raising=False)

    def test_session_verifies_with_certifi_by_default(self, monkeypatch):
        created = []
        monkeypatch.setattr(transport_curl, "Session", lambda **kw: created.append(kw) or Fake([ok()], []))
        t = CurlCffiTransport()
        t.start("x")
        t._fresh_session(t._session)  # les sessions neuves aussi
        assert len(created) == 2
        assert all(kw["verify"] == certifi.where() for kw in created)
        assert all(kw["impersonate"] == IMPERSONATE for kw in created)

    @pytest.mark.parametrize("var", ["SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE"])
    def test_env_var_with_existing_file_overrides(self, monkeypatch, tmp_path, var):
        pem = tmp_path / "entreprise.pem"
        pem.write_text("-----BEGIN CERTIFICATE-----\n")
        monkeypatch.setenv(var, str(pem))
        assert transport_curl.ca_bundle() == str(pem)
        assert CurlCffiTransport()._ca_bundle == str(pem)

    def test_env_var_with_missing_file_falls_back_to_certifi(self, monkeypatch, tmp_path):
        monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "absent.pem"))
        monkeypatch.setenv("CURL_CA_BUNDLE", str(tmp_path))  # un dossier n'est pas un bundle
        assert transport_curl.ca_bundle() == certifi.where()

    @pytest.mark.parametrize("exc", [
        CertificateVerifyError("SSL certificate problem: unable to get local issuer certificate", 60),
        type("CurlErr", (OSError,), {"code": 60})("SSL certificate problem"),
    ])
    def test_cert_error_is_named_and_not_retried(self, make, exc):
        t = make(exc, ok())
        with pytest.raises(CertificateError) as ei:
            t.get(META)
        e = ei.value
        assert isinstance(e, NetworkError) and len(t.calls) == 1
        msg = str(e)
        assert msg.startswith("Impossible de vérifier le certificat de sécurité (TLS) de Lexis 360")
        assert certifi.where() in msg
        assert "proxy d'entreprise" in msg and "antivirus" in msg and "SSL_CERT_FILE" in msg
        assert "curl 60" in technical_details(e)
        out = mcp_server._handle_error(e)
        assert out.startswith("❌ Impossible de vérifier le certificat") and "Détails techniques" in out
