"""Versions datées d'un article de code : recherche des anciennes versions, choix à une date."""

from __future__ import annotations

import itertools
import re
import time
from dataclasses import dataclass

from lex360.exceptions import Lex360Error, NotFoundError
from lex360.legis.cards import fetch_card
from lex360.legis.links_graph import REQUEST_FAILED, versions_from_graph
from lex360.legis.normalize import NO_END_MS, article_key, iso_to_ms, ms_date
from lex360.models import LegisTarget, LegisVersion


@dataclass
class VersionLookup:
    versions: list[LegisVersion]
    method: str  # « liens », « ids consécutifs », « aucune »
    failure: str = ""  # pourquoi l'historique est incomplet ("" s'il est complet ou si tout a répondu)


def collect_versions(client, head: LegisTarget, branch_id: str | None) -> VersionLookup:
    """Versions connues d'un article : tête + anciennes, sans dépendre de /links.

    1. Sondage des ids LEGIARTI consécutifs depuis la 1re version (`lnf-branchversion`) :
       robuste, 1 requête `metadata` par version.
    2. Si l'historique n'est pas complet (trou ; complet, il couvre toute date depuis la
       1re version), dernier recours : /links (COMBINING), qui échoue de façon déterministe sur
       les articles les plus cités (voir links_graph).
    """
    versions = {head.id: LegisVersion(id=head.id, debut_ms=head.debut_ms, fin_ms=head.fin_ms, statut=head.statut)}
    siblings, failure = _versions_from_siblings(client, branch_id, head.nc or "", head.article or "")
    versions = {v.id: v for v in siblings} | versions
    method = "ids consécutifs" if len(versions) > 1 else "aucune"

    if not _is_complete(versions, branch_id):
        graph = versions_from_graph(client, head.id)
        failure = graph.failure or failure
        if graph.found is not None:
            versions = {v.id: v for v in graph.found} | versions
            method = "liens" if method == "aucune" else "ids consécutifs + liens"

    if not all([_fill_missing_dates(client, v) for v in versions.values()]):
        failure = failure or REQUEST_FAILED
    return VersionLookup(sorted(versions.values(), key=lambda v: v.debut_ms or 0), method,
                         failure="" if _is_complete(versions, branch_id) else failure)


def _versions_from_siblings(client, branch_id: str | None, nc: str, article: str,
                            limit: int = 10) -> tuple[list[LegisVersion], str]:
    """(versions, cause d'interruption ou "") : sondage des ids LEGIARTI consécutifs à partir de la
    1re version (`lnf-branchversion`).

    Les versions chargées en bloc par Lexis portent des ids consécutifs ; les versions
    postérieures (ids isolés) restent hors d'atteinte -> trous détectés par l'appelant.
    """
    m = re.fullmatch(r"LEGIARTI(\d{12})", branch_id or "")
    if not m:
        return [], ""
    base = int(m.group(1))
    out: list[LegisVersion] = []
    for k in range(limit):
        vid = f"LG_SLD-LEGIARTI{base + k:012d}_0WJN"
        try:
            c = fetch_card(client, vid)
        except NotFoundError:  # fin de la série
            break
        except Lex360Error:
            return out, REQUEST_FAILED
        if c["nc"] != nc or article_key(c["article"]) != article_key(article):
            break
        out.append(LegisVersion(id=vid, debut_ms=c["debut_ms"], fin_ms=c["fin_ms"], statut=c["statut"]))
    return out, ""


def _is_complete(versions: dict[str, LegisVersion], branch_id: str | None) -> bool:
    """Vrai si les versions connues vont sans trou de la 1re version à la dernière.

    Une dernière version dont la fin est à venir annonce sans doute la suivante, déjà publiée."""
    if not (branch_id and any(branch_id in v.id for v in versions.values())):
        return False
    ordered = sorted(versions.values(), key=lambda v: v.debut_ms or 0)
    if _is_future(ordered[-1].fin_ms):
        return False
    return all(a.fin_ms is not None and b.debut_ms is not None and a.fin_ms == b.debut_ms
               for a, b in itertools.pairwise(ordered))


def _is_future(ms: int | None) -> bool:
    """Vrai pour une date réelle (pas « sans fin ») postérieure à maintenant."""
    return ms is not None and time.time() * 1000 < ms < NO_END_MS


def _fill_missing_dates(client, v: LegisVersion) -> bool:
    """Complète une version sans date de fin ou sans statut ; en cas de panne, faux et version inchangée."""
    if v.fin_ms is not None and v.statut is not None:
        return True
    try:
        c = fetch_card(client, v.id)
    except NotFoundError:
        return True
    except Lex360Error:
        return False
    v.debut_ms, v.fin_ms, v.statut = c["debut_ms"] or v.debut_ms, c["fin_ms"], c["statut"]
    return True


def version_at(vl: VersionLookup, date_iso: str) -> tuple[LegisVersion | None, str]:
    """(version en vigueur à `date_iso`, réserve éventuelle), ou (None, explication).

    Fin inconnue : « en vigueur » pour la dernière version ; pour une autre, elle prend fin au plus
    tard au début de la suivante, sans certitude (une version peut manquer entre les deux)."""
    ms = iso_to_ms(date_iso)
    for v, following in itertools.zip_longest(vl.versions, vl.versions[1:]):
        end = v.fin_ms or (following.debut_ms if following else None) or 4e13
        if (v.debut_ms or 0) <= ms < end:
            unknown = "début" if v.debut_ms is None else "fin" if v.fin_ms is None and following else ""
            return v, (f"la date de {unknown} de la version du {ms_date(v.debut_ms) or '?'} (`{v.id}`) est inconnue, et une "
                       "autre version, absente de la liste, a pu s'appliquer à cette date") if unknown else ""
    first = vl.versions[0].debut_ms if vl.versions else None
    if first and ms < first:
        return None, "date antérieure à la première version connue"
    return None, "la version en vigueur à cette date n'est pas récupérable"


def format_versions(vl: VersionLookup, read_id: str | None = None) -> str:
    lines = []
    prev = None
    for v in vl.versions:
        if prev is not None and prev.fin_ms and v.debut_ms and prev.fin_ms < v.debut_ms:
            lines.append(f"- ⚠ {ms_date(prev.fin_ms)} → {ms_date(v.debut_ms)} : période NON récupérable via Lexis (une ou plusieurs versions)")
        fin = ms_date(v.fin_ms) or ("fin inconnue" if v is not vl.versions[-1] else
                                    "sans fin prévue" if _is_future(v.debut_ms) else "en vigueur")
        mark = (" (à venir)" if _is_future(v.debut_ms) else "") + (" ← lue" if v.id == read_id else "")
        lines.append(f"- {ms_date(v.debut_ms) or '?'} → {fin} `{v.id}`{mark}")
        prev = v
    return "\n".join(lines)
