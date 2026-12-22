"""Tests de la gestion des tokens JWT."""

import json
import os
import stat
import time

import pytest

from lex360.auth import (
    TokenManager,
    decode_jwt_payload,
    get_token_expiry,
    is_token_expired,
)
from lex360.exceptions import AuthError
from tests.conftest import _b64, make_jwt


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
    with pytest.raises(AuthError):
        decode_jwt_payload(f"x.{_b64(['une', 'liste'])}.x")


def test_unreadable_expiry_is_left_to_the_server(tmp_path, monkeypatch):
    token = f"x.{_b64({'sub': 'x', 'exp': 'demain'})}.x"
    assert get_token_expiry(token) is None
    monkeypatch.setenv("LEX_TOKEN", token)
    assert TokenManager(token_path=tmp_path / "token.json").validated_token() == token


def test_token_manager_save_and_load(tmp_path, monkeypatch):
    monkeypatch.delenv("LEX_TOKEN", raising=False)
    tok = make_jwt(time.time() + 3600)
    path = tmp_path / "token.json"
    TokenManager(token_path=path).save(tok)

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["access_token"] == tok
    assert "expires_at" in data
    assert TokenManager(token_path=path).load() == tok


posix_only = pytest.mark.skipif(os.name == "nt", reason="droits POSIX (ACL sous Windows)")


@posix_only
def test_token_saved_private(tmp_path, monkeypatch):
    """Dossier créé en 0700, jeton en 0600 même avec un umask permissif, sans fichier temporaire."""
    monkeypatch.delenv("LEX_TOKEN", raising=False)
    old = os.umask(0o022)
    try:
        path = tmp_path / "lex" / "token.json"
        TokenManager(token_path=path).save(make_jwt(time.time() + 3600))
        TokenManager(token_path=path).save(make_jwt(time.time() + 7200))  # remplacement
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert [p.name for p in path.parent.iterdir()] == ["token.json"]


@posix_only
def test_existing_open_token_is_restricted(tmp_path, monkeypatch):
    """Un token.json en 0644 (version antérieure) est ramené à 0600 dès sa lecture."""
    monkeypatch.delenv("LEX_TOKEN", raising=False)
    tok = make_jwt(time.time() + 3600)
    path = tmp_path / "token.json"
    path.write_text(json.dumps({"access_token": tok}), encoding="utf-8")
    os.chmod(path, 0o644)
    assert TokenManager(token_path=path).load() == tok
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_private_write_failure_leaves_no_temp(tmp_path, monkeypatch):
    """Échec du remplacement : OSError propagée, aucun fichier temporaire laissé."""
    from lex360 import private_files

    def boom(src, dst):
        raise PermissionError("verrouillé")

    monkeypatch.setattr(private_files.os, "replace", boom)
    with pytest.raises(OSError):
        private_files.write_private(tmp_path / "f.json", "{}")
    assert list(tmp_path.iterdir()) == []


def test_restrict_never_raises_on_windows(tmp_path, monkeypatch):
    """Sous Windows (chmod sans effet), restrict ne fait rien et ne lève pas."""
    from lex360 import private_files

    monkeypatch.setattr(private_files.os, "name", "nt")
    monkeypatch.setattr(private_files.os, "chmod", lambda *a: (_ for _ in ()).throw(OSError("x")))
    private_files.restrict(tmp_path / "absent.json")
    private_files.write_private(tmp_path / "f.json", "{}")
    assert (tmp_path / "f.json").read_text(encoding="utf-8") == "{}"
