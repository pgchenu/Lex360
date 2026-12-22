"""Modèles Pydantic pour les réponses de l'API Lexis 360."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

# --- Utilitaires ---

def ms_to_datetime(ms: int | None) -> datetime | None:
    """Convertit un timestamp en millisecondes en datetime UTC.

    Les dates de Lexis (`date` d'un document, d'une décision) valent minuit UTC : lues en
    heure locale, elles tomberaient la veille à l'ouest de Greenwich (Antilles, Guyane).
    Avant 1970 elles sont négatives, ce que `datetime.fromtimestamp` refuse sous Windows.
    """
    if ms is None:
        return None
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ms)


class LexisModel(BaseModel):
    """Objet renvoyé par Lexis : champs inconnus gardés, `null` traité comme un champ absent (sinon
    un seul `null` ferait rejeter toute une page de résultats)."""
    model_config = ConfigDict(extra="allow")

    @model_validator(mode="before")
    @classmethod
    def _null_is_absent(cls, data: Any) -> Any:
        return {k: v for k, v in data.items() if v is not None} if isinstance(data, dict) else data


# --- Documents : métadonnées ---

class DocumentInfo(LexisModel):
    """Informations du document (clé 'document' dans les metadata)."""

    id: str = ""
    kid: str = ""
    title: str = ""
    type: str = ""
    date: int | None = None
    doc_id_stable: str = Field(default="", alias="docIdStable")
    type_contenu: str = Field(default="", alias="typeContenu")
    combining_id: str | None = Field(default=None, alias="combiningId")
    thematique: str = ""
    creation_date: int | None = Field(default=None, alias="creationDate")
    commented_by: int | None = Field(default=None, alias="commentedBy")
    nb_dec_similaire: int | None = Field(default=None, alias="nbDecSimilaire")
    code_publication: str | None = Field(default=None, alias="codePublication")
    signatures: list[str] = Field(default_factory=list)
    type_contribution: str | None = Field(default=None, alias="typeContribution")
    ror: list[str] = Field(default_factory=list)

    @property
    def date_dt(self) -> datetime | None:
        return ms_to_datetime(self.date)


class JurisprudenceInfo(LexisModel):
    """Informations jurisprudence (clé 'jurisprudence')."""

    annee: int | None = None
    classe_juridiction: str = Field(default="", alias="classeJuridiction")
    classe_juridiction_short: str = Field(default="", alias="classeJuridictionShort")
    date_de_decision: int | None = Field(default=None, alias="dateDeDecision")
    numero_jurisprudence: list[str] = Field(default_factory=list, alias="numeroJurisprudence")
    solution_juridique: str = Field(default="", alias="solutionJuridique")
    solution_juridique_label: str = Field(default="", alias="solutionJuridiqueLabel")
    code_publications: list[str] = Field(default_factory=list, alias="codePublications")
    type_formation: str = Field(default="", alias="typeFormation")
    type_formation_code: str = Field(default="", alias="typeFormationCode")
    type_decision: str = Field(default="", alias="typeDecision")
    type_jp: str = Field(default="", alias="typeJp")
    type_litiges: list[str] = Field(default_factory=list, alias="typeLitiges")
    themes: list[str] = Field(default_factory=list)
    crit_selection: list[str] = Field(default_factory=list, alias="critSelection")
    legi_ref: dict[str, Any] | None = Field(default=None, alias="legiRef")


class EncycloInfo(LexisModel):
    """Informations encyclopédie (clé 'encyclo')."""

    type: str = ""
    code_publication: str = Field(default="", alias="codePublication")
    code_publication_label: str = Field(default="", alias="codePublicationLabel")
    matricule: str = ""
    auteur: list[str] = Field(default_factory=list)
    type_contribution: str = Field(default="", alias="typeContribution")


class RevueInfo(LexisModel):
    """Informations revue (clé 'revue')."""

    date: int | None = None
    matiere_code: str = Field(default="", alias="matiereCode")
    matricule: int | None = None
    numero: list[int] = Field(default_factory=list)
    numero_label: str = Field(default="", alias="numeroLabel")
    sommaire_id: str = Field(default="", alias="sommaireId")
    type_contribution_code: str = Field(default="", alias="typeContributionCode")
    type_contribution_label: str = Field(default="", alias="typeContributionLabel")
    matiere: str = ""
    has_pdf: bool = Field(default=False, alias="hasPdf")


class DoctrineInfo(LexisModel):
    """Informations doctrine (clé 'doctrine')."""

    thematique: str = ""


class DocumentMetadata(LexisModel):
    """Métadonnées complètes d'un document (/api/document/metadata/{docId})."""
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    id: str = Field(default="", alias="_id")
    creation_date: int | None = Field(default=None, alias="creationDate")
    document: DocumentInfo = Field(default_factory=DocumentInfo)
    jurisprudence: JurisprudenceInfo | None = None
    encyclo: EncycloInfo | None = None
    revue: RevueInfo | None = None
    doctrine: DoctrineInfo | None = None
    from_field: str | None = Field(default=None, alias="from")


# --- Recherche ---

class SearchHitSource(LexisModel):
    """Contenu source d'un résultat de recherche."""

    document: dict[str, Any] = Field(default_factory=dict)
    jurisprudence: dict[str, Any] | None = None
    revue: dict[str, Any] | None = None
    doctrine: dict[str, Any] | None = None
    news: dict[str, Any] | None = None
    taxo: dict[str, Any] | None = None
    encyclo: dict[str, Any] | None = None


class SearchHit(LexisModel):
    """Un résultat de recherche."""

    id: str
    score: float = 0
    source: SearchHitSource = Field(default_factory=SearchHitSource)

    @property
    def title(self) -> str:
        return self.source.document.get("title") or ""

    @property
    def doc_type(self) -> str:
        return self.source.document.get("type") or ""

    @property
    def date(self) -> int | None:
        return self.source.document.get("date")

    @property
    def date_dt(self) -> datetime | None:
        return ms_to_datetime(self.date)


class CombiningInfo(LexisModel):
    """Informations de combining dans la réponse de recherche."""

    last_combining_offset: int = Field(default=0, alias="lastCombiningOffset")
    nb_hits_collected: int = Field(default=0, alias="nbHitsCollected")
    combining_http_status: str = Field(default="", alias="combiningHttpStatus")
    has_combined: bool = Field(default=False, alias="hasCombined")


class SearchData(LexisModel):
    """Données de la réponse de recherche."""

    total: int = 0
    total_text: str = Field(default="", alias="totalText")
    max_score: float = Field(default=0, alias="maxScore")
    hits: list[SearchHit] = Field(default_factory=list)
    # Posés par lex360.search : résultats reçus, et résultats annoncés à cette page mais absents.
    received: int = 0
    missing: int = 0
    # Posés par lex360.search si `hits` a été filtré localement : résultats examinés, puis retenus.
    examined: int | None = None
    matched: int | None = None
    # Posé par `search_by_number` si Lexis a d'autres résultats que ceux examinés : nombre examiné.
    examined_first: int | None = None
    combining: CombiningInfo | None = None
    ner_service: dict[str, Any] | None = Field(default=None, alias="ner_service")


class SearchResponse(LexisModel):
    """Réponse complète de /api/recherche//search."""

    data: SearchData = Field(default_factory=SearchData)


# --- Navigation ---

class NavigationLinkMeta(LexisModel):
    """Métadonnées d'un lien de navigation."""

    document: dict[str, Any] = Field(default_factory=dict)
    jurisprudence: dict[str, Any] | None = None
    encyclo: dict[str, Any] | None = None
    revue: dict[str, Any] | None = None


class NavigationLink(LexisModel):
    """Un lien dans le volet droit (navigation)."""

    doc_id: str = Field(default="", alias="docId")
    title: str = ""
    type: str = ""
    date: int | None = None
    metas: NavigationLinkMeta | None = None

    @property
    def date_dt(self) -> datetime | None:
        return ms_to_datetime(self.date)


class NavigationSection(LexisModel):
    """Section du volet droit (liens groupés par type)."""

    title: str = ""
    qualif: str | None = None
    direction: str | None = None
    ordre: int = 0
    links: list[NavigationLink] = Field(default_factory=list)


class TimelineEntry(LexisModel):
    """Une entrée de la frise chronologique."""

    doc_id: str | None = Field(default=None, alias="docId")
    doc_id_source: str | None = Field(default=None, alias="docIdSource")
    qualif: str = ""
    title: str | None = None
    label: str | None = None
    annee: int | None = None
    classe_juridiction: str = Field(default="", alias="classeJuridiction")
    classe_juridiction_code: str = Field(default="", alias="classeJuridictionCode")
    date: list[int] = Field(default_factory=list)
    numeros: list[str] = Field(default_factory=list)
    siege: str = ""
    direction: str = ""
    solution_label: str | None = Field(default=None, alias="solutionLabel")


# --- Législation (résolution et versions) ---

@dataclass
class LegisVersion:
    """Une version datée d'un article de code."""
    id: str
    debut_ms: int | None = None
    fin_ms: int | None = None
    statut: str | None = None


@dataclass
class LegisTarget:
    """Cible résolue d'une référence législative (article, texte, code, section, convention)."""
    kind: str
    id: str
    label: str = ""
    legi: str | None = None
    nc: str | None = None
    code_label: str | None = None
    toc: str | None = None
    article: str | None = None
    debut: str | None = None
    fin: str | None = None
    statut: str | None = None
    debut_ms: int | None = None
    fin_ms: int | None = None
    article_req: str | None = None
