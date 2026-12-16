"""Avis de mise à jour : nouvelle version de Lex360 publiée sur GitHub.

Au démarrage du serveur MCP, un thread d'arrière-plan lit la dernière release publiée
(`GET /repos/pgchenu/Lex360/releases/latest`, anonyme, sans aucune donnée utilisateur) et
la met en cache dans `~/.lex360/update_check.json` pour 24 h. Un outil n'attend jamais
GitHub : tant que la vérification n'a pas abouti, aucun avis. Toute erreur (hors ligne,
quota 403, délai, JSON invalide) est ignorée silencieusement (journal de débogage seulement).

`LEX360_NO_UPDATE_CHECK=1` désactive la vérification et l'avis.
"""

from __future__ import annotations

import json
import logging
import os
import re
import ssl
import sys
import threading
import time
import urllib.request
from pathlib import Path

from lex360 import __version__
from lex360.exceptions import debug_enabled
from lex360.private_files import write_private

logger = logging.getLogger(__name__)

API_URL = "https://api.github.com/repos/pgchenu/Lex360/releases/latest"
RELEASES_URL = "https://github.com/pgchenu/Lex360/releases/latest"
CACHE_PATH = Path.home() / ".lex360" / "update_check.json"
CHECK_INTERVAL = 24 * 3600  # secondes entre deux appels à GitHub
TIMEOUT = 4.0  # secondes, connexion et lecture
ENV_DISABLE = "LEX360_NO_UPDATE_CHECK"

_VERSION_RE = re.compile(r"^[vV]?(\d+)\.(\d+)(?:\.(\d+))?$")

_lock = threading.Lock()
_thread: threading.Thread | None = None
_latest: str | None = None  # dernière version publiée connue (sans « v »)
_shown = False  # avis déjà ajouté à une réponse dans ce processus


def _debug(msg: str) -> None:
    if debug_enabled():
        print(f"[lex360] mise à jour : {msg}", file=sys.stderr, flush=True)
    else:
        logger.debug("mise à jour : %s", msg)


def env_flag(name: str) -> bool:
    """Vrai si la variable d'environnement est définie (toute valeur sauf 0/false/no/off)."""
    value = os.environ.get(name, "").strip().lower()
    return value not in ("", "0", "false", "no", "off")


def disabled() -> bool:
    """Vrai si LEX360_NO_UPDATE_CHECK est défini (toute valeur sauf 0/false/no/off)."""
    return env_flag(ENV_DISABLE)


def parse_version(s: str | None) -> tuple[int, int, int] | None:
    """`X.Y.Z` ou `vX.Y.Z` (ou `X.Y`) → tuple d'entiers ; autre chose (préversion…) → None."""
    if not isinstance(s, str):
        return None
    m = _VERSION_RE.match(s.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)


def is_newer(latest: str | None, current: str | None) -> bool:
    """Vrai seulement si les deux versions sont lisibles et `latest` > `current`."""
    a, b = parse_version(latest), parse_version(current)
    return a is not None and b is not None and a > b


def fetch_latest(url: str = API_URL, timeout: float = TIMEOUT) -> dict | None:
    """Dernière release publiée : {"version", "url", "published_at"}, ou None en cas d'échec."""
    try:
        from lex360.transport_curl import ca_bundle

        req = urllib.request.Request(url, headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"lex360/{__version__}",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        ctx = ssl.create_default_context(cafile=ca_bundle())
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            data = json.loads(resp.read(1_000_000))
        if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
            _debug("réponse ignorée (brouillon, préversion ou format inattendu)")
            return None
        tag = data.get("tag_name")
        if not isinstance(tag, str) or parse_version(tag) is None:
            _debug(f"tag illisible : {tag!r}")
            return None
        return {
            "version": tag.strip().lstrip("vV"),
            "url": data.get("html_url") or RELEASES_URL,
            "published_at": data.get("published_at"),
        }
    except Exception as e:  # hors ligne, 403 (quota), délai, JSON invalide…
        _debug(f"échec de la vérification ({type(e).__name__}: {e})")
        return None


def _read_cache() -> dict | None:
    try:
        data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_cache(data: dict) -> None:
    try:
        # 0600 dans ~/.lex360 (0700), fichier temporaire propre au processus : Claude Desktop
        # et Claude Code peuvent écrire en même temps.
        write_private(CACHE_PATH, json.dumps(data, indent=2, ensure_ascii=False))
    except OSError as e:
        _debug(f"cache non écrit ({type(e).__name__})")


def cache_is_fresh(data: dict | None, now: float | None = None) -> bool:
    """Cache utilisable sans appeler GitHub : moins de 24 h et même version installée."""
    if not data or data.get("installed_version") != __version__:
        return False
    checked_at = data.get("checked_at")
    if not isinstance(checked_at, (int, float)):
        return False
    age = (time.time() if now is None else now) - checked_at
    return 0 <= age < CHECK_INTERVAL


def check() -> str | None:
    """Dernière version connue (cache frais, sinon GitHub), ou None. Ne lève jamais."""
    global _latest
    try:
        cached = _read_cache()
        if cached is not None and cache_is_fresh(cached):
            latest = cached.get("latest_version")
        else:
            release = fetch_latest()
            if release is None:
                return None
            latest = release["version"]
            _write_cache({
                "checked_at": time.time(),
                "installed_version": __version__,
                "latest_version": latest,
                "url": release["url"],
                "published_at": release["published_at"],
            })
        if isinstance(latest, str):
            _latest = latest
            _debug(f"dernière version publiée {latest}, installée {__version__}")
        return _latest
    except Exception as e:
        _debug(f"erreur inattendue ({type(e).__name__}: {e})")
        return None


def start() -> None:
    """Lance la vérification dans un thread démon (une fois par processus). Non bloquant."""
    global _thread
    if disabled():
        return
    with _lock:
        if _thread is not None:
            return
        _thread = threading.Thread(target=check, name="lex360-update-check", daemon=True)
        _thread.start()


def notice(always: bool = False) -> str:
    """Avis à ajouter en fin de réponse si une version plus récente est connue, sinon "".

    Une seule fois par processus (session du serveur), sauf `always=True` (outil `guide`).
    """
    global _shown
    if disabled() or not is_newer(_latest, __version__):
        return ""
    with _lock:
        if _shown and not always:
            return ""
        _shown = True
    return (
        "\n\n---\n"
        f"ℹ️ Une nouvelle version de Lex360 est disponible ({_latest} ; version installée : {__version__}). "
        f"Téléchargez le fichier `.mcpb` sur {RELEASES_URL} puis faites-le glisser sur la page "
        "Paramètres → Application de bureau → Extensions de Claude Desktop. "
        "(Signalez-le à l'utilisateur.)"
    )


def with_notice(result, always: bool = False):
    """Ajoute l'avis à la fin d'une réponse texte ; toute autre valeur est rendue telle quelle."""
    if not isinstance(result, str):
        return result
    try:
        return result + notice(always=always)
    except Exception:
        return result


def _reset() -> None:
    """Remet l'état du module à zéro (tests)."""
    global _thread, _latest, _shown
    with _lock:
        _thread, _latest, _shown = None, None, False
