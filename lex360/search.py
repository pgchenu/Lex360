"""Endpoints de recherche /api/recherche/."""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from lex360.models import SearchHit, SearchResponse
from lex360.transport import Transport

_POURVOI_RE = re.compile(r"^(\d{2})-(\d{2})(\d{3})$")  # n° de pourvoi écrit sans son point

# Agrégations par défaut (toutes les facettes)
DEFAULT_AGGREGATIONS = [
    "TYPELITIGES", "CLASSEJURIDICTION", "ANNEE", "THEMATIQUE",
    "CODEPUBLICATIONENCYCLO", "CODEPUBLICATIONJP", "MATIERE", "CODE",
    "TYPEDOC", "NEWSTHEMATIQUE", "PARTIE", "OFFICIALPUBLICATIONS",
    "CRITERESSELECTION", "COMMENTEDBY", "FILTRECONCLUSIONS",
    "SOLUTIONJURIDIQUE", "LEGIREFDE", "LEGIFILTRE",
]


@dataclass(frozen=True)
class TypeDoc:
    """Type de document demandé : filtre envoyé à l'API et, pour un sous-type que ce filtre ne
    distingue pas, seul type de résultat à garder."""
    api: str
    hit_type: str = ""


# Seule table des types de document (outils `rechercher` et `doctrine_liee`, client Python).
# L'enum DocumentType de l'API ne correspond pas aux types affichés dans les résultats, qui
# provoquent une erreur 500 s'ils sont envoyés comme filtre : le filtre « DOCTRINE » ramène des
# « DOCTRINE_FASCICULE » et des « DOCTRINE_SYNTHESE », « REVUES » des « DOCTRINE_REVUE ».
# Un type absent d'ici est transmis tel quel : JURISPRUDENCE, REVUES, DOCTRINE, FORMULE,
# FICHES_PRATIQUES, PUBLICATION_OFFICIELLE, ACTUALITIES, CODES, LEGISLATION_FRANCAISE, JORF,
# CONVENTION_COLLECTIVE, JURISPRUDENCE_COURCASSATION, JURISPRUDENCE_COUAPPEL.
_FASCICULE = TypeDoc("DOCTRINE", "DOCTRINE_FASCICULE")
_SYNTHESE = TypeDoc("DOCTRINE", "DOCTRINE_SYNTHESE")
TYPEDOC_ALIASES: dict[str, TypeDoc] = {
    "DOCTRINE_FASCICULE": _FASCICULE, "FASCICULE": _FASCICULE, "FASCICULES": _FASCICULE,
    "DOCTRINE_SYNTHESE": _SYNTHESE, "SYNTHESE": _SYNTHESE, "SYNTHESES": _SYNTHESE,
    **dict.fromkeys(("ENCYCLOPEDIE", "ENCYCLOPEDIES"), TypeDoc("DOCTRINE")),
    **dict.fromkeys(("DOCTRINE_REVUE", "REVUE"), TypeDoc("REVUES")),
    **dict.fromkeys(("PRATIQUE", "FICHE_PRATIQUE"), TypeDoc("FICHES_PRATIQUES")),
    **dict.fromkeys(("CODE", "SOURCES_CODE"), TypeDoc("CODES")),
    **dict.fromkeys(("LEGISLATION", "SOURCES_LEGISLATION"), TypeDoc("LEGISLATION_FRANCAISE")),
    "JO": TypeDoc("JORF"),
    **dict.fromkeys(("CONVENTIONS_COLLECTIVES", "CONVCOLL", "SOURCES_CONVCOLL"), TypeDoc("CONVENTION_COLLECTIVE")),
}


def resolve_typedoc(value: str) -> TypeDoc:
    """Type saisi (casse, accents, espaces et tirets indifférents) → filtre de l'API."""
    plain = unicodedata.normalize("NFKD", value.strip().upper())
    key = re.sub(r"[\s-]+", "_", "".join(c for c in plain if not unicodedata.combining(c)))
    return TYPEDOC_ALIASES.get(key, TypeDoc(key))


def _resolve_filters(filters: list[dict[str, Any]] | None) -> tuple[list[dict[str, Any]], set[str]]:
    """(filtres pour l'API, types de résultats à garder ensuite ; vide : tous)."""
    resolved, keep = [], set()
    for f in filters or []:
        if f.get("name") == "typeDoc":
            types = [resolve_typedoc(v) for v in f["values"]]
            f = {"name": "typeDoc", "values": list(dict.fromkeys(t.api for t in types))}
            # Un type sans sous-type demande tout ce que ramène son filtre : rien à écarter.
            if all(t.hit_type for t in types):
                keep = {t.hit_type for t in types}
        resolved.append(f)
    return resolved, keep


def search(
    transport: Transport,
    query: str,
    *,
    filters: list[dict[str, Any]] | None = None,
    sort: str = "SCORE",
    sort_order: str = "DESC",
    offset: int = 0,
    size: int = 10,
    date_from: str = "0",
    date_to: str | None = None,
    aggregations: list[str] | None = None,
    highlight: bool = True,
    relevance_profile: str | None = None,
    fields: list[str] | None = None,
) -> SearchResponse:
    """
    Recherche principale sur Lexis 360.

    Endpoint : POST /api/recherche//search (double-slash intentionnel)

    Pour un sous-type que l'API ne filtre pas (ex : DOCTRINE_FASCICULE), les résultats sont
    triés à la réception ; `data.examined` donne alors le nombre de résultats examinés.
    """
    if date_to is None:
        date_to = str(int(time.time() * 1000))

    api_filters, keep = _resolve_filters(filters)
    # Demander plus de résultats si l'on doit en écarter
    api_size = size * 3 if keep else size

    body = {
        "q": query,
        "project": "all",
        "highlight": highlight,
        "offset": offset,
        "size": api_size,
        "from": date_from,
        "to": date_to,
        "filters": api_filters,
        "sorts": [{"field": sort, "order": sort_order}],
        "aggregations": aggregations if aggregations is not None else DEFAULT_AGGREGATIONS,
        "relevanceProfile": relevance_profile,
        "combining": None,
        "fields": fields,
    }

    data = transport.post("/api/recherche//search", body)
    response = SearchResponse.model_validate(data)

    if keep:
        response.data.examined = len(response.data.hits)
        response.data.hits = [h for h in response.data.hits if h.doc_type.upper() in keep][:size]

    return response


def search_by_number(
    transport: Transport,
    number: str,
    *,
    size: int = 5,
    strict: bool = True,
) -> SearchResponse:
    """
    Recherche une décision par numéro (pourvoi, JurisData, RG, requête).

    Le numéro est recherché tel quel comme expression exacte, dans la jurisprudence.

    Si strict=True (défaut), ne retourne que les décisions dont le numéro
    apparaît dans le titre ou les signatures (la décision elle-même),
    excluant les décisions qui ne font que citer ce numéro dans leur corps.
    """
    number = _POURVOI_RE.sub(r"\1-\2.\3", number.strip())  # la recherche exacte exige le point
    # Demander plus de résultats pour compenser le filtrage strict
    api_size = size * 3 if strict else size
    response = search(
        transport,
        f'"{number}"',
        filters=[{"name": "typeDoc", "values": ["JURISPRUDENCE"]}],
        sort="SCORE",
        size=api_size,
        highlight=False,
        aggregations=[],
    )

    if strict:
        found = [h for h in response.data.hits if _number_matches_hit(number, h)]
        response.data.hits, response.data.total = found[:size], len(found)

    return response


def _number_matches_hit(number: str, hit: SearchHit) -> bool:
    """Vrai si le numéro, entier, figure dans le titre (« n° 22-84.760 ») ou une signature
    (« 3#2023-11-28|CJ_IJCASS|22-84.760 ») du résultat ; les points ne comptent pas."""
    texts = [hit.title, *(hit.source.document.get("signatures") or [])]
    wanted = set(_numbers(number))
    if not wanted:
        return any(number in text for text in texts)
    return wanted <= {n for text in texts for n in _numbers(text)}


def _numbers(text: str) -> list[str]:
    """Numéros contenus dans un texte, sans leurs points : « n° 22-84.760 » → ["22-84760"]."""
    return [n.replace(".", "") for n in re.findall(r"\d[\d./-]*\d|\d", text)]
