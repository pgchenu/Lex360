"""Lecture d'un article de code, d'un texte non codifié ou d'une convention (`lire_texte_legal`)."""

from __future__ import annotations

from lex360.legis.annotations import format_annotations, missing_parts_notice
from lex360.legis.article import parse_article_html
from lex360.legis.cards import is_ended, is_past
from lex360.legis.fetch import fetch_html
from lex360.legis.ids import legi_of
from lex360.legis.normalize import check_date, iso_to_ms
from lex360.legis.resolution import failure_message, resolve
from lex360.legis.uncodified import (
    TextArticle,
    articles_count,
    find_articles,
    numbering_notes,
    split_articles,
    text_header,
)
from lex360.legis.versions import (
    VersionLookup,
    collect_versions,
    format_versions,
    version_at,
)
from lex360.models import LegisTarget
from lex360.notices import EMPTY_DOCUMENT, anomaly, prepend
from lex360.pagination import DEFAULT_CAP, paginate
from lex360.text import html_to_markdown

LEGIFRANCE_HINT = ("Pour le texte exact à cette date, utilisez un MCP Légifrance (article + historique des versions) "
                   "ou consultez legifrance.gouv.fr.")


def read_legal(client, *, code="", nature="", numero="", article="", date="", nor="", id="", reference="",
               annotations="plan", historique=False, max_car=DEFAULT_CAP, page=1) -> str:
    """Implémentation de `lire_texte_legal`."""
    if date:
        check_date(date)
    res = resolve(client, code=code, nature=nature, numero=numero, article=article,
                  nor=nor, id=id, reference=reference)
    if not res.target:
        return failure_message(res)
    t = res.target
    if t.kind == "code":
        return prepend(res.notices, (
            f"**{t.label}** — c'est un code entier. Parcourez-le avec `plan_texte(code=\"{t.label}\")` "
            f"puis lisez un article avec `lire_texte_legal(code=\"{t.label}\", article=\"…\")`."))
    if t.kind == "section":
        return (f"`{t.id}` est une section de code ({t.label}). Utilisez `plan_texte(noeud=\"{t.id}\", code=\"{t.code_label or ''}\")` "
                "pour la parcourir.")
    if t.kind == "article":
        notices, text = _read_code_article(client, t, date, annotations, historique)
    elif t.kind == "texte":
        notices, text = _read_uncodified(client, t, article or t.article_req or "", date)
    elif t.kind == "convention":
        notices, text = _read_convention(client, t, article, date)
    else:
        return "Type de document non géré ici : utilisez `lire_doctrine`, `lire_decision` ou `lire_texte` avec cet id."
    # Après la pagination : un avis qualifie toutes les pages, pas seulement la première.
    return prepend([*res.notices, *notices], paginate(text, max_car, page))


# ── articles de code ──

def _read_code_article(client, t: LegisTarget, date: str, annotations: str, historique: bool) -> tuple[list[str], str]:
    """(avis, article en vigueur, ou à `date` si cette version est retrouvée ; sinon texte actuel, avec un avis)."""
    parsed = parse_article_html(fetch_html(client, t.id))
    outside = _is_before(t, date) or _is_after(t, date)
    lookup = _known_versions(client, t, parsed["meta"]) if historique or outside else None
    shown_id, notice = t.id, _date_notice(t, date)
    if outside and lookup:
        shown_id, notice = _version_to_show(t, lookup, date)
    elif historique and lookup and lookup.failure:
        notice = notice or anomaly(f"historique incomplet : {lookup.failure}.")
    if shown_id != t.id:
        parsed = parse_article_html(fetch_html(client, shown_id))

    out = [*_article_heading(t.label, shown_id, parsed["banner"]), *_article_content(parsed, annotations)]
    if lookup and (historique or len(lookup.versions) > 1):
        out += ["", _versions_section(lookup, shown_id)]
    out += ["", f"_Suite : `jurisprudence_citant(id=\"{t.id}\")`, `doctrine_liee(id=\"{t.id}\")`._"]
    return [notice, *parsed["notices"], missing_parts_notice(parsed["annotations"], annotations)], "\n".join(out)


def _article_heading(label: str, shown_id: str, banner: list[str]) -> list[str]:
    """Titre (le libellé vaut pour toutes les versions) et bandeau de version."""
    legi = legi_of(shown_id)
    title = f"## {label} — `{shown_id}`" + (f" (Légifrance {legi})" if legi else "")
    return [title, *(f"_{line}_" for line in banner)]


def _article_content(parsed: dict, annotations: str) -> list[str]:
    """Texte de l'article, NOTA, liens relatifs (leur nombre seul, sauf `annotations="tout"`) et annotations."""
    out = ["", parsed["corps"] or "_(texte vide)_"]
    if parsed["nota"]:
        out += ["", f"**NOTA** : {parsed['nota']}"]
    if parsed["related"]:
        whole = annotations.strip().lower() == "tout"
        out += ["", "**Liens relatifs** : " + (" / ".join(parsed["related"]) if whole else
                                              f"{len(parsed['related'])}, à lire avec `annotations=\"tout\"`.")]
    ann = format_annotations(parsed["annotations"], annotations, parsed["ann_updated"], parsed["ann_author"])
    return [*out, "", ann] if ann else out


def _known_versions(client, t: LegisTarget, meta: dict) -> VersionLookup:
    return collect_versions(client, t, meta.get("lnf-branchversion") or meta.get("id-groupe"))


def _is_before(t: LegisTarget, date: str) -> bool:
    return bool(date and t.debut_ms and iso_to_ms(date) < t.debut_ms)


def _is_after(t: LegisTarget, date: str) -> bool:
    """Vrai si la version visée ne s'applique plus à `date` (sa fin peut être à venir, mais déjà connue)."""
    return bool(date and is_ended(t) and iso_to_ms(date) >= (t.fin_ms or 0))


def _date_notice(t: LegisTarget, date: str) -> str:
    """Avis si la version lue n'est pas, ou n'est pas sûrement, celle en vigueur à `date`."""
    if date and not t.debut_ms:
        return anomaly(f"Lexis ne donne pas la date d'entrée en vigueur de cette version : rien ne prouve qu'elle s'appliquait au {date}. "
                       + LEGIFRANCE_HINT)
    if not _is_after(t, date):
        return ""
    if is_past(t):
        return anomaly(f"cette version est abrogée ou remplacée depuis le {t.fin} : elle ne s'appliquait plus au {date}. " + LEGIFRANCE_HINT)
    return anomaly(f"cette version cesse de s'appliquer le {t.fin} : ce n'est pas le texte applicable au {date}. " + LEGIFRANCE_HINT)


def _version_to_show(t: LegisTarget, lookup: VersionLookup, date: str) -> tuple[str, str]:
    """(id de la version en vigueur à `date`, réserve éventuelle) ; sinon (id de la version actuelle, avis)."""
    version, why = version_at(lookup, date)
    if version is None:
        return t.id, _date_notice(t, date) if _is_after(t, date) else _unavailable_version_notice(t, lookup, date, why)
    return version.id, anomaly(f"version au {date} incertaine : {why}. {LEGIFRANCE_HINT}") if why else ""


def _unavailable_version_notice(t: LegisTarget, lookup: VersionLookup, date: str, why: str) -> str:
    cause = f" ({lookup.failure})" if lookup.failure else ""
    return anomaly(f"version au {date} non récupérable{cause} : {why}. "
                   f"Texte en vigueur aujourd'hui (depuis {t.debut}) ci-dessous, à ne PAS utiliser comme texte applicable au {date}. "
                   + LEGIFRANCE_HINT + (f" Id Légifrance de la version courante : {t.legi}." if t.legi else ""))


def _versions_section(lookup: VersionLookup, shown_id: str) -> str:
    extra = ""
    if lookup.method == "ids consécutifs":
        extra = " _(historique partiel : versions retrouvées par ids consécutifs ; des versions intermédiaires peuvent manquer)_"
    return f"### Versions connues ({len(lookup.versions)}){extra}\n{format_versions(lookup, shown_id)}"


# ── textes non codifiés ──

def _read_uncodified(client, t: LegisTarget, article: str, date: str) -> tuple[list[str], str]:
    """(avis, un article d'une loi, d'un décret… ou, sans `article`, le plan du texte)."""
    html = fetch_html(client, t.id)
    meta, head = text_header(html)
    arts, outline = split_articles(html)
    label = meta.get("combining-label")
    out = [
        f"## {t.label or head}",
        f"`{t.id}` (Légifrance {t.legi or legi_of(t.id) or '?'})" + (f" — NOR {meta['nor']}" if meta.get("nor") else ""),
        f"_Consolidation : {label}. Les textes non codifiés n'ont pas de version datée dans Lexis._" if label else "",
    ]
    notices = [anomaly(f"`date` ignorée : Lexis ne donne que la consolidation courante des textes non codifiés, pas le texte au {date}. "
                       + LEGIFRANCE_HINT) if date else ""]
    if not arts:  # circulaire, texte sans articles… : rendu en entier plutôt qu'un plan vide
        if article:
            notices.append(anomaly(f"article {article} introuvable : aucun article n'a été repéré dans ce texte, rendu en entier."))
        text = html_to_markdown(html, keep_breaks=True)
        notices.append("" if text else EMPTY_DOCUMENT)
        out += ["", text]
    elif article:
        out += _article_lines(arts, outline, article)
    else:
        out += ["", f"{articles_count(arts)}. Plan (précisez `article=\"…\"` pour lire un article) :",
                *(outline or ["Articles : " + ", ".join(a.name for a in arts)]), *numbering_notes(arts)]
    return notices, "\n".join(out)


def _article_lines(arts: list[TextArticle], outline: list[str], article: str) -> list[str]:
    """Texte de l'article et ses voisins ; s'ils sont plusieurs à porter ce numéro, tous, chacun avec sa
    place dans le texte ; à défaut, les numéros existants et le plan."""
    found = find_articles(arts, article)
    if not found:
        return [f"Article « {article} » introuvable dans ce texte ({articles_count(arts)} : {', '.join(a.name for a in arts)}).",
                *outline, *numbering_notes(arts)]
    if len(found) == 1:
        return ["", arts[found[0]].text, _neighbours(arts, found[0])]
    total = len(found)
    # Annoncés d'emblée : le deuxième peut n'arriver qu'à la page suivante.
    out = ["", f"**{total} passages de ce texte correspondent à « {article} »**, tous reproduits ci-dessous : "
               + " ; ".join(f"({n}) {arts[i].place}" for n, i in enumerate(found, 1)) + "."]
    for n, i in enumerate(found, 1):
        label = f"Article {arts[i].number}" if arts[i].number else arts[i].label or "Bloc sans numéro"
        out += ["", f"### ({n}/{total}) {label} — {arts[i].place}", "", arts[i].text, _neighbours(arts, i)]
    return out


def _neighbours(arts: list[TextArticle], i: int) -> str:
    nav = [f"précédent : {arts[i - 1].name}" if i > 0 else "", f"suivant : {arts[i + 1].name}" if i + 1 < len(arts) else ""]
    return "\n_" + " — ".join(x for x in nav if x) + "_"


# ── conventions collectives ──

def _read_convention(client, t: LegisTarget, article: str, date: str) -> tuple[list[str], str]:
    ignored = " et ".join(name for name, value in (("`article`", article), ("`date`", date)) if value)
    notice = anomaly(f"{ignored} sans effet sur une convention collective : elle est rendue en entier, dans sa version courante.") if ignored else ""
    text = html_to_markdown(fetch_html(client, t.id), keep_breaks=True)
    return [notice, "" if text else EMPTY_DOCUMENT], f"## {t.label}\n`{t.id}`\n\n{text}"
