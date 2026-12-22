"""Classe principale orchestrant transport, auth et modules API."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from lex360.auth import DEFAULT_TOKEN_PATH, TokenManager
from lex360.models import (
    DocumentMetadata,
    NavigationSection,
    SearchResponse,
    TimelineEntry,
)
from lex360.notices import anomaly, prepend
from lex360.transport import CurlCffiTransport

logger = logging.getLogger(__name__)

# Seuil sous lequel `get_doctrine` retourne le markdown complet plutôt qu'une ToC
_TOC_FALLBACK_THRESHOLD = 3000

# Types de documents dont le contenu est structuré (headings) → Markdown
_STRUCTURED_TYPES = {
    "DOCTRINE_FASCICULE",
    "DOCTRINE_REVUE",
    "DOCTRINE_SYNTHESE",
    "PRATIQUE",
    "FORMULE",
    "ACTUALITIES",
    "SOURCES_CODE",
    "SOURCES_LEGISLATION",
    "PUBLICATION_OFFICIELLE",
}


class Lex360Client:
    """
    Client principal pour l'API Lexis 360 Intelligence.

    Conventions de sortie :
    - Liens / navigation / métadonnées → objets Pydantic (sérialisables en JSON)
    - Contenu d'un document → str (Markdown pour les docs structurés, texte brut pour la JP)

    Usage :
        with Lex360Client() as client:
            results = client.search("licenciement abusif")
            text = client.get_document("JP_KODCASS-0519779_0KRH")
    """

    def __init__(
        self,
        token_path: Path | str = DEFAULT_TOKEN_PATH,
    ):
        self.auth = TokenManager(token_path)
        self.transport = CurlCffiTransport()
        self._started = False

    def start(self) -> None:
        """Démarre le transport et charge le token."""
        token = self.auth.validated_token()
        self.transport.start(token)
        self._started = True
        logger.info("Client Lex360 démarré.")

    def refresh_token(self) -> str:
        """Relit le jeton (env / fichier), le valide et le transmet au transport.

        Lève une AuthError explicite (absent, mal formé, expiré).
        """
        self.auth.refresh()
        token = self.auth.validated_token()
        self.transport.update_token(token)
        return token

    def close(self) -> None:
        """Ferme la session."""
        self.transport.close()
        self._started = False

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *args):
        self.close()

    # ──────────────────────────────────────────────
    # Recherche (→ JSON)
    # ──────────────────────────────────────────────

    def search(
        self,
        query: str,
        *,
        filters: list[dict[str, Any]] | None = None,
        sort: str = "SCORE",
        sort_order: str = "DESC",
        offset: int = 0,
        size: int = 10,
        **kwargs,
    ) -> SearchResponse:
        """Recherche full-text sur Lexis 360."""
        from lex360.search import search
        return search(
            self.transport, query,
            filters=filters, sort=sort, sort_order=sort_order,
            offset=offset, size=size, **kwargs,
        )

    def search_by_number(
        self, number: str, *, size: int = 5, strict: bool = True,
    ) -> SearchResponse:
        """Recherche une décision par numéro (pourvoi, JurisData, RG, requête).

        strict=True : ne garde que les décisions portant ce numéro.
        strict=False : inclut aussi les décisions qui le citent.
        """
        from lex360.search import search_by_number
        return search_by_number(self.transport, number, size=size, strict=strict)

    # ──────────────────────────────────────────────
    # Métadonnées (→ JSON)
    # ──────────────────────────────────────────────

    def get_metadata(self, doc_id: str) -> DocumentMetadata:
        """Récupère les métadonnées d'un document."""
        from lex360.documents import get_metadata
        return get_metadata(self.transport, doc_id)

    # ──────────────────────────────────────────────
    # Contenu (→ Markdown ou texte brut)
    # ──────────────────────────────────────────────

    def get_document(self, doc_id: str, *, format: str = "auto") -> str:
        """
        Récupère le contenu d'un document.

        Formats :
        - "auto" : Markdown pour les docs structurés, texte brut pour la JP
        - "markdown" : force le Markdown
        - "text" : force le texte brut
        - "html" : retourne le HTML brut
        """
        from lex360.documents import get_content
        from lex360.text import html_to_markdown, html_to_text

        html = get_content(self.transport, doc_id)

        if format == "html":
            return html
        if format == "markdown":
            return html_to_markdown(html)
        if format == "text":
            return html_to_text(html)

        # Auto : détecter le type depuis le préfixe du docId
        doc_type = self._guess_type(doc_id)
        if doc_type in _STRUCTURED_TYPES:
            return html_to_markdown(html)
        return html_to_text(html)

    def get_doctrine(
        self,
        doc_id: str,
        *,
        sections: list[str] | None = None,
        paragraphs: list[int] | None = None,
    ) -> str | dict:
        """
        Lecture ToC-first d'un document de doctrine.

        - sections=None : retourne la ToC sous forme de dict
          ({"doc_id", "title", "char_count_total", "sections": [...]}), complétée pour un
          fascicule des dates de publication / mise à jour et de la plage des paragraphes.
        - paragraphs=[16, 17] : markdown des paragraphes « § n » d'un fascicule (prioritaire
          sur `sections`).
        - sections=["*"] : retourne le markdown complet.
        - sections=[uid, ...] : retourne le markdown des sous-arbres demandés,
          chacun préfixé par un commentaire breadcrumb. Les UIDs inconnus sont
          marqués `<!-- {uid} not found -->` et signalés en tête.

        Fast-path : si le markdown rendu est plus court que `_TOC_FALLBACK_THRESHOLD`,
        retourne directement le markdown complet (str) au lieu de la ToC ; de même, avec un
        avis d'anomalie, pour un long document sans aucun titre.
        """
        from lex360.documents import get_content
        from lex360.text import (
            build_toc,
            extract_paragraphs,
            extract_sections,
            fascicule_info,
            fascicule_title,
            html_to_markdown,
            toc_to_dict,
        )

        html = get_content(self.transport, doc_id)
        markdown = html_to_markdown(html)

        if paragraphs:
            return extract_paragraphs(markdown, paragraphs)

        if sections == ["*"]:
            return markdown

        roots, by_uid = build_toc(markdown)

        if sections:
            return extract_sections(sections, by_uid)

        if len(markdown) < _TOC_FALLBACK_THRESHOLD:
            return markdown
        if not roots:
            return prepend([anomaly("aucun titre reconnu dans ce document : pas de table des matières, "
                                    "le texte entier suit.")], markdown)

        # Titre du fascicule (méta `hierlev`) plutôt que le premier titre (« Points-clés ») ;
        # pour un article de revue, le premier titre est bien celui de l'article.
        toc = toc_to_dict(roots, markdown, doc_id=doc_id, title=fascicule_title(html))
        info = fascicule_info(markdown)
        if info:
            # Après l'en-tête, avant la liste des sections (plus lisible dans le JSON).
            toc = {**{k: toc[k] for k in ("doc_id", "title", "char_count_total")}, **info,
                   "sections": toc["sections"]}
        return toc

    # ──────────────────────────────────────────────
    # Navigation / liens (→ JSON)
    # ──────────────────────────────────────────────

    def get_links(self, doc_id: str, jp: bool = False) -> list[NavigationSection]:
        """
        Récupère les liens de navigation pour un document.

        Pour la jurisprudence (jp=True) : décisions liées, commentaires,
        articles citant, textes visés.
        Pour les autres (jp=False) : liens généraux.
        """
        from lex360.navigation import get_links
        return get_links(self.transport, doc_id, jp=jp)

    def get_toc(self, doc_id: str) -> dict[str, Any]:
        """Récupère la table des matières d'un document."""
        from lex360.navigation import get_toc
        return get_toc(self.transport, doc_id)

    def get_timeline(self, doc_ids: list[str]) -> dict[str, list[TimelineEntry]]:
        """Récupère la frise chronologique procédurale."""
        from lex360.navigation import get_timeline
        return get_timeline(self.transport, doc_ids)

    # ──────────────────────────────────────────────
    # Utilitaires internes
    # ──────────────────────────────────────────────

    @staticmethod
    def _guess_type(doc_id: str) -> str:
        """Devine le type de document à partir du préfixe du docId."""
        prefixes = {
            "EN_": "DOCTRINE_FASCICULE",
            "PS_": "DOCTRINE_REVUE",
            "FP_": "PRATIQUE",
            "KC_NEWS": "ACTUALITIES",
            "LG_": "SOURCES_CODE",
            "JP_": "JURISPRUDENCE_COURCASSATION",
            "JU_": "JURISPRUDENCE_COUAPPEL",
            "JK_": "JURISPRUDENCE",
        }
        for prefix, doc_type in prefixes.items():
            if doc_id.startswith(prefix):
                return doc_type
        return ""
