"""Cache disque autour d'une requête : copie fraîche, mise en cache, copie périmée en cas de
panne de Lexis (voir lex360/disk_cache.py)."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from lex360 import disk_cache
from lex360.exceptions import IncompleteResponseError, NetworkError, ServerError
from lex360.transport.validation import is_expected

logger = logging.getLogger(__name__)

# Pannes côté Lexis pour lesquelles une copie périmée du cache est servie : les mêmes que
# celles qui valent l'indice OpenLégi (blocage, réseau, certificat, 5xx, réponse incomplète).
LEXIS_FAILURES = (NetworkError, ServerError, IncompleteResponseError)


def cached(account: Callable[[], str], method: str, path: str, params, body,
           fetch: Callable[[], tuple[str, Any]], *, as_json: bool) -> Any:
    """Réponse en cache si fraîche ; sinon requête, mise en cache si elle a la forme attendue
    (`validation`), et copie périmée si Lexis est en panne (LEXIS_FAILURES).

    `fetch()` renvoie (texte brut, valeur) d'une réponse valide (statut vérifié, JSON
    décodé) ou lève. `account()` : condensat du compte, qui isole les copies de chacun.
    """
    kind = None if disk_cache.disabled() else disk_cache.kind_for(method, path)
    if kind is None:
        value = fetch()[1]
        is_expected(method, path, value)  # lève si Lexis a répondu par une erreur
        return value
    key = disk_cache.make_key(account(), method, path, params, body)
    entry = disk_cache.lookup(key)
    copy = _decode(entry, method, path, as_json)
    if entry is not None and entry.fresh and copy is not None:
        logger.debug("cache disque : copie fraîche (%s)", entry.kind)
        return copy
    try:
        text, value = fetch()
        expected = is_expected(method, path, value)
    except LEXIS_FAILURES:
        if entry is None or not entry.stale_ok or copy is None:
            raise
        disk_cache.note_stale(entry)
        return copy
    if expected:
        disk_cache.store(key, kind, text)
    return value


def _decode(entry: disk_cache.Entry | None, method: str, path: str, as_json: bool) -> Any:
    """Contenu d'une copie ; None si elle est absente, illisible ou mal formée (enregistrée par
    une version qui ne vérifiait pas le contenu)."""
    if entry is None:
        return None
    try:
        value = json.loads(entry.text) if as_json else entry.text
        return value if is_expected(method, path, value) else None
    except (ValueError, IncompleteResponseError):
        return None
