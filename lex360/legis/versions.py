"""Versions datées d'un article de code : recherche des anciennes versions, choix à une date."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

from lex360.exceptions import Lex360Error
from lex360.legis.cards import fetch_card
from lex360.legis.links_graph import known_failure, versions_from_graph
from lex360.legis.normalize import article_key, iso_to_ms, ms_date
from lex360.models import LegisTarget, LegisVersion


@dataclass
class VersionLookup:
    versions: list[LegisVersion]
    method: str  # « liens », « ids consécutifs », « aucune »
    hot: bool = False
    permanent: bool = False  # cité plus d'~1 million de fois : limite connue de Lexis


def collect_versions(client, head: LegisTarget, branch_id: str | None) -> VersionLookup:
    """Versions connues d'un article : tête + anciennes, sans dépendre de /links.

    1. Sondage des ids LEGIARTI consécutifs depuis la 1re version (`lnf-branchversion`) :
       robuste, 1 requête `metadata` par version.
    2. Si l'historique n'est pas complet (trou ; complet, il couvre toute date depuis la
       1re version), dernier recours : /links (COMBINING). Il échoue de façon déterministe sur les
       articles très cités (plafond de 10 000 décisions) ; l'échec est mémorisé et ne coûte
       qu'une fois. Compte des décisions citantes (1 `search` légère) pour qualifier l'article.
    """
    versions = {head.id: LegisVersion(id=head.id, debut_ms=head.debut_ms, fin_ms=head.fin_ms, statut=head.statut)}
    method = "aucune"
    if branch_id:
        for v in _versions_from_siblings(client, branch_id, head.nc or "", head.article or ""):
            versions.setdefault(v.id, v)
        if len(versions) > 1:
            method = "ids consécutifs"

    graph = known_failure(head.id)
    if graph is None and not _is_complete(versions, branch_id):
        graph = versions_from_graph(client, head.id)
        if graph.found is not None:
            for v in graph.found:
                versions.setdefault(v.id, v)
            method = "liens" if method == "aucune" else "ids consécutifs + liens"

    for v in versions.values():
        _fill_missing_dates(client, v)
    return VersionLookup(sorted(versions.values(), key=lambda v: v.debut_ms or 0), method,
                         hot=bool(graph and graph.hot), permanent=bool(graph and graph.permanent))


def _versions_from_siblings(client, branch_id: str, nc: str, article: str, limit: int = 10) -> list[LegisVersion]:
    """Sondage des ids LEGIARTI consécutifs à partir de la 1re version (`lnf-branchversion`).

    Les versions chargées en bloc par Lexis portent des ids consécutifs ; les versions
    postérieures (ids isolés) restent hors d'atteinte -> trous détectés par l'appelant.
    """
    m = re.fullmatch(r"LEGIARTI(\d{12})", branch_id or "")
    if not m:
        return []
    base = int(m.group(1))
    out: list[LegisVersion] = []
    for k in range(limit):
        vid = f"LG_SLD-LEGIARTI{base + k:012d}_0WJN"
        try:
            c = fetch_card(client, vid)
        except Lex360Error:  # id inexistant (fin de la série) ou panne
            break
        if c["nc"] != nc or article_key(c["article"]) != article_key(article):
            break
        out.append(LegisVersion(id=vid, debut_ms=c["debut_ms"], fin_ms=c["fin_ms"], statut=c["statut"]))
    return out


def _is_complete(versions: dict[str, LegisVersion], branch_id: str | None) -> bool:
    """Vrai si les versions connues vont sans trou de la 1re version à la version en vigueur."""
    if not (branch_id and any(branch_id in v.id for v in versions.values())):
        return False
    ordered = sorted(versions.values(), key=lambda v: v.debut_ms or 0)
    return all(a.fin_ms is not None and b.debut_ms is not None and a.fin_ms == b.debut_ms
               for a, b in itertools.pairwise(ordered))


def _fill_missing_dates(client, v: LegisVersion) -> None:
    """Complète une version sans date de fin ou sans statut ; laissée telle quelle en cas d'échec."""
    if v.fin_ms is not None and v.statut is not None:
        return
    try:
        c = fetch_card(client, v.id)
    except Lex360Error:
        return
    v.debut_ms, v.fin_ms, v.statut = c["debut_ms"] or v.debut_ms, c["fin_ms"], c["statut"]


def version_at(vl: VersionLookup, date_iso: str) -> tuple[LegisVersion | None, str]:
    """Version en vigueur à `date_iso` parmi les versions connues, ou (None, explication)."""
    ms = iso_to_ms(date_iso)
    for v, following in itertools.zip_longest(vl.versions, vl.versions[1:]):
        # Fin inconnue : « en vigueur » pour la dernière version ; pour une autre, elle prend fin
        # au plus tard au début de la suivante, sans certitude (une version peut manquer entre les deux).
        end = v.fin_ms or (following.debut_ms if following else None) or 4e13
        if (v.debut_ms or 0) <= ms < end:
            if v.fin_ms is None and following:
                return None, f"la date de fin de la version du {ms_date(v.debut_ms) or '?'} (`{v.id}`) est inconnue"
            return v, ""
    first = vl.versions[0].debut_ms if vl.versions else None
    if first and ms < first:
        return None, "date antérieure à la première version connue"
    return None, "la version en vigueur à cette date n'est pas récupérable"


def format_versions(vl: VersionLookup, read_id: str | None = None) -> str:
    lines = []
    prev = None
    for v in vl.versions:
        if prev is not None and prev.fin_ms and v.debut_ms and prev.fin_ms < v.debut_ms:
            lines.append(f"- ⚠ {ms_date(prev.fin_ms)} → {ms_date(v.debut_ms)} : version(s) NON récupérable(s) via Lexis")
        fin = ms_date(v.fin_ms) or "en vigueur"
        mark = " ← lue" if v.id == read_id else ""
        lines.append(f"- {ms_date(v.debut_ms) or '?'} → {fin} `{v.id}`{mark}")
        prev = v
    return "\n".join(lines)
