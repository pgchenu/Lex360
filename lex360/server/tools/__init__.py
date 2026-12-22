"""Outils MCP : importer ces modules les enregistre auprès du serveur."""

# L'ordre des imports est celui de la liste d'outils montrée aux clients MCP : ne pas le trier.
# isort: off
from lex360.server.tools import guide, legislation, search, documents, support

__all__ = ["documents", "guide", "legislation", "search", "support"]
