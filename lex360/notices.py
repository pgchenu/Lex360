"""Avis d'anomalie : une réponse inhabituelle ou incomplète le dit, au lieu d'avoir l'air normale.

Une seule forme pour tous les outils : une ligne « ⚠ Anomalie : … » en tête de réponse. Les
instructions du serveur demandent à l'agent de la rapporter à l'utilisateur : ne l'émettre que si
la réponse n'est pas celle qu'il attend (un article sans NOTA, une recherche sans résultat sont
des réponses normales).
"""

from __future__ import annotations

PREFIX = "⚠ Anomalie :"


def anomaly(text: str) -> str:
    """Avis d'une ligne, au format commun."""
    return f"{PREFIX} {text}"


EMPTY_DOCUMENT = anomaly("Lexis a renvoyé ce document sans aucun texte.")


def text_or_anomaly(text: str) -> str:
    """Texte d'un document ; un avis s'il est vide."""
    return text if text.strip() else EMPTY_DOCUMENT


def prepend(notices: list[str], text: str) -> str:
    """`text` précédé des avis non vides ; inchangé s'il n'y en a pas."""
    lines = [notice for notice in notices if notice]
    return "\n".join(lines) + "\n\n" + text if lines else text


def split_notices(text: str) -> tuple[list[str], str]:
    """Inverse de `prepend` : (avis en tête, texte). Permet de répéter les avis sur chaque page."""
    head, separator, rest = text.partition("\n\n")
    return ([head], rest) if separator and head.startswith(PREFIX) else ([], text)
