"""Lecture d'un article de code, d'un texte non codifié ou d'une convention (`lire_texte_legal`)."""

from __future__ import annotations

from lex360.legis.annotations import format_annotations
from lex360.legis.article import parse_article_html
from lex360.legis.cards import is_ended
from lex360.legis.fetch import fetch_html
from lex360.legis.ids import legi_of
from lex360.legis.normalize import check_date, iso_to_ms
from lex360.legis.resolution import failure_message, resolve
from lex360.legis.uncodified import find_article, split_articles, text_header
from lex360.legis.versions import (
    VersionLookup,
    collect_versions,
    format_versions,
    version_at,
)
from lex360.models import LegisTarget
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
        return (f"**{t.label}** — c'est un code entier. Parcourez-le avec `plan_texte(code=\"{t.label}\")` "
                f"puis lisez un article avec `lire_texte_legal(code=\"{t.label}\", article=\"…\")`.")
    if t.kind == "section":
        return (f"`{t.id}` est une section de code ({t.label}). Utilisez `plan_texte(noeud=\"{t.id}\", code=\"{t.code_label or ''}\")` "
                "pour la parcourir.")
    if t.kind == "article":
        text = _read_code_article(client, t, date, annotations, historique)
    elif t.kind == "texte":
        text = _read_uncodified(client, t, article or t.article_req or "", date)
    elif t.kind == "convention":
        text = f"## {t.label}\n`{t.id}`\n\n{html_to_markdown(fetch_html(client, t.id))}"
    else:
        return "Type de document non géré ici : utilisez `lire_doctrine`, `lire_decision` ou `lire_texte` avec cet id."
    return paginate(text, max_car, page)


# ── articles de code ──

def _read_code_article(client, t: LegisTarget, date: str, annotations: str, historique: bool) -> str:
    """Article en vigueur, ou à `date` si cette version est retrouvée (sinon texte actuel + avertissement)."""
    parsed = parse_article_html(fetch_html(client, t.id))
    predates = bool(date and t.debut_ms and iso_to_ms(date) < t.debut_ms)
    lookup = _known_versions(client, t, parsed["meta"]) if historique or predates else None
    shown_id, note = t.id, ""
    if predates and lookup:
        shown_id, note = _version_to_show(t, lookup, date)
    elif date and is_ended(t) and iso_to_ms(date) >= (t.fin_ms or 0):
        note = f"⚠ Cette version est abrogée/remplacée depuis {t.fin}."
    if shown_id != t.id:
        parsed = parse_article_html(fetch_html(client, shown_id))

    out = [*_article_heading(t.label, shown_id, parsed["banner"], note), *_article_content(parsed, annotations)]
    if lookup and (historique or len(lookup.versions) > 1):
        out += ["", _versions_section(lookup, shown_id)]
    out += ["", f"_Suite : `jurisprudence_citant(id=\"{t.id}\")`, `doctrine_liee(id=\"{t.id}\")`._"]
    return "\n".join(out)


def _article_heading(label: str, shown_id: str, banner: list[str], note: str) -> list[str]:
    """Titre (le libellé vaut pour toutes les versions), bandeau de version et avertissement éventuel."""
    legi = legi_of(shown_id)
    title = f"## {label} — `{shown_id}`" + (f" (Légifrance {legi})" if legi else "")
    return [title, *(f"_{line}_" for line in banner), *([note] if note else [])]


def _article_content(parsed: dict, annotations: str) -> list[str]:
    """Texte de l'article, liens relatifs (`annotations="tout"` seulement) et annotations."""
    out = ["", parsed["corps"] or "_(texte vide)_"]
    if parsed["related"] and annotations.strip().lower() == "tout":
        out += ["", "**Liens relatifs** : " + " / ".join(parsed["related"])[:600]]
    ann = format_annotations(parsed["annotations"], annotations, parsed["ann_updated"], parsed["ann_author"])
    return [*out, "", ann] if ann else out


def _known_versions(client, t: LegisTarget, meta: dict) -> VersionLookup:
    return collect_versions(client, t, meta.get("lnf-branchversion") or meta.get("id-groupe"))


def _version_to_show(t: LegisTarget, lookup: VersionLookup, date: str) -> tuple[str, str]:
    """(id de la version en vigueur à `date`, "") ; sinon (id de la version actuelle, avertissement)."""
    version, why = version_at(lookup, date)
    if version is None:
        return t.id, _unavailable_version_note(t, lookup, date, why)
    return version.id, ""


def _unavailable_version_note(t: LegisTarget, lookup: VersionLookup, date: str, why: str) -> str:
    cause = ""
    if lookup.permanent:
        cause = (" (article cité plus d’un million de fois : limite connue de Lexis, qui ne sait pas "
                 "calculer l’historique de tels articles ; `/links` n’a pas été appelé)")
    elif lookup.hot:
        cause = " (article très cité : Lexis ne sait pas calculer son historique)"
    return (f"⚠ **Version au {date} non récupérable{cause}** : {why}. "
            f"Texte en vigueur aujourd'hui (depuis {t.debut}) ci-dessous, à ne PAS utiliser comme texte applicable au {date}. "
            + LEGIFRANCE_HINT + (f" Id Légifrance de la version courante : {t.legi}." if t.legi else ""))


def _versions_section(lookup: VersionLookup, shown_id: str) -> str:
    extra = ""
    if lookup.method == "ids consécutifs":
        extra = " _(historique partiel : versions retrouvées par ids consécutifs ; des versions intermédiaires peuvent manquer)_"
    return f"### Versions connues ({len(lookup.versions)}){extra}\n{format_versions(lookup, shown_id)}"


# ── textes non codifiés ──

def _read_uncodified(client, t: LegisTarget, article: str, date: str) -> str:
    """Un article d'une loi, d'un décret… ou, sans `article`, le plan du texte."""
    html = fetch_html(client, t.id)
    meta, head = text_header(html)
    arts, outline = split_articles(html)
    label = meta.get("combining-label")
    out = [
        f"## {(t.label or head)[:300]}",
        f"`{t.id}` (Légifrance {t.legi or legi_of(t.id) or '?'})" + (f" — NOR {meta['nor']}" if meta.get("nor") else ""),
        f"_Consolidation : {label}. Les textes non codifiés n'ont pas de version datée dans Lexis._" if label else "",
    ]
    if date:
        out.append(f"⚠ `date` ignorée : Lexis ne donne que la consolidation courante des textes non codifiés. {LEGIFRANCE_HINT}")
    if article:
        out += _article_lines(arts, outline, article)
    else:
        out += ["", f"{len(arts)} article(s). Plan (précisez `article=\"…\"` pour lire un article) :", *outline[:80]]
        if not outline and arts:
            out.append("Articles : " + ", ".join(list(arts)[:60]))
    return "\n".join(out)


def _article_lines(arts: dict[str, str], outline: list[str], article: str) -> list[str]:
    """Texte de l'article et ses voisins ; à défaut, un échantillon des numéros et le plan."""
    key, text = find_article(arts, article)
    numbers = list(arts)
    if text is None or key is None:
        sample = ", ".join(numbers[:12])
        return [f"Article « {article} » introuvable dans ce texte ({len(arts)} articles : {sample}…).",
                "\n".join(outline[:40])]
    i = numbers.index(key)
    nav = [f"précédent : {numbers[i - 1]}" if i > 0 else "", f"suivant : {numbers[i + 1]}" if i + 1 < len(numbers) else ""]
    return ["", text, "\n_" + " — ".join(x for x in nav if x) + "_"]
