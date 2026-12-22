"""Contenu d'une réponse HTTP 200 : est-ce bien ce que ce point d'accès renvoie d'ordinaire ?

Lexis peut répondre 200 avec une page HTML, un message d'erreur en JSON ou un document coupé en
route. Gardée en cache, une telle réponse serait resservie jusqu'à 30 jours.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from lex360.exceptions import IncompleteResponseError
from lex360.text import document_html

RECORDS = "/api/document/records/"
_ERROR_KEYS = frozenset({"error", "errors", "exception", "message"})


def _has(key: str, kind: type) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, dict) and isinstance(v.get(key), kind)


# Forme observée de chaque réponse JSON (docs/api-lexis360.md), par début de chemin.
_SHAPES: dict[str, Callable[[Any], bool]] = {
    "/api/document/metadata/": _has("document", dict),
    "/api/recherche//search": lambda v: _has("data", dict)(v) and isinstance(v["data"].get("hits"), list),
    "/api/recherche//aggregate": lambda v: isinstance(v, list),
    "/api/navigation/links/": lambda v: isinstance(v, list),
    "/api/navigation/time-line": _has("directs", dict),
    "/api/navigation/codes/": lambda v: _has("root", list)(v) and bool(v["root"]),
    # Un document sans titres donne `{}` : réponse valable, mais trop pauvre pour être gardée.
    "/api/navigation/generate-toc/": lambda v: bool(v) and not _is_error(v),
}


def _is_error(value: Any) -> bool:
    """Message d'erreur envoyé avec un statut 200, ou réponse vide (`null`, `{"data": null}`)."""
    if isinstance(value, dict):
        return bool(value.keys() & _ERROR_KEYS) or value.get("data", "") is None
    return not isinstance(value, list)


def is_expected(method: str, path: str, value: Any) -> bool:
    """Vrai si la réponse a la forme attendue, donc peut être mise en cache.

    Faux pour une forme inconnue mais sans signe d'erreur : elle est rendue à l'appelant, qui
    sait se contenter d'une réponse partielle, mais jamais gardée. Lève IncompleteResponseError,
    traitée comme une panne de Lexis, pour un message d'erreur ou un document incomplet.
    """
    if path.startswith(RECORDS):
        document_html(value, path.removeprefix(RECORDS))
        return True
    shape = next((s for start, s in _SHAPES.items() if path.startswith(start)), None)
    if shape is None:
        return False
    if shape(value):
        return True
    if _is_error(value):
        raise IncompleteResponseError(
            "Lexis 360 a répondu par un message d'erreur au lieu du contenu demandé. Réessayez "
            "dans quelques secondes.", status_code=200, body=str(value)[:500],
        ).with_context(method=method, path=path)
    return False
