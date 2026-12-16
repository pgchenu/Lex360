"""Journal local des requêtes Lexis 360 : une ligne JSON par requête logique (après reprises).

Objectif : mesurer le comportement réel de Lexis (latences, reprises, blocages) sans jamais
enregistrer de donnée personnelle : les utilisateurs sont des avocats, une requête ou un
identifiant de document peut révéler une affaire client.

Ce qui est écrit (`~/.lex360/requests.jsonl`) : horodatage UTC (seconde), politique, méthode
HTTP, résultat (« ok », « http_4xx »/« http_5xx » + statut, ou nature de l'erreur), durée totale,
nombre de tentatives et liste [durée, code curl ou null, nature] par tentative, octets reçus,
version de lex360, plateforme.

Ce qui n'est JAMAIS écrit : URL, chemin, identifiants de documents, paramètres de requête,
termes de recherche, corps de requête, en-têtes, jetons, noms d'utilisateur, chemins personnels.

Stockage : anneau borné (MAX_ENTRIES entrées, ~MAX_BYTES octets) ; au-delà, le fichier est
réécrit en ne gardant que les KEEP_ENTRIES dernières entrées, par remplacement atomique. Un
verrou protège les écritures concurrentes (threads) ; deux processus peuvent écrire en même
temps, le lecteur ignore les lignes mal formées. Aucune écriture ne fait de fsync et le journal
ne lève jamais d'exception dans le chemin des requêtes.

`LEX360_NO_REQUEST_LOG=1` désactive le journal.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
import threading
from datetime import UTC, datetime
from pathlib import Path

from lex360.private_files import O_BINARY, restrict, secure_dir, write_private
from lex360.update_check import env_flag

logger = logging.getLogger(__name__)

# Même répertoire que le jeton et le cache de mise à jour (voir lex360/auth.py).
LOG_PATH = Path.home() / ".lex360" / "requests.jsonl"
ENV_DISABLE = "LEX360_NO_REQUEST_LOG"

MAX_ENTRIES = 500  # plafond d'entrées conservées
MAX_BYTES = 256 * 1024  # plafond de taille du fichier (~256 Ko)
KEEP_ENTRIES = 400  # entrées gardées lors d'une réécriture

_lock = threading.Lock()


def disabled() -> bool:
    """Vrai si LEX360_NO_REQUEST_LOG est défini (toute valeur sauf 0/false/no/off)."""
    return env_flag(ENV_DISABLE)


def build_record(*, policy: str, method: str, outcome: str, status: int | None,
                 duration: float, attempt_list: list, nbytes: int,
                 ts: str | None = None) -> dict:
    """Construit une entrée à partir de primitives uniquement (aucune URL, aucun corps).

    `attempt_list` : liste de [durée (s), code curl ou None, nature ou None] par tentative.
    """
    from lex360 import __version__  # import tardif : évite tout cycle d'imports

    if ts is None:
        ts = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "ts": ts,
        "policy": policy,
        "method": method.upper(),
        "outcome": outcome,
        "status": status,
        "duration": round(float(duration), 2),
        "attempts": len(attempt_list),
        "attempt_list": attempt_list,
        "bytes": int(nbytes),
        "version": __version__,
        "platform": sys.platform,
    }


def _rewrite(path: Path, lines: list[str]) -> None:
    """Réécrit le journal en ne gardant que `lines` (0600, remplacement atomique)."""
    write_private(path, "".join(lines))


def append(record: dict, path: Path | str | None = None) -> None:
    """Ajoute une entrée au journal et applique le plafond. Ne lève jamais d'exception."""
    try:
        if disabled():
            return
        p = Path(path) if path is not None else LOG_PATH
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with _lock:
            secure_dir(p.parent)
            # Créé en 0600 comme le jeton et le cache ; un ancien journal en 0644 est resserré.
            fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND | O_BINARY, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(line)
            restrict(p)
            # Lecture bornée (≤ MAX_BYTES + une ligne) pour compter : négligeable devant
            # la requête réseau qui précède.
            with open(p, encoding="utf-8") as f:
                lines = f.readlines()
            if len(lines) > MAX_ENTRIES or p.stat().st_size > MAX_BYTES:
                _rewrite(p, lines[-KEEP_ENTRIES:])
    except Exception as e:  # le journal ne doit jamais casser une requête
        logger.debug("journal des requêtes non écrit (%s)", type(e).__name__)


def read_entries(path: Path | str | None = None) -> list[dict]:
    """Entrées du journal ; les lignes mal formées (ex. écriture concurrente) sont ignorées."""
    p = Path(path) if path is not None else LOG_PATH
    entries = []
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    entries.append(data)
    except OSError:
        pass
    return entries


def clear(path: Path | str | None = None) -> int:
    """Supprime le journal ; retourne le nombre d'entrées supprimées. Ne lève jamais."""
    p = Path(path) if path is not None else LOG_PATH
    try:
        n = len(read_entries(p))
        p.unlink(missing_ok=True)
        return n
    except OSError as e:
        logger.debug("journal des requêtes non supprimé (%s)", type(e).__name__)
        return 0


def _percentile(sorted_values: list[float], p: float) -> float:
    """Percentile par rang le plus proche (nearest-rank)."""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil(p / 100 * len(sorted_values)))
    return sorted_values[min(rank, len(sorted_values)) - 1]


def summarize(entries: list[dict]) -> dict:
    """Agrégats de diagnostic (hors ligne) : par politique, durées, reprises, échecs."""
    by_policy: dict[str, list[dict]] = {}
    for e in entries:
        by_policy.setdefault(str(e.get("policy", "?")), []).append(e)
    policies = {}
    for name, group in sorted(by_policy.items()):
        durations = sorted(float(e.get("duration", 0)) for e in group)
        n = len(group)
        n_ok = sum(1 for e in group if e.get("outcome") == "ok")
        n_retry = sum(1 for e in group if int(e.get("attempts", 1)) > 1)
        failures: dict[str, int] = {}
        for e in group:
            outcome = str(e.get("outcome", ""))
            if outcome != "ok":
                key = outcome if outcome.startswith("http_") else outcome or "erreur"
                if outcome.startswith("http_") and e.get("status") is not None:
                    key = f"{outcome} ({e['status']})"
                failures[key] = failures.get(key, 0) + 1
        policies[name] = {
            "count": n,
            "ok": n_ok,
            "success_rate": n_ok / n if n else 0.0,
            "p50": round(_percentile(durations, 50), 2),
            "p95": round(_percentile(durations, 95), 2),
            "max": round(durations[-1], 2) if durations else 0.0,
            "retry_share": n_retry / n if n else 0.0,
            "failures": failures,
        }
    timestamps = sorted(str(e.get("ts", "")) for e in entries if e.get("ts"))
    return {
        "count": len(entries),
        "first": timestamps[0] if timestamps else None,
        "last": timestamps[-1] if timestamps else None,
        "policies": policies,
        "versions": sorted({str(e.get("version")) for e in entries if e.get("version")}),
        "platforms": sorted({str(e.get("platform")) for e in entries if e.get("platform")}),
    }
