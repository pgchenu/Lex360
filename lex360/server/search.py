"""Recherche plein texte de l'outil `rechercher` : types de document, filtre par collection."""

from __future__ import annotations

import re

from lex360.client import Lex360Client
from lex360.exceptions import UserInputError
from lex360.legis.normalize import norm
from lex360.notices import prepend
from lex360.server.format_search import (
    collection_counts,
    collections_line,
    format_search_results,
    missing_results_notice,
)
from lex360.wording import counted, first_shown

_JCL_PREFIX = re.compile(r"^(juris[\s-]?classeur|jcl)\b\.?\s*")
# Résultats examinés pour le filtre `collection` (filtre local : l'API n'a pas de filtre
# documenté par code de publication d'encyclopédie, voir docs/api-lexis360.md).
COLLECTION_POOL = 50


def _collection_key(s: str) -> str:
    return _JCL_PREFIX.sub("", norm(s or "")).strip()


def _in_collection(hit, wanted: str) -> bool:
    """Vrai si le résultat appartient à la collection demandée : code exact (ENOI_…) ou
    libellé contenant la saisie (sans accents ni préfixe « JurisClasseur » / « JCl. »)."""
    enc = hit.source.encyclo or {}
    code, label = str(enc.get("codePublication") or ""), str(enc.get("codePublicationLabel") or "")
    if not (code or label):
        return False
    if wanted.strip().upper() == code.upper():
        return True
    key = _collection_key(wanted)
    return bool(key) and key in _collection_key(label)


def find_decision(client: Lex360Client, numero: str, *, strict: bool, limite: int) -> str:
    """Corps de `rechercher_decision`. Le tri par numéro est local : au-delà des résultats examinés,
    le nombre de décisions n'est qu'un minimum, et une absence n'est pas prouvée."""
    if not re.search(r"\d", numero):
        raise UserInputError(f"« {numero} » n'est pas un numéro de décision. Exemples : 22-84.760, 2025-017611, 19/01466.")
    response = client.search_by_number(numero, strict=strict, size=limite)
    return prepend([missing_results_notice(response.data)], _format_decisions(response))


def _format_decisions(response) -> str:
    data = response.data
    if data.examined_first is None:
        return format_search_results(response)
    if not data.hits:
        return (f"Aucune décision portant ce numéro parmi les {data.examined_first} premiers résultats de Lexis, qui en a d'autres. "
                "Vérifiez le numéro, ou voyez aussi les décisions qui le citent avec `strict=False`.")
    return format_search_results(response, header=(
        f"**Au moins {counted(data.total, 'résultat')}** ({first_shown(len(data.hits))}) : décisions portant ce numéro parmi "
        f"les {data.examined_first} premiers résultats de Lexis, qui en a d'autres"))


def search_documents(
    client: Lex360Client,
    requete: str,
    type_doc: str = "",
    limite: int = 10,
    tri: str = "pertinence",
    collection: str = "",
) -> str:
    """Corps de `rechercher`.

    `collection` : filtre local (après la requête) sur la collection JurisClasseur ; implique
    type_doc=DOCTRINE si aucun type n'est donné. Les COLLECTION_POOL premiers résultats sont examinés.
    """
    if not requete.strip():
        raise UserInputError("`requete` est vide : donnez au moins un mot à chercher.")
    sort = "SCORE" if tri == "pertinence" else "DOCUMENT_DATE"
    collection = collection.strip()
    if collection and not type_doc:
        type_doc = "DOCTRINE"
    filters = None
    if type_doc:
        filters = [{"name": "typeDoc", "values": [type_doc]}]
    response = client.search(requete, filters=filters, sort=sort, size=max(limite, COLLECTION_POOL) if collection else limite)
    text = _format_collection(response, collection, limite) if collection and response.data.hits else format_search_results(response)
    return prepend([missing_results_notice(response.data)], text)


def _format_collection(response, collection: str, limite: int) -> str:
    """Résultats de la collection demandée ; à défaut, les collections présentes."""
    data, seen = response.data, response.data.hits
    kept = [h for h in seen if _in_collection(h, collection)]
    data.hits = kept[:limite]
    shown = f" ({first_shown(limite)})" if len(kept) > limite else ""
    of_type = "" if data.examined is None else " du type demandé"
    header = (f"**{counted(len(kept), 'résultat')} de la collection « {collection} »**{shown} parmi les {len(seen)} premiers{of_type} "
              f"examinés (sur {data.total}{', tous types confondus' if of_type else ''}) — filtre local")
    if not kept:
        found = collection_counts(seen)
        return header + ".\n" + (f"Collections présentes : {collections_line(found, 8)}"
                                 if found else "Aucune collection JurisClasseur dans ces résultats.")
    return format_search_results(response, header=header, known=len(kept))
