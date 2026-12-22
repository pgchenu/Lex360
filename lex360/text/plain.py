"""HTML → texte brut : décisions de justice et contenus non structurés."""

from __future__ import annotations

import re

from bs4 import NavigableString, Tag

from lex360.text.dom import (
    BLOCK_TAGS,
    INLINE_TAGS,
    clean_soup,
    flat_text,
    is_inline_container,
    is_text,
    own_text,
)


def html_to_text(html: str) -> str:
    """
    Convertit du HTML/XML en texte brut lisible.

    Adapté pour les décisions de justice et contenus non structurés.
    """
    soup = clean_soup(html)
    body = soup.find("body") or soup

    parts: list[str] = []
    _walk(body, parts)

    text = "\n".join(parts)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _walk(element: Tag, parts: list[str]) -> None:
    """Parcourt le DOM et extrait du texte brut avec sauts de ligne aux blocs."""
    for child in element.children:
        if isinstance(child, NavigableString):
            _add_orphan_text(own_text(child), parts)
        elif isinstance(child, Tag):
            _add_element(child, parts)


def _add_orphan_text(text: str, parts: list[str]) -> None:
    """Texte orphelin au niveau bloc : ajouté au dernier paragraphe."""
    if not text:
        return
    if parts and not parts[-1].endswith("\n"):
        parts[-1] += " " + text
    else:
        parts.append(text)


def _add_element(tag: Tag, parts: list[str]) -> None:
    """Ajoute un élément de niveau bloc, selon sa nature."""
    name = tag.name
    if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
        text = flat_text(tag)
        if text:
            parts.extend(["", text, ""])
    elif name == "hr":
        parts.append("")
    elif name == "table":
        parts.extend([tag.get_text(" ", strip=True), ""])
    elif name in ("ul", "ol"):
        _add_list(tag, parts)
    elif name in ("p", "li") or (name in BLOCK_TAGS and is_inline_container(tag)):
        # Paragraphes et divs inline : collecter le texte en flux
        text = _inline_text(tag).strip()
        if text:
            parts.extend([text, ""])
    else:
        # Conteneurs avec sous-blocs : descendre récursivement
        _walk(tag, parts)


def _add_list(tag: Tag, parts: list[str]) -> None:
    """Liste à puces. Tout enfant compte, pas seulement les <li> (texte ou <div> placés
    dans la liste)."""
    for item in tag.children:
        if isinstance(item, NavigableString):
            text, prefix = own_text(item), "  "
        elif isinstance(item, Tag):
            text, prefix = _inline_text(item).strip(), "  - " if item.name == "li" else "  "
        else:
            continue
        if text:
            parts.append(prefix + text)
    parts.append("")


def _inline_text(tag: Tag) -> str:
    """Collecte tout le texte inline d'un élément, en préservant le flux."""
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            if is_text(child):
                parts.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue
        if child.name == "br":
            parts.append("\n")
        elif child.name in INLINE_TAGS:
            parts.append(_inline_text(child))
        else:
            # Bloc dans un contexte inline : séparé de ses voisins (« Cour de cassation »
            # puis « Chambre sociale », jamais « cassationChambre »)
            parts.append("\n" + flat_text(child) + "\n")
    result = "".join(parts)
    # Normaliser les sauts de ligne internes au paragraphe en espaces
    result = result.replace("\n", " ")
    result = re.sub(r"[ \t]+", " ", result)
    return result
