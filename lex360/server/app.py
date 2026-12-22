"""Instance FastMCP : les outils et le prompt s'y enregistrent."""

from __future__ import annotations

import time
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import Tool
from pydantic import ValidationError

from lex360.server.arguments import invalid_arguments

from lex360.server.stdio import serve_stdio

STARTED = time.time()  # affiché par `diagnostic` (redémarrage après un nouveau jeton ?)


class StrictFastMCP(FastMCP):
    """FastMCP qui refuse un argument inconnu, au lieu de l'ignorer.

    Ignoré, un `date` mal orthographié rendrait la version actuelle d'un article comme si c'était
    celle demandée. Un client légitime n'envoie que les paramètres déclarés (ses propres
    métadonnées passent par `_meta`, hors des arguments), et l'erreur permet à l'agent de corriger.
    """

    async def list_tools(self) -> list[Tool]:
        return [t.model_copy(update={"inputSchema": {**t.inputSchema, "additionalProperties": False}})
                for t in await super().list_tools()]

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        for tool in await super().list_tools():
            if tool.name == name:
                _check_arguments(name, arguments, list(tool.inputSchema["properties"]))
        try:
            return await super().call_tool(name, arguments)
        except ToolError as e:  # le corps des outils ne lève rien : seul le schéma refuse ici
            if isinstance(e.__cause__, ValidationError):
                raise ToolError(invalid_arguments(name, e.__cause__)) from e
            raise

    async def run_stdio_async(self) -> None:
        """Une annulation qui croise une réponse n'arrête pas le serveur (voir `server/stdio.py`)."""
        await serve_stdio(self._mcp_server)


def _check_arguments(tool: str, arguments: dict[str, Any], accepted: list[str]) -> None:
    unknown = [f"`{a}`" for a in arguments if a not in accepted]
    if unknown:
        raise ToolError(f"Paramètre inconnu de `{tool}` : {', '.join(unknown)}. L'outil n'a pas été exécuté. "
                        f"Paramètres acceptés : {', '.join(f'`{a}`' for a in accepted)}.")


mcp = StrictFastMCP(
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
