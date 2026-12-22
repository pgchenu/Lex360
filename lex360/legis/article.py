"""Analyse du HTML d'un article de code : bandeau de version, texte, NOTA, annotations LexisNexis."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup

from lex360.legis.annotations import parse_annotations
from lex360.legis.html_text import para_lines, para_text
from lex360.notices import anomaly
from lex360.text import flat_text, html_to_markdown

_RE_NOTA = re.compile(r"^\W*NOTA\b[\s*:]*", re.M)  # note officielle, en fin d'article


def parse_article_html(html: str) -> dict:
    """Extrait bandeau de version, texte, NOTA et annotations (sections) d'un article de code.
    `notices` : ce que la page annonce et qui n'a pas pu être lu."""
    soup = BeautifulSoup(html, "html.parser")
    meta = {m.get("name"): m.get("content") for m in soup.find_all("meta") if m.get("name") and m.get("name") != "selector"}
    banner = soup.select_one("div.enteteCodeCommentes")
    has_nota = _mentions_nota(soup)
    corps, nota, related = _article_body(soup)
    has_annotations = soup.select_one("div.annotationBody") is not None
    sections = parse_annotations(soup)
    updated = soup.select_one("span.annotationUpdateDate")
    author = soup.select_one("div.codeAnnote")
    return {
        "meta": meta, "banner": [line for p in banner.find_all("p") for line in para_lines(p)] if banner else [],
        "corps": corps, "nota": nota, "related": related,
        "annotations": sections, "ann_updated": flat_text(updated) if updated else None,
        "ann_author": para_text(author) if author else None,
        "notices": [
            "" if corps else anomaly("Lexis a renvoyé cet article sans texte."),
            anomaly("cet article comporte une NOTA (souvent ses conditions d'entrée en vigueur) qui n'a pas pu être affichée : "
                    "vérifiez-la sur Légifrance.") if has_nota and not nota else "",
            anomaly("les annotations LexisNexis de cet article n'ont pas pu être lues.") if has_annotations and not sections else "",
        ],
    }


def _mentions_nota(soup) -> bool:
    """Vrai si la page contient une NOTA, où qu'elle soit hors des annotations."""
    return any(node.find_parent(class_="annotationBody") is None for node in soup.find_all(string=re.compile(r"\bNOTA\b"))
               if node.find_parent(["head", "script", "style"]) is None)


def _article_body(soup) -> tuple[str, str, list[str]]:
    """(texte de l'article, NOTA, liens relatifs) ; les titres et mentions de la DILA sont écartés."""
    block = soup.select_one("div.articleBlock")
    if not block:
        return "", "", []
    related = []
    for x in block.select("div.moreLinksBlock"):
        related.append(para_text(x))
        x.decompose()
    for p in block.select("p.titleLvl2, p.titleLvl1, p.titleLvl3, p.grayPara"):
        p.decompose()
    lines = [line for line in html_to_markdown(str(block), keep_breaks=True).split("\n") if not re.match(r"\W*© Direction", line)]
    text, nota = "\n".join(lines).strip(), ""
    m = _RE_NOTA.search(text)
    if m:
        text, nota = text[:m.start()].strip(), text[m.end():].strip()
    return text, nota, related
