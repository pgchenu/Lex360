"""Avis de mise à jour (lex360.update_check) : versions, cache 24 h, échecs silencieux, injection (hors réseau)."""

import asyncio
import json
import os
import stat
import threading
import time

import pytest

from lex360 import update_check as uc
from lex360.legis import format_codes
from lex360.mcp_server import mcp
from lex360.server import session
from lex360.server.guide import build_guide
from lex360.server.tools.documents import lire_decision
from lex360.server.tools.guide import guide
from lex360.server.tools.legislation import lister_codes

CURRENT = "0.4.0"


@pytest.fixture
def env(monkeypatch, tmp_path):
    """Vérification active, version installée 0.4.0, cache temporaire, GitHub interdit par défaut."""
    monkeypatch.delenv(uc.ENV_DISABLE, raising=False)
    monkeypatch.setattr(uc, "__version__", CURRENT)
    monkeypatch.setattr(uc, "CACHE_PATH", tmp_path / "update_check.json")

    def no_network(*a, **kw):
        raise AssertionError("appel réseau inattendu")

    monkeypatch.setattr(uc.urllib.request, "urlopen", no_network)
    uc._reset()
    yield tmp_path
    if uc._thread is not None:
        uc._thread.join(5)
    uc._reset()


def fake_fetch(monkeypatch, version="0.5.0"):
    calls = []

    def fetch(*a, **kw):
        calls.append(1)
        return None if version is None else {"version": version, "url": uc.RELEASES_URL, "published_at": None}

    monkeypatch.setattr(uc, "fetch_latest", fetch)
    return calls


# ──────────────────────────────────────────────
# Comparaison de versions
# ──────────────────────────────────────────────


@pytest.mark.parametrize("s, expected", [
    ("0.4.0", (0, 4, 0)), ("v0.5.0", (0, 5, 0)), ("V1.2.3", (1, 2, 3)), (" 1.2 ", (1, 2, 0)),
    ("0.10.0", (0, 10, 0)),
    ("0.5.0-rc1", None), ("0+unknown", None), ("latest", None), ("", None), (None, None), ("1", None),
])
def test_parse_version(s, expected):
    assert uc.parse_version(s) == expected


@pytest.mark.parametrize("latest, current, newer", [
    ("0.5.0", "0.4.0", True), ("v0.4.1", "0.4.0", True), ("0.10.0", "0.9.0", True), ("1.0", "0.9.9", True),
    ("0.4.0", "0.4.0", False), ("v0.4.0", "0.4.0", False), ("0.3.9", "0.4.0", False),
    ("0.5.0", "0+unknown", False), ("garbage", "0.4.0", False), (None, "0.4.0", False), ("0.5.0-rc1", "0.4.0", False),
])
def test_is_newer(latest, current, newer):
    assert uc.is_newer(latest, current) is newer


# ──────────────────────────────────────────────
# Cache et fréquence des appels à GitHub
# ──────────────────────────────────────────────


def test_cache_freshness(monkeypatch):
    monkeypatch.setattr(uc, "__version__", CURRENT)
    now = 1_000_000.0
    fresh = {"checked_at": now - 3600, "installed_version": CURRENT, "latest_version": "0.5.0"}
    assert uc.cache_is_fresh(fresh, now)
    assert not uc.cache_is_fresh({**fresh, "checked_at": now - uc.CHECK_INTERVAL - 1}, now)  # > 24 h
    assert not uc.cache_is_fresh({**fresh, "checked_at": now + 3600}, now)  # horloge revenue en arrière
    assert not uc.cache_is_fresh({**fresh, "installed_version": "0.3.0"}, now)  # mise à jour entre-temps
    assert not uc.cache_is_fresh({**fresh, "checked_at": "hier"}, now)
    assert not uc.cache_is_fresh(None, now)


def test_check_fetches_then_writes_cache(env, monkeypatch):
    calls = fake_fetch(monkeypatch, "0.5.0")
    assert uc.check() == "0.5.0"
    data = json.loads(uc.CACHE_PATH.read_text(encoding="utf-8"))
    assert data["latest_version"] == "0.5.0" and data["installed_version"] == CURRENT
    assert time.time() - data["checked_at"] < 60
    assert len(calls) == 1
    if os.name != "nt":  # droits POSIX (ACL sous Windows)
        assert stat.S_IMODE(uc.CACHE_PATH.stat().st_mode) == 0o600
    assert not list(uc.CACHE_PATH.parent.glob("*.tmp"))


def test_fresh_cache_skips_github(env, monkeypatch):
    calls = fake_fetch(monkeypatch, "9.9.9")
    uc.CACHE_PATH.write_text(json.dumps(
        {"checked_at": time.time() - 3600, "installed_version": CURRENT, "latest_version": "0.6.0"}))
    assert uc.check() == "0.6.0"
    assert calls == []


@pytest.mark.parametrize("cache", [
    {"checked_at": time.time() - 25 * 3600, "installed_version": CURRENT, "latest_version": "0.6.0"},
    {"checked_at": time.time() - 60, "installed_version": "0.3.0", "latest_version": "0.4.0"},
])
def test_stale_or_other_version_cache_refetches(env, monkeypatch, cache):
    calls = fake_fetch(monkeypatch, "0.7.0")
    uc.CACHE_PATH.write_text(json.dumps(cache))
    assert uc.check() == "0.7.0"
    assert len(calls) == 1
    assert json.loads(uc.CACHE_PATH.read_text())["latest_version"] == "0.7.0"


def test_corrupt_cache_is_ignored(env, monkeypatch):
    fake_fetch(monkeypatch, "0.5.0")
    uc.CACHE_PATH.write_text("{pas du json")
    assert uc.check() == "0.5.0"


# ──────────────────────────────────────────────
# Échecs silencieux
# ──────────────────────────────────────────────


class _Resp:
    def __init__(self, body: bytes):
        self.body = body

    def read(self, n=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _urlopen_returning(monkeypatch, body=None, exc=None):
    seen = {}

    def urlopen(req, timeout=None, context=None):
        seen.update(url=req.full_url, headers=dict(req.header_items()), timeout=timeout)
        if exc:
            raise exc
        return _Resp(body)

    monkeypatch.setattr(uc.urllib.request, "urlopen", urlopen)
    return seen


def test_fetch_latest_parses_release(env, monkeypatch):
    seen = _urlopen_returning(monkeypatch, json.dumps({
        "tag_name": "v0.5.0", "html_url": "https://github.com/pgchenu/Lex360/releases/tag/v0.5.0",
        "published_at": "2026-12-20T10:00:00Z", "draft": False, "prerelease": False,
    }).encode())
    rel = uc.fetch_latest()
    assert rel == {"version": "0.5.0", "url": "https://github.com/pgchenu/Lex360/releases/tag/v0.5.0",
                   "published_at": "2026-12-20T10:00:00Z"}
    assert seen["url"] == uc.API_URL
    assert seen["headers"]["User-agent"] == f"lex360/{uc.__version__}"
    assert seen["headers"]["Accept"] == "application/vnd.github+json"
    assert seen["timeout"] <= 5


@pytest.mark.parametrize("body, exc", [
    (None, OSError("réseau injoignable")),
    (None, TimeoutError("timed out")),
    (None, uc.urllib.error.HTTPError(uc.API_URL, 403, "rate limit exceeded", {}, None)),
    (b"<html>pas du json</html>", None),
    (b"[]", None),
    (json.dumps({"tag_name": "nightly"}).encode(), None),
    (json.dumps({"tag_name": "v0.6.0", "prerelease": True}).encode(), None),
])
def test_fetch_failures_are_silent(env, monkeypatch, capsys, body, exc):
    _urlopen_returning(monkeypatch, body, exc)
    assert uc.fetch_latest() is None
    assert uc.check() is None
    assert not uc.CACHE_PATH.exists()
    assert capsys.readouterr().out == ""  # stdout = canal MCP : rien n'y est écrit
    assert uc.notice() == ""


def test_unwritable_cache_is_silent(env, monkeypatch, tmp_path):
    fake_fetch(monkeypatch, "0.5.0")
    blocker = tmp_path / "fichier"
    blocker.write_text("x")
    monkeypatch.setattr(uc, "CACHE_PATH", blocker / "update_check.json")  # parent = fichier
    assert uc.check() == "0.5.0"


# ──────────────────────────────────────────────
# Désactivation
# ──────────────────────────────────────────────


@pytest.mark.parametrize("value, off", [("1", True), ("true", True), ("oui", True), ("0", False), ("", False)])
def test_opt_out_env(env, monkeypatch, value, off):
    monkeypatch.setenv(uc.ENV_DISABLE, value)
    assert uc.disabled() is off


def test_opt_out_disables_check_and_notice(env, monkeypatch):
    calls = fake_fetch(monkeypatch, "0.5.0")
    uc.check()  # une version plus récente connue…
    monkeypatch.setenv(uc.ENV_DISABLE, "1")
    uc._thread = None
    uc.start()
    assert uc._thread is None  # …mais aucun thread lancé
    assert uc.notice() == "" and uc.notice(always=True) == ""
    assert len(calls) == 1


# ──────────────────────────────────────────────
# Avis dans les réponses des outils
# ──────────────────────────────────────────────


def test_notice_appended_once_at_end(env, monkeypatch):
    fake_fetch(monkeypatch, "0.5.0")
    uc.check()
    first = lister_codes(filtre="travail")
    assert first.startswith(format_codes("travail"))  # contenu juridique d'abord
    assert first.endswith("(Signalez-le à l'utilisateur.)")
    assert "\n\n---\nℹ️ Une nouvelle version de Lex360 est disponible (0.5.0 ; version installée : 0.4.0)" in first
    assert uc.RELEASES_URL in first
    assert "Application de bureau → Extensions" in first
    assert lister_codes(filtre="travail") == format_codes("travail")  # une fois


def test_guide_always_shows_notice(env, monkeypatch):
    fake_fetch(monkeypatch, "0.5.0")
    uc.check()
    lister_codes()  # avis consommé
    assert "nouvelle version de Lex360" not in lister_codes()
    assert "nouvelle version de Lex360" in guide()
    assert "nouvelle version de Lex360" in guide()


@pytest.mark.parametrize("latest", ["0.4.0", "0.3.0", None])
def test_no_notice_when_not_newer(env, monkeypatch, latest):
    fake_fetch(monkeypatch, latest)
    uc.check()
    assert guide() == build_guide()
    assert lister_codes() == format_codes()


def test_notice_on_error_results(env, monkeypatch):
    fake_fetch(monkeypatch, "0.5.0")
    uc.check()

    def boom():
        raise RuntimeError("panne")

    monkeypatch.setattr(session, "get_client", boom)
    out = lire_decision(doc_id="JP_X")
    assert out.startswith("❌") and "nouvelle version de Lex360" in out


def test_tool_call_does_not_wait_for_github(env, monkeypatch):
    release = threading.Event()

    def slow_fetch(*a, **kw):
        release.wait(10)
        return {"version": "0.5.0", "url": uc.RELEASES_URL, "published_at": None}

    monkeypatch.setattr(uc, "fetch_latest", slow_fetch)
    t0 = time.monotonic()
    out = lister_codes()  # lance la vérification en arrière-plan
    assert time.monotonic() - t0 < 1
    assert out == format_codes()  # vérification en cours : pas d'avis
    assert uc._thread is not None and uc._thread.is_alive()
    release.set()
    uc._thread.join(5)
    assert "nouvelle version de Lex360" in lister_codes()


def test_protocol_result_and_schema(env, monkeypatch):
    """Par FastMCP : avis dans le contenu texte comme dans le structuredContent ; paramètres inchangés."""
    fake_fetch(monkeypatch, "0.5.0")
    uc.check()
    result = asyncio.run(mcp.call_tool("lister_codes", {"filtre": "travail"}))
    content, structured = result if isinstance(result, tuple) else (result, None)
    text = "".join(getattr(c, "text", "") for c in content)
    assert text.endswith("(Signalez-le à l'utilisateur.)")
    if structured is not None:
        assert structured["result"] == text
    params = mcp._tool_manager._tools["lire_texte_legal"].parameters["properties"]
    assert {"code", "article", "nature", "numero", "date", "annotations", "page"} <= set(params)
