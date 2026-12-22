"""Aides communes de lecture du HTML de Lexis : nature des éléments et texte à plat."""

from __future__ import annotations

import re

from bs4 import BeautifulSoup, NavigableString, Tag

WS_RE = re.compile(r"[ \t\r\n\f\v]+")  # pas l'espace insécable, gardé tel quel

# Tags dont le contenu est inline (texte courant, pas de bloc)
INLINE_TAGS = frozenset({
    "a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "dfn",
    "em", "i", "kbd", "mark", "q", "rp", "rt", "ruby", "s", "samp",
    "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr",
})

# Tags qui délimitent des blocs (paragraphes, sections, etc.)
BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "aside", "header", "footer", "main",
    "nav", "figure", "figcaption", "details", "summary", "address",
    "blockquote", "pre", "hr", "table", "ul", "ol", "li", "dl", "dt", "dd",
    "h1", "h2", "h3", "h4", "h5", "h6",
})


def clean_soup(html: str) -> BeautifulSoup:
    """Parse le HTML et supprime les éléments non-contenu."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["style", "script", "link"]):
        tag.decompose()
    return soup


def is_inline_container(tag: Tag) -> bool:
    """Vérifie si un tag ne contient que du contenu inline (pas de sous-blocs)."""
    for child in tag.descendants:
        if isinstance(child, Tag) and child.name in BLOCK_TAGS:
            return False
    return True


def is_text(node: NavigableString) -> bool:
    """Texte du document (exclut commentaires, CDATA de script, déclarations)."""
    return type(node) is NavigableString


def own_text(node: NavigableString) -> str:
    """Texte d'un nœud sans blancs aux bords ; "" pour un commentaire ou une déclaration."""
    return str(node).strip() if is_text(node) else ""


def flat_text(tag: Tag) -> str:
    """Texte d'un élément sur une ligne, blancs normalisés, sans souder les mots.

    Contrairement à `get_text(strip=True)`, garde les blancs entre éléments (« I. <a> </a>
    <span>Introduction » → « I. Introduction ») et sépare les blocs imbriqués
    (`<h2><div>Cour de cassation</div><h2>Chambre sociale</h2></h2>`).
    """
    out: list[str] = []

    def walk(el: Tag) -> None:
        for child in el.children:
            if isinstance(child, NavigableString):
                if is_text(child):
                    out.append(str(child))
            elif isinstance(child, Tag):
                sep = child.name in BLOCK_TAGS or child.name == "br"
                if sep:
                    out.append(" ")
                walk(child)
                if sep:
                    out.append(" ")

    walk(tag)
    return WS_RE.sub(" ", "".join(out)).strip()
