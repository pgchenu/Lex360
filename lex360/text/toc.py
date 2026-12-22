"""Table des matières : arbre des titres à identifiants `s1.2`, extraction de sections.

Tout part du Markdown rendu, jamais du HTML : un titre du plan est une ligne de titre du texte,
et une section va de cette ligne au titre suivant de même niveau ou de niveau supérieur. (Compter
les titres du HTML d'un côté et ceux du rendu de l'autre donnait des sections vides dès qu'un
titre en contenait un autre, comme dans tous les articles de revue.)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from lex360.notices import anomaly, prepend
from lex360.wording import agree

HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+\S")


@dataclass
class HeadingNode:
    """Un noeud de table des matières avec UID hiérarchique."""
    uid: str
    title: str
    level: int  # 1..6
    text: str = field(default="", repr=False)  # Markdown de la section, titre et descendants compris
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

    @property
    def title_only(self) -> bool:
        """Vrai si la section ne contient que des titres."""
        return all(HEADING_LINE_RE.match(line) for line in self.text.split("\n") if line.strip())


def build_toc(markdown: str) -> tuple[list[HeadingNode], dict[str, HeadingNode]]:
    """
    Construit l'arbre des titres avec UID hiérarchiques (s1, s1.1, s2, ...).

    Pour chaque titre rencontré dans l'ordre du document, l'attache au plus
    récent ancêtre de niveau strictement inférieur. Tolère les sauts de niveau
    (ex : h1 suivi directement de h3).

    Retourne (racines, index uid → noeud, dans l'ordre du document).
    """
    lines = markdown.split("\n")
    headings = [(i, len(m.group(1))) for i, line in enumerate(lines) if (m := HEADING_LINE_RE.match(line))]

    roots: list[HeadingNode] = []
    by_uid: dict[str, HeadingNode] = {}
    stack: list[HeadingNode] = []

    for n, (start, level) in enumerate(headings):
        while stack and stack[-1].level >= level:
            stack.pop()

        parent = stack[-1] if stack else None
        siblings = parent.children if parent else roots
        index = len(siblings) + 1
        uid = f"{parent.uid}.{index}" if parent else f"s{index}"
        end = next((i for i, other in headings[n + 1:] if other <= level), len(lines))

        node = HeadingNode(uid=uid, title=lines[start][level:].strip(), level=level, parent=parent,
                           text="\n".join(lines[start:end]).rstrip())
        siblings.append(node)
        by_uid[uid] = node
        stack.append(node)

    return roots, by_uid


def toc_to_dict(
    roots: list[HeadingNode],
    full_markdown: str,
    *,
    doc_id: str = "",
    title: str = "",
) -> dict:
    """Sérialise la ToC au format JSON documenté (uid, title, chars, children)."""
    def _node_dict(n: HeadingNode) -> dict:
        d: dict = {"uid": n.uid, "title": n.title, "chars": len(n.text)}
        if n.children:
            d["children"] = [_node_dict(c) for c in n.children]
        return d

    return {
        "doc_id": doc_id,
        "title": title or (roots[0].title if roots else ""),
        "char_count_total": len(full_markdown),
        "sections": [_node_dict(n) for n in roots],
    }


def extract_sections(uids: list[str], by_uid: dict[str, HeadingNode]) -> str:
    """Retourne le markdown des sous-arbres demandés, préfixés d'un breadcrumb.

    Un avis en tête signale les sections introuvables (à leur place : `<!-- {uid} not found -->`)
    et celles qui n'ont aucun texte.
    """
    parts: list[str] = []
    missing: list[str] = []
    empty: list[str] = []
    for uid in uids:
        node = by_uid.get(uid)
        if node is None:
            missing.append(uid)
            parts.append(f"<!-- {uid} not found -->")
            continue
        if node.title_only:
            empty.append(uid)
        parts.append(f"<!-- {uid} — {node.breadcrumb} -->\n{node.text}")
    return prepend([
        anomaly(f"{agree(len(missing), 'section introuvable')} dans ce document : {', '.join(missing)}. "
                "Reprenez les `uid` de la table des matières (appel sans `sections`).") if missing else "",
        _empty_sections_notice(empty, by_uid),
    ], "\n\n---\n\n".join(parts))


def _empty_sections_notice(empty: list[str], by_uid: dict[str, HeadingNode]) -> str:
    """Avis pour les sections réduites à leur titre.

    Une fiche pratique ou un article de revue met tous ses titres au même niveau : un titre suivi
    d'un autre y annonce d'ordinaire des sous-parties, sans que rien ne manque. Le texte est alors
    seulement indiqué ; l'anomalie est réservée aux plans hiérarchisés et à la fin du document."""
    if not empty:
        return ""
    order = list(by_uid)
    after = order[order.index(empty[-1]) + 1:][:1]
    if after and len({node.level for node in by_uid.values()}) == 1:
        return f"_Titre seul : {', '.join(empty)}. Le plan de ce document n'est pas hiérarchisé : le texte suit, à partir de {after[0]}._"
    return anomaly(f"{agree(len(empty), 'section')} sans texte sous {'leur' if len(empty) > 1 else 'son'} titre : {', '.join(empty)}."
                   + (f" Le texte se trouve peut-être dans la section suivante ({after[0]})." if after else ""))
