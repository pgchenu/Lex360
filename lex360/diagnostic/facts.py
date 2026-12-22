"""Données du diagnostic : version, mise à jour, certificats, jeton, journal, réglages.

Aucune de ces fonctions ne contacte Lexis ni ne renvoie de secret (sauf le jeton lui-même,
second élément de `token_info`, réservé au test de connexion).
"""

from __future__ import annotations

import functools
import os
import platform
import re
import ssl
import time
from pathlib import Path
from typing import Any

from lex360 import __version__, disk_cache, request_log, update_check
from lex360.auth import TokenManager, decode_jwt_payload, is_well_formed
from lex360.diagnostic.labels import R46, parse_utc
from lex360.settings import env_flag
from lex360.transport.certificates import CA_BUNDLE_ENV_VARS, ca_bundle
from lex360.transport.curl import IMPERSONATE

RECENT = 24 * 3600  # fenêtre « récente » du journal (secondes)

# Réglages affichés avec leur valeur (aucun n'est secret).
KNOBS = ("LEX360_NO_CACHE", "LEX360_NO_REQUEST_LOG", "LEX360_NO_UPDATE_CHECK",
         "LEX360_CALL_TIMEOUT", "LEX360_TIMEOUT_SCALE", "LEX360_MAX_ATTEMPTS", "LEX360_CACHE_MAX_MB", "LEX360_DEBUG")
FLAG_KNOBS = ("LEX360_NO_CACHE", "LEX360_NO_REQUEST_LOG", "LEX360_NO_UPDATE_CHECK")
# Variables affichées par leur seule présence (un proxy peut contenir un mot de passe).
PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY",
              "all_proxy", "NO_PROXY", "no_proxy")


# ── version et installation ──

def install_kind() -> str:
    """Mode d'installation deviné d'après l'emplacement du paquet."""
    p = str(Path(__file__).resolve()).replace("\\", "/")
    if "Claude Extensions" in p or "/Claude/Extensions/" in p:
        return "extension Claude Desktop (.mcpb)"
    if "/archive-v0/" in p or "/uv/cache/" in p.lower():
        return "uvx"
    if "/uv/tools/" in p:
        return "uv tool"
    if "site-packages" in p:
        return "paquet Python (pip / environnement virtuel)"
    return "copie de travail (sources)"


def environment() -> dict:
    out: dict[str, Any] = {
        "version": __version__, "python": platform.python_version(),
        "platform": platform.platform(terse=True), "install": install_kind(),
        "impersonate": IMPERSONATE}
    try:
        import curl_cffi
        out["curl_cffi"] = curl_cffi.__version__
        m = re.search(r"libcurl/(\S+)", getattr(curl_cffi, "__curl_version__", ""))
        out["libcurl"] = m.group(1) if m else None
    except Exception:  # pragma: no cover
        out["curl_cffi"] = None
    try:
        import certifi
        out["certifi"] = certifi.__version__
    except Exception:  # pragma: no cover
        out["certifi"] = None
    return out


def update_info() -> dict:
    out: dict[str, Any] = {"disabled": update_check.disabled(), "latest": update_check._latest,
                           "checked_at": None, "available": False}
    cached = update_check._read_cache()
    if cached and cached.get("installed_version") == __version__:
        out["latest"] = out["latest"] or cached.get("latest_version")
        if isinstance(cached.get("checked_at"), (int, float)):
            out["checked_at"] = cached["checked_at"]
    out["available"] = (not out["disabled"]
                        and update_check.is_newer(out["latest"], __version__))
    return out


# ── certificats ──

@functools.lru_cache(maxsize=8)
def _bundle_roots(path: str, mtime: float, size: int) -> tuple[int, bool | None, str | None]:
    """(nombre de racines, R46 présente, erreur) ; mis en cache par (chemin, date, taille)."""
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cafile=path)
        # subject : tuple de RDN, chacun tuple de paires (clé, valeur)
        certs: list[Any] = ctx.get_ca_certs()
    except Exception as e:
        return 0, None, type(e).__name__
    has = any(k == "commonName" and v == R46
              for c in certs for rdn in c.get("subject", ()) for k, v in rdn)
    return len(certs), has, None


def cert_info() -> dict:
    path = ca_bundle()
    source = "certifi"
    ignored = []
    for var in CA_BUNDLE_ENV_VARS:
        val = os.environ.get(var, "").strip()
        if not val:
            continue
        if os.path.isfile(val):
            if source == "certifi":
                source = var
        else:
            ignored.append(var)  # défini mais fichier absent : ignoré par ca_bundle()
    try:
        st = os.stat(path)
        count, has_r46, error = _bundle_roots(path, st.st_mtime, st.st_size)
    except OSError as e:
        count, has_r46, error = 0, None, type(e).__name__
    return {"path": path, "source": source, "ignored": ignored, "count": count,
            "has_r46": has_r46, "error": error}


# ── jeton ──

def token_info(now: float | None = None) -> tuple[dict, str | None]:
    """(état du jeton sans aucun secret, jeton ou None). Le jeton ne sort jamais du module
    autrement que pour le test de connexion."""
    now = time.time() if now is None else now
    tm = TokenManager()
    tm._announced = str(tm._token_path)  # pas d'annonce sur stderr (elle contient le chemin)
    token = tm.load()
    info: dict[str, Any] = {
        "env": tm._env_state, "file": tm._file_state, "file_path": str(tm._token_path),
        "source": None, "state": None, "exp": None, "iat": None, "account": None, "length": None}
    if not token:
        info["state"] = "placeholder" if tm._env_state == "non remplie" else "missing"
        return info, None
    info["source"] = "LEX_TOKEN" if tm.source == "LEX_TOKEN" else "fichier"
    if not is_well_formed(token):
        info["state"], info["length"] = "malformed", len(token)
        return info, token
    try:
        payload = decode_jwt_payload(token)
    except Exception:
        info["state"] = "unreadable"
        return info, token
    acc = disk_cache.account_id(token)
    info["account"] = acc[:8] if acc != "anon" else None
    for k in ("exp", "iat"):
        if isinstance(payload.get(k), (int, float)):
            info[k] = float(payload[k])
    exp = info["exp"]
    if exp is not None and now >= exp:
        info["state"] = "expired"
    elif exp is not None and exp - now < 3600:
        info["state"] = "expiring"
    else:
        info["state"] = "valid"
    return info, token


# ── journal des requêtes, réglages ──

def log_info(now: float | None = None) -> dict:
    now = time.time() if now is None else now
    entries = request_log.read_entries()
    recent = [e for e in entries if (parse_utc(str(e.get("ts"))) or 0) >= now - RECENT]
    last_failure = None
    for e in reversed(entries):
        if request_log.is_failure(e):
            last_failure = {"ts": parse_utc(str(e.get("ts"))), "policy": e.get("policy"),
                            "outcome": str(e.get("outcome", "")), "status": e.get("status")}
            break
    return {"path": str(request_log.LOG_PATH), "disabled": request_log.disabled(),
            "all": request_log.summarize(entries), "recent": request_log.summarize(recent),
            "last_failure": last_failure, "max_entries": request_log.MAX_ENTRIES}


def settings_info() -> dict:
    # Claude Desktop passe toujours les interrupteurs de user_config (« false » par défaut) :
    # un LEX360_NO_* à false n'est pas un réglage particulier.
    knobs = {k: v if len(v) <= 20 else v[:19] + "…" for k in KNOBS
             if (v := os.environ.get(k, "").strip()) and (k not in FLAG_KNOBS or env_flag(k))}
    proxies = sorted({v.upper() for v in PROXY_VARS if os.environ.get(v, "").strip()})
    return {"knobs": knobs, "proxies": proxies}
