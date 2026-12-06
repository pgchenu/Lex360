"""Tests de la gestion des tokens JWT (hors réseau) et du jeton réel (intégration)."""

import json
import time

import pytest

from lex360.auth import (
    TokenManager,
    decode_jwt_payload,
    get_token_expiry,
    is_token_expired,
)
from lex360.exceptions import AuthError
from tests.conftest import make_jwt


def test_jwt_decode_and_expiry():
    exp = time.time() + 3600
    tok = make_jwt(exp)
    assert decode_jwt_payload(tok)["sub"] == "x"
    assert get_token_expiry(tok) == exp
    assert not is_token_expired(tok)
    assert is_token_expired(make_jwt(time.time() - 60))


def test_decode_invalid_jwt():
    with pytest.raises(AuthError):
        decode_jwt_payload("not.a.valid-jwt")


def test_token_manager_save_and_load(tmp_path, monkeypatch):
    monkeypatch.delenv("LEX_TOKEN", raising=False)
    tok = make_jwt(time.time() + 3600)
    path = tmp_path / "token.json"
    TokenManager(token_path=path).save(tok)

    data = json.loads(path.read_text())
    assert data["access_token"] == tok
    assert "expires_at" in data
    assert TokenManager(token_path=path).load() == tok


@pytest.mark.integration
def test_live_token_is_accepted(token, client):
    """Auth de bout en bout : le jeton réel n'est pas expiré et /whoami répond."""
    assert not is_token_expired(token), "Le token de test est expiré"
    assert client.transport.get("/api/user/whoami")
