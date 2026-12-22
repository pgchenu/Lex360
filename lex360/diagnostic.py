"""Diagnostic de Lex360 : version, certificats, jeton, test de connexion, journal, cache.

Une seule implémentation pour l'outil MCP `diagnostic` (Claude Desktop, où la ligne de
commande est inaccessible) et la commande `lex360 diagnostic` : `collect()` rassemble des
données structurées, `interpret()` en tire des constats, `render()` produit le rapport
Markdown (français, compact).

Le rapport est fait pour être transmis au développeur : il ne contient JAMAIS le jeton (ni
ses claims, seulement un condensat court du compte), aucun identifiant de document, aucune
requête, aucune URL de document, et le dossier personnel est remplacé par `~`.

Le test de connexion (`probe`) fait UNE requête légère authentifiée (`/api/user/whoami`,
réponse ~400 octets, jetée sans être lue) directement avec curl : sans cache disque, sans
journal des requêtes, sans nouvelle tentative, plafonné à quelques secondes. Sans jeton
utilisable, la même requête part sans en-tête d'autorisation (un 401 prouve alors que Lexis
est joignable).
"""

from __future__ import annotations

import contextlib
import functools
import io
import os
import platform
import re
import ssl
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ISSUES_URL = "https://github.com/pgchenu/Lex360/issues"
PROBE_PATH = "/api/user/whoami"
PROBE_CONNECT = 3.0  # secondes
PROBE_TOTAL = 6.0  # secondes
R46 = "GlobalSign Root R46"  # racine de la chaîne de certificats de Lexis 360
RECENT = 24 * 3600  # fenêtre « récente » du journal (secondes)

# Réglages affichés avec leur valeur (aucun n'est secret).
KNOBS = ("LEX360_NO_CACHE", "LEX360_NO_REQUEST_LOG", "LEX360_NO_UPDATE_CHECK",
         "LEX360_TIMEOUT_SCALE", "LEX360_MAX_ATTEMPTS", "LEX360_CACHE_MAX_MB", "LEX360_DEBUG")
FLAG_KNOBS = ("LEX360_NO_CACHE", "LEX360_NO_REQUEST_LOG", "LEX360_NO_UPDATE_CHECK")
# Variables affichées par leur seule présence (un proxy peut contenir un mot de passe).
PROXY_VARS = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY",
              "all_proxy", "NO_PROXY", "no_proxy")

POLICY_LABELS = {"document": "contenu", "search": "recherche", "light": "métadonnées",
                 "toc": "sommaires", "links": "liens"}

OUTCOME_LABELS = {
    "no_byte": "aucun octet reçu (requête ignorée par Lexis)",
    "stall": "bloqué en cours de réception",
    "connect": "connexion non établie",
    "budget": "délai total épuisé",
    "curl_60": "certificat TLS non vérifié",
    "curl_6": "nom de domaine introuvable (DNS)",
    "curl_7": "connexion refusée",
    "curl_35": "échec de la négociation TLS",
    "curl_56": "connexion coupée",
}


# ──────────────────────────────────────────────
# Aides
# ──────────────────────────────────────────────

def home(text: object) -> str:
    """Remplace le dossier personnel par `~`."""
    s = str(text)
    h = str(Path.home())
    return s.replace(h, "~") if h and h != "/" else s


def duration(seconds: float) -> str:
    """Durée lisible : « 45 s », « 12 min », « 2 h 05 min », « 3 j 4 h »."""
    s = int(abs(seconds))
    if s < 60:
        return f"{s} s"
    m = s // 60
    if m < 60:
        return f"{m} min"
    h, m = divmod(m, 60)
    if h < 24:
        return f"{h} h {m:02d} min"
    d, h = divmod(h, 24)
    return f"{d} j {h} h"


def local(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y %H:%M")


def _parse_utc(ts: str) -> float | None:
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    except (TypeError, ValueError):
        return None


def outcome_label(outcome: str, status=None) -> str:
    if outcome.startswith("http_"):
        if status == 401 or status == 403:
            return f"HTTP {status} (jeton refusé)"
        return f"HTTP {status}" if status else outcome
    return OUTCOME_LABELS.get(outcome, outcome.replace("curl_", "curl "))


def _ms(x) -> str:
    return "?" if x is None else f"{x * 1000:.0f} ms"


# ──────────────────────────────────────────────
# Environnement, version, mise à jour
# ──────────────────────────────────────────────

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
    from lex360 import __version__
    from lex360.transport_curl import IMPERSONATE

    out: dict[str, Any] = {"version": __version__, "python": platform.python_version(),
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
    from lex360 import __version__
    from lex360 import update_check as uc

    out: dict[str, Any] = {"disabled": uc.disabled(), "latest": uc._latest, "checked_at": None,
           "available": False}
    cached = uc._read_cache()
    if cached and cached.get("installed_version") == __version__:
        out["latest"] = out["latest"] or cached.get("latest_version")
        if isinstance(cached.get("checked_at"), (int, float)):
            out["checked_at"] = cached["checked_at"]
    out["available"] = not out["disabled"] and uc.is_newer(out["latest"], __version__)
    return out


# ──────────────────────────────────────────────
# Certificats
# ──────────────────────────────────────────────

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
    from lex360.transport_curl import CA_BUNDLE_ENV_VARS, ca_bundle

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


# ──────────────────────────────────────────────
# Jeton
# ──────────────────────────────────────────────

def token_info(now: float | None = None) -> tuple[dict, str | None]:
    """(état du jeton sans aucun secret, jeton ou None). Le jeton ne sort jamais du module
    autrement que pour le test de connexion."""
    from lex360 import disk_cache
    from lex360.auth import TokenManager, decode_jwt_payload, is_well_formed

    now = time.time() if now is None else now
    tm = TokenManager()
    tm._announced = str(tm._token_path)  # pas d'annonce sur stderr (elle contient le chemin)
    token = tm.load()
    info: dict[str, Any] = {"env": tm._env_state, "file": tm._file_state, "file_path": str(tm._token_path),
            "source": None, "state": None, "exp": None, "iat": None, "account": None,
            "length": None}
    if token:
        info["source"] = "LEX_TOKEN" if tm.source == "LEX_TOKEN" else "fichier"
    if not token:
        info["state"] = "placeholder" if tm._env_state == "non remplie" else "missing"
        return info, None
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


# ──────────────────────────────────────────────
# Test de connexion
# ──────────────────────────────────────────────

def _curl_factory():  # remplacé dans les tests
    from curl_cffi import Curl
    return Curl()


_HTTP_VERSIONS = {1: "1.0", 2: "1.1", 3: "2", 30: "3"}


def classify_status(status: int, body: str, authenticated: bool) -> str:
    """Issue d'une réponse HTTP du test : ok, unauth_ok, token_rejected, fingerprint,
    server, http."""
    from lex360.transport_curl import _is_html, _looks_json

    b = body or ""
    if status in (401, 403) and b.strip() and (_is_html(b) or (status == 403 and not _looks_json(b))):
        return "fingerprint"
    if 200 <= status < 300:
        return "ok" if authenticated else "http"
    if status in (401, 403):
        return "token_rejected" if authenticated else "unauth_ok"
    if status >= 500:
        return "server"
    return "http"


def classify_error(e: BaseException) -> tuple[str, str | None]:
    """(issue, nature d'expiration) d'une erreur curl du test."""
    from lex360.transport_curl import (
        _curl_code,
        _is_cert_error,
        _is_timeout,
        _timeout_kind,
    )

    code = _curl_code(e)
    if _is_cert_error(e):
        return "certificate", None
    if _is_timeout(e):
        return "timeout", _timeout_kind(e, clipped=False)[0]
    if code in (5, 6):
        return "dns", None
    if code == 7:
        return "connect", None
    if code == 35:
        return "tls", None
    return "network", None


def probe(token: str | None, *, connect: float = PROBE_CONNECT,
          total: float = PROBE_TOTAL) -> dict:
    """Une requête légère vers Lexis 360, chronométrée. Ne lève jamais.

    Aucune donnée de la réponse n'est conservée hormis le statut et la taille.
    """
    from curl_cffi import CurlInfo, CurlOpt

    from lex360.exceptions import redact
    from lex360.transport import build_url
    from lex360.transport_curl import IMPERSONATE, ca_bundle

    authenticated = bool(token)
    out: dict[str, Any] = {"authenticated": authenticated, "outcome": "network", "status": None,
           "curl_code": None, "timeout_kind": None, "timings": {}, "http_version": None,
           "bytes": 0, "error": None}
    buf = io.BytesIO()
    c = None
    try:
        c = _curl_factory()
        c.setopt(CurlOpt.URL, build_url(PROBE_PATH).encode())
        c.impersonate(IMPERSONATE)
        c.setopt(CurlOpt.CAINFO, ca_bundle().encode())
        if token:
            c.setopt(CurlOpt.HTTPHEADER, [f"Authorization: Bearer {token}".encode()])
        c.setopt(CurlOpt.WRITEDATA, buf)
        c.setopt(CurlOpt.CONNECTTIMEOUT_MS, int(connect * 1000))
        c.setopt(CurlOpt.TIMEOUT_MS, int(total * 1000))
        try:
            c.perform()
        except Exception as e:
            out["outcome"], out["timeout_kind"] = classify_error(e)
            code = getattr(e, "code", None)
            out["curl_code"] = code if isinstance(code, int) else None
            msg = re.sub(r"\s*See https?://\S+( first for more details\.?)?", "", str(e))
            out["error"] = redact(f"{type(e).__name__}: {msg}", 200)
        else:
            out["status"] = int(c.getinfo(CurlInfo.RESPONSE_CODE))
            body = buf.getvalue()
            out["bytes"] = len(body)
            out["outcome"] = classify_status(
                out["status"], body[:4096].decode("utf-8", "replace"), authenticated)
        timings = {}
        for key, info in (("dns", "NAMELOOKUP_TIME"), ("connect", "CONNECT_TIME"),
                          ("tls", "APPCONNECT_TIME"), ("ttfb", "STARTTRANSFER_TIME"),
                          ("total", "TOTAL_TIME")):
            try:
                v = float(c.getinfo(getattr(CurlInfo, info)))
                timings[key] = v if v > 0 else None
            except Exception:
                timings[key] = None
        out["timings"] = timings
        with contextlib.suppress(Exception):
            out["http_version"] = _HTTP_VERSIONS.get(int(c.getinfo(CurlInfo.HTTP_VERSION)))
    except Exception as e:  # garde-fou : le diagnostic ne doit jamais échouer
        out["error"] = redact(f"{type(e).__name__}: {e}", 200)
    finally:
        buf.close()
        try:
            if c is not None:
                c.close()
        except Exception:
            pass
    return out


# ──────────────────────────────────────────────
# Journal et cache
# ──────────────────────────────────────────────

def log_info(now: float | None = None) -> dict:
    from lex360 import request_log

    now = time.time() if now is None else now
    entries = request_log.read_entries()
    recent = [e for e in entries if (_parse_utc(str(e.get("ts"))) or 0) >= now - RECENT]
    last_failure = None
    for e in reversed(entries):
        if e.get("outcome") != "ok":
            last_failure = {"ts": _parse_utc(str(e.get("ts"))), "policy": e.get("policy"),
                            "outcome": str(e.get("outcome", "")), "status": e.get("status")}
            break
    return {"path": str(request_log.LOG_PATH), "disabled": request_log.disabled(),
            "all": request_log.summarize(entries), "recent": request_log.summarize(recent),
            "last_failure": last_failure, "max_entries": request_log.MAX_ENTRIES}


def settings_info() -> dict:
    from lex360.update_check import env_flag
    # Claude Desktop passe toujours les interrupteurs de user_config (« false » par défaut) :
    # un LEX360_NO_* à false n'est pas un réglage particulier.
    knobs = {k: os.environ[k].strip()[:20] for k in KNOBS
             if os.environ.get(k, "").strip() and (k not in FLAG_KNOBS or env_flag(k))}
    proxies = sorted({v.upper() for v in PROXY_VARS if os.environ.get(v, "").strip()})
    return {"knobs": knobs, "proxies": proxies}


# ──────────────────────────────────────────────
# Collecte, interprétation
# ──────────────────────────────────────────────

_last_probe: tuple[float, dict] | None = None  # dernier test de connexion (heure, résultat)


def collect(*, network: bool = True, in_flight: tuple[int, int] | None = None,
            started: float | None = None, now: float | None = None,
            reuse_probe: float = 0.0) -> dict:
    """Toutes les données du diagnostic (structurées, sans secret). Ne lève pas.

    `reuse_probe` : sans test réseau, reprend le dernier test de ce processus s'il date de
    moins de `reuse_probe` secondes (rapport d'incident rapide après un diagnostic).
    """
    global _last_probe
    from lex360 import disk_cache

    now = time.time() if now is None else now
    tok, token = token_info(now)
    usable = token if tok["state"] in ("valid", "expiring") else None
    pr = None
    if network:
        pr = probe(usable)
        _last_probe = (now, pr)
    elif reuse_probe and _last_probe and 0 <= now - _last_probe[0] < reuse_probe:
        pr = dict(_last_probe[1], done_at=_last_probe[0])
    data = {
        "now": now,
        "env": environment(),
        "update": update_info(),
        "cert": cert_info(),
        "token": tok,
        "probe": pr,
        "log": log_info(now),
        "cache": disk_cache.stats(),
        "settings": settings_info(),
        "in_flight": in_flight,
        "started": started,
    }
    data["findings"] = interpret(data)
    return data


_FIX = ("collez un nouveau jeton (favori « Lex360 token ») dans Paramètres → Application de "
        "bureau → Extensions → Lex360 → « Configurer »")


def interpret(d: dict) -> list[tuple[str, str]]:
    """Constats automatiques : liste de (niveau, texte), niveau ∈ {"❌", "⚠️", "ℹ️"}."""
    f: list[tuple[str, str]] = []
    tok, cert, pr = d["token"], d["cert"], d.get("probe")
    now = d["now"]

    # Jeton
    state = tok["state"]
    if state == "missing":
        f.append(("❌", f"Aucun jeton Lexis 360 : {_FIX}."))
    elif state == "placeholder":
        f.append(("❌", "Le champ « Jeton Lexis 360 » de l'extension est vide (Claude Desktop "
                  f"transmet le gabarit brut) : {_FIX}."))
    elif state == "malformed":
        f.append(("❌", "Le jeton n'a pas la forme attendue (trois blocs commençant par « eyJ ») : "
                  f"il a sans doute été mal copié ; {_FIX}."))
    elif state == "unreadable":
        f.append(("❌", f"Le jeton est illisible : {_FIX}."))
    elif state == "expired":
        f.append(("❌", f"Jeton expiré il y a {duration(now - tok['exp'])} : reconnectez-vous à "
                  f"Lexis 360 puis {_FIX}."))
    elif state == "expiring":
        f.append(("⚠️", f"Le jeton expire dans {duration(tok['exp'] - now)} : prévoyez de le "
                  "renouveler."))
    if tok["env"] == "non remplie" and tok["source"] == "fichier":
        f.append(("ℹ️", "Le champ jeton de l'extension est vide ; le jeton vient du fichier "
                  "~/.lex360/token.json."))

    # Certificats
    bad_bundle = cert["has_r46"] is False
    for var in cert["ignored"]:
        f.append(("⚠️", f"{var} désigne un fichier introuvable : variable ignorée."))
    if cert["error"]:
        f.append(("❌", f"Fichier de certificats illisible ({cert['error']}) : mettez à jour "
                  "Lex360."))
    elif bad_bundle:
        if cert["source"] == "certifi":
            f.append(("❌", f"La liste de certificats ne contient pas {R46} (racine de Lexis "
                      "360) : mettez à jour Lex360."))
        else:
            f.append(("⚠️", f"Le fichier désigné par {cert['source']} ne contient pas {R46} "
                      "(racine de Lexis 360) : il ne suffit que derrière un proxy qui "
                      "réémet les certificats."))

    # Test de connexion
    if pr is not None:
        o = pr["outcome"]
        if o == "token_rejected":
            f.append(("❌", f"Lexis 360 refuse le jeton (HTTP {pr['status']}) alors qu'il n'est pas "
                      "expiré : session fermée ou ouverte ailleurs ; reconnectez-vous à Lexis 360 "
                      f"puis {_FIX}."))
        elif o == "fingerprint":
            f.append(("❌", "Lexis 360 bloque le client (empreinte navigateur non reconnue) : "
                      "mettez à jour Lex360 ; si c'est déjà la dernière version, signalez-le."))
        elif o == "certificate":
            if bad_bundle and cert["source"] == "certifi":
                f.append(("❌", "Certificat de Lexis 360 non vérifié : liste de certificats trop "
                          "ancienne ; mettez à jour Lex360."))
            else:
                f.append(("❌", "Certificat de Lexis 360 non vérifié alors que la liste de "
                          "certificats est à jour : un proxy d'entreprise ou un antivirus "
                          "inspecte sans doute les connexions HTTPS ; demandez au service "
                          "informatique son certificat (.pem) et indiquez son chemin dans "
                          "SSL_CERT_FILE."))
        elif o == "dns":
            f.append(("❌", "Nom de domaine de Lexis 360 introuvable : pas d'Internet, DNS ou "
                      "proxy en cause."))
        elif o in ("connect", "tls") or (o == "timeout" and pr["timeout_kind"] == "connect"):
            f.append(("❌", "Connexion à Lexis 360 impossible : réseau, VPN, proxy ou pare-feu."
                      + (" Un proxy est configuré (voir Réglages)." if d["settings"]["proxies"]
                         else "")))
        elif o == "timeout":
            f.append(("⚠️", "Lexis 360 n'a pas répondu au test dans le délai (problème connu de "
                      "leur côté) : réessayez dans quelques minutes."))
        elif o == "server":
            f.append(("⚠️", f"Lexis 360 renvoie une erreur serveur (HTTP {pr['status']}) : panne "
                      "temporaire de leur côté."))
        elif o in ("network", "http"):
            f.append(("❌", "Test de connexion en échec ("
                      + (f"HTTP {pr['status']}" if pr["status"] else (pr["error"] or "erreur"))
                      + ")."))

    # Journal (24 h si assez de requêtes, sinon tout le journal)
    log = d["log"]
    s = log["recent"] if log["recent"]["count"] >= 5 else log["all"]
    window = "ces dernières 24 h" if s is log["recent"] else "dans le journal"
    for name, p in s["policies"].items():
        if p["count"] < 5:
            continue
        label = POLICY_LABELS.get(name, name)
        fails = p["count"] - p["ok"]
        if p["success_rate"] < 0.9 and fails >= 2:
            top = max(p["failures"].items(), key=lambda kv: kv[1])[0] if p["failures"] else ""
            f.append(("⚠️", f"Échecs fréquents sur « {label} » {window} : "
                      f"{1 - p['success_rate']:.0%} ({fails}/{p['count']})"
                      + (f", surtout « {outcome_label(top.split(' ')[0])} »" if top else "")
                      + "."))
        elif p["retry_share"] >= 0.2:
            f.append(("ℹ️", f"Lexis 360 a souvent dû être relancé pour « {label} » {window} "
                      f"({p['retry_share']:.0%} des requêtes) : réponses lentes ou ignorées de "
                      "leur côté, compensées par les nouvelles tentatives."))

    # Mise à jour, réglages
    up = d["update"]
    if up["available"]:
        f.append(("⚠️", f"Mise à jour disponible : Lex360 {up['latest']} (installée : "
                  f"{d['env']['version']}). Fichier .mcpb sur "
                  "https://github.com/pgchenu/Lex360/releases/latest."))
    knobs = d["settings"]["knobs"]
    try:
        if float(knobs.get("LEX360_TIMEOUT_SCALE", 1)) < 1:
            f.append(("⚠️", "LEX360_TIMEOUT_SCALE < 1 : délais raccourcis, échecs plus fréquents."))
    except ValueError:
        pass
    if "LEX360_MAX_ATTEMPTS" in knobs and knobs["LEX360_MAX_ATTEMPTS"] in ("1", "2"):
        f.append(("ℹ️", "LEX360_MAX_ATTEMPTS limite les nouvelles tentatives : les blocages "
                  "passagers de Lexis deviennent des erreurs."))

    order = {"❌": 0, "⚠️": 1, "ℹ️": 2}
    return sorted(f, key=lambda x: order[x[0]])


# ──────────────────────────────────────────────
# Rendu
# ──────────────────────────────────────────────

def _size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} Mo"
    return f"{n / 1024:.1f} Ko" if n < 10 * 1024 else f"{n / 1024:.0f} Ko"


_TOKEN_STATES = {
    "missing": "❌ absent", "placeholder": "❌ champ de l'extension vide",
    "malformed": "❌ mal formé", "unreadable": "❌ illisible", "expired": "❌ expiré",
    "expiring": "⚠️ valide, expire bientôt", "valid": "✅ valide",
}

_PROBE_LABELS = {
    "ok": "✅ jeton accepté", "unauth_ok": "✅ Lexis 360 joignable (jeton non testé)",
    "token_rejected": "❌ jeton refusé", "fingerprint": "❌ client bloqué (empreinte)",
    "certificate": "❌ certificat TLS non vérifié", "dns": "❌ DNS",
    "connect": "❌ connexion impossible", "tls": "❌ négociation TLS en échec",
    "timeout": "⚠️ délai dépassé", "server": "⚠️ erreur serveur Lexis",
    "http": "❌ réponse inattendue", "network": "❌ erreur réseau",
}


def _render_token(t: dict, now: float) -> list[str]:
    lines = [f"- État : {_TOKEN_STATES.get(t['state'], t['state'])}"]
    if t["exp"]:
        rel = (f"il y a {duration(now - t['exp'])}" if now >= t["exp"]
               else f"dans {duration(t['exp'] - now)}")
        lines[0] += f" — expiration {local(t['exp'])} ({rel})"
    if t["iat"]:
        lines.append(f"- Émis le {local(t['iat'])}")
    if t["state"] == "malformed":
        lines.append(f"- Texte reçu : {t['length']} caractères")
    src = {"LEX_TOKEN": "variable LEX_TOKEN (champ de l'extension)",
           "fichier": f"fichier {home(t['file_path'])}"}.get(t["source"] or "", "aucune")
    lines.append(f"- Source : {src} — LEX_TOKEN {t['env']}, fichier {t['file']}")
    if t["account"]:
        lines.append(f"- Compte (condensat) : {t['account']}")
    return lines


def _render_probe(p: dict | None, now: float) -> list[str]:
    if p is None:
        return ["- Non effectué (test_reseau=False / --hors-ligne)."]
    line = f"- {_PROBE_LABELS.get(p['outcome'], p['outcome'])}"
    extra = []
    if p["status"]:
        extra.append(f"HTTP {p['status']}")
    if p["http_version"] and p["status"]:
        extra.append(f"HTTP/{p['http_version']}")
    if p["timeout_kind"]:
        from lex360.transport_curl import TIMEOUT_LABELS
        extra.append(TIMEOUT_LABELS.get(p["timeout_kind"], p["timeout_kind"]))
    if p["curl_code"] is not None:
        extra.append(f"curl {p['curl_code']}")
    if extra:
        line += f" ({', '.join(extra)})"
    if p.get("done_at"):
        line += f" — test effectué il y a {duration(now - p['done_at'])}"
    lines = [line]
    t = p["timings"]
    if t:
        lines.append(f"- Durées cumulées : DNS {_ms(t.get('dns'))}, connexion {_ms(t.get('connect'))}, "
                     f"TLS {_ms(t.get('tls'))}, premier octet {_ms(t.get('ttfb'))}, "
                     f"total {_ms(t.get('total'))}")
    if p["error"]:
        lines.append(f"- Erreur : `{p['error']}`")
    if not p["authenticated"]:
        lines.append("- Sans jeton utilisable : test fait sans authentification.")
    return lines


def _render_log(log: dict, now: float) -> list[str]:
    s = log["all"]
    lines = []
    if log["disabled"]:
        lines.append("- Journal désactivé (LEX360_NO_REQUEST_LOG).")
    if s["count"] == 0:
        lines.append("- Aucune requête enregistrée.")
        return lines
    first, last = _parse_utc(s["first"] or ""), _parse_utc(s["last"] or "")
    span = f", du {local(first)} au {local(last)}" if first and last else ""
    r = log["recent"]
    ok_recent = sum(p["ok"] for p in r["policies"].values())
    recent = (f" ; 24 h : {r['count']}, {ok_recent / r['count']:.0%} de succès"
              if r["count"] else " ; aucune ces dernières 24 h")
    lines.append(f"- {s['count']} requête(s){span}{recent}")
    lines.append("")
    lines.append("| Type | Requêtes | Succès | p50 | p95 | max | Relancées | Échecs |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for name, p in s["policies"].items():
        fails = ", ".join(f"{outcome_label(k.split(' ')[0], _status_of(k))} ×{n}"
                          for k, n in sorted(p["failures"].items())) or "—"
        lines.append(f"| {POLICY_LABELS.get(name, name)} | {p['count']} | {p['success_rate']:.0%} | "
                     f"{p['p50']:.2f} s | {p['p95']:.2f} s | {p['max']:.2f} s | "
                     f"{p['retry_share']:.0%} | {fails} |")
    lines.append("")
    lf = log["last_failure"]
    if lf:
        when = f"{local(lf['ts'])} (il y a {duration(now - lf['ts'])})" if lf["ts"] else "?"
        lines.append(f"- Dernier échec : {when}, {POLICY_LABELS.get(lf['policy'], lf['policy'])}, "
                     f"{outcome_label(lf['outcome'], lf['status'])}")
    if len(s["versions"]) > 1 or len(s["platforms"]) > 1:
        lines.append(f"- Versions : {', '.join(s['versions'])} ; plateformes : "
                     f"{', '.join(s['platforms'])}")
    return lines


def _status_of(key: str):
    m = re.search(r"\((\d+)\)", key)
    return int(m.group(1)) if m else None


_KIND_LABELS = {"decision": "décisions", "doctrine": "doctrine", "legis": "codes et textes",
                "graph": "liens et citations", "search": "recherches"}


def _render_cache(c: dict) -> list[str]:
    head = "- Désactivé (LEX360_NO_CACHE)" if c["disabled"] else "- Activé"
    if not c["exists"]:
        return [head + ", vide (aucun fichier)."]
    head += (f" : {c['entries']} entrée(s), {_size(c['bytes'])} sur {_size(c['max_bytes'])} "
             f"(fichier {_size(c['file_bytes'])})")
    lines = [head]
    if c["by_kind"]:
        lines.append("- " + ", ".join(
            f"{_KIND_LABELS.get(kind, kind)} {k['entries']} ({k['fresh']} à jour)"
            for kind, k in sorted(c["by_kind"].items())))
    cn = c["counters"]
    hits, misses = cn.get("hit", 0), cn.get("miss", 0) + cn.get("expired", 0)
    parts = []
    if hits + misses:
        parts.append(f"{hits / (hits + misses):.0%} des lectures servies par le cache "
                     f"({hits}/{hits + misses})")
    if cn.get("stale"):
        parts.append(f"{cn['stale']} copie(s) périmée(s) servie(s) pendant une panne de Lexis")
    if cn.get("evicted"):
        parts.append(f"{cn['evicted']} entrée(s) évincée(s) (plafond)")
    if parts:
        lines.append("- " + " ; ".join(parts))
    return lines


def render(d: dict) -> str:
    """Rapport Markdown compact, sans secret ni chemin personnel."""
    now = d["now"]
    env, up, cert = d["env"], d["update"], d["cert"]
    out = ["# Diagnostic Lex360", "", f"_{local(now)}_", "", "## Interprétation", ""]
    if d["findings"]:
        out += [f"- {lvl} {text}" for lvl, text in d["findings"]]
    else:
        out.append("- ✅ Aucun problème détecté.")

    out += ["", "## Version et environnement", ""]
    if up["disabled"]:
        latest = "vérification des mises à jour désactivée"
    elif up["latest"]:
        latest = f"dernière publiée : {up['latest']}" + (
            f", vérifiée le {local(up['checked_at'])}" if up["checked_at"] else "")
    else:
        latest = "dernière version publiée pas encore connue"
    out.append(f"- Lex360 {env['version']} ({latest}) — {env['install']}")
    out.append(f"- Python {env['python']} — {env['platform']}")
    out.append(f"- curl_cffi {env.get('curl_cffi')} (libcurl {env.get('libcurl')}, empreinte "
               f"{env['impersonate']}) — certifi {env.get('certifi')}")
    r46 = {True: f"{R46} présente ✅", False: f"{R46} absente ❌", None: "illisible ❌"}[cert["has_r46"]]
    out.append(f"- Certificats : {cert['source']} ({home(cert['path'])}), {cert['count']} racines, {r46}")
    srv = []
    if d.get("started"):
        srv.append(f"serveur démarré il y a {duration(now - d['started'])}")
    if d.get("in_flight") is not None:
        srv.append(f"appels Lexis en cours : {d['in_flight'][0]}/{d['in_flight'][1]}")
    if srv:
        line = " ; ".join(srv)
        out.append("- " + line[0].upper() + line[1:])

    out += ["", "## Jeton", "", *_render_token(d["token"], now)]
    out += ["", "## Connexion à Lexis 360 (test en direct)", "", *_render_probe(d.get("probe"), now)]
    out += ["", "## Journal des requêtes", "", *_render_log(d["log"], now)]
    out += ["", "## Cache disque", "", *_render_cache(d["cache"])]
    st = d["settings"]
    out += ["", "## Réglages", ""]
    if st["knobs"]:
        out.append("- " + ", ".join(f"{k}={v}" for k, v in st["knobs"].items()))
    if st["proxies"]:
        out.append(f"- Proxy défini (valeur masquée) : {', '.join(st['proxies'])}")
    if not (st["knobs"] or st["proxies"]):
        out.append("- Aucun réglage particulier.")
    out += ["", "---",
            "_Ce rapport ne contient ni jeton, ni identifiant de document, ni recherche : il peut "
            f"être transmis tel quel au développeur (issue GitHub : {ISSUES_URL})._"]
    return home("\n".join(out))


def run(*, network: bool = True, in_flight=None, started=None, reuse_probe: float = 0.0) -> str:
    """Collecte et rendu (point d'entrée commun de l'outil MCP, de la CLI et du rapport
    d'incident)."""
    return render(collect(network=network, in_flight=in_flight, started=started,
                          reuse_probe=reuse_probe))


def maintenance(*, vider_cache: bool = False, effacer_journal: bool = False) -> str:
    """Actions destructives explicites : vider le cache, effacer le journal."""
    from lex360 import disk_cache, request_log

    lines = []
    if effacer_journal:
        n = request_log.clear()
        lines.append(f"Journal effacé : {n} entrée(s) supprimée(s) ({home(request_log.LOG_PATH)}).")
    if vider_cache:
        from lex360.legis.tree import clear_tree_cache, tree_dir

        n = disk_cache.clear()
        lines.append(f"Cache vidé : {n} entrée(s) supprimée(s) ({home(disk_cache.CACHE_PATH)}).")
        t = clear_tree_cache()
        if t:
            lines.append(f"Arbres de codes supprimés : {t} fichier(s) ({home(tree_dir())}).")
    return "\n".join(lines)
