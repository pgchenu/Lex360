"""Serveur MCP de Lex360 (Model Context Protocol, transport stdio).

    app          instance FastMCP et ses instructions
    session      client Lexis 360 partagé par les outils
    tooling      décorateur `tool` : fil d'exécution, limiteur, erreurs, avis
    errors       messages d'erreur des outils
    guide        contenu de l'outil `guide` (le prompt long est dans lex360/data/guide.md)
    search       outil `rechercher` : types de document, filtre par collection
    format_*     mise en forme Markdown des réponses
    tools/       un module par famille d'outils ; les importer les enregistre

Point d'entrée : lex360/mcp_server.py.
"""
