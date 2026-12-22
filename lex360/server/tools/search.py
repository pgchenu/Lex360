"""Outils de recherche : plein texte et numéro de décision."""

from typing import Annotated, Literal

from pydantic import Field

from lex360.search import resolve_typedoc
from lex360.server import session
from lex360.server.errors import handle_error
from lex360.server.format_search import format_search_results
from lex360.server.search import search_documents
from lex360.server.tooling import tool


@tool(
    title="Rechercher dans Lexis 360",
    description=(
        "Recherche full-text dans Lexis 360. Retourne titre, type, date et doc_id. "
        "Utilisez type_doc pour filtrer : DOCTRINE, JURISPRUDENCE, REVUES, FICHES_PRATIQUES, "
        "CODES (articles de codes), LEGISLATION_FRANCAISE (lois, décrets, arrêtés…), JORF (Journal officiel brut), "
        "CONVENTION_COLLECTIVE. Tri par 'pertinence' (défaut) ou 'date'. "
        "Exemples : rechercher(\"licenciement économique\", type_doc=\"DOCTRINE\") ; "
        "rechercher(\"IDCC 1486\", type_doc=\"CONVENTION_COLLECTIVE\"). "
        "Question de fond : commencez par type_doc=\"DOCTRINE\" pour trouver le fascicule JurisClasseur ; chaque "
        "résultat de doctrine donne sa collection, son n° de fascicule, ses auteurs et sa date (« publié le » ou « mis à jour le »). "
        "`collection` (ex. \"Travail Traité\", \"JCl. Civil Code\" ou un code ENOI_…) ne garde que cette collection "
        "(filtre local sur les 50 premiers résultats). "
        "Pour lire un article de code ou un texte de loi déjà identifié, préférez lire_texte_legal (pas de recherche préalable)."
    ),
)
def rechercher(
    requete: str,
    type_doc: str = "",
    limite: Annotated[int, Field(ge=1, le=50, description="Nombre de résultats (1 à 50).")] = 10,
    tri: Literal["pertinence", "date"] = "pertinence",
    collection: Annotated[str, Field(description="Collection JurisClasseur (libellé, même partiel, ou code ENOI_…) ; implique type_doc=DOCTRINE.")] = "",
) -> str:
    """Recherche full-text sur Lexis 360."""
    try:
        return search_documents(session.get_client(), requete, type_doc=type_doc, limite=limite, tri=tri,
                                collection=collection)
    except Exception as e:  # ici, et non dans `tool` : le conseil de repli dépend du type cherché
        return handle_error(e, doctrine=bool(collection.strip()) or resolve_typedoc(type_doc).api == "DOCTRINE")


@tool(
    title="Rechercher une décision par numéro",
    description=(
        "Recherche une décision de justice par numéro : pourvoi (22-84.760), "
        "JurisData (2025-017611), RG (19/01466). "
        "strict=True ne retourne que les décisions portant ce numéro."
    ),
)
def rechercher_decision(numero: str, strict: bool = True) -> str:
    """Recherche par numéro de décision."""
    return format_search_results(session.get_client().search_by_number(numero, strict=strict))
