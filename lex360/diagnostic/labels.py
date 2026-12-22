"""Libellés français et mise en forme des valeurs du diagnostic."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

R46 = "GlobalSign Root R46"  # racine de la chaîne de certificats de Lexis 360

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


def parse_utc(ts: str) -> float | None:
    """Horodatage du journal des requêtes, ou None s'il est illisible."""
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


def ms(seconds: float | None) -> str:
    return "?" if seconds is None else f"{seconds * 1000:.0f} ms"


def size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} Mo"
    return f"{n / 1024:.1f} Ko" if n < 10 * 1024 else f"{n / 1024:.0f} Ko"
