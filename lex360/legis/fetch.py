"""HTML d'un document législatif, gardé en mémoire (LRU) pour les relectures du même appel ou du suivant."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict

from lex360 import disk_cache
from lex360.text import document_html

_html_cache: OrderedDict[str, tuple[float, str]] = OrderedDict()  # LRU : id → (heure, HTML)
_HTML_CACHE_MAX = 13
_HTML_TTL = 3600.0  # secondes : un serveur ouvert plusieurs jours doit voir les textes consolidés
# Outils exécutés en parallèle (threads) : lecture, insertion et éviction sous verrou (sinon
# KeyError ou « dictionary changed size during iteration »). La requête reste hors verrou.
_html_lock = threading.Lock()


def _now() -> float:  # isolée pour les tests
    return time.monotonic()


def clear_html_cache() -> None:
    with _html_lock:
        _html_cache.clear()


def fetch_html(client, docid: str) -> str:
    """HTML d'un document (SSE `records`), sans le JSON de liens qui suit (événements suivants)."""
    with _html_lock:
        loaded, cached = _html_cache.get(docid, (0.0, ""))
        if cached and _now() - loaded < _HTML_TTL:
            _html_cache.move_to_end(docid)
            return cached
    # Copie périmée servie par le cache disque (Lexis indisponible) : pas gardée en mémoire,
    # sinon elle serait resservie ensuite sans la note « version en cache ».
    stale_before = disk_cache.stale_count()
    # Pas de boucle ici : le transport rejoue déjà les requêtes ignorées par Lexis
    # (4 tentatives sous un budget de 25 s) ; rejouer encore doublait l'attente.
    raw = client.transport.get_text(f"/api/document/records/{docid}")
    html = document_html(raw, docid)  # IncompleteResponseError sans contenu
    if disk_cache.stale_count() > stale_before:
        return html
    with _html_lock:
        _html_cache[docid] = (_now(), html)  # deux threads ont pu charger le même document
        _html_cache.move_to_end(docid)
        while len(_html_cache) > _HTML_CACHE_MAX:
            _html_cache.popitem(last=False)
    return html
