"""Tests de classification des erreurs (sans réseau, sans vrai jeton)."""

import time

import pytest

from lex360 import mcp_server
from lex360.auth import TokenManager, _strip_token, is_placeholder, is_well_formed
from lex360.exceptions import (
    APIError,
    CertificateError,
    ExpiredTokenError,
    IncompleteResponseError,
    LexisHangError,
    MalformedTokenError,
    MissingTokenError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ServerError,
    TokenRejectedError,
)
from lex360.transport_curl import CurlCffiTransport, check_status
from tests.conftest import make_jwt


@pytest.fixture(autouse=True)
def _fresh_failure_count(monkeypatch):
    """Compteur de pannes Lexis du processus remis à zéro (ligne diagnostic/signalement)."""
    monkeypatch.setattr(mcp_server, "_lexis_failures", 0)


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
        assert "LEX_TOKEN" in msg and "token.json" in msg and "Application de bureau" in msg
        assert "Lex360 token" in msg and "Copier le jeton" not in msg

    def test_empty_env(self, mgr, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", "")
        with pytest.raises(MissingTokenError, match="vide"):
            mgr.validated_token()

    def test_placeholder_env(self, mgr, monkeypatch):
        monkeypatch.setenv("LEX_TOKEN", "${user_config.lex_token}")
        with pytest.raises(MissingTokenError, match="non remplie") as ei:
            mgr.validated_token()
        assert "Jeton Lexis 360" in str(ei.value)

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
        assert "\n\nDétails techniques :\n```\n" in out
        if status == 500:  # panne côté Lexis : l'indice OpenLégi suit le bloc de détails
            assert out.index("Détails techniques") < out.index("OpenLégi")
        else:
            assert out.endswith("\n```")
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

    def test_unexpected_exception_origin_hides_home(self, monkeypatch):
        from pathlib import Path
        here = Path(__file__).parent
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: here))
        try:
            {}["k"]
        except KeyError as e:
            out = mcp_server._handle_error(e)
        assert str(here) not in out and "~" in out and "test_09_errors.py:" in out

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


class TestOpenlegiFallbackHint:
    """Indice OpenLégi ajouté uniquement après un échec côté Lexis."""

    HINT = "serveur MCP OpenLégi (Légifrance) est connecté"
    NO_DOCTRINE = "OpenLégi ne contient pas de doctrine"

    @pytest.mark.parametrize("err", [
        LexisHangError(attempts=4, elapsed=24.5, kinds=["no_byte"]),
        NetworkError("réseau coupé"),
        ServerError("HTTP 503", status_code=503),
        IncompleteResponseError("sans contenu", status_code=200),
        CertificateError(ca_bundle="/etc/ssl/cert.pem"),
    ])
    def test_hint_present_on_lexis_side_failures(self, err):
        out = mcp_server._handle_error(err, tool_name="lire_texte_legal")
        assert self.HINT in out
        assert self.NO_DOCTRINE not in out

    @pytest.mark.parametrize("err", [
        MissingTokenError("jeton absent"),
        ExpiredTokenError("jeton expiré", expired_at=1.0),
        MalformedTokenError("pas un JWT"),
        TokenRejectedError("401", status_code=401),
        NotFoundError("introuvable", doc_id="X"),
        RateLimitError("429", status_code=429),
        APIError("Erreur API 400", status_code=400),
        ValueError("saisie invalide"),
    ])
    def test_hint_absent_on_non_lexis_failures(self, err):
        out = mcp_server._handle_error(err, tool_name="lire_texte_legal")
        assert "OpenLégi" not in out

    @pytest.mark.parametrize("tool", ["lire_doctrine", "doctrine_liee"])
    def test_doctrine_variant(self, tool):
        out = mcp_server._handle_error(NetworkError("réseau coupé"), tool_name=tool)
        assert self.NO_DOCTRINE in out
        assert self.HINT not in out

    def test_doctrine_flag_for_doctrine_search(self):
        out = mcp_server._handle_error(ServerError("500", status_code=500), tool_name="rechercher", doctrine=True)
        assert self.NO_DOCTRINE in out

    def test_no_tool_context_gives_standard_hint(self):
        # Hors outil (pas de nom posé par `_tool`), pas de déduction par la pile d'appels.
        def lire_doctrine():
            return mcp_server._handle_error(NetworkError("réseau coupé"))
        out = lire_doctrine()
        assert self.HINT in out and self.NO_DOCTRINE not in out

    @pytest.mark.parametrize("tool, expected, absent", [
        ("lire_doctrine", NO_DOCTRINE, HINT),
        ("lire_decision", HINT, NO_DOCTRINE),
    ])
    def test_tool_name_from_tool_wrapper_via_call_tool(self, monkeypatch, tool, expected, absent):
        """Le nom vient du décorateur `_tool`, posé dans le thread de travail (FastMCP call_tool)."""
        import asyncio

        from lex360 import update_check as uc
        from tests.conftest import stub_client

        monkeypatch.setenv(uc.ENV_DISABLE, "1")
        monkeypatch.setattr(mcp_server, "_get_client", lambda: stub_client())

        def boom(*a, **kw):
            raise NetworkError("réseau coupé")

        monkeypatch.setattr(mcp_server, f"_{tool}_impl", boom)
        result = asyncio.run(mcp_server.mcp.call_tool(tool, {"doc_id": "X"}))
        content = result[0] if isinstance(result, tuple) else result
        out = "".join(getattr(c, "text", "") for c in content)
        assert expected in out and absent not in out
        assert mcp_server._current_tool.get() is None

    def test_order_message_details_hint_then_update_notice_once(self, monkeypatch, tmp_path):
        """Via call_tool : ❌ message → détails → indice OpenLégi → avis de mise à jour (une fois)."""
        import asyncio
        import threading

        from lex360 import update_check as uc
        from tests.conftest import stub_client

        monkeypatch.delenv(uc.ENV_DISABLE, raising=False)
        monkeypatch.setattr(uc, "__version__", "0.4.0")
        monkeypatch.setattr(uc, "CACHE_PATH", tmp_path / "update_check.json")
        monkeypatch.setattr(uc, "fetch_latest", lambda *a, **kw: {
            "version": "0.5.0", "url": uc.RELEASES_URL, "published_at": None})
        monkeypatch.setattr(mcp_server, "_get_client", lambda: stub_client())

        def boom(*a, **kw):
            raise ServerError("HTTP 503", status_code=503).with_context(method="GET", path="/api/x")

        monkeypatch.setattr(mcp_server, "_lire_decision_impl", boom)
        uc._reset()
        uc.check()
        uc._thread = threading.Thread()  # start() : vérification déjà faite
        try:
            async def main():
                outs = []
                for _ in range(2):
                    result = await mcp_server.mcp.call_tool("lire_decision", {"doc_id": "X"})
                    content = result[0] if isinstance(result, tuple) else result
                    outs.append("".join(getattr(c, "text", "") for c in content))
                return outs

            first, second = asyncio.run(main())
        finally:
            uc._reset()
        notice = "nouvelle version de Lex360"
        assert (first.index("❌") < first.index("Détails techniques") < first.index(self.HINT)
                < first.index(notice))
        assert self.HINT in second and notice not in second

    def test_hint_after_details_and_message(self):
        err = ServerError("HTTP 500", status_code=500).with_context(method="GET", path="/api/x")
        out = mcp_server._handle_error(err, tool_name="lire_texte_legal")
        assert out.index("❌") < out.index("Détails techniques") < out.index(self.HINT)
        assert out.rstrip().endswith("annotations LexisNexis.")
        assert "«" not in out and "»" not in out

    def test_certificate_hint_after_fix_message(self):
        out = mcp_server._handle_error(CertificateError(), tool_name="lire_texte_legal")
        assert out.index("SSL_CERT_FILE") < out.index(self.HINT)

    def test_instructions_state_the_rule(self):
        instr = mcp_server.mcp.instructions
        assert "OpenLégi" in instr and "source principale" in instr

    def test_guide_states_the_rule(self):
        out = mcp_server._guide_impl("responsabilité civile")
        assert "OpenLégi" in out and "repli" in out
