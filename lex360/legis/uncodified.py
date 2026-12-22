"""Textes non codifiés (lois, décrets, arrêtés…) : découpage du HTML consolidé en articles et plan."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from bs4 import BeautifulSoup

from lex360.legis.html_text import html_block_text, para_text
from lex360.legis.normalize import norm
from lex360.wording import counted

UNNUMBERED = "sans numéro"

# Un titre ouvre lui-même un <div> ; l'ancre d'un bloc sans numéro (annexe, préambule) est `article_`.
_TOKEN = re.compile(
    r'<div class="bold textAlignCenter">(?P<title>\s*[^<\s][^<]*)<a id="etl_title_\d+"'
    r'|<span class="bold textAlignCenter"><a name="article_(?P<article>[^"]*)"'
    r'|<(?P<close>/?)div\b[^>]*(?<!/)>')
_TITLE_BLOCK = '<div class="marginTopBottom14"><p class="textAlignCenter"><div class="bold textAlignCenter">'


@dataclass(frozen=True)
class TextArticle:
    """Article d'un texte non codifié. Son numéro n'est pas une clé : une annexe a souvent son propre article 1."""

    number: str  # "" : bloc sans numéro
    headings: tuple[str, ...]  # intertitres qui le contiennent, du plus large au plus précis
    text: str

    @property
    def name(self) -> str:
        """Ce qui le désigne dans `article=` : son numéro, à défaut l'intertitre qui le contient."""
        return self.number or (self.headings[-1] if self.headings else UNNUMBERED)

    @property
    def place(self) -> str:
        return " › ".join(self.headings) or "hors intertitre"


def split_articles(html: str) -> tuple[list[TextArticle], list[str]]:
    """(articles dans l'ordre du texte, tous gardés même à numéro égal ; plan [lignes]) d'un texte non codifié."""
    marks = list(_marks(html))
    found = [(start, headings, number) for start, headings, number in marks if number is not None]
    ends = [*(start for start, _, _ in found[1:]), len(html)]
    articles = [TextArticle(number, headings, _article_text(html[start:end], number))
                for (start, headings, number), end in zip(found, ends, strict=False)]
    return articles, _outline([(headings, number) for _, headings, number in marks])


def _marks(html: str) -> Iterator[tuple[int, tuple[str, ...], str | None]]:
    """(position, intertitres ouverts, numéro) de chaque intertitre (numéro None) et de chaque article."""
    open_titles: list[tuple[int, str]] = []  # (profondeur, titre) : l'imbrication des <div> donne le niveau
    depth = 0
    for m in _TOKEN.finditer(html):
        if m["article"] is None:
            depth += -1 if m["close"] else 1
            open_titles = [t for t in open_titles if depth >= t[0] - 1]  # le bloc qui contient le titre est refermé
        if m["title"]:
            open_titles = [*(t for t in open_titles if t[0] < depth), (depth, m["title"].strip())]
        if m["title"] or m["article"] is not None:
            number = None if m["title"] else m["article"].strip()
            yield m.start(), tuple(title for _, title in open_titles), number


def _outline(marks: list[tuple[tuple[str, ...], str | None]]) -> list[str]:
    """Une ligne par intertitre, et pour des articles hors intertitre ; rien si le texte n'a aucun intertitre."""
    if not any(headings for headings, _ in marks):
        return []
    sections: list[tuple[tuple[str, ...], list[str]]] = []
    for headings, number in marks:
        if number is None or not sections or sections[-1][0] != headings:
            sections.append((headings, []))
        if number is not None:
            sections[-1][1].append(number)
    return [_outline_line(*section) for section in sections]


def _article_text(fragment: str, number: str) -> str:
    text = html_block_text(fragment.split(_TITLE_BLOCK)[0])
    return text if number else re.sub(r"^Article\s*\.-\s*", "", text)


def _outline_line(headings: tuple[str, ...], numbers: list[str]) -> str:
    """Intertitre, en retrait selon son niveau, et articles qui le suivent."""
    title = headings[-1] if headings else "Hors intertitre"
    return "  " * (len(headings) - 1) + f"- {title}" + (f" ({_ranges(numbers)})" if numbers else "")


def _ranges(numbers: list[str]) -> str:
    """« art. 17–18 » ; une numérotation qui recommence ouvre une autre plage : « art. 1–5, puis art. 1–3 »."""
    runs: list[list[str]] = []
    for number in numbers:
        if number and runs and runs[-1][0] and number not in runs[-1]:
            runs[-1].append(number)
        else:
            runs.append([number])
    return ", puis ".join(
        UNNUMBERED if not run[0] else f"art. {run[0]}" + (f"–{run[-1]}" if len(run) > 1 else "") for run in runs)


def articles_count(arts: list[TextArticle]) -> str:
    """« 60 articles », « 60 articles et 1 bloc sans numéro »."""
    numbered = sum(1 for a in arts if a.number)
    blocks = len(arts) - numbered
    return counted(numbered, "article") + (f" et {counted(blocks, 'bloc')} {UNNUMBERED}" if blocks else "")


def numbering_notes(arts: list[TextArticle]) -> list[str]:
    """Ce qu'une liste de numéros ne dit pas : numéros portés par plusieurs articles, blocs sans numéro."""
    counts = Counter(a.number for a in arts if a.number)
    repeated = [number for number, n in counts.items() if n > 1]
    blocks = list(dict.fromkeys(a.name for a in arts if not a.number))
    notes = []
    if repeated:
        notes.append(f"_Numéros portés par plusieurs articles : {', '.join(repeated)}. `lire_texte_legal` les rend tous, "
                     "chacun avec sa place dans le texte._")
    if blocks:
        notes.append("_Blocs sans numéro (annexe, préambule…), à lire avec : "
                     + ", ".join(f'`article="{name}"`' for name in blocks) + "._")
    return notes


def text_header(html: str) -> tuple[dict, str]:
    """(métadonnées `<meta>`, titre affiché) d'un texte non codifié."""
    soup = BeautifulSoup(html, "html.parser")
    meta = {m.get("name"): m.get("content") for m in soup.find_all("meta") if m.get("name")}
    first = soup.select_one("div#Legislation div.textAlignCenter")
    return meta, para_text(first) if first else ""


def find_articles(arts: list[TextArticle], wanted: str) -> list[int]:
    """Positions de tous les articles demandés (« 17 », « L. 123-4 », « 3-1 », « premier », « Annexe »)."""
    w = _bare_number(wanted)
    if not w:
        return []
    if w == _bare_number(UNNUMBERED):
        return [i for i, a in enumerate(arts) if not a.number]
    keys = [_bare_number(a.name) for a in arts]
    exact = [i for i, key in enumerate(keys) if key == w]
    # Lettre L, R, D ou A omise d'un côté ; deux lettres différentes sont deux articles différents.
    bare = _without_letter(w)
    return exact or [i for i, key in enumerate(keys) if _without_letter(key) == bare and (key == bare or w == bare)]


def _bare_number(number: str) -> str:
    return re.sub(r"[^a-z0-9-]", "", norm(number).replace("premier", "1").replace("1er", "1"))


def _without_letter(number: str) -> str:
    return re.sub(r"^[lrda](?=\d)", "", number)
