"""Diagnostic de Lex360 : version, certificats, jeton, test de connexion, journal, cache.

Une seule implémentation pour l'outil MCP `diagnostic` (Claude Desktop, où la ligne de
commande est inaccessible) et la commande `lex360 diagnostic` :

- `facts` et `connection_test` rassemblent des données structurées ;
- `findings` en tire des constats (causes probables, action à faire) ;
- `report` produit le rapport Markdown (français, compact) ;
- `actions` enchaîne le tout (`run`) et vide cache ou journal (`maintenance`).

Le rapport est fait pour être transmis au développeur : il ne contient JAMAIS le jeton (ni
ses claims, seulement un condensat court du compte), aucun identifiant de document, aucune
requête, aucune URL de document, et le dossier personnel est remplacé par `~`.
"""

from lex360.diagnostic.actions import collect, maintenance, run
from lex360.diagnostic.labels import home
from lex360.diagnostic.report import render

__all__ = ["collect", "home", "maintenance", "render", "run"]
