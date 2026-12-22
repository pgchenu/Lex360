"""Plan paresseux d'un code (niveau par niveau) ou d'un texte non codifié (`plan_texte`)."""

from __future__ import annotations

from lex360.legis.fetch import fetch_html
from lex360.legis.ids import require_id
from lex360.legis.resolution import Resolution, failure_message, resolve
from lex360.legis.tree import code_tree
from lex360.legis.uncodified import split_articles
from lex360.models import LegisTarget

_MAX_CHARS = 7000


def plan(client, *, code="", id="", noeud="", profondeur=1, cap=120) -> str:
    """Implémentation de `plan_texte` : codes (arbre élagué) ou textes non codifiés (titres)."""
    depth = max(1, min(int(profondeur or 1), 4))
    noeud = require_id(noeud) if noeud.strip() else ""
    res = resolve(client, code=code, id=id) if (code or id) else Resolution(message="Précisez `code` (libellé) ou `id`.")
    if not res.target:
        return failure_message(res)
    t = res.target
    if t.kind == "texte":
        return _uncodified_plan(client, t, cap)
    if t.kind not in ("code", "article", "section") or not t.toc:
        return "Cet identifiant n'a pas d'arborescence. Passez un `code` (voir `lister_codes`) ou l'id d'un texte `LG_FULLTNC-…`."
    return _code_plan(client, t, noeud, depth, cap)


def _uncodified_plan(client, t: LegisTarget, cap: int) -> str:
    arts, outline = split_articles(fetch_html(client, t.id))
    head = f"## Plan — {t.label}\n`{t.id}` — {len(arts)} article(s). Lire : `lire_texte_legal(id=\"{t.id}\", article=\"…\")`.\n"
    return head + ("\n".join(outline[:cap]) or "Aucun intertitre : articles " + ", ".join(list(arts)[:60]))


def _code_plan(client, t: LegisTarget, noeud: str, depth: int, cap: int) -> str:
    nodes = code_tree(client, t.toc or "").get("root") or []
    title = t.label
    if not nodes:
        return f"Plan indisponible pour « {t.label} » (arbre vide côté Lexis)."
    if noeud:
        node = _find_node(nodes, noeud)
        if not node:
            return f"Nœud « {noeud} » introuvable dans {t.label}. Repartez de `plan_texte(code=\"{t.label}\")`."
        nodes = node.get("children") or []
        title = f"{t.label} › {_node_label(node)}"
    lines: list[str] = []
    _walk(nodes, 0, depth, cap, lines)
    return (f"## Plan — {title}\n_Descendre : `plan_texte(code=\"{t.label}\", noeud=\"<id>\")` ; "
            f"lire un article : `lire_texte_legal(id=\"<id article>\")`._\n" + "\n".join(lines))


def _walk(nodes: list[dict], level: int, depth: int, cap: int, lines: list[str]) -> bool:
    """Ajoute à `lines` les nœuds sur `depth` niveaux ; False si le plan a été tronqué."""
    for n in nodes:
        if len(lines) >= cap or sum(len(x) for x in lines) > _MAX_CHARS:
            lines.append("… (tronqué : précisez `noeud=<id>` d'une sous-section pour descendre)")
            return False
        kids = n.get("children") or []
        nid = n.get("doc_id_stable") or ""
        label = (n.get("title") or "").strip() if nid.startswith("LG_SLD-LEGIARTI") else _node_label(n)
        more = f" — {len(kids)} sous-éléments" if kids and level + 1 >= depth else ""
        lines.append(f"{'  ' * level}- {label} `{nid}`{more}")
        if kids and level + 1 < depth and not _walk(kids, level + 1, depth, cap, lines):
            return False
    return True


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
