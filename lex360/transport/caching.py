"""Cache disque autour d'une requête : copie fraîche, mise en cache, copie périmée en cas de
panne de Lexis (voir lex360/disk_cache.py)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from lex360 import disk_cache
from lex360.exceptions import IncompleteResponseError, NetworkError, ServerError

logger = logging.getLogger(__name__)

# Pannes côté Lexis pour lesquelles une copie périmée du cache est servie : les mêmes que
# celles qui valent l'indice OpenLégi (blocage, réseau, certificat, 5xx, réponse incomplète).
LEXIS_FAILURES = (NetworkError, ServerError, IncompleteResponseError)


def cached(account: Callable[[], str], method: str, path: str, params, body,
           fetch: Callable[[], tuple[str, Any]], *, as_json: bool) -> Any:
    """Réponse en cache si fraîche ; sinon requête, mise en cache si valide, et copie
    périmée si Lexis est en panne (LEXIS_FAILURES ou contenu de document incomplet).

    `fetch()` renvoie (texte brut, valeur) d'une réponse valide (statut vérifié, JSON
    décodé) ou lève. `account()` : condensat du compte, qui isole les copies de chacun.
    """
    kind = None if disk_cache.disabled() else disk_cache.kind_for(method, path)
    if kind is None:
        return fetch()[1]
    decode = json.loads if as_json else str
    key = disk_cache.make_key(account(), method, path, params, body)
    entry = disk_cache.lookup(key)
    if entry is not None and entry.fresh:
        try:
            value = decode(entry.text)
            logger.debug("cache disque : copie fraîche (%s)", entry.kind)
            return value
        except ValueError:
            entry = None  # copie illisible : on la remplace
    stale = entry if entry is not None and entry.stale_ok else None
    try:
        text, value = fetch()
    except LEXIS_FAILURES:
        if stale is None:
            raise
        disk_cache.note_stale(stale)
        return decode(stale.text)
    if not as_json and _is_incomplete_document(path, text):
        # Réponse sans contenu (IncompleteResponseError plus haut) : jamais stockée.
        if stale is None:
            return text
        disk_cache.note_stale(stale)
        return stale.text
    disk_cache.store(key, kind, text)
    return value


def _is_incomplete_document(path: str, text: str) -> bool:
    return path.startswith("/api/document/records/") and not disk_cache.records_complete(text)
