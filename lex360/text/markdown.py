"""HTML → Markdown : fascicules, revues, synthèses, textes en vigueur."""

from __future__ import annotations

import re

from bs4 import NavigableString, Tag

from lex360.text.dom import (
    BLOCK_TAGS,
    clean_soup,
    flat_text,
    is_inline_container,
    is_text,
    own_text,
)

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
# Niveau d'un titre de fascicule : dans sa classe, tous étant des <h2> (« titleLvl3 » pour « 1° »).
# « textAlignCentertitleLvl3 » : note de mise à jour (« § 22 … ») placée dans une section de niveau 3.
_TITLE_LEVEL_RE = re.compile(r"(textAlignCenter)?titleLvl([1-5])\b")

# Place d'un <br> gardé (caractère à usage privé, jamais dans un texte de Lexis)
_BREAK = "\ue000"

# Mise en forme inline rendue en Markdown ; les autres éléments ne gardent que leur texte
_INLINE_MARKS = {"b": "**{}**", "strong": "**{}**", "i": "*{}*", "em": "*{}*", "sup": "^{}"}


def html_to_markdown(html: str, *, keep_breaks: bool = False) -> str:
    """
    Convertit du HTML/XML Lexis 360 en Markdown lisible.

    Adapté pour les contenus structurés : fascicules JurisClasseur,
    articles de revue, synthèses, fiches pratiques.
    Préserve les titres, listes, gras/italique, liens et notes.

    `keep_breaks` : chaque <br> sépare deux paragraphes, au lieu de valoir une espace. C'est le cas
    des textes de loi, où il sépare souvent les alinéas (« al. 2 » doit rester repérable) ; dans la
    doctrine, il coupe seulement des lignes.
    """
    soup = clean_soup(html)
    if keep_breaks:
        for br in soup.find_all("br"):
            if br.find_parent(["table", "li", "blockquote", *_HEADINGS]) is None:
                br.replace_with(_BREAK)

    # Trouver le body ou le contenu principal
    body = soup.find("body") or soup

    parts: list[str] = []
    _walk(body, parts)

    text = re.sub(rf"\s*(?:{_BREAK}\s*)+", "\n\n", "\n".join(parts))
    # Normaliser les sauts de ligne excessifs
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# Blocs
# ---------------------------------------------------------------------------


def _walk(element: Tag, parts: list[str]) -> None:
    """Parcourt récursivement l'arbre DOM et génère du Markdown."""
    for child in element.children:
        if isinstance(child, NavigableString):
            _add_orphan_text(own_text(child), parts)
        elif isinstance(child, Tag):
            _add_element(child, parts)


def _add_orphan_text(text: str, parts: list[str]) -> None:
    """Texte orphelin au niveau bloc : rattaché au dernier paragraphe."""
    if not text:
        return
    if parts and parts[-1] and not parts[-1].startswith("#") and parts[-1] != "---":
        parts[-1] += " " + text
    else:
        parts.append(text)


def _add_element(tag: Tag, parts: list[str]) -> None:
    """Ajoute un élément de niveau bloc, selon sa nature."""
    name = tag.name
    if name in _HEADINGS:
        text = flat_text(tag)
        if text:
            parts.extend(["", _heading_line(tag, text), ""])
    elif name in ("ul", "ol"):
        _add_list(tag, parts)
        parts.append("")
    elif name == "blockquote":  # notes de bas de page, remarques
        parts.extend(f"> {line}" if line.strip() else ">" for line in _block_text(tag).split("\n"))
        parts.append("")
    elif name == "table":
        parts.extend([_table_to_markdown(tag), ""])
    elif name == "hr":
        parts.extend(["---", ""])
    elif name == "p" or (name in BLOCK_TAGS and is_inline_container(tag)):
        # Paragraphe, ou div/section avec uniquement du contenu inline
        text = _inline_text(tag)
        if text:
            # Après un texte orphelin, sans ligne vide, les deux ne feraient qu'un paragraphe
            parts.extend(["", text, ""] if parts and parts[-1] else [text, ""])
    else:
        # Conteneurs avec sous-blocs : descendre récursivement
        _walk(tag, parts)


def _heading_line(tag: Tag, text: str) -> str:
    """Ligne de titre, au niveau donné par sa classe, à défaut par sa balise.

    Un encadré (« Attention », « Conseil pratique ») est un <h1> placé au milieu d'un paragraphe : ce
    n'est pas une section, qui couperait celle où il se trouve."""
    classes = " ".join(tag.get("class") or [])
    if "titleWithIcon" in classes:
        return f"**{text}**"
    m = _TITLE_LEVEL_RE.search(classes)
    level = int(m.group(2)) + bool(m.group(1)) if m else int(tag.name[1])
    return f"{'#' * level} {text}"


def _block_text(tag: Tag) -> str:
    """Extrait le texte bloc d'un élément (paragraphes séparés par des sauts de ligne)."""
    parts: list[str] = []
    _walk(tag, parts)
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Texte inline
# ---------------------------------------------------------------------------


def _inline_text(tag: Tag) -> str:
    """Extrait le texte inline d'un élément avec gras/italique.

    Gère récursivement les tags inline imbriqués (span, a, etc.)
    courants dans le HTML Lexis 360.
    """
    result = _inline_raw(tag)
    # Normaliser les sauts de ligne HTML (et <br>) en espaces
    result = result.replace("\n", " ")
    result = re.sub(r"[ \t]+", " ", result)
    return result.strip()


def _inline_raw(tag: Tag) -> str:
    """Texte inline sans retrait des blancs aux bords des éléments imbriqués.

    Les blancs entre éléments (`<span class="pnum">§ 2 </span> </a><span>Enjeu`) et les
    <br> d'un élément imbriqué (`<span>Isabelle Beyneix</span><span><br/>Professeure`)
    séparent des mots : les retirer à chaque niveau les soudait (« § 2Enjeu »).
    """
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            if is_text(child):
                parts.append(str(child))
        elif isinstance(child, Tag):
            parts.append("\n" if child.name == "br" else _inline_element(child))
    return "".join(parts)


def _inline_element(tag: Tag) -> str:
    """Un élément dans un contexte inline, avec sa mise en forme et ses blancs de bord."""
    inner = _inline_raw(tag)
    if not inner.strip():
        return " " if inner else ""  # élément vide d'un blanc (`<a> </a>`) : garde la séparation
    if tag.name in BLOCK_TAGS:
        return f" {inner} "  # bloc dans un contexte inline : jamais collé au voisin
    mark = _INLINE_MARKS.get(tag.name)
    if mark is None:
        return inner  # span, a, cite, abbr, etc. → texte inline direct
    # Une mise en forme Markdown ne peut pas enjamber un saut de paragraphe : répétée de part et d'autre.
    return _BREAK.join(_marked(line, mark) for line in inner.split(_BREAK))


def _marked(text: str, mark: str) -> str:
    if not text.strip():
        return text
    lead = " " if text[:1].isspace() else ""
    trail = " " if text[-1:].isspace() else ""
    return lead + mark.format(text.strip()) + trail


# ---------------------------------------------------------------------------
# Listes et tableaux
# ---------------------------------------------------------------------------


def _top_sublists(li: Tag) -> list[Tag]:
    """Listes imbriquées de premier niveau d'un `<li>` (pas celles des listes imbriquées)."""
    out = []
    for s in li.find_all(["ul", "ol"]):
        p = s.parent
        while p is not None and p is not li and p.name not in ("ul", "ol", "li"):
            p = p.parent
        if p is li:
            out.append(s)
    return out


def _add_list(tag: Tag, parts: list[str], depth: int = 0) -> None:
    """Parcourt une liste HTML et génère du Markdown.

    Un `<li>` garde son propre texte même s'il contient une sous-liste (« 3. Les frais…,
    c'est-à-dire : » puis ses tirets) ; le texte ou les éléments placés directement dans la
    liste hors `<li>` sont gardés aussi : rien n'est perdu.
    """
    indent = "  " * depth
    counter = 0
    for child in tag.children:
        if isinstance(child, NavigableString):
            text = own_text(child)
            if text:
                parts.append(f"{indent}{text}")
            continue
        if not isinstance(child, Tag):
            continue
        if child.name != "li":
            text = _inline_text(child)
            if text:
                parts.append(f"{indent}{text}")
            continue
        counter += 1
        subs = [s.extract() for s in _top_sublists(child)]
        text = _inline_text(child)
        prefix = f"{indent}{counter}." if tag.name == "ol" else f"{indent}-"
        if text:
            parts.append(f"{prefix} {text}")
        for sub in subs:
            _add_list(sub, parts, depth + 1)


def _table_to_markdown(table: Tag) -> str:
    """Convertit un tableau HTML en tableau Markdown."""
    rows: list[list[str]] = []
    for tr in table.find_all("tr"):
        # « | » dans une cellule fermerait la colonne Markdown : échappé.
        cells = [flat_text(cell).replace("|", "\\|") for cell in tr.find_all(["th", "td"])]
        if cells:
            rows.append(cells)

    if not rows:
        return ""

    # Largeur max par colonne
    n_cols = max(len(r) for r in rows)
    # Normaliser le nombre de colonnes
    for row in rows:
        while len(row) < n_cols:
            row.append("")

    lines: list[str] = []
    # Première ligne = header
    lines.append("| " + " | ".join(rows[0]) + " |")
    lines.append("| " + " | ".join("---" for _ in range(n_cols)) + " |")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")

    return "\n".join(lines)
