"""Décisions et doctrine qui citent un article ou un texte (`jurisprudence_citant`, `doctrine_liee`).

Recherches filtrées ou plein texte : le graphe de liens (`/links`) n'est jamais appelé.
"""

from __future__ import annotations

import re

from lex360.legis.cards import is_ended
from lex360.legis.normalize import check_date, iso_to_ms, ms_date, norm
from lex360.legis.resolution import failure_message, resolve
from lex360.legis.search import hits, raw_search
from lex360.models import LegisTarget

SEARCH_CAP = 10000  # plafond de `total` et de la pagination côté Lexis

JURIDICTIONS = {
    "cass": "Cour de cassation", "cass.": "Cour de cassation", "cour de cassation": "Cour de cassation",
    "ca": "Cour d'appel", "cour d'appel": "Cour d'appel", "ce": "Conseil d'État", "conseil d'etat": "Conseil d'État",
    "conseil d'état": "Conseil d'État", "cc": "Conseil constitutionnel", "cph": "Conseil de prud'hommes",
    "prud'hommes": "Conseil de prud'hommes", "tj": "Tribunal judiciaire", "tc": "Tribunal de commerce",
    "caa": "Cour administrative d'appel", "ta": "Tribunal administratif",
}

_SORTS = {"pertinence": ("SCORE", "DESC"), "ancien": ("DOCUMENT_DATE", "ASC")}


def juridiction_label(j: str) -> str:
    return JURIDICTIONS.get((j or "").strip().lower(), (j or "").strip())


# ── décisions citantes ──

def citing_decisions(client, *, code="", nature="", numero="", article="", nor="", id="", reference="",
                     juridiction="", depuis="", jusqua="", q="", page=1, taille=10, tri="date") -> str:
    """Implémentation de `jurisprudence_citant`."""
    res = resolve(client, code=code, nature=nature, numero=numero, article=article, nor=nor, id=id, reference=reference)
    t = res.target
    if not t:
        return failure_message(res)
    if t.kind not in ("article", "texte"):
        return "Indiquez un article précis (`code` + `article`) ou un texte (`nature` + `numero`)."
    taille = max(1, min(int(taille), 25))
    page = max(1, int(page))
    filters = [{"name": "typeDoc", "values": ["JURISPRUDENCE"]}, {"name": "legiFiltre", "values": [t.id]}]
    if juridiction:
        filters.append({"name": "classeJuridiction", "values": [juridiction_label(juridiction)]})
    sort, order = _SORTS.get(tri, ("DOCUMENT_DATE", "DESC"))
    resp = raw_search(client, q or "", filters, size=taille, offset=(page - 1) * taille, sort=sort, order=order,
                      date_from=iso_to_ms(check_date(depuis)) if depuis else 0,
                      date_to=(iso_to_ms(check_date(jusqua)) + 86399999) if jusqua else None, cache_kind="graph")
    total = int((resp.get("data") or {}).get("total") or 0)
    head = _decisions_head(t, _criteria(juridiction, depuis, jusqua, q), total, page)
    found = hits(resp)
    if not found:
        return head
    suite = ""
    if total > page * taille and page * taille < SEARCH_CAP:
        suite = f"\n_Suite : même appel avec `page={page + 1}`. Lire une décision : `lire_decision(id)`._"
    return head + "\n" + "\n".join(_decision_lines(found)) + suite


def _criteria(juridiction: str, depuis: str, jusqua: str, q: str) -> str:
    """Filtres rappelés dans l'en-tête."""
    return ", ".join(x for x in [
        juridiction_label(juridiction) if juridiction else "", f"depuis {depuis}" if depuis else "",
        f"jusqu'au {jusqua}" if jusqua else "", f"mot-clé « {q} »" if q else ""] if x)


def _decisions_head(t: LegisTarget, criteria: str, total: int, page: int) -> str:
    head = f"## Décisions citant {t.label}" + (f" ({criteria})" if criteria else "")
    if t.kind == "article" and is_ended(t):
        head += f"\n_Version abrogée le {t.fin} : seules les décisions visant cette version sont listées._"
    if total >= SEARCH_CAP:
        return head + ("\n**≥ 10 000 décisions (plafond Lexis, liste NON exhaustive).** Cet article est cité par une très grande part de la "
                       "jurisprudence : restreignez avec `juridiction`, `depuis`/`jusqua` et surtout un mot-clé `q` (ex. q=\"référé provision\").")
    return head + (f"\n{total} décision(s) — page {page}" if total else "\nAucune décision.")


def _decision_lines(found: list[dict]) -> list[str]:
    """Une ligne par décision ; les doublons (même titre) sont écartés."""
    seen: set[str] = set()
    lines = []
    for h in found:
        d = h["source"].get("document") or {}
        j = h["source"].get("jurisprudence") or {}
        title = re.sub(r"\s+", " ", d.get("title") or "")
        key = re.sub(r"[^a-z0-9]", "", norm(title))
        if key in seen:
            continue
        seen.add(key)
        analyse = "_1_" in h["id"] or j.get("typeJp", "").upper().startswith("ANALYSE")
        pub = j.get("codePublication") or d.get("codePublication")
        lines.append(f"- {title} — `{h['id']}`" + (" [analyse JurisData]" if analyse else "")
                     + (f" [{pub}]" if pub and "BULL" in str(pub) else ""))
    return lines


# ── doctrine ──

def related_doctrine(client, *, code="", nature="", numero="", article="", nor="", id="", reference="",
                     type_doc="fascicules", page=1, taille=10) -> str:
    """Implémentation de `doctrine_liee` (recherche plein texte, jamais /links)."""
    res = resolve(client, code=code, nature=nature, numero=numero, article=article, nor=nor, id=id, reference=reference)
    t = res.target
    if not t:
        return failure_message(res)
    taille = max(1, min(int(taille), 20))
    article_number = t.article if t.kind == "article" and t.code_label else None
    if article_number:
        q = f'"{article_number}" "{(t.code_label or "").lower()}"'
    elif t.kind == "texte":
        q = f'"{_short_title(t.label)}"'
    else:
        return "Indiquez un article (`code` + `article`) ou un texte (`nature` + `numero`)."
    dtype = "REVUES" if type_doc == "revues" else "DOCTRINE"
    resp = raw_search(client, q, [{"name": "typeDoc", "values": [dtype]}], size=taille * 2,
                      offset=(max(1, page) - 1) * taille * 2, cache_kind="graph")
    total = (resp.get("data") or {}).get("total", 0)
    head = f"## Doctrine liée à {t.label}\n{total} résultat(s) plein texte (✓ = l'article figure dans les références citées du document)."
    found = hits(resp)
    if not found:
        return head + "\nAucun résultat."
    found = sorted(found, key=lambda h: not _cites(h, article_number))  # tri stable : pertinence conservée
    lines = [_doctrine_line(h, _cites(h, article_number)) for h in found[:taille]]
    return head + "\n" + "\n".join(lines) + "\n_Lire : `lire_doctrine(id)` (table des matières d'abord)._"


def _short_title(label: str) -> str:
    """« Loi n° 2016-1691 » : la partie du titre que la doctrine cite telle quelle."""
    m = re.search(r"((?:LOI|Loi|loi|ORDONNANCE|DÉCRET|Décret|décret)[^()]{0,40}?n°\s*\d{2,4}-\d+)", label)
    return m.group(1) if m else label[:80]


def _cites(h: dict, article_number: str | None) -> bool:
    """Vrai si l'article figure dans les références citées du document."""
    cited = (h["source"].get("taxo") or {}).get("leg_refcited_article") or []
    return bool(article_number and (article_number in cited or article_number.split(". ", 1)[-1] in cited))


def _doctrine_line(h: dict, cites: bool) -> str:
    d, e = h["source"].get("document") or {}, h["source"].get("encyclo") or {}
    title = re.sub(r"\s+", " ", d.get("title") or "")[:200]
    day = ms_date(d.get("date"))
    return (f"- {title} — `{h['id']}`"
            + (f" [{e.get('codePublicationLabel')}]" if e.get("codePublicationLabel") else "")
            + (f" ({day[:4]})" if day else "")
            + (" ✓ cite l'article" if cites else ""))
