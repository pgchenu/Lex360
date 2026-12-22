"""Textes non codifiés (lois, décrets, arrêtés…) : découpage du HTML consolidé en articles et plan."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from bs4 import BeautifulSoup

from lex360.legis.html_text import html_block_text, para_text
from lex360.legis.normalize import norm
from lex360.wording import counted

UNNUMBERED = "sans numéro"

# Un titre ouvre lui-même un <div> ; l'ancre d'un bloc sans numéro (annexe, préambule) est `article_`.
_TOKEN = re.compile(
    r'<div class="bold textAlignCenter">(?P<title>\s*[^<\s][^<]*)<a id="etl_title_\d+"[^>]*>'
    r'|<span class="bold textAlignCenter"><a name="article_(?P<article>[^"]*)"'
    r'|<(?P<close>/?)div\b[^>]*(?<!/)>')
_CREDIT = re.compile(r"© Direction légale de l'information administrative - DILA\s*$")  # pied de page, pas du texte

# Contenu des blocs qui entourent les articles, reconnu à ses débuts de ligne : leur nom en est tiré.
_OPENING = (
    ("Notice", re.compile(r"^(?:Publics concernés|Notice)\s*:", re.M)),
    ("Visas", re.compile(r"^Vus? ", re.M)),
    ("Considérants", re.compile(r"^Considérant\b", re.M)),
    ("Formule de promulgation", re.compile(r"promulgue la loi|^L'Assemblée nationale\b.*\b(?:adopté|délibéré)", re.M)),
)
_OFFICE = r"(?:vice-)?(?:président|premi[eè]r|ministre|garde des sceaux|secrétaire|haut[- ]commissaire|préf[eè]t|direct(?:eur|rice))"
_CLOSING = (
    ("Signatures", re.compile(rf"^(?:Fait (?:à|le|en)\b|Par l[ea] {_OFFICE}|L[ea]s? {_OFFICE}|Pour l[ea]s? {_OFFICE})", re.M | re.I)),
    ("Travaux préparatoires", re.compile(r"^\W*(?:\(1\)\W*)?Travaux pr[ée]paratoires\b", re.M | re.I)),
    ("Nota", re.compile(r"^NOTA\b", re.M)),
)


@dataclass(frozen=True)
class TextArticle:
    """Article d'un texte non codifié. Son numéro n'est pas une clé : une annexe a souvent son propre article 1."""

    number: str  # "" : bloc sans numéro
    headings: tuple[str, ...]  # intertitres qui le contiennent, du plus large au plus précis
    text: str
    parts: tuple[str, ...] = ()  # bloc qui précède ou suit les articles : ce qu'il contient (« Visas », « Signatures »)

    @property
    def label(self) -> str:
        """« Signatures, travaux préparatoires et nota » ; "" pour un article ou le contenu d'un intertitre."""
        *first, last = [part if i == 0 else part.lower() for i, part in enumerate(self.parts)] or [""]
        return " et ".join(x for x in (", ".join(first), last) if x)

    @property
    def name(self) -> str:
        """Ce qui le désigne dans `article=` : son numéro, à défaut son contenu ou l'intertitre qui le contient."""
        return self.number or self.label or (self.headings[-1] if self.headings else UNNUMBERED)

    @property
    def place(self) -> str:
        return " › ".join(self.headings) or "hors intertitre"


@dataclass
class _Mark:
    """Intertitre (numéro None) ou article : où il commence, et où se referme le <div> qui le contient."""

    start: int
    text_start: int
    headings: tuple[str, ...]
    number: str | None
    depth: int  # profondeur du <div> qui le contient
    close: int | None = None

    def leave(self, depth: int, position: int) -> None:
        """Note la première position où la profondeur passe sous celle du <div>."""
        if self.close is None and depth < self.depth:
            self.close = position


def split_articles(html: str) -> tuple[list[TextArticle], list[str]]:
    """(articles et blocs sans numéro dans l'ordre du texte, tous gardés même à numéro égal ; plan [lignes]) d'un
    texte non codifié. Sans aucun article, la liste est vide : le texte se lit alors en entier."""
    marks = _marks(html)
    if all(mark.number is None for mark in marks):
        return [], _outline([(mark.headings, None) for mark in marks])
    blocks = _opening_block(html[:marks[0].start])
    entries: list[tuple[tuple[str, ...], TextArticle | None]] = [(b.headings, b) for b in blocks]
    for mark, end in zip(marks, [*(m.start for m in marks[1:]), len(html)], strict=True):
        found = _blocks_of(html, mark, end)
        if mark.number is None:
            entries.append((mark.headings, None))
        entries += [(b.headings, b) for b in found]
        blocks += found
    return blocks, _outline(entries)


def _marks(html: str) -> list[_Mark]:
    """Intertitres et articles, dans l'ordre du texte."""
    marks: list[_Mark] = []
    open_titles: list[tuple[int, str]] = []  # (profondeur, titre) : l'imbrication des <div> donne le niveau
    depth = 0
    for m in _TOKEN.finditer(html):
        if m["article"] is None:
            depth += -1 if m["close"] else 1
            open_titles = [t for t in open_titles if depth >= t[0] - 1]  # le bloc qui contient le titre est refermé
            if marks:
                marks[-1].leave(depth, m.start())
        if m["title"]:
            open_titles = [*(t for t in open_titles if t[0] < depth), (depth, m["title"].strip())]
        if m["title"] or m["article"] is not None:
            headings = tuple(title for _, title in open_titles)
            marks.append(_Mark(m.start(), m.end(), headings, None, depth - 1) if m["title"]
                         else _Mark(m.start(), m.start(), headings, m["article"].strip(), depth))
    return marks


def _opening_block(fragment: str) -> list[TextArticle]:
    """Ce qui précède le premier article ou intertitre (visas, formule de promulgation…), sans l'en-tête du texte."""
    soup = BeautifulSoup(fragment, "html.parser")
    for el in soup.select("head, div#Legislation > div.textAlignCenter:first-child"):
        el.decompose()
    text = html_block_text(str(soup))
    return [TextArticle("", (), text, _parts(text, _OPENING) or ("Préambule",))] if text else []


def _blocks_of(html: str, mark: _Mark, end: int) -> list[TextArticle]:
    """Article, ou texte qui suit un intertitre sans être un article ; puis les signatures et travaux préparatoires
    placés après lui, à part. Tout autre texte qui le suit lui reste rattaché : rien n'est perdu."""
    close = end if mark.close is None else mark.close
    after = html_block_text(html[close:end])
    parts = _parts(after, _CLOSING)
    text = html_block_text(html[mark.text_start:close if parts else end])
    if not mark.number:
        text = re.sub(r"^Article\s*\.-\s*", "", text)
    blocks = []
    if mark.number is not None or _CREDIT.sub("", text):
        blocks.append(TextArticle(mark.number or "", mark.headings, text))
    if parts:
        blocks.append(TextArticle("", (), after, parts))
    return blocks


def _parts(text: str, kinds: tuple[tuple[str, re.Pattern[str]], ...]) -> tuple[str, ...]:
    return tuple(name for name, pattern in kinds if pattern.search(text))


def _outline(entries: list[tuple[tuple[str, ...], TextArticle | None]]) -> list[str]:
    """Une ligne par intertitre (bloc None), par bloc qui entoure les articles, et
    pour des articles hors intertitre ; rien si le texte n'a aucun intertitre."""
    if not any(headings for headings, _ in entries):
        return []
    lines: list[tuple[tuple[str, ...], list[str]]] = []
    for headings, block in entries:
        if block and block.parts:
            lines.append(((block.label,), []))
        elif block is None or not lines or lines[-1][0] != headings:
            lines.append((headings, []))
        if block and not block.parts:
            lines[-1][1].append(block.number)
    return [_outline_line(*line) for line in lines]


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
        notes.append("_Blocs sans numéro (visas, annexe, signatures…), à lire avec : "
                     + ", ".join(f'`article="{name}"`' for name in blocks) + "._")
    return notes


def text_header(html: str) -> tuple[dict, str]:
    """(métadonnées `<meta>`, titre affiché) d'un texte non codifié."""
    soup = BeautifulSoup(html, "html.parser")
    meta = {m.get("name"): m.get("content") for m in soup.find_all("meta") if m.get("name")}
    first = soup.select_one("div#Legislation div.textAlignCenter")
    return meta, para_text(first) if first else ""


def find_articles(arts: list[TextArticle], wanted: str) -> list[int]:
    """Positions de tous les articles demandés (« 17 », « L. 123-4 », « 3-1 », « premier », « Annexe », « Visas »)."""
    w = _bare_number(wanted)
    if not w:
        return []
    if w == _bare_number(UNNUMBERED):
        return [i for i, a in enumerate(arts) if not a.number]
    keys = [_bare_number(a.name) for a in arts]
    exact = [i for i, key in enumerate(keys) if key == w] or _by_alias(arts, w)
    # Lettre L, R, D ou A omise d'un côté ; deux lettres différentes sont deux articles différents.
    bare = _without_letter(w)
    return exact or [i for i, key in enumerate(keys) if _without_letter(key) == bare and (key == bare or w == bare)]


def _by_alias(arts: list[TextArticle], wanted: str) -> list[int]:
    """Blocs qui entourent les articles, désignés par un seul de leurs éléments, au singulier ou au pluriel, ou par
    « Préambule » pour ce qui précède le premier article."""
    opening = {name for name, _ in _OPENING}
    names = [{*a.parts, "Préambule"} if opening & set(a.parts) else set(a.parts) for a in arts]
    return [i for i, parts in enumerate(names) if wanted.rstrip("s") in {_bare_number(p).rstrip("s") for p in parts}]


def _bare_number(number: str) -> str:
    return re.sub(r"[^a-z0-9-]", "", norm(number).replace("premier", "1").replace("1er", "1"))


def _without_letter(number: str) -> str:
    return re.sub(r"^[lrda](?=\d)", "", number)
