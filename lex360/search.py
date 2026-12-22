"""Endpoints de recherche /api/recherche/."""

from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from lex360.exceptions import UserInputError
from lex360.models import SearchHit, SearchResponse
from lex360.transport import Transport
from lex360.typography import clean
from lex360.wording import counted

# Borne « sans limite » de `from` : 1er janvier de l'an 1. « 0 » (1er janvier 1970) écartait en
# silence tout ce qui est plus ancien, jusqu'à l'ordonnance de Villers-Cotterêts (1539) ; Lexis
# refuse `null` (400) et la chaîne vide (500).
EARLIEST_MS = "-62135596800000"
SEARCH_CAP = 10000  # plafond de `total` et de la pagination côté Lexis

# « JurisData n° 2025-017611 », « pourvoi n° 22-84.760 », « RG 19/01466 » : seul le numéro est cherché.
_NUMBER_PREFIX_RE = re.compile(
    r"^(?:(?:juris-?data|j\.?d\.|pourvois?|r\.?g\.?|requ[êe]te|affaire|aff\.|d[ée]cision|num[ée]ro|n[°ºo]s?\.?)\s*[:,]?\s*)+(?=\S*\d)",
    re.I)
NUMBER_POOL = 50  # résultats examinés pour trouver les décisions qui portent un numéro

_POURVOI_RE = re.compile(r"^(\d{2})-(\d{2})(\d{3})$")  # n° de pourvoi écrit sans son point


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
# Une valeur inconnue provoque la même erreur 500, que rien ne distingue d'une panne : elle est
# refusée avant toute requête. Valeurs acceptées, vérifiées en direct le 2026-12-22 :
API_TYPES = ("DOCTRINE", "JURISPRUDENCE", "REVUES", "FICHES_PRATIQUES", "FORMULE", "ACTUALITIES", "CODES",
             "LEGISLATION_FRANCAISE", "JORF", "PUBLICATION_OFFICIELLE", "CONVENTION_COLLECTIVE")
# Types affichés des décisions : aucun n'est un filtre (500), le filtre « JURISPRUDENCE » les ramène tous.
_DECISIONS = ("COURCASSATION", "COURAPP", "CONSEILETAT", "COURADMINAPP", "TA", "TRIBJUD", "CPRUDH",
              "CONSEILCONSTIT", "COURJUSTICEUNIONEURO", "AUTRE")
_FASCICULE = TypeDoc("DOCTRINE", "DOCTRINE_FASCICULE")
_SYNTHESE = TypeDoc("DOCTRINE", "DOCTRINE_SYNTHESE")
TYPEDOC_ALIASES: dict[str, TypeDoc] = {
    **{t: TypeDoc(t) for t in API_TYPES},
    **{f"JURISPRUDENCE_{t}": TypeDoc("JURISPRUDENCE", f"JURISPRUDENCE_{t}") for t in _DECISIONS},
    "DOCTRINE_FASCICULE": _FASCICULE, "FASCICULE": _FASCICULE, "FASCICULES": _FASCICULE,
    "DOCTRINE_SYNTHESE": _SYNTHESE, "SYNTHESE": _SYNTHESE, "SYNTHESES": _SYNTHESE,
    **dict.fromkeys(("ENCYCLOPEDIE", "ENCYCLOPEDIES"), TypeDoc("DOCTRINE")),
    **dict.fromkeys(("DOCTRINE_REVUE", "REVUE"), TypeDoc("REVUES")),
    **dict.fromkeys(("PRATIQUE", "FICHE_PRATIQUE"), TypeDoc("FICHES_PRATIQUES")),
    **dict.fromkeys(("CODE", "SOURCES_CODE"), TypeDoc("CODES")),
    **dict.fromkeys(("LEGISLATION", "SOURCES_LEGISLATION"), TypeDoc("LEGISLATION_FRANCAISE")),
    "JO": TypeDoc("JORF"), "ACTUALITES": TypeDoc("ACTUALITIES"),
    **dict.fromkeys(("CONVENTIONS_COLLECTIVES", "CONVCOLL", "SOURCES_CONVCOLL"), TypeDoc("CONVENTION_COLLECTIVE")),
}


def find_typedoc(value: str) -> TypeDoc | None:
    """Type saisi (casse, accents, espaces et tirets indifférents) → filtre de l'API ; None s'il est inconnu."""
    plain = unicodedata.normalize("NFKD", clean(value).upper())
    return TYPEDOC_ALIASES.get(re.sub(r"[\s-]+", "_", "".join(c for c in plain if not unicodedata.combining(c))))


def resolve_typedoc(value: str) -> TypeDoc:
    """Comme `find_typedoc` ; UserInputError si le type est inconnu."""
    found = find_typedoc(value)
    if found is None:
        raise UserInputError(f"type_doc « {value} » inconnu. Valeurs : {', '.join(API_TYPES)} ; et, triés à la "
                             "réception, FASCICULE et SYNTHESE.")
    return found


def missing_hits(received: int, total: int, offset: int, size: int) -> int:
    """Résultats demandés et annoncés par Lexis (`total`), mais absents de sa réponse."""
    return max(0, min(size, min(total, SEARCH_CAP) - offset) - received)


def total_label(total: int) -> str:
    """« 713 résultats » ; au plafond de Lexis, le nombre réel n'est pas connu."""
    return "≥ 10 000 résultats (plafond Lexis)" if total >= SEARCH_CAP else counted(total, "résultat")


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
    date_from: str = EARLIEST_MS,
    date_to: str | None = None,
    relevance_profile: str | None = None,
    fields: list[str] | None = None,
) -> SearchResponse:
    """
    Recherche principale sur Lexis 360.

    Endpoint : POST /api/recherche//search (double-slash intentionnel)

    Pour un sous-type que l'API ne filtre pas (ex : DOCTRINE_FASCICULE), les résultats sont
    triés à la réception ; `data.examined` donne alors le nombre de résultats examinés et
    `data.matched` celui des résultats du bon type, dont `size` au plus sont gardés.
    """
    if date_to is None:
        date_to = str(int(time.time() * 1000))

    api_filters, keep = _resolve_filters(filters)
    # Demander plus de résultats si l'on doit en écarter
    api_size = size * 3 if keep else size

    # Ni surlignage ni agrégations : inutilisés par Lex360, et `/search` ne renvoie jamais les
    # agrégations (docs/api-lexis360.md) ; les facettes passent par `/aggregate`.
    body = {
        "q": query,
        "project": "all",
        "highlight": False,
        "offset": offset,
        "size": api_size,
        "from": date_from,
        "to": date_to,
        "filters": api_filters,
        "sorts": [{"field": sort, "order": sort_order}],
        "aggregations": [],
        "relevanceProfile": relevance_profile,
        "combining": None,
        "fields": fields,
    }

    data = transport.post("/api/recherche//search", body)
    response = SearchResponse.model_validate(data)
    found = response.data
    found.received = len(found.hits)
    found.missing = missing_hits(found.received, found.total, offset, api_size)

    if keep:
        kept = [h for h in found.hits if h.doc_type.upper() in keep]
        found.examined, found.matched = len(found.hits), len(kept)
        found.hits = kept[:size]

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
    est l'un des siens (titre, signatures, numéros JurisData…), excluant les décisions
    qui ne font que citer ce numéro dans leur corps. `data.total` est alors le nombre de
    décisions gardées et, si Lexis a d'autres résultats, `data.examined_first` celui des
    résultats examinés.
    """
    number = _NUMBER_PREFIX_RE.sub("", clean(number))
    number = _POURVOI_RE.sub(r"\1-\2.\3", number)  # la recherche exacte exige le point
    api_size = max(size, NUMBER_POOL) if strict else size
    response = search(
        transport,
        f'"{number}"',
        filters=[{"name": "typeDoc", "values": ["JURISPRUDENCE"]}],
        sort="SCORE",
        size=api_size,
    )

    if strict:
        data = response.data
        if data.total > len(data.hits):
            data.examined_first = len(data.hits)
        found = [h for h in data.hits if _number_matches_hit(number, h)]
        data.hits, data.total = found[:size], len(found)

    return response


def _number_matches_hit(number: str, hit: SearchHit) -> bool:
    """Vrai si le numéro, entier, est l'un de ceux du résultat ; les points ne comptent pas.

    Il figure dans le titre (« n° 22-84.760 ») ou une signature (« 3#2023-11-28|CJ_IJCASS|22-84.760 ») ;
    un n° JurisData, seulement dans `numeroJurisprudence` et `ror` (« JurisData 2025-017611 ») : la
    signature le découpe (« 8#PNO_RJURISDATA|2025|017611 »)."""
    document, decision = hit.source.document, hit.source.jurisprudence or {}
    texts = [hit.title, *(document.get("signatures") or []), *(document.get("ror") or []),
             *(decision.get("numeroJurisprudence") or [])]
    wanted = set(_numbers(number))
    if not wanted:
        return any(number in text for text in texts)
    return wanted <= {n for text in texts for n in _numbers(text)}


def _numbers(text: str) -> list[str]:
    """Numéros contenus dans un texte, sans leurs points : « n° 22-84.760 » → ["22-84760"]."""
    return [n.replace(".", "") for n in re.findall(r"\d[\d./-]*\d|\d", text)]
