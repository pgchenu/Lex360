"""Analyse du HTML d'un article de code : bandeau de version, texte, annotations LexisNexis."""

from __future__ import annotations

from bs4 import BeautifulSoup

from lex360.legis.annotations import parse_annotations
from lex360.legis.html_text import para_text
from lex360.text import flat_text


def parse_article_html(html: str) -> dict:
    """Extrait bandeau de version, texte et annotations (sections) d'un article de code."""
    soup = BeautifulSoup(html, "html.parser")
    meta = {m.get("name"): m.get("content") for m in soup.find_all("meta") if m.get("name") and m.get("name") != "selector"}
    banner = soup.select_one("div.enteteCodeCommentes")
    corps, related = _article_body(soup)
    sections = parse_annotations(soup)
    updated = soup.select_one("span.annotationUpdateDate")
    author = soup.select_one("div.codeAnnote")
    return {
        "meta": meta, "banner": [para_text(p) for p in banner.find_all("p")] if banner else [],
        "corps": corps, "related": related,
        "annotations": sections, "ann_updated": flat_text(updated) if updated else None,
        "ann_author": para_text(author) if author else None,
    }


def _article_body(soup) -> tuple[str, list[str]]:
    """(texte de l'article, liens relatifs) ; les titres et mentions de la DILA sont écartés."""
    block = soup.select_one("div.articleBlock")
    if not block:
        return "", []
    related = []
    for x in block.select("div.moreLinksBlock"):
        related.append(para_text(x))
        x.decompose()
    for p in block.select("p.titleLvl2, p.titleLvl1, p.titleLvl3, p.grayPara"):
        p.decompose()
    paras = [para_text(p) for p in block.find_all("p") if p.get_text(strip=True)]
    return "\n\n".join(p for p in paras if not p.startswith("© Direction")), related
