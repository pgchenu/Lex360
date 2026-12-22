"""Tests de la CLI `lex360` (login ; `diagnostic` est couvert par test_14, test_15 et test_16)."""

import json
import sys
import time
from types import SimpleNamespace

import pytest
from click.testing import CliRunner

from lex360 import cli
from lex360.auth import TokenManager
from tests.conftest import make_jwt

runner = CliRunner()


@pytest.fixture
def token_file(tmp_path, monkeypatch):
    """Isole `login` du vrai ~/.lex360/token.json."""
    path = tmp_path / "token.json"
    monkeypatch.setattr(cli, "TokenManager", lambda: TokenManager(token_path=path))
    return path


def test_login_saves_a_well_formed_token(token_file):
    tok = make_jwt(time.time() + 3600)
    result = runner.invoke(cli.main, ["login", "--token", tok])
    assert result.exit_code == 0, result.output
    assert json.loads(token_file.read_text(encoding="utf-8"))["access_token"] == tok


def test_login_reads_a_piped_token(token_file):
    tok = make_jwt(time.time() + 3600)
    result = runner.invoke(cli.main, ["login"], input=tok + "\n")
    assert result.exit_code == 0 and tok not in result.output
    assert json.loads(token_file.read_text(encoding="utf-8"))["access_token"] == tok


def test_login_hides_a_typed_token(token_file, monkeypatch):
    tok = make_jwt(time.time() + 3600)
    monkeypatch.setattr(cli, "sys", SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True), exit=sys.exit))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: tok)
    assert runner.invoke(cli.main, ["login"]).exit_code == 0
    assert json.loads(token_file.read_text(encoding="utf-8"))["access_token"] == tok


def test_login_refuses_garbage_and_saves_nothing(token_file):
    result = runner.invoke(cli.main, ["login", "--token", "pas-un-jeton"])
    assert result.exit_code == 1
    assert not token_file.exists()


def test_only_setup_and_diagnostic_commands():
    assert set(cli.main.commands) == {"login", "diagnostic"}
