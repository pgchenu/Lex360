"""Recherche plein texte de l'outil `rechercher` : types de document, filtre par collection."""

from __future__ import annotations

import re

from lex360.client import Lex360Client
from lex360.legis.normalize import norm
from lex360.server.format_search import collection_counts, format_search_results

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
    sort = "SCORE" if tri == "pertinence" else "DOCUMENT_DATE"
    collection = collection.strip()
    if collection and not type_doc:
        type_doc = "DOCTRINE"
    filters = None
    if type_doc:
        filters = [{"name": "typeDoc", "values": [type_doc]}]
    if not collection:
        response = client.search(requete, filters=filters, sort=sort, size=limite)
        return format_search_results(response)
    response = client.search(requete, filters=filters, sort=sort, size=max(limite, COLLECTION_POOL))
    seen = response.data.hits
    if not seen:
        return format_search_results(response)
    kept = [h for h in seen if _in_collection(h, collection)]
    response.data.hits = kept[:limite]
    header = (f"**{len(kept)} résultat(s) de la collection « {collection} »** parmi les {len(seen)} premiers "
              f"examinés (sur {response.data.total}) — filtre local")
    if not kept:
        found = collection_counts(seen)
        return header + ".\n" + ("Collections présentes : " + " ; ".join(f"{k} ({n})" for k, n in found[:8])
                                 if found else "Aucune collection JurisClasseur dans ces résultats.")
    return format_search_results(response, header=header)
