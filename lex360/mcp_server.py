"""Point d'entrée du serveur MCP (commande `lex360-mcp`, `entry_point` de manifest.json).

Transport : stdio uniquement. Jeton : variable d'environnement LEX_TOKEN. Le serveur lui-même
est dans lex360/server/.
"""

from __future__ import annotations

import lex360.server.tools  # noqa: F401  (enregistre les outils)
from lex360 import update_check
from lex360.server.app import mcp


def main() -> None:
    """Lance le serveur MCP en mode stdio."""
    update_check.start()  # thread démon : le résultat est prêt avant le premier appel d'outil
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
