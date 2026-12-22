"""Décisions et doctrine qui citent un article ou un texte (`jurisprudence_citant`, `doctrine_liee`).

Recherches filtrées ou plein texte : le graphe de liens (`/links`) n'est jamais appelé.
"""

from __future__ import annotations

import re

from lex360.exceptions import UserInputError
from lex360.legis.cards import is_past
from lex360.legis.courts import court_label
from lex360.legis.normalize import (
    check_date,
    end_of_day_ms,
    iso_to_ms,
    ms_date,
    norm,
    norm_article,
)
from lex360.legis.resolution import failure_message, resolve
from lex360.legis.search import hits, raw_search
from lex360.legis.titles import own_nature, short_title
from lex360.models import LegisTarget
from lex360.notices import anomaly, prepend
from lex360.search import SEARCH_CAP, find_typedoc, missing_hits, total_label
from lex360.wording import agree, counted, limited

# Plafonds de `taille`.
_MAX_DECISIONS = 25
_MAX_DOCTRINE = 20
_SORTS = {"pertinence": ("SCORE", "DESC"), "ancien": ("DOCUMENT_DATE", "ASC")}
# Façon dont une décision écrit « article 17 de la loi n° … », selon la nature du texte.
_OF_TEXT = {"loi": "de la loi", "loi organique": "de la loi", "loi constitutionnelle": "de la loi", "ordonnance": "de l'ordonnance",
            "décret": "du décret", "décret-loi": "du décret", "arrêté": "de l'arrêté", "circulaire": "de la circulaire",
            "instruction": "de l'instruction"}


# ── décisions citantes ──

def citing_decisions(client, *, code="", nature="", numero="", article="", nor="", id="", reference="",
                     juridiction="", depuis="", jusqua="", q="", page=1, taille=10, tri="date") -> str:
    """Implémentation de `jurisprudence_citant`."""
    period = _period(depuis, jusqua)
    juridiction = court_label(juridiction) if juridiction.strip() else ""
    q = q.strip()
    res = resolve(client, code=code, nature=nature, numero=numero, article=article, nor=nor, id=id, reference=reference)
    t = res.target
    if not t:
        return failure_message(res)
    if t.kind not in ("article", "texte"):
        return "Indiquez un article précis (`code` + `article`) ou un texte (`nature` + `numero`)."
    (taille, limit_note), page = limited("taille", taille, _MAX_DECISIONS), max(1, int(page))
    filters = [{"name": "typeDoc", "values": ["JURISPRUDENCE"]}, {"name": "legiFiltre", "values": [t.id]}]
    if juridiction:
        filters.append({"name": "classeJuridiction", "values": [juridiction]})
    sort, order = _SORTS.get(tri, ("DOCUMENT_DATE", "DESC"))
    phrase = _article_phrase(t)
    resp = raw_search(client, " ET ".join([f'"{phrase}"', *([f"({q})"] if q else [])]) if phrase else q, filters,
                      size=taille, offset=(page - 1) * taille, sort=sort, order=order, cache_kind="graph", **period)
    total = int((resp.get("data") or {}).get("total") or 0)
    head = _decisions_head(t, _criteria(juridiction, depuis, jusqua, q), total, page)
    found = hits(resp)
    notices = [*res.notices, _missing_hits_notice(found, total, (page - 1) * taille, taille), _article_notice(phrase)]
    suite = ""
    if found and page * taille < min(total, SEARCH_CAP):
        suite = f"_Suite : même appel avec `page={page + 1}`. Lire une décision : `lire_decision(id)`._"
    return prepend(notices, "\n".join(x for x in [head, *_decision_lines(found), limit_note, suite] if x))


def _period(depuis: str, jusqua: str) -> dict:
    """Bornes de la recherche, jours donnés inclus."""
    start = iso_to_ms(check_date(depuis)) if depuis else None
    end = end_of_day_ms(check_date(jusqua)) if jusqua else None
    if start is not None and end is not None and start > end:
        raise UserInputError(f"Période vide : `depuis` ({depuis}) est postérieur à `jusqua` ({jusqua}).")
    return ({} if start is None else {"date_from": start}) | ({} if end is None else {"date_to": end})


def _article_phrase(t: LegisTarget) -> str:
    """« article 17 de la loi », pour l'article d'un texte non codifié ; "" s'il n'est pas demandé.

    Lexis n'indexe les citations de ces textes que pour le texte entier (`legiFiltre` n'accepte pas
    d'article) : à défaut, l'article est cherché dans les décisions qui citent le texte."""
    if t.kind != "texte" or not t.article_req:
        return ""
    number = norm_article(t.article_req)
    return " ".join(["article", "1er" if number == "1" else number, _OF_TEXT.get(own_nature(t.label), "")]).strip()


def _article_notice(phrase: str) -> str:
    if not phrase:
        return ""
    return anomaly(f"liste approchée. Lexis ne relie les décisions qu'au texte entier, pas à ses articles : sont retenues celles qui "
                   f"citent ce texte et contiennent « {phrase} ». Il peut en manquer (autre formulation) et certaines peuvent viser "
                   "cet article dans un autre texte. Sans `article`, toutes les décisions citant le texte sont listées.")


def _criteria(juridiction: str, depuis: str, jusqua: str, q: str) -> str:
    """Filtres rappelés dans l'en-tête."""
    return ", ".join(x for x in [
        juridiction, f"depuis {depuis}" if depuis else "",
        f"jusqu'au {jusqua}" if jusqua else "", f"mot-clé « {q} »" if q else ""] if x)


def _decisions_head(t: LegisTarget, criteria: str, total: int, page: int) -> str:
    article = f", art. {norm_article(t.article_req)}" if t.kind == "texte" and t.article_req else ""
    head = f"## Décisions citant {t.label}{article}" + (f" ({criteria})" if criteria else "")
    if t.kind == "article" and is_past(t):
        head += (f"\n_Version en vigueur jusqu'au {t.fin} seulement, mais Lexis ne distingue pas les versions : les décisions listées "
                 "visent l'article sous toutes ses rédactions, même si son contenu a changé._")
    if total >= SEARCH_CAP:
        return head + ("\n**≥ 10 000 décisions (plafond Lexis, liste NON exhaustive).** Cet article est cité par une très grande part de la "
                       "jurisprudence : restreignez avec `juridiction`, `depuis`/`jusqua` et surtout un mot-clé `q` (ex. q=\"référé provision\").")
    return head + (f"\n{counted(total, 'décision')} — page {page}" if total else "\nAucune décision.")


def _decision_lines(found: list[dict]) -> list[str]:
    """Une ligne par décision, puis les ids écartés parce que leur titre est déjà dans la page."""
    seen: set[str] = set()
    repeated: list[str] = []
    lines = []
    for h in found:
        d = h["source"].get("document") or {}
        j = h["source"].get("jurisprudence") or {}
        title = re.sub(r"\s+", " ", d.get("title") or "")
        key = re.sub(r"[^a-z0-9]", "", norm(title)) or h["id"]
        if key in seen:
            repeated.append(f"`{h['id']}`")
            continue
        seen.add(key)
        analyse = "_1_" in h["id"] or j.get("typeJp", "").upper().startswith("ANALYSE")
        published = "BULL" in str(j.get("codePublication") or d.get("codePublication"))
        lines.append(f"- {title} — `{h['id']}`" + (" [analyse JurisData]" if analyse else "")
                     + (" [publié au Bulletin]" if published else ""))
    if repeated:
        n = len(repeated)
        lines.append(f"_{counted(n, 'document')} de même titre qu'une décision ci-dessus, non {agree(n, 'répété')} : {', '.join(repeated)}._")
    return lines


# ── doctrine ──

def related_doctrine(client, *, code="", nature="", numero="", article="", nor="", id="", reference="",
                     type_doc="fascicules", page=1, taille=10) -> str:
    """Implémentation de `doctrine_liee` (recherche plein texte, jamais /links)."""
    api_type, kept_types = _doctrine_types(type_doc)
    res = resolve(client, code=code, nature=nature, numero=numero, article=article, nor=nor, id=id, reference=reference)
    t = res.target
    if not t:
        return failure_message(res)
    (taille, limit_note), page = limited("taille", taille, _MAX_DOCTRINE), max(1, int(page))
    article_number = t.article if t.kind == "article" and t.code_label else None
    q = _doctrine_query(t)
    if not q:
        return "Indiquez un article (`code` + `article`) ou un texte (`nature` + `numero`)."
    # Les documents qui citent l'article passent en tête sur deux pages à la fois : ces deux pages
    # lisent la même fenêtre de résultats et en montrent chacune une moitié.
    window, half = divmod(page - 1, 2)
    offset = window * 2 * taille
    resp = raw_search(client, q, [{"name": "typeDoc", "values": [api_type]}], size=taille * 2, offset=offset, cache_kind="graph")
    total = int((resp.get("data") or {}).get("total") or 0)
    head = f"## Doctrine liée à {t.label}\n{total_label(total)} plein texte (✓ = l'article figure dans les références citées du document)."
    found = hits(resp)
    kept = _of_types(found, kept_types)
    if len(kept) < len(found):
        head += " Les documents d'un autre type que celui demandé ne sont pas montrés : une page peut être courte."
    if limit_note:
        head += f"\n{limit_note}"
    notices = [*res.notices, _missing_hits_notice(found, total, offset, taille * 2), _whole_text_notice(t)]
    ranked = sorted(kept, key=lambda h: not _cites(h, article_number))  # tri stable : pertinence conservée
    shown = ranked[half * taille:][:taille]
    suite = f"_Suite : même appel avec `page={page + 1}`._ " if page * taille < min(total, SEARCH_CAP) else ""
    if not shown:
        return prepend(notices, f"{head}\nAucun résultat{'.' if page == 1 else ' sur cette page.'} {suite}".strip())
    lines = [_doctrine_line(h, _cites(h, article_number)) for h in shown]
    return prepend(notices, "\n".join([head, *lines, suite + "_Lire : `lire_doctrine(id)` (table des matières d'abord)._"]))


def _doctrine_query(t: LegisTarget) -> str:
    """Termes cherchés dans la doctrine ; "" si la cible n'est ni un article ni un texte."""
    if t.kind == "article" and t.article and t.code_label:
        return f'"{t.article}" "{t.code_label.lower()}"'
    if t.kind == "texte":
        named = short_title(t.label)
        return f'"{named}"' if named else t.label[:200]  # sans numéro ni date : les mots du titre, sans exiger la phrase
    return ""


def _doctrine_types(type_doc: str) -> tuple[str, set[str]]:
    """(filtre Lexis de `type_doc`, types de résultats à garder ; vide : tous). Mêmes alias que `rechercher`.
    Le filtre « DOCTRINE » ramène aussi des articles de revue : ils sont écartés des fascicules et des synthèses."""
    wanted = find_typedoc(type_doc or "fascicules")
    if wanted is None or wanted.api not in ("DOCTRINE", "REVUES"):
        raise UserInputError(f"type_doc « {type_doc} » inconnu ici. Valeurs : fascicules, revues.")
    if wanted.hit_type == "DOCTRINE_FASCICULE":
        return wanted.api, {"DOCTRINE_FASCICULE", "DOCTRINE_SYNTHESE"}
    return wanted.api, {wanted.hit_type} if wanted.hit_type else set()


def _of_types(found: list[dict], types: set[str]) -> list[dict]:
    return [h for h in found if not types or (h["source"].get("document") or {}).get("type") in types]


def _whole_text_notice(t: LegisTarget) -> str:
    """Avis si l'article demandé d'un texte non codifié n'a pas servi à la recherche."""
    if t.kind != "texte" or not t.article_req:
        return ""
    return anomaly(f"`article` non pris en compte : ces résultats portent sur le texte entier, pas sur son article {t.article_req} "
                   "(la doctrine n'est pas indexée par article pour les textes non codifiés).")


def _missing_hits_notice(found: list[dict], total: int, offset: int, size: int) -> str:
    """Avis si Lexis annonce des résultats à cette page sans les renvoyer tous."""
    missing = missing_hits(len(found), total, offset, size)
    if not missing:
        return ""
    sent = f"n'en a renvoyé que {len(found)} sur {len(found) + missing}" if found else "n'en a renvoyé aucun"
    return anomaly(f"Lexis annonce {counted(total, 'résultat')} mais {sent} pour cette page : liste incomplète, à redemander.")


def _cites(h: dict, article_number: str | None) -> bool:
    """Vrai si l'article figure dans les références citées du document."""
    cited = (h["source"].get("taxo") or {}).get("leg_refcited_article") or []
    return bool(article_number and (article_number in cited or article_number.split(". ", 1)[-1] in cited))


def _doctrine_line(h: dict, cites: bool) -> str:
    d, e = h["source"].get("document") or {}, h["source"].get("encyclo") or {}
    title = re.sub(r"\s+", " ", d.get("title") or "")
    if len(title) > 200:
        title = title[:200].rsplit(" ", 1)[0] + "…"
    day = ms_date(d.get("date"))
    return (f"- {title} — `{h['id']}`"
            + (f" [{e.get('codePublicationLabel')}]" if e.get("codePublicationLabel") else "")
            + (f" ({day[:4]})" if day else "")
            + (" ✓ cite l'article" if cites else ""))
