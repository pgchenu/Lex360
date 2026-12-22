"""Recherche interne de Lexis, utilisée pour trouver l'id d'un texte et les documents citants."""

from __future__ import annotations

import time

from lex360 import disk_cache
from lex360.search import EARLIEST_MS

F_CODES = {"name": "typeDoc", "values": ["CODES"]}
F_LEGIS = {"name": "typeDoc", "values": ["LEGISLATION_FRANCAISE"]}
F_CC = {"name": "typeDoc", "values": ["CONVENTION_COLLECTIVE"]}


def search_body(q, filters, *, size=10, offset=0, sort="SCORE", order="DESC",
                date_from: int | str = EARLIEST_MS, date_to: int | str | None = None, aggregations=None) -> dict:
    return {
        "q": q, "project": "all", "highlight": False, "offset": offset, "size": size,
        "from": str(date_from), "to": str(date_to if date_to is not None else int(time.time() * 1000)),
        "filters": filters or [], "sorts": [{"field": sort, "order": order}],
        "aggregations": aggregations or [], "relevanceProfile": None, "combining": None, "fields": None,
    }


def raw_search(client, q, filters, *, cache_kind: str = "legis", **kw) -> dict:
    """Recherche interne. Cache disque : « legis » (résolution d'un code, d'un texte : 1 jour,
    copie périmée servie si Lexis est en panne), « graph » pour les listes citantes."""
    with disk_cache.kind_override(cache_kind):
        return client.transport.post("/api/recherche//search", search_body(q, filters, **kw))


def hits(resp: dict) -> list[dict]:
    return (resp.get("data") or {}).get("hits") or []
