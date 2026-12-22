"""Texte des fragments HTML propres à la législation (articles, annotations, textes consolidés)."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup


def para_text(el) -> str:
    """Texte d'un paragraphe, blancs normalisés et ponctuation recollée."""
    s = el.get_text(" ", strip=True).replace("\u00a0", " ")
    s = re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", s)).strip()
    return s.replace(" .", ".").replace(" ,", ",").replace(" )", ")").replace("( ", "(")


def html_block_text(fragment: str) -> str:
    """Texte d'un fragment HTML : paragraphes et <br> -> sauts de ligne, le reste en ligne."""
    frag = re.sub(r"<br\s*/?>", "\n", fragment)
    frag = re.sub(r"</p>|</div>", "\n", frag)
    txt = BeautifulSoup(frag, "html.parser").get_text(" ")
    txt = txt.replace("\u00a0", " ")
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\s*\n\s*", "\n", txt).strip()
    txt = re.sub(r"^(Article\s+\S+)\s*\n\.-\s*", r"\1 .- ", txt)
    return re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", re.sub(r"\s+([.,;:])", r"\1", txt)))
