"""Graphe de liens de Lexis (`/api/navigation/links`) : quand l'appeler, et quand s'en passer.

Cet endpoint échoue de façon déterministe sur les articles très cités. On compte donc d'abord
les décisions citantes (1 requête légère) et on mémorise les échecs pour ne les payer qu'une fois.
"""

from __future__ import annotations

from dataclasses import dataclass

from lex360.exceptions import (
    GRAPH_UNCOMPUTABLE_THRESHOLD,
    GraphTimeoutError,
    Lex360Error,
)
from lex360.legis.search import raw_search, search_body
from lex360.models import LegisVersion

HOT_THRESHOLD = 5000  # au-delà : article « très cité »

_links_failed: set[str] = set()
# Articles cités plus de GRAPH_UNCOMPUTABLE_THRESHOLD fois : /links ne réussit jamais, on ne l'appelle plus.
_links_permanent: set[str] = set()
# Plafond de ces mémos (processus Desktop de longue durée) : au-delà, le mémo repart de zéro,
# ce qui ne coûte qu'un nouvel essai de /links par article.
_LINKS_MEMO_MAX = 1000


@dataclass
class GraphVersions:
    """Versions lues dans le graphe ; `found` est None si le graphe n'a pas pu répondre."""
    found: list[LegisVersion] | None = None
    hot: bool = False  # article très cité
    permanent: bool = False  # cité plus d'~1 million de fois : limite connue de Lexis


def _memo_add(memo: set[str], docid: str) -> None:
    if len(memo) >= _LINKS_MEMO_MAX:
        memo.clear()
    memo.add(docid)


def citing_count(client, docid: str) -> int:
    """Nombre exact de décisions citant l'article : 1 requête `aggregate` légère (25-150 ms).

    Le `search` plafonne `total` à 10 000 ; l'agrégat TYPEDOC donne le compte réel.
    Repli sur `search` (plafonné) si la forme de la réponse n'est pas celle attendue.
    """
    filters = [{"name": "typeDoc", "values": ["JURISPRUDENCE"]}, {"name": "legiFiltre", "values": [docid]}]
    data = client.transport.post("/api/recherche//aggregate",
                                 search_body("", filters, size=0, aggregations=["TYPEDOC"]))
    if isinstance(data, list):
        for agg in data:
            if str(agg.get("key", "")).lower() == "typedoc":
                return sum(int(b.get("count") or 0) for b in agg.get("buckets", [])
                           if b.get("code") == "JURISPRUDENCE")
        return 0
    resp = raw_search(client, "", filters, size=0)
    return int((resp.get("data") or {}).get("total") or 0)


def _count_or_none(client, docid: str) -> int | None:
    try:
        return citing_count(client, docid)
    except Lex360Error:
        return None


def _links_skipped(docid: str, count: int | None) -> bool:
    """Vrai (et mémorisé) si l'article est cité au-delà du seuil : /links ne doit pas être appelé."""
    if docid in _links_permanent:
        return True
    if count is not None and count >= GRAPH_UNCOMPUTABLE_THRESHOLD:
        _memo_add(_links_permanent, docid)
        return True
    return False


def guard_links(client, docid: str) -> None:
    """Avant un appel direct à /links : lève GraphTimeoutError(permanent=True) sans l'appeler
    si l'article de code est cité plus d'~1 million de fois. Les autres ids (décisions,
    doctrine) ne passent pas par là : pas de requête en plus."""
    if not docid.startswith("LG_SLD-LEGIARTI"):
        return
    # Compte : 25-150 ms, évite un appel voué à l'échec (~14 s).
    count = None if docid in _links_permanent else _count_or_none(client, docid)
    if _links_skipped(docid, count):
        raise GraphTimeoutError(permanent=True, status_code=None)  # aucune requête /links : pas de statut HTTP


def known_failure(docid: str) -> GraphVersions | None:
    """Échec du graphe déjà mémorisé pour cet article (aucune requête) ; None sinon."""
    if docid in _links_failed or docid in _links_permanent:
        return GraphVersions(hot=True, permanent=docid in _links_permanent)
    return None


def versions_from_graph(client, docid: str) -> GraphVersions:
    """Anciennes versions d'un article d'après /links (section COMBINING). Ne lève jamais de
    Lex360Error : un échec est mémorisé."""
    count = _count_or_none(client, docid)
    if _links_skipped(docid, count):  # > ~1 M de décisions : /links échoue toujours, on ne l'appelle pas
        return GraphVersions(hot=True, permanent=True)
    try:
        found = _combining_versions(client, docid)
    except Lex360Error:  # GraphTimeoutError et autres 5xx : mémorisé, jamais bloquant
        _memo_add(_links_failed, docid)
        return GraphVersions(hot=True)
    return GraphVersions(found, hot=count is not None and count >= HOT_THRESHOLD)


def _combining_versions(client, docid: str) -> list[LegisVersion]:
    data = client.transport.get(f"/api/navigation/links/{docid}", {"jp": "false"})
    out: list[LegisVersion] = []
    for sec in data if isinstance(data, list) else []:
        if sec.get("qualif") == "COMBINING":
            for lk in sec.get("links", []):
                leg = ((lk.get("metas") or {}).get("legislation")) or {}
                out.append(LegisVersion(id=lk["docId"], debut_ms=lk.get("date") or leg.get("dateDebutValidite"),
                                        fin_ms=leg.get("dateFinValidite"), statut=leg.get("statutJuridique")))
    return out
