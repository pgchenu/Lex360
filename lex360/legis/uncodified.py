"""Textes non codifiés (lois, décrets, arrêtés…) : découpage du HTML consolidé en articles et plan."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from lex360.legis.html_text import html_block_text, para_text
from lex360.legis.normalize import norm


def split_articles(html: str) -> tuple[dict[str, str], list[str]]:
    """(articles {numéro: texte}, plan [lignes]) d'un texte non codifié."""
    parts = re.split(r'(?=<span class="bold textAlignCenter"><a name="article_)', html)
    arts: dict[str, str] = {}
    for p in parts[1:]:
        m = re.match(r'<span class="bold textAlignCenter"><a name="article_([^"]+)"', p)
        if not m:
            continue
        p = re.split(r'<div class="marginTopBottom14"><p class="textAlignCenter"><div class="bold textAlignCenter">', p)[0]
        arts[m.group(1)] = html_block_text(p)
    return arts, _outline(html)


def _outline(html: str) -> list[str]:
    """Intertitres du texte, chacun avec la plage d'articles qu'il couvre."""
    lines: list[str] = []
    title = ""
    articles: list[str] = []
    for m in re.finditer(r'<div class="bold textAlignCenter">([^<]+)<a id="etl_title_\d+"|<a name="article_([^"]+)"', html):
        if m.group(1):
            if title:
                lines.append(_outline_line(title, articles))
            title, articles = m.group(1).strip(), []
        else:
            articles.append(m.group(2))
    if title:
        lines.append(_outline_line(title, articles))
    return lines


def _outline_line(title: str, articles: list[str]) -> str:
    if not articles:
        return f"- {title}"
    first, last = articles[0], articles[-1]
    return f"- {title} (art. {first}–{last})" if first != last else f"- {title} (art. {first})"


def text_header(html: str) -> tuple[dict, str]:
    """(métadonnées `<meta>`, titre affiché) d'un texte non codifié."""
    soup = BeautifulSoup(html, "html.parser")
    meta = {m.get("name"): m.get("content") for m in soup.find_all("meta") if m.get("name")}
    first = soup.select_one("div#Legislation div.textAlignCenter")
    return meta, para_text(first) if first else ""


def find_article(arts: dict[str, str], wanted: str) -> tuple[str | None, str | None]:
    """(clé, texte) de l'article demandé (« 17 », « L. 123-4 », « 3-1 », « premier »)."""
    w = _bare_number(wanted)
    keys = {k: _bare_number(k) for k in arts}
    for k, key in keys.items():
        if key == w:
            return k, arts[k]
    # Lettre L, R, D ou A omise d'un côté ; deux lettres différentes sont deux articles différents.
    bare = _without_letter(w)
    for k, key in keys.items():
        if _without_letter(key) == bare and (key == bare or w == bare):
            return k, arts[k]
    return None, None


def _bare_number(number: str) -> str:
    return re.sub(r"[^a-z0-9-]", "", norm(number).replace("premier", "1").replace("1er", "1"))


def _without_letter(number: str) -> str:
    return re.sub(r"^[lrda](?=\d)", "", number)
