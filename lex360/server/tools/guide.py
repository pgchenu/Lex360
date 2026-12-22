"""Outil `guide` et prompt `guide_lexis360`."""

from lex360.server.app import mcp
from lex360.server.guide import build_guide, prompt
from lex360.server.tooling import tool


@tool(
    always_notice=True,
    network=False,
    title="Guide de Lexis 360",
    description=(
        "Recommande les outils Lexis 360 selon le contexte juridique et liste les codes disponibles. "
        "À appeler en premier. Sans argument, retourne un panorama général des outils. Méthode par "
        "défaut pour une question de fond : fascicule JurisClasseur d'abord, puis textes en vigueur, "
        "jurisprudence, revues."
    ),
)
def guide(contexte_juridique: str = "") -> str:
    """Recommande les outils selon le besoin juridique."""
    return build_guide(contexte_juridique)


@mcp.prompt(
    name="guide_lexis360",
    description=(
        "Guide d'orientation Lexis 360 : pourquoi mobiliser cette source, "
        "ce qu'elle apporte, et comment l'interroger sans hallucination. "
        "À invoquer en début de session juridique."
    ),
)
def guide_lexis360() -> str:
    """Message d'orientation injecté par l'utilisateur via le client MCP."""
    return prompt()
