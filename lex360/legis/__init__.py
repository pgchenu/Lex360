"""Législation et réglementation françaises via Lexis 360.

Résolution de références structurées (code + article, nature + numéro, NOR, id),
lecture d'articles et de textes avec annotations LexisNexis, plan paresseux,
décisions et doctrine citantes. Tout passe par `client.transport` (JSON/SSE) et
n'utilise JAMAIS `/api/navigation/links` pour l'essentiel : cet endpoint
(graphe interne de Lexis) échoue de façon déterministe sur les articles très cités.

Les fonctions publiques retournent du Markdown compact (français) destiné à un LLM.

Par où passe un appel :

    resolution  référence -> document (s'appuie sur reference, codes, ids, search, cards)
    reading     lire_texte_legal  (article, annotations, versions, uncodified, fetch)
    outline     plan_texte        (tree, uncodified)
    citing      jurisprudence_citant, doctrine_liee
    links_graph garde-fou de /links, anciennes versions tirées du graphe
"""

from lex360.legis.citing import citing_decisions, related_doctrine
from lex360.legis.codes import format_codes
from lex360.legis.ids import require_id
from lex360.legis.links_graph import guard_links
from lex360.legis.outline import plan
from lex360.legis.reading import read_legal
from lex360.legis.resolution import format_candidates, resolve

__all__ = [
    "citing_decisions",
    "format_candidates",
    "format_codes",
    "guard_links",
    "plan",
    "read_legal",
    "related_doctrine",
    "require_id",
    "resolve",
]
