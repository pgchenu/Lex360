"""Plan paresseux d'un code (niveau par niveau) ou d'un texte non codifié (`plan_texte`)."""

from __future__ import annotations

from lex360.legis.fetch import fetch_html
from lex360.legis.ids import require_id
from lex360.legis.resolution import failure_message, resolve
from lex360.legis.tree import code_tree
from lex360.legis.uncodified import articles_count, numbering_notes, split_articles
from lex360.models import LegisTarget
from lex360.notices import anomaly, prepend
from lex360.pagination import DEFAULT_CAP, paginate
from lex360.wording import counted, limited

_MAX_DEPTH = 4


def plan(client, *, code="", nature="", numero="", nor="", id="", noeud="", profondeur=1, page=1) -> str:
    """Implémentation de `plan_texte` : codes (arbre élagué) ou textes non codifiés (titres)."""
    depth, limit_note = limited("profondeur", profondeur, _MAX_DEPTH)
    noeud = require_id(noeud) if noeud.strip() else ""
    if not (code or nature or numero or nor or id):
        return "Précisez `code` (libellé), `nature` + `numero`, `nor` ou `id`."
    res = resolve(client, code=code, nature=nature, numero=numero, nor=nor, id=id)
    if not res.target:
        return failure_message(res)
    t = res.target
    if t.kind == "texte":
        text = _uncodified_plan(client, t)
    elif t.kind in ("code", "article", "section") and t.toc:
        text = _code_plan(client, t, noeud, depth)
    else:
        return "Cet identifiant n'a pas d'arborescence. Passez un `code` (voir `lister_codes`) ou l'id d'un texte `LG_FULLTNC-…`."
    return prepend(res.notices, "\n".join(x for x in [paginate(text, DEFAULT_CAP, page), limit_note] if x))


def _uncodified_plan(client, t: LegisTarget) -> str:
    arts, outline = split_articles(fetch_html(client, t.id))
    if not (arts or outline):
        return (anomaly("plan vide : aucun article ni intertitre n'a été repéré dans ce texte.")
                + f"\n\n## {t.label}\nTexte complet : `lire_texte_legal(id=\"{t.id}\")`.")
    head = f"## Plan — {t.label}\n`{t.id}` — {articles_count(arts)}. Lire : `lire_texte_legal(id=\"{t.id}\", article=\"…\")`.\n"
    lines = outline or ["Aucun intertitre : articles " + ", ".join(a.name for a in arts)]
    return head + "\n".join([*lines, *numbering_notes(arts)])


def _code_plan(client, t: LegisTarget, noeud: str, depth: int) -> str:
    nodes = code_tree(client, t.toc or "").get("root") or []
    title = t.label
    if not nodes:
        return anomaly(f"plan indisponible pour « {t.label} » (arbre vide côté Lexis). "
                       "Ses articles restent lisibles avec `lire_texte_legal`.")
    if noeud:
        node = _find_node(nodes, noeud)
        if not node:
            return f"Nœud « {noeud} » introuvable dans {t.label}. Repartez de `plan_texte(code=\"{t.label}\")`."
        nodes = node.get("children") or []
        title = f"{t.label} › {_node_label(node)}"
        if not nodes:
            return _leaf_node(node, title)
    return (f"## Plan — {title}\n_Descendre : `plan_texte(code=\"{t.label}\", noeud=\"<id>\")` ; "
            f"lire un article : `lire_texte_legal(id=\"<id article>\")`._\n" + "\n".join(_node_lines(nodes, 0, depth)))


def _leaf_node(node: dict, title: str) -> str:
    """Nœud sans sous-élément : normal pour un article, pas pour une section."""
    nid = node.get("doc_id_stable") or ""
    if nid.startswith("LG_SLD-LEGIARTI"):
        return f"`{nid}` est un article ({title}) : lisez-le avec `lire_texte_legal(id=\"{nid}\")`."
    return anomaly(f"section vide côté Lexis : {title} n'a aucun sous-élément.")


def _node_lines(nodes: list[dict], level: int, depth: int) -> list[str]:
    """Une ligne par nœud, sur `depth` niveaux ; au dernier, le nombre de sous-éléments non montrés."""
    lines: list[str] = []
    for n in nodes:
        kids = n.get("children") or []
        nid = n.get("doc_id_stable") or ""
        label = (n.get("title") or "").strip() if nid.startswith("LG_SLD-LEGIARTI") else _node_label(n)
        deeper = level + 1 < depth
        lines.append(f"{'  ' * level}- {label} `{nid}`" + (f" — {counted(len(kids), 'sous-élément')}" if kids and not deeper else ""))
        if deeper:
            lines += _node_lines(kids, level + 1, depth)
    return lines


def _find_node(nodes: list[dict], nid: str) -> dict | None:
    for n in nodes:
        if n.get("doc_id_stable") == nid:
            return n
        r = _find_node(n.get("children") or [], nid)
        if r:
            return r
    return None


def _node_label(n: dict) -> str:
    """Titre d'une section, suivi de sa plage d'articles."""
    title = (n.get("title") or "").strip()
    ind = n.get("indice") or []
    if ind and isinstance(ind, list) and len(ind) >= 2 and isinstance(ind[0], dict):
        a = ind[0].get("title", "").replace("Article ", "").strip()
        b = ind[-1].get("title", "").replace("Article ", "").strip()
        return f"{title} [{a} → {b}]"
    return title
