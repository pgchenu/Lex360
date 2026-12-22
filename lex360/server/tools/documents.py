"""Outils qui partent de l'identifiant d'un document : lecture, métadonnées, liens, frise, sommaire."""

import json
from typing import Annotated

from pydantic import Field

from lex360 import legis
from lex360.client import Lex360Client
from lex360.notices import prepend, split_notices, text_or_anomaly
from lex360.pagination import DEFAULT_CAP, paginate
from lex360.server import session
from lex360.server.format_document import (
    format_links,
    format_metadata,
    format_timeline,
    format_toc,
)
from lex360.server.tooling import tool
from lex360.text import parse_paragraph_spec

_P_MAX_CAR = Annotated[int, Field(description="Taille de page en caractères (1 000 à 60 000).")]
# Décisions et documents bruts : la page par défaut contient une décision ordinaire entière, pour
# que le dispositif, à la fin, ne soit pas coupé.
_LONG_PAGE = 30000


def _page(text: str, max_car: int, page: int) -> str:
    """Page d'un document. Un avis d'anomalie qualifie toutes les pages, pas seulement la première."""
    notices, body = split_notices(text_or_anomaly(text))
    return prepend(notices, paginate(body, max_car, page))


@tool(
    title="Lire un fascicule ou un article de revue",
    description=(
        "Lit un fascicule de doctrine ou article de revue (EN_*, PS_*, FP_*). "
        "Le fascicule JurisClasseur est la lecture de première intention d'une question de fond. "
        "Sans `sections` : retourne la table des matières JSON "
        "(uid hiérarchiques s1/s1.1/s2…, title, chars, children) — économe "
        "en tokens, à appeler en premier sur un long document. "
        "Avec `sections=[\"s2\",\"s4.1\"]` : retourne le markdown des "
        "sous-arbres demandés (chaque section inclut ses descendants et est "
        "préfixée par un commentaire breadcrumb). "
        "Avec `sections=[\"*\"]` : retourne le document entier en Markdown (à éviter : un fascicule dépasse "
        "souvent 100 000 caractères). Pour un fascicule, la table des matières indique aussi la première "
        "publication, la dernière mise à jour, la plage des paragraphes et les § mis à jour ; "
        "`paragraphes=\"16-18\"` (ou \"16,22\") lit des § précis, avec leurs notes de mise à jour "
        "(utile pour un renvoi « V. n° 16 »). Markdown paginé : ~8 000 caractères (`max_car`), "
        "`page=2` pour la suite. Fast-path : un document court ou sans titres retourne directement "
        "le markdown complet."
    ),
)
def lire_doctrine(
    doc_id: str,
    sections: list[str] | None = None,
    paragraphes: Annotated[str, Field(description="Paragraphes « § » d'un fascicule : « 16 », « 16-18 », « 16,22 » (40 au plus).")] = "",
    page: int = 1,
    max_car: Annotated[int, Field(description="Taille de page en caractères (défaut 8000).")] = 8000,
) -> str:
    """ToC JSON par défaut, ou markdown des sections ou paragraphes demandés."""
    return read_doctrine(session.get_client(), doc_id, sections=sections, paragraphes=paragraphes,
                         page=page, max_car=max_car)


def read_doctrine(
    client: Lex360Client,
    doc_id: str,
    sections: list[str] | None = None,
    paragraphes: str = "",
    page: int = 1,
    max_car: int = DEFAULT_CAP,
) -> str:
    """Corps de `lire_doctrine`.

    - sections=None  : ToC JSON (économe en tokens, à appeler en premier ; non paginée)
    - sections=[uid] : markdown des sous-arbres demandés (avec breadcrumb)
    - sections=["*"] : markdown complet
    - paragraphes="16-18" : paragraphes « § n » d'un fascicule (prioritaire sur `sections`)
    Le markdown est paginé (~max_car caractères, `page=`).
    """
    wanted = parse_paragraph_spec(paragraphes) if paragraphes.strip() else None  # UserInputError si mal formé
    result = client.get_doctrine(legis.require_id(doc_id), sections=sections, paragraphs=wanted)
    if isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False, indent=2)
    return _page(result, max_car, page)


@tool(
    title="Lire une décision de justice",
    description=(
        "Lit le texte d'une décision de justice (texte brut). "
        "Pour : arrêts de cassation (JP_*), cours d'appel (JU_*), "
        "autres juridictions (JK_*). Les ids viennent de jurisprudence_citant, rechercher ou rechercher_decision. "
        "Une décision tient presque toujours en une page ; sinon `page=2` pour la suite (le dispositif est à la fin)."
    ),
)
def lire_decision(doc_id: str, page: int = 1, max_car: _P_MAX_CAR = _LONG_PAGE) -> str:
    """Texte d'une décision de justice."""
    return _page(session.get_client().get_document(legis.require_id(doc_id), format="text"), max_car, page)


@tool(
    title="Métadonnées d'un document",
    description=(
        "Métadonnées enrichies d'un document : titre, type, date, auteur, "
        "juridiction, solution, thématique ; pour un fascicule JurisClasseur : collection, n° de fascicule, "
        "auteurs, date de dernière mise à jour. Fonctionne pour tous types de documents."
    ),
)
def metadata_document(doc_id: str) -> str:
    """Métadonnées d'un document."""
    return format_metadata(session.get_client().get_metadata(legis.require_id(doc_id)))


@tool(
    title="Liens d'un document",
    description=(
        "Liens croisés d'une décision ou d'un document de doctrine : doctrine citant, décisions liées, "
        "textes visés dans les motifs. jurisprudence=True active le mode JP (commentaires, décisions dans le même sens). "
        "Peut échouer (délai dépassé côté Lexis) sur les articles de code très cités : pour un article, "
        "utilisez jurisprudence_citant et doctrine_liee. Longue liste : `page=2` pour la suite."
    ),
)
def liens_document(doc_id: str, jurisprudence: bool = False, page: int = 1) -> str:
    """Liens de navigation d'un document."""
    client = session.get_client()
    doc_id = legis.require_id(doc_id)
    legis.guard_links(client, doc_id)
    return paginate(format_links(client.get_links(doc_id, jp=jurisprudence)), DEFAULT_CAP, page)


@tool(
    title="Historique procédural d'une décision",
    description=(
        "Frise chronologique procédurale d'une décision : parcours de l'affaire "
        "à travers les instances (TGI → CA → Cass.), avec dates, solutions et numéros."
    ),
)
def frise_chronologique(doc_id: str) -> str:
    """Historique procédural d'une décision."""
    return format_timeline(session.get_client().get_timeline([legis.require_id(doc_id)]))


@tool(
    title="Table des matières d'un document",
    description=(
        "Table des matières d'un document de doctrine (fascicule, fiche pratique). "
        "Pour lire un fascicule JurisClasseur, préférez lire_doctrine(doc_id) : plan avec uid et tailles, puis "
        "sections choisies. Pour un code ou un texte législatif, utilisez plan_texte."
    ),
)
def table_des_matieres(doc_id: str) -> str:
    """Table des matières d'un document."""
    return format_toc(session.get_client().get_toc(legis.require_id(doc_id)))


@tool(
    title="Lire un article de code (déprécié)",
    description=(
        "DÉPRÉCIÉ (supprimé dans une prochaine version) : utilisez lire_texte_legal, qui accepte `code` + `article` "
        "sans id préalable (ex. lire_texte_legal(code=\"Code civil\", article=\"1240\")). "
        "Cet alias lit un article à partir de son id (LG_SLD-LEGIARTI…_0WJN) ; annotations=True donne le plan des annotations."
    ),
)
def lire_article_code(doc_id: str, annotations: bool = True) -> str:
    """Alias déprécié de lire_texte_legal(id=…)."""
    return legis.read_legal(session.get_client(), id=legis.require_id(doc_id),
                            annotations="plan" if annotations else "non")


@tool(
    title="Lire un document brut",
    description=(
        "Lit un document brut non couvert par lire_doctrine ou lire_decision (publications officielles, "
        "documents JORF, annexes). Pour un article de code, une loi, un décret : préférez lire_texte_legal. "
        "Document long : `page=2` pour la suite."
    ),
)
def lire_texte(doc_id: str, page: int = 1, max_car: _P_MAX_CAR = _LONG_PAGE) -> str:
    """Lecture d'un document brut."""
    return _page(session.get_client().get_document(legis.require_id(doc_id), format="auto"), max_car, page)
