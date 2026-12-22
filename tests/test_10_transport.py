"""Fiabilité réseau du transport : délais courts, nouvelles tentatives, erreurs nommées.

Entièrement hors ligne : la session curl_cffi est remplacée par un faux scénarisé.
Les délais sont réduits par LEX360_TIMEOUT_SCALE=0.1 (métadonnées : 0,15 s/tentative).
Le temps est virtuel (`Clock`) : les délais, le budget et la nature des expirations ne
dépendent ni de la charge de la machine ni de la précision de time.sleep (les runners
macOS de la CI dépassaient un sommeil de 0,15 s de 70 ms, ce qui écourtait la dernière
tentative et la classait « budget total épuisé »).
"""

from types import SimpleNamespace

import certifi
import pytest
from curl_cffi.requests.exceptions import CertificateVerifyError, Timeout

from lex360 import transport_curl
from lex360.exceptions import (
    CertificateError,
    FingerprintBlockedError,
    GraphTimeoutError,
    LexisHangError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ServerError,
    TokenRejectedError,
    technical_details,
)
from lex360.server.errors import handle_error
from lex360.transport_curl import IMPERSONATE, CurlCffiTransport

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


HANG = "hang"  # en-têtes puis plus rien : le plafond total de curl expire, 0 octet
CONNECT = "connect"  # connexion jamais établie : le délai de connexion expire


class Stall:
    """Quelques octets reçus, puis plus rien : le plafond total expire."""

    def __init__(self, nbytes):
        self.nbytes = nbytes


def total(timeout):
    """Plafond total appliqué par curl_cffi hors stream : connexion + reste."""
    return sum(timeout) if isinstance(timeout, tuple) else timeout


class Clock:
    """Horloge virtuelle remplaçant le module `time` de transport_curl : sleep avance
    monotonic au lieu d'attendre. `lag` : dépassement ajouté à chaque délai curl expiré,
    pour simuler une machine lente."""

    def __init__(self):
        self.now, self.lag = 0.0, 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, seconds)


class Fake:
    """Session factice : joue un scénario partagé entre toutes les sessions « neuves »."""

    def __init__(self, script, calls, clock=None):
        self.script, self.calls, self.clock = script, calls, clock or Clock()

    def _expire(self, seconds):
        self.clock.sleep(seconds + self.clock.lag)

    def _do(self, method, url, timeout=None, **kw):
        step = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        self.calls.append((method, url, timeout, self.clock.monotonic()))
        t = total(timeout)
        if step is HANG:  # le serveur ignore la requête : le délai curl expire
            self._expire(t)
            raise Timeout("Failed to perform, curl: (28) Operation timed out after %d milliseconds "
                          "with 0 out of 100000 bytes received." % (t * 1000), 28)
        if step is CONNECT:
            c = timeout[0] if isinstance(timeout, tuple) else timeout
            self._expire(c)
            raise Timeout("Failed to perform, curl: (28) Connection timed out after %d milliseconds."
                          % (c * 1000), 28)
        if isinstance(step, Stall):
            self._expire(t)
            raise Timeout("Failed to perform, curl: (28) Operation timed out after %d milliseconds "
                          "with %d out of 100000 bytes received." % (t * 1000, step.nbytes), 28)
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
    clock = Clock()
    monkeypatch.setattr(transport_curl, "time", clock)

    def _make(*script):
        calls, sessions = [], []
        t = CurlCffiTransport()
        shared = list(script)

        def _new():
            sessions.append(1)
            return Fake(shared, calls, clock)

        t._session_factory = _new
        t.start("x")
        t.calls, t.sessions, t.clock = calls, sessions, clock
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
        assert t.get(META) == {"a": 1}
        assert t.clock.monotonic() <= 0.15 + 0.15  # un délai court + une reprise ≤ 150 ms
        assert len(t.calls) == 2
        assert len(t.sessions) == 2  # démarrage + connexion neuve après le délai

    def test_all_hang_raises_named_error_with_attempts(self, make):
        t = make(HANG)
        with pytest.raises(LexisHangError) as ei:
            t.get(META)
        elapsed = t.clock.monotonic()
        e = ei.value
        assert isinstance(e, NetworkError) and e.attempts == 3 and len(t.calls) == 3
        assert str(e).startswith("Lexis 360 n'a pas répondu (le serveur de Lexis a ignoré la requête, "
                                 "problème connu de leur côté, qui touche aussi leur site web) ; 3 tentatives en ")
        assert str(e).endswith("Réessayez dans quelques secondes.")
        details = technical_details(e)
        assert "Tentatives :" in details and "#1" in details and "#3" in details and "curl 28" in details
        assert details.count("aucun octet reçu (curl 28)") == 3
        assert e.kinds == ["no_byte"] * 3
        assert elapsed < 8.0 * 0.1  # 3 x 0,15 s + 2 reprises ≤ 0,15 s, dans le budget

    @pytest.mark.parametrize("lag,last", [(0.03, "no_byte"), (0.05, "budget")])
    def test_slow_machine_last_attempt_kind(self, make, monkeypatch, lag, last):
        """Machine lente : chaque délai curl déborde de `lag` et les reprises attendent
        150 ms. Rognée de quelques ms (0,145 s sur 0,15 s), la 3e tentative reste « aucun
        octet reçu » ; nettement écourtée (0,125 s), elle est « budget total épuisé »."""
        monkeypatch.setattr(transport_curl, "random", SimpleNamespace(uniform=lambda a, b: b))
        t = make(HANG)
        t.clock.lag = lag
        with pytest.raises(LexisHangError) as ei:
            t.get(META)
        e = ei.value
        assert e.kinds == ["no_byte", "no_byte", last] and len(t.calls) == 3
        assert total(t.calls[2][2]) < 0.15  # la 3e tentative a bien été rognée
        assert "a ignoré la requête" in str(e)
        assert technical_details(e).count("aucun octet reçu") == 3

    def test_single_attempt_wording(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_MAX_ATTEMPTS", "1")
        t = make(HANG)
        with pytest.raises(LexisHangError, match="1 tentative en"):
            t.get(META)
        assert len(t.calls) == 1

    def test_budget_is_bounded(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_MAX_ATTEMPTS", "6")
        t = make(HANG)
        with pytest.raises(LexisHangError):
            t.get(META)
        # budget léger 8 s × 0,1 = 0,8 s : la dernière tentative est réduite au reste
        assert t.clock.monotonic() <= 0.8 + 1e-9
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
        assert 3.0 * 0.05 <= gap <= 3.5 * 0.05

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
        connect, rest = t.calls[0][2]
        assert connect == pytest.approx(0.3) and connect + rest == pytest.approx(0.8)  # 3 s, 8 s x 0,1
        assert transport_curl.POLICY_LIGHT.attempt == 1.5

    def test_429_large_retry_after_fails_fast(self, make):
        t = make(Resp(429, "", {"retry-after": "30"}))
        with pytest.raises(RateLimitError):
            t.get(META)
        assert len(t.calls) == 1

    def test_429_small_retry_after_honoured_once(self, make):
        t = make(Resp(429, "", {"retry-after": "0.05"}), ok())
        assert t.get(META) == {"a": 1}
        assert t.calls[1][3] - t.calls[0][3] == pytest.approx(0.05)
        t = make(Resp(429, "", {"retry-after": "0.01"}))
        with pytest.raises(RateLimitError):
            t.get(META)
        assert len(t.calls) == 2


RECORDS = "/api/document/records/DOC_1"


class TestDocumentDeadlines:
    """Contenu (records) : plafond dur par tentative, reprise immédiate, 4 tentatives."""

    def test_policy_values(self):
        p = transport_curl.POLICY_DOCUMENT
        assert (p.attempt, p.budget, p.connect, p.max_attempts) == (6.0, 25.0, 3.0, 4)
        assert not hasattr(p, "stream")  # plus de détecteur LOW_SPEED_TIME (mode stream)

    def test_hard_deadline_then_immediate_retry_on_fresh_session(self, make):
        t = make(HANG, Resp(200, "data: hello"))
        assert t.get_text(RECORDS) == "data: hello"
        assert len(t.calls) == 2 and len(t.sessions) == 2  # connexion neuve pour la reprise
        connect, rest = t.calls[0][2]
        assert connect == pytest.approx(0.3) and connect + rest == pytest.approx(0.6)  # 3 s, 6 s x 0,1
        gap = t.calls[1][3] - t.calls[0][3]
        # plafond, puis 20 à 150 ms (pas d'attente croissante)
        assert 0.6 + 0.02 <= gap <= 0.6 + 0.15
        assert t.clock.monotonic() == pytest.approx(gap)  # la réponse arrive sans délai

    def test_four_attempts_then_error_with_per_attempt_details(self, make, caplog):
        t = make(HANG)
        with caplog.at_level("WARNING", logger="lex360.transport_curl"):
            with pytest.raises(LexisHangError) as ei:
                t.get_text(RECORDS)
        e = ei.value
        assert e.attempts == 4 and len(t.calls) == 4 and len(t.sessions) == 5
        assert "4 tentatives en " in str(e) and "a ignoré la requête" in str(e)
        details = technical_details(e)
        for i in range(1, 5):
            assert f"#{i} 0." in details
        # 4 x 0,6 s + reprises dépassent le budget réduit (2,5 s) : la 4e peut être écourtée
        assert details.count("aucun octet reçu") == 4
        warn = " ".join(r.getMessage() for r in caplog.records)
        assert "GET /api/document/records/DOC_1 (4 tentatives en " in warn
        assert "#1" in warn and "#4" in warn and "aucun octet reçu" in warn

    def test_mid_stream_stall_retried_with_same_deadline(self, make):
        # Le blocage réel livre ~3 Ko puis se fige : pas de plafond allongé ensuite.
        t = make(Stall(3274), Resp(200, "data: ok"))
        assert t.get_text(RECORDS) == "data: ok"
        assert total(t.calls[1][2]) == pytest.approx(0.6)

    def test_stall_message_does_not_claim_zero_bytes(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_MAX_ATTEMPTS", "2")
        t = make(Stall(5000))
        with pytest.raises(LexisHangError) as ei:
            t.get_text(RECORDS)
        e = ei.value
        assert e.kinds == ["stall", "stall"]
        assert "a commencé à envoyer la réponse puis s'est interrompu" in str(e)
        assert "ignoré" not in str(e) and "0 octet" not in str(e)
        assert "bloqué en cours de réception (5000 octets reçus) (curl 28)" in technical_details(e)

    def test_budget_exceeded_is_named(self, make, monkeypatch):
        # budget 10 s x 0,1 = 1 s : 0,6 s (bloqué), puis il reste < 0,6 s : plafond réduit
        monkeypatch.setattr(transport_curl, "POLICY_DOCUMENT",
                            transport_curl.Policy("document", 6.0, 10.0, max_attempts=4))
        t = make(Stall(10))
        with pytest.raises(LexisHangError) as ei:
            t.get_text(RECORDS)
        assert t.clock.monotonic() <= 1.0 + 1e-9
        assert ei.value.kinds == ["stall", "budget"]
        assert "budget total épuisé (10 octets reçus)" in technical_details(ei.value)

    def test_connect_timeout_is_named(self, make, monkeypatch):
        monkeypatch.setenv("LEX360_MAX_ATTEMPTS", "2")
        t = make(CONNECT)
        with pytest.raises(LexisHangError) as ei:
            t.get_text(RECORDS)
        e = ei.value
        assert e.kinds == ["connect", "connect"]
        assert str(e).startswith("Impossible d'établir la connexion avec Lexis 360")
        assert "#1 0.3" in technical_details(e) and "connexion non établie (curl 28)" in technical_details(e)

    def test_http2_stream_reset_is_retried(self, make):
        class Reset(OSError):
            code = 92
        t = make(Reset("HTTP/2 stream 1 was not closed cleanly: INTERNAL_ERROR"), Resp(200, "data: x"))
        assert t.get_text(RECORDS) == "data: x"
        assert len(t.calls) == 2


class TestPolicies:
    @pytest.mark.parametrize("method,path,name", [
        ("GET", META, "light"), ("GET", "/api/user/whoami", "light"),
        ("POST", "/api/recherche//search", "search"),
        ("GET", "/api/navigation/generate-toc/X", "toc"),
        ("GET", LINKS + "?jp=true", "links"),
        ("GET", "/api/document/records/X", "document"),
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
        pem.write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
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
        out = handle_error(e)
        assert out.startswith("❌ Impossible de vérifier le certificat") and "Détails techniques" in out
