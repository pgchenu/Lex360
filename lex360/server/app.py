"""Instance FastMCP : les outils et le prompt s'y enregistrent."""

from __future__ import annotations

import time

from mcp.server.fastmcp import FastMCP

STARTED = time.time()  # affiché par `diagnostic` (redémarrage après un nouveau jeton ?)

mcp = FastMCP(
    "lex360",
    instructions=(
        "Serveur Lexis 360 Intelligence — doctrine juridique française (JurisClasseur, revues), "
        "jurisprudence enrichie, codes annotés, législation et réglementation avec annotations "
        "LexisNexis, navigation inter-documents. "
        "Anomalies : si une réponse porte une ligne « ⚠ Anomalie : … », ou vous paraît fausse ou incomplète "
        "(NOTA absente, plan ou section vide, version d'une autre date), dites-le clairement à l'utilisateur, "
        "sans l'ignorer ni la contourner en silence ; vous pouvez proposer `signaler_probleme`. "
        "Pour une question de fond, commencez par la doctrine : "
        "le fascicule JurisClasseur (`rechercher(type_doc=\"DOCTRINE\")` ou `doctrine_liee`), puis "
        "vérifiez les textes en vigueur (`lire_texte_legal`), la jurisprudence et les revues. Pour lire "
        "un article de code ou un texte de loi, appelez directement `lire_texte_legal`. Commencez par "
        "l'outil `guide` pour le panorama. "
        "Lex360 est la source principale ; si Lexis 360 est indisponible, un serveur MCP OpenLégi "
        "(Légifrance) connecté peut servir de repli pour les textes, en le signalant à l'utilisateur. "
        "En cas d'erreurs répétées (jeton, réseau, lenteurs), appelez `diagnostic` ; pour un "
        "problème persistant, proposez `signaler_probleme` (ticket GitHub pré-rempli)."
    ),
)
