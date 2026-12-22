"""Fascicule JurisClasseur : numéro, et nature de la date affichée (publication ou mise à jour)."""

from __future__ import annotations

from datetime import UTC, datetime

# Écart maximal entre la date d'un fascicule et son intégration chez Lexis (`creationDate`)
# pour une première publication : observé de -5 à +40 jours ; une mise à jour vient des mois
# ou des années après.
_PUBLICATION_WINDOW_MS = 60 * 86_400_000


def fascicule_date_kind(date_ms: int | None, creation_ms: int | None,
                        first_published: str | None = None) -> str | None:
    """« publication », « update » ou None (inconnu) pour `document.date` d'un fascicule.

    `document.date` est la date affichée en tête du fascicule : la dernière mise à jour s'il y
    en a eu une, sinon la première publication. Vérifié en direct (2026-12-16, 24 fascicules,
    en-tête « Première publication / Dernière mise à jour » du document) :
    - `taxo.contrib_date` (résultats de recherche seulement) est exactement la première
      publication : même jour que `date` = publication, antérieure = mise à jour ;
    - sans lui (métadonnées), `creationDate` (intégration chez Lexis) suit en général la
      première publication de quelques jours ou semaines, mais peut la précéder (5 jours
      observés) : `date` plus de 60 jours après `creationDate` = mise à jour.
    """
    if not date_ms:
        return None
    if first_published:
        try:
            first = datetime.fromisoformat(first_published.replace("Z", "+00:00")).date()
        except ValueError:
            first = None
        if first is not None:
            day = datetime.fromtimestamp(date_ms / 1000, UTC).date()
            return "publication" if day <= first else "update"
    if creation_ms:
        return "publication" if date_ms <= creation_ms + _PUBLICATION_WINDOW_MS else "update"
    return None


def matricule(encyclo: dict | None, signatures: list | None) -> str:
    """N° de fascicule : `encyclo.matricule`, sinon la signature « {codePublication}|{matricule} »."""
    num = str((encyclo or {}).get("matricule") or "").strip()
    if num:
        return num
    for sig in signatures or []:
        head, sep, tail = str(sig).rpartition("|")
        if sep and head.startswith("ENOI_") and tail.strip():
            return tail.strip()
    return ""
