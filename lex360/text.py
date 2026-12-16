"""Parsing SSE et extraction de texte depuis le HTML/XML Lexis 360."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, NavigableString, Tag

_SSE_LINE_RE = re.compile(r"\r\n|\r|\n")


def sse_events(raw: str) -> list[tuple[str, str]]:
    """Événements d'un flux text/event-stream : liste de (type, données).

    Selon la spécification SSE (WHATWG) : lignes terminées par CRLF, LF ou CR ; un
    événement se termine par une ligne vide ; les lignes `data` d'un même événement sont
    jointes par "\\n" ; un seul espace est retiré après les deux-points ; les lignes
    commençant par « : » sont des commentaires ; type par défaut « message ».
    """
    events: list[tuple[str, str]] = []
    data: list[str] = []
    event = ""
    for line in _SSE_LINE_RE.split(raw):
        if not line:
            if data:
                events.append((event or "message", "\n".join(data)))
            data, event = [], ""
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            data.append(value)
        elif name == "event":
            event = value
    if data:  # flux tronqué sans ligne vide finale
        events.append((event or "message", "\n".join(data)))
    return events


def parse_sse(raw: str) -> str:
    """
    Parse une réponse text/event-stream et extrait le contenu HTML.

    Le flux de /api/document/records/{docId} compte un événement par bloc, chacun sur une
    seule ligne `data:` (observé) :
        id: DOC_ID
        event: DOCVIEW
        data: <html>...</html>

    puis EXTERNAL_LINKS, DIRECT_LINKS (JSON de liens) et COMPLETE. Seules les données des
    événements DOCVIEW sont gardées ; sans DOCVIEW (flux inattendu), toutes les données,
    dans l'ordre.
    """
    events = sse_events(raw)
    doc = [d for e, d in events if e == "DOCVIEW"]
    return "".join(doc if doc else (d for _, d in events))


def document_html(raw: str, doc_id: str) -> str:
    """HTML d'un flux SSE `records` : événement DOCVIEW, coupé après `</html>`.

    Lève IncompleteResponseError si Lexis a répondu sans le contenu (pas de `<body`) :
    une chaîne vide ferait croire à l'agent que le document n'a pas de texte.
    """
    from lex360.exceptions import IncompleteResponseError

    html = parse_sse(raw)
    end = html.find("</html>")
    if end >= 0:
        html = html[: end + 7]
    if "<body" not in html:
        path = f"/api/document/records/{doc_id}"
        raise IncompleteResponseError(
            f"Lexis 360 a renvoyé le document « {doc_id} » sans son contenu (réponse "
            "incomplète). Réessayez dans quelques secondes.",
            status_code=200, body=raw[:300],
        ).with_context(method="GET", path=path)
    return html


# --- Conversion HTML → texte brut ---

def html_to_text(html: str) -> str:
    """
    Convertit du HTML/XML en texte brut lisible.

    Adapté pour les décisions de justice et contenus non structurés.
    """
    soup = _clean_soup(html)
    body = soup.find("body") or soup

    parts: list[str] = []
    _walk_text(body, parts)

    text = "\n".join(parts)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# Tags dont le contenu est inline (texte courant, pas de bloc)
_INLINE_TAGS = frozenset({
    "a", "abbr", "b", "bdi", "bdo", "br", "cite", "code", "data", "dfn",
    "em", "i", "kbd", "mark", "q", "rp", "rt", "ruby", "s", "samp",
    "small", "span", "strong", "sub", "sup", "time", "u", "var", "wbr",
})

# Tags qui délimitent des blocs (paragraphes, sections, etc.)
_BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "aside", "header", "footer", "main",
    "nav", "figure", "figcaption", "details", "summary", "address",
    "blockquote", "pre", "hr", "table", "ul", "ol", "li", "dl", "dt", "dd",
    "h1", "h2", "h3", "h4", "h5", "h6",
})


def _is_inline_container(tag: Tag) -> bool:
    """Vérifie si un tag ne contient que du contenu inline (pas de sous-blocs)."""
    for child in tag.descendants:
        if isinstance(child, Tag) and child.name in _BLOCK_TAGS:
            return False
    return True


def _collect_inline_text(tag: Tag) -> str:
    """Collecte tout le texte inline d'un élément, en préservant le flux."""
    parts: list[str] = []
    for child in tag.children:
        if isinstance(child, NavigableString):
            if _is_text(child):
                parts.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue
        if child.name == "br":
            parts.append("\n")
        elif child.name in _INLINE_TAGS:
            parts.append(_collect_inline_text(child))
        else:
            # Bloc dans un contexte inline : séparé de ses voisins (« Cour de cassation »
            # puis « Chambre sociale », jamais « cassationChambre »)
            parts.append("\n" + flat_text(child) + "\n")
    result = "".join(parts)
    # Normaliser les sauts de ligne internes au paragraphe en espaces
    result = result.replace("\n", " ")
    result = re.sub(r"[ \t]+", " ", result)
    return result


def _walk_text(element: Tag, parts: list[str]) -> None:
    """Parcourt le DOM et extrait du texte brut avec sauts de ligne aux blocs."""
    for child in element.children:
        if isinstance(child, NavigableString):
            text = str(child).strip() if _is_text(child) else ""
            if text:
                # Texte orphelin au niveau bloc — l'ajouter au dernier paragraphe
                if parts and not parts[-1].endswith("\n"):
                    parts[-1] += " " + text
                else:
                    parts.append(text)
            continue
        if not isinstance(child, Tag):
            continue

        name = child.name

        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = flat_text(child)
            if text:
                parts.append("")
                parts.append(text)
                parts.append("")
            continue

        if name == "hr":
            parts.append("")
            continue

        if name == "table":
            parts.append(child.get_text(" ", strip=True))
            parts.append("")
            continue

        if name in ("ul", "ol"):
            # Tout enfant compte, pas seulement les <li> (texte ou <div> placés dans la liste).
            for item in child.children:
                if isinstance(item, NavigableString):
                    text = str(item).strip() if _is_text(item) else ""
                elif isinstance(item, Tag):
                    text = _collect_inline_text(item).strip()
                else:
                    continue
                if text:
                    parts.append(("  - " if getattr(item, "name", None) == "li" else "  ") + text)
            parts.append("")
            continue

        # Paragraphes et divs inline : collecter le texte en flux
        if name in ("p", "li") or (name in _BLOCK_TAGS and _is_inline_container(child)):
            text = _collect_inline_text(child).strip()
            if text:
                parts.append(text)
                parts.append("")
            continue

        # Conteneurs avec sous-blocs : descendre récursivement
        _walk_text(child, parts)


# --- Conversion HTML → Markdown ---

# Correspondance heading → niveau Markdown
_HEADING_LEVELS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####", "h5": "#####", "h6": "######"}


def html_to_markdown(html: str) -> str:
    """
    Convertit du HTML/XML Lexis 360 en Markdown lisible.

    Adapté pour les contenus structurés : fascicules JurisClasseur,
    articles de revue, synthèses, fiches pratiques.
    Préserve les titres, listes, gras/italique, liens et notes.
    """
    soup = _clean_soup(html)

    # Trouver le body ou le contenu principal
    body = soup.find("body") or soup

    parts: list[str] = []
    _walk(body, parts)

    text = "\n".join(parts)
    # Normaliser les sauts de ligne excessifs
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clean_soup(html: str) -> BeautifulSoup:
    """Parse le HTML et supprime les éléments non-contenu."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all(["style", "script", "link"]):
        tag.decompose()
    return soup


def _walk(element: Tag, parts: list[str]) -> None:
    """Parcourt récursivement l'arbre DOM et génère du Markdown."""
    for child in element.children:
        if isinstance(child, NavigableString):
            text = str(child).strip() if _is_text(child) else ""
            if text:
                # Texte orphelin au niveau bloc — rattacher au dernier paragraphe
                if parts and parts[-1] and not parts[-1].startswith("#") and parts[-1] != "---":
                    parts[-1] += " " + text
                else:
                    parts.append(text)
            continue

        if not isinstance(child, Tag):
            continue

        name = child.name

        # Headings
        if name in _HEADING_LEVELS:
            text = flat_text(child)
            if text:
                parts.append("")
                parts.append(f"{_HEADING_LEVELS[name]} {text}")
                parts.append("")
            continue

        # Paragraphes
        if name == "p":
            text = _inline_text(child)
            if text:
                parts.append(text)
                parts.append("")
            continue

        # Listes
        if name in ("ul", "ol"):
            _walk_list(child, parts, ordered=(name == "ol"))
            parts.append("")
            continue

        # Blocs de citation (notes de bas de page, remarques)
        if name == "blockquote":
            for line in _block_text(child).split("\n"):
                parts.append(f"> {line}" if line.strip() else ">")
            parts.append("")
            continue

        # Tables — rendu simplifié en texte
        if name == "table":
            parts.append(_table_to_markdown(child))
            parts.append("")
            continue

        # Séparateurs
        if name == "hr":
            parts.append("---")
            parts.append("")
            continue

        # Divs/sections avec uniquement du contenu inline → traiter comme un paragraphe
        if name in _BLOCK_TAGS and _is_inline_container(child):
            text = _inline_text(child)
            if text:
                parts.append(text)
                parts.append("")
            continue

        # Conteneurs avec sous-blocs : descendre récursivement
        _walk(child, parts)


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
            if _is_text(child):
                parts.append(str(child))
            continue
        if not isinstance(child, Tag):
            continue

        if child.name == "br":
            parts.append("\n")
            continue

        # Récurser dans les tags inline pour préserver le flux
        inner = _inline_raw(child)
        if not inner.strip():
            if inner:  # élément vide d'un blanc (`<a> </a>`) : garde la séparation
                parts.append(" ")
            continue
        if child.name in _BLOCK_TAGS:
            inner = f" {inner} "  # bloc dans un contexte inline : jamais collé au voisin

        if child.name in ("b", "strong", "i", "em", "sup"):
            core = inner.strip()
            lead = " " if inner[:1].isspace() else ""
            trail = " " if inner[-1:].isspace() else ""
            mark = {"b": "**{}**", "strong": "**{}**", "i": "*{}*", "em": "*{}*", "sup": "^{}"}[child.name]
            parts.append(lead + mark.format(core) + trail)
        else:
            # span, a, cite, abbr, etc. → texte inline direct
            parts.append(inner)

    return "".join(parts)


def _is_text(node: NavigableString) -> bool:
    """Texte du document (exclut commentaires, CDATA de script, déclarations)."""
    return type(node) is NavigableString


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
                if _is_text(child):
                    out.append(str(child))
            elif isinstance(child, Tag):
                sep = child.name in _BLOCK_TAGS or child.name == "br"
                if sep:
                    out.append(" ")
                walk(child)
                if sep:
                    out.append(" ")

    walk(tag)
    return _WS_RE.sub(" ", "".join(out)).strip()


_WS_RE = re.compile(r"[ \t\r\n\f\v]+")  # pas l'espace insécable, gardé tel quel


def _block_text(tag: Tag) -> str:
    """Extrait le texte bloc d'un élément (paragraphes séparés par des sauts de ligne)."""
    parts: list[str] = []
    _walk(tag, parts)
    return "\n".join(parts)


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


def _walk_list(tag: Tag, parts: list[str], ordered: bool, depth: int = 0) -> None:
    """Parcourt une liste HTML et génère du Markdown.

    Un `<li>` garde son propre texte même s'il contient une sous-liste (« 3. Les frais…,
    c'est-à-dire : » puis ses tirets) ; le texte ou les éléments placés directement dans la
    liste hors `<li>` sont gardés aussi : rien n'est perdu.
    """
    indent = "  " * depth
    counter = 0
    for child in tag.children:
        if isinstance(child, NavigableString):
            text = str(child).strip() if _is_text(child) else ""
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
        prefix = f"{indent}{counter}." if ordered else f"{indent}-"
        if text:
            parts.append(f"{prefix} {text}")
        for sub in subs:
            _walk_list(sub, parts, ordered=(sub.name == "ol"), depth=depth + 1)


# --- Table des matières (UID hiérarchiques) + extraction par section ---

@dataclass
class HeadingNode:
    """Un noeud de table des matières avec UID hiérarchique."""
    uid: str
    title: str
    level: int  # 1..6
    children: list[HeadingNode] = field(default_factory=list)
    parent: HeadingNode | None = field(default=None, repr=False)

    @property
    def breadcrumb(self) -> str:
        """Chaîne 'Parent > Enfant > Petit-enfant'."""
        chain: list[str] = []
        node: HeadingNode | None = self
        while node is not None:
            chain.append(node.title)
            node = node.parent
        return " > ".join(reversed(chain))


def build_toc(html: str) -> tuple[list[HeadingNode], dict[str, HeadingNode]]:
    """
    Construit l'arbre des titres avec UID hiérarchiques (s1, s1.1, s2, ...).

    Pour chaque h1..h6 rencontré dans l'ordre du document, l'attache au plus
    récent ancêtre de niveau strictement inférieur. Tolère les sauts de niveau
    (ex : h1 suivi directement de h3).

    Retourne (racines, index uid → noeud).
    """
    soup = _clean_soup(html)
    body = soup.find("body") or soup
    headings = body.find_all(["h1", "h2", "h3", "h4", "h5", "h6"])

    roots: list[HeadingNode] = []
    by_uid: dict[str, HeadingNode] = {}
    stack: list[HeadingNode] = []

    for tag in headings:
        title = flat_text(tag)
        if not title:
            continue
        level = int(tag.name[1])

        while stack and stack[-1].level >= level:
            stack.pop()

        parent = stack[-1] if stack else None
        siblings = parent.children if parent else roots
        index = len(siblings) + 1
        uid = f"{parent.uid}.{index}" if parent else f"s{index}"

        node = HeadingNode(uid=uid, title=title, level=level, parent=parent)
        siblings.append(node)
        by_uid[uid] = node
        stack.append(node)

    return roots, by_uid


def _flatten_toc(roots: list[HeadingNode]) -> list[HeadingNode]:
    """Aplatit l'arbre dans l'ordre du document."""
    flat: list[HeadingNode] = []
    def _walk(nodes: list[HeadingNode]) -> None:
        for n in nodes:
            flat.append(n)
            _walk(n.children)
    _walk(roots)
    return flat


_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+\S")


def _heading_line_indices(markdown_lines: list[str]) -> list[tuple[int, int]]:
    """Indices et niveaux des lignes de titre dans le markdown rendu."""
    out: list[tuple[int, int]] = []
    for i, line in enumerate(markdown_lines):
        m = _HEADING_LINE_RE.match(line)
        if m:
            out.append((i, len(m.group(1))))
    return out


def _split_markdown_by_uid(
    markdown: str,
    roots: list[HeadingNode],
) -> dict[str, str]:
    """Découpe le markdown rendu en sous-arbres par UID.

    Le rendu HTML→Markdown parcourt le DOM dans l'ordre du document, donc la
    séquence des lignes de titre dans le markdown correspond à `_flatten_toc`.
    """
    flat = _flatten_toc(roots)
    if not flat:
        return {}

    lines = markdown.split("\n")
    heading_lines = _heading_line_indices(lines)

    if len(heading_lines) != len(flat):
        # Désaccord (ex : titre filtré côté rendu) — pas de découpage fiable.
        return {n.uid: "" for n in flat}

    result: dict[str, str] = {}
    for idx, node in enumerate(flat):
        start_line, _level = heading_lines[idx]
        end_line = len(lines)
        for j in range(idx + 1, len(flat)):
            if flat[j].level <= node.level:
                end_line = heading_lines[j][0]
                break
        result[node.uid] = "\n".join(lines[start_line:end_line]).rstrip()
    return result


def toc_to_dict(
    roots: list[HeadingNode],
    full_markdown: str,
    *,
    doc_id: str = "",
    title: str = "",
) -> dict:
    """Sérialise la ToC au format JSON documenté (uid, title, chars, children)."""
    sliced = _split_markdown_by_uid(full_markdown, roots)

    def _node_dict(n: HeadingNode) -> dict:
        d: dict = {
            "uid": n.uid,
            "title": n.title,
            "chars": len(sliced.get(n.uid, "")),
        }
        if n.children:
            d["children"] = [_node_dict(c) for c in n.children]
        return d

    return {
        "doc_id": doc_id,
        "title": title or (roots[0].title if roots else ""),
        "char_count_total": len(full_markdown),
        "sections": [_node_dict(n) for n in roots],
    }


def extract_sections(
    full_markdown: str,
    uids: list[str],
    roots: list[HeadingNode],
    by_uid: dict[str, HeadingNode],
) -> str:
    """Retourne le markdown des sous-arbres demandés, préfixés d'un breadcrumb.

    UIDs inconnus produisent un commentaire `<!-- {uid} not found -->`
    sans interrompre la collecte.
    """
    sliced = _split_markdown_by_uid(full_markdown, roots)
    parts: list[str] = []
    for uid in uids:
        node = by_uid.get(uid)
        if node is None:
            parts.append(f"<!-- {uid} not found -->")
            continue
        body = sliced.get(uid, "").strip()
        parts.append(f"<!-- {uid} — {node.breadcrumb} -->\n{body}")
    return "\n\n---\n\n".join(parts)


# --- Fascicules JurisClasseur : paragraphes numérotés (§) et dates ---

# Un paragraphe de fascicule est rendu en début de ligne « § 16 Diversité des sanctions… »
# (`<span class="pnum">§ 16 </span>` dans le HTML de Lexis). Les blocs « Mise à jour » propres
# à un paragraphe sont des titres « ## § 16Exercice du pouvoir… » placés après lui.
_PNUM_RE = re.compile(r"^(#{1,6}\s+)?§\s*(\d+)(?!\d)")
_MAX_PARAGRAPHS = 40


def parse_paragraph_spec(spec: str) -> list[int]:
    """« 16 », « 16-18 », « 16, 22, 30-31 » → numéros triés (au plus 40). ValueError si illisible."""
    out: set[int] = set()
    spec = re.sub(r"\s*(?:-|–|\bà\b)\s*", "-", (spec or "").replace("§", " ").strip())
    for part in re.split(r"[,;\s]+", spec):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:[-–à](\d+))?", part)
        if not m:
            raise ValueError(f"Paragraphe illisible : « {part} » (ex. « 16 », « 16-18 », « 16,22 »).")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if b < a:
            a, b = b, a
        out.update(range(a, min(b, a + _MAX_PARAGRAPHS) + 1))
    if not out:
        raise ValueError("Indiquez au moins un numéro de paragraphe (ex. « 16 » ou « 16-18 »).")
    return sorted(out)[:_MAX_PARAGRAPHS]


def extract_paragraphs(full_markdown: str, numbers: list[int]) -> str:
    """Markdown des paragraphes « § n » demandés (avec leurs blocs de mise à jour).

    Un paragraphe court de sa ligne « § n » jusqu'au prochain « § m » ou au prochain titre
    qui n'est pas un bloc de mise à jour de ce même paragraphe. Chaque groupe est précédé
    du dernier titre de section rencontré. Numéros absents : `<!-- § n not found -->`.
    """
    wanted = set(numbers)
    blocks: dict[int, list[str]] = {}
    heading = ""
    current: int | None = None
    for line in full_markdown.split("\n"):
        m = _PNUM_RE.match(line)
        if m:
            current = int(m.group(2))
            if current in wanted and current not in blocks:
                blocks[current] = [f"<!-- § {current}" + (f" — {heading}" if heading else "") + " -->"]
        elif _HEADING_LINE_RE.match(line):
            current = None
            heading = line.lstrip("#").strip()
        if current in wanted:
            blocks[current].append(line)
    parts = []
    for n in sorted(wanted):
        parts.append("\n".join(blocks[n]).rstrip() if n in blocks else f"<!-- § {n} not found -->")
    return "\n\n---\n\n".join(parts)


_HIERLEV_RE = re.compile(r'<meta\s+name="hierlev"\s+content="([^"]*)"')
_FASC_TITLE_RE = re.compile(r"(Fasc\.\s*[^\s:]+\s*:\s*\S.*)$", re.S)


def fascicule_title(html: str) -> str:
    """Titre d'un fascicule JurisClasseur (« Fasc. 18-40 : Droit disciplinaire »), lu dans la
    méta `hierlev` (« JurisClasseur Travail TraitéFasc. 18-40 : Droit disciplinaire ») ; "" sinon.

    Le premier titre du corps est souvent « Points-clés » : il ne nomme pas le document.
    """
    import html as html_mod

    m = _HIERLEV_RE.search(html)
    if not m:
        return ""
    t = _FASC_TITLE_RE.search(html_mod.unescape(m.group(1)))
    return _WS_RE.sub(" ", t.group(1)).strip() if t else ""


_DATE_FR = r"(\d{1,2}(?:er)?\s+[^\W\d_]+\s+\d{4})"


def fascicule_info(full_markdown: str) -> dict:
    """Dates (première publication, dernière mise à jour), plage des § et § mis à jour d'un fascicule.

    Lues dans l'en-tête rendu (« Première publication : 15 février 2023 Dernière mise à jour :
    18 février 2026 », « Mise à jour du … - § 16 … »). Clés absentes si l'information manque.
    """
    info: dict = {}
    head = full_markdown[:6000]
    for key, label in (("premiere_publication", "Première publication"),
                       ("derniere_mise_a_jour", "Dernière mise à jour")):
        m = re.search(label + r"\s*:\s*" + _DATE_FR, head)
        if m:
            info[key] = m.group(1)
    nums = [int(m.group(2)) for line in full_markdown.split("\n")
            if (m := _PNUM_RE.match(line)) and not m.group(1)]
    if nums:
        info["paragraphes"] = f"§ {min(nums)} à § {max(nums)}"
    updated = sorted({int(n) for n in re.findall(r"^Mise à jour du [^\n]*? - §\s*(\d+)", full_markdown, re.M)})
    if updated:
        info["paragraphes_mis_a_jour"] = updated
    return info


# --- Rendu Markdown des tableaux ---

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
