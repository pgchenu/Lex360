"""Tests de la CLI, exécutée en processus (CliRunner) : plus rapide qu'un subprocess et mesurée par la couverture."""

import contextlib
import json
import time

import pytest
from click.testing import CliRunner

from lex360 import cli
from lex360.auth import TokenManager
from lex360.exceptions import NotFoundError
from tests.conftest import DOC_ID_FASCICULE, FIXTURES, make_jwt, stub_client

SEARCH_JSON = json.loads((FIXTURES / "search_codes_1240.json").read_text(encoding="utf-8"))
runner = CliRunner()


@pytest.fixture
def token_file(tmp_path, monkeypatch):
    """Isole `login` du vrai ~/.lex360/token.json."""
    path = tmp_path / "token.json"
    monkeypatch.setattr(cli, "TokenManager", lambda: TokenManager(token_path=path))
    return path


@pytest.fixture
def stub(monkeypatch):
    """Remplace le client de la CLI par un client rejoué ; retourne le constructeur."""
    def install(**kw):
        c = stub_client(**kw)
        monkeypatch.setattr(cli, "_make_client", lambda: contextlib.nullcontext(c))
        return c
    return install


class TestCliOffline:

    def test_login_saves_a_well_formed_token(self, token_file):
        tok = make_jwt(time.time() + 3600)
        result = runner.invoke(cli.main, ["login", "--token", tok])
        assert result.exit_code == 0, result.output
        assert json.loads(token_file.read_text(encoding="utf-8"))["access_token"] == tok

    def test_login_refuses_garbage_and_saves_nothing(self, token_file):
        result = runner.invoke(cli.main, ["login", "--token", "pas-un-jeton"])
        assert result.exit_code == 1
        assert not token_file.exists()

    def test_search_text_and_json(self, stub):
        stub(post=SEARCH_JSON)
        text = runner.invoke(cli.main, ["search", "responsabilité", "--limit", "2"])
        assert text.exit_code == 0 and "résultats" in text.output and "Code civil" in text.output
        data = runner.invoke(cli.main, ["search", "responsabilité", "--json"])
        assert json.loads(data.output)["data"]["hits"]

    def test_search_detects_case_number(self, stub):
        c = stub(post=SEARCH_JSON)
        result = runner.invoke(cli.main, ["search", "22-84.760"])
        assert "pourvoi" in result.output
        assert c.transport.calls[0][2]["q"] == '"22-84.760"'

    def test_lexis_errors_are_friendly_not_tracebacks(self, monkeypatch):
        class Boom:
            def __enter__(self):
                raise NotFoundError("introuvable", doc_id="X")
            def __exit__(self, *a):
                return False
        monkeypatch.setattr(cli, "_make_client", Boom)
        result = runner.invoke(cli.main, ["doc", "read", "X"])
        assert result.exit_code == 1 and result.output.startswith("Erreur")
        assert "Traceback" not in result.output


@pytest.mark.integration
class TestCliLive:
    """Un parcours réel suffit : la CLI ne fait que mettre en forme les appels du client."""

    def test_search_then_read(self, token):
        found = runner.invoke(cli.main, ["search", "22-84.760", "--limit", "2"])
        assert found.exit_code == 0, found.output
        assert "pourvoi" in found.output.lower()

        read = runner.invoke(cli.main, ["doc", "read", DOC_ID_FASCICULE])
        assert read.exit_code == 0, read.output
        assert len(read.output) > 100
