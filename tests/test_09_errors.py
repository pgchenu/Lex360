"""Tests de classification des erreurs (sans réseau, sans vrai jeton)."""

import base64
import json
import time

import pytest

from lex360 import mcp_server
from lex360.auth import TokenManager, _strip_token, is_placeholder, is_well_formed
from lex360.exceptions import (
    APIError, ExpiredTokenError, MalformedTokenError, MissingTokenError,
    NetworkError, NotFoundError, RateLimitError, ServerError, TokenRejectedError,
)
from lex360.transport_curl import CurlCffiTransport, check_status


def _b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def make_jwt(exp: float | None) -> str:
    payload = {"sub": "x"} if exp is None else {"sub": "x", "exp": exp}
    return f"{_b64({'alg': 'none'})}.{_b64(payload)}.c2ln"


@pytest.fixture
def mgr(tmp_path, monkeypatch):
    monkeypatch.delenv("LEX_TOKEN", raising=False)
    return TokenManager(token_path=tmp_path / "token.json")


class TestStripping:
    def test_bearer_prefix_any_case(self):
        t = make_jwt(None)
        assert _strip_token(f"Bearer {t}") == t
        assert _strip_token(f"  bearer   {t}\n") == t
        assert _strip_token(f'"Bearer {t}"') == t

    def test_placeholder(self):
        assert is_placeholder("${user_config.lex_token}")
        assert not is_placeholder(make_jwt(None))

    def test_well_formed(self):
        assert is_well_formed(make_jwt(None))
        assert not is_well_formed("garbage")
        assert not is_well_formed("a.b")
        assert not is_well_formed("a..c")


class TestTokenClassification:
    def test_missing_absent(self, mgr):
        with pytest.raises(MissingTokenError) as ei:
            mgr.validated_token()
        msg = str(ei.value)
        assert "LEX_TOKEN" in msg and "token.json" in msg and "Extensions" in msg

    def test_empty_env(self, mgr, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", "")
        with pytest.raises(MissingTokenError, match="vide"):
            mgr.validated_token()

    def test_placeholder_env(self, mgr, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", "${user_config.lex_token}")
        with pytest.raises(MissingTokenError, match="non remplie"):
            mgr.validated_token()

    def test_empty_env_falls_back_to_file(self, mgr, monkeypatch, capsys):
        tok = make_jwt(time.time() + 3600)
        mgr.save(tok)
        monkeypatch.setenv("LEX_TOKEN", "")
        m2 = TokenManager(token_path=mgr._token_path)
        assert m2.validated_token() == tok
        assert str(mgr._token_path) in capsys.readouterr().err

    def test_bearer_in_env(self, mgr, monkeypatch):
        tok = make_jwt(time.time() + 3600)
        monkeypatch.setenv("LEX_TOKEN", f"Bearer {tok}")
        assert mgr.validated_token() == tok

    def test_malformed_not_echoed(self, mgr, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", "motdepassecolle-secret")
        with pytest.raises(MalformedTokenError) as ei:
            mgr.validated_token()
        assert "pas un jeton valide" in str(ei.value)
        assert "motdepassecolle" not in str(ei.value)

    def test_expired(self, mgr, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", make_jwt(time.time() - 7200))
        with pytest.raises(ExpiredTokenError, match="expiré le .* à ") as ei:
            mgr.validated_token()
        assert ei.value.expired_at is not None

    def test_no_exp_skips_check(self, mgr, monkeypatch):
        tok = make_jwt(None)
        monkeypatch.setenv("LEX_TOKEN", tok)
        assert mgr.validated_token() == tok

    def test_refresh_detects_change(self, mgr, monkeypatch):
        a, b = make_jwt(time.time() + 3600), make_jwt(time.time() + 7200)
        monkeypatch.setenv("LEX_TOKEN", a)
        assert mgr.validated_token() == a
        monkeypatch.setenv("LEX_TOKEN", b)
        assert mgr.refresh() is True
        assert mgr.validated_token() == b
        assert mgr.refresh() is False


class TestStatusMapping:
    @pytest.mark.parametrize("status,exc", [
        (401, TokenRejectedError), (403, TokenRejectedError),
        (404, NotFoundError), (429, RateLimitError),
        (500, ServerError), (503, ServerError), (418, APIError),
    ])
    def test_status(self, status, exc):
        with pytest.raises(exc):
            check_status({"status": status, "body": ""}, "https://x/api/document/metadata/DOC_1?a=b")

    def test_not_found_names_id(self):
        with pytest.raises(NotFoundError) as ei:
            check_status({"status": 404, "body": ""}, "https://x/api/document/metadata/DOC_1?a=b")
        assert "DOC_1" in str(ei.value) and ei.value.doc_id == "DOC_1"

    def test_429_5xx_suggest_retry(self):
        for st in (429, 502):
            with pytest.raises(APIError, match="[Rr]éessayez|[Pp]atientez"):
                check_status({"status": st, "body": ""}, "u")


class TestTransportNetwork:
    def test_network_error_translated(self):
        class Boom:
            def get(self, *a, **k):
                raise OSError("Could not resolve host: www.lexis360intelligence.fr")
        t = CurlCffiTransport()
        t._session, t._token = Boom(), "x"
        with pytest.raises(NetworkError, match="Impossible de joindre Lexis 360.*resolve host"):
            t.get("/api/x")

    def test_http_status_via_fake_session(self):
        class R:
            status_code, text = 429, ""
        class S:
            def get(self, *a, **k):
                return R()
        t = CurlCffiTransport()
        t._session, t._token = S(), "x"
        with pytest.raises(RateLimitError):
            t.get("/api/x")


class TestHandleError:
    def test_messages_distinct(self):
        errs = [MissingTokenError("a manque"), ExpiredTokenError("b exp"),
                NetworkError("c réseau"), NotFoundError("d id", doc_id="d")]
        msgs = {mcp_server._handle_error(e) for e in errs}
        assert len(msgs) == 4
        assert all(m.startswith("❌ ") for m in msgs)

    def test_unexpected_redacts_token(self):
        tok = make_jwt(1)
        out = mcp_server._handle_error(ValueError(f"boom {tok}"))
        assert tok not in out and "ValueError" in out

    def test_get_client_expired(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", make_jwt(time.time() - 60))
        monkeypatch.setattr(mcp_server, "_client", None)
        with pytest.raises(ExpiredTokenError):
            mcp_server._get_client()


class _Resp:
    def __init__(self, status, text, headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}


def _transport(resp=None, exc=None):
    class S:
        def get(self, *a, **k):
            if exc:
                raise exc
            return resp
    t = CurlCffiTransport()
    t._session, t._token = S(), "x"
    return t


class TestTechnicalDetails:
    def _err(self, status, body, headers):
        t = _transport(_Resp(status, body, headers))
        with pytest.raises(Exception) as ei:
            t.get("/api/document/metadata/DOC_1", {"secret": "abc"})
        return ei.value

    @pytest.mark.parametrize("status,exc", [(401, TokenRejectedError), (429, RateLimitError), (500, ServerError)])
    def test_details_block(self, status, exc):
        tok = make_jwt(1)
        e = self._err(status, f'{{"error":"boom","token":"{tok}"}}', {
            "x-request-id": "req-123", "retry-after": "30", "x-envoy-upstream-service-time": "12",
            "set-cookie": "sid=SECRETCOOKIE", "authorization": "Bearer zzz", "content-type": "x"})
        out = mcp_server._handle_error(e)
        assert out.startswith("❌ ")
        assert "\n\nDétails techniques :\n```\n" in out and out.endswith("\n```")
        assert "GET /api/document/metadata/DOC_1" in out
        assert f"Statut HTTP : {status}" in out
        assert "x-request-id: req-123" in out and "retry-after: 30" in out
        assert "x-envoy-upstream-service-time: 12" in out
        assert "boom" in out
        assert "secret=abc" not in out and "?" not in out.split("Requête")[1].split("\n")[0]
        for leak in (tok, "SECRETCOOKIE", "Bearer zzz", "content-type"):
            assert leak not in out

    def test_header_token_masked_in_body_and_header(self):
        tok = make_jwt(1)
        e = self._err(500, f"echo {tok}", {"x-request-id": tok})
        out = mcp_server._handle_error(e)
        assert tok not in out and "[masqué]" in out

    def test_body_truncated(self):
        e = self._err(500, "é" * 5000, {})
        out = mcp_server._handle_error(e)
        assert "é" * 800 in out and "é" * 801 not in out

    def test_network_error_details(self):
        class CurlErr(OSError):
            code = 6
        t = _transport(exc=CurlErr("Could not resolve host: x"))
        with pytest.raises(NetworkError) as ei:
            t.get("/api/x")
        out = mcp_server._handle_error(ei.value)
        assert "curl 6" in out and "resolve host" in out and "GET /api/x" in out

    def test_unexpected_exception(self):
        try:
            {}["k"]
        except KeyError as e:
            out = mcp_server._handle_error(e)
        assert "Détails techniques" in out and "KeyError" in out
        assert "test_09_errors.py:" in out

    def test_no_details_for_missing_token(self):
        out = mcp_server._handle_error(MissingTokenError("a manque"))
        assert out == "❌ a manque"

    def test_debug_traceback_to_stderr(self, monkeypatch, capsys):
        monkeypatch.setenv("LEX360_DEBUG", "1")
        try:
            raise ValueError("kaboom")
        except ValueError as e:
            mcp_server._handle_error(e)
        assert "Traceback" in capsys.readouterr().err
        monkeypatch.delenv("LEX360_DEBUG")
        try:
            raise ValueError("kaboom")
        except ValueError as e:
            mcp_server._handle_error(e)
        assert capsys.readouterr().err == ""
