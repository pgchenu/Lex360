"""Titres des textes non codifiés : nature, numéro, date et appellation propres au texte.

Un titre cite souvent d'autres textes (« LOI n° 2018-287 du 20 avril 2018 ratifiant l'ordonnance
n° 2016-131 du 10 février 2016 ») : seuls comptent le numéro et la date qui le désignent lui-même,
placés juste après sa nature.
"""

from __future__ import annotations

import re

from lex360.legis.normalize import RE_DATE_FR, french_date, norm

NATURES = [
    "loi", "loi organique", "loi constitutionnelle", "ordonnance", "décret",
    "décret-loi", "arrêté", "circulaire", "instruction", "convention collective",
]
_NATURE = r"\s*(?:[^\W\d_]+[.\s-]+){1,3}?"  # « LOI organique », « Décret-loi », « Arrêté interministériel »
_RE_NUMBER = re.compile(rf"{_NATURE}n°\s*(\d[\d-]*)", re.I)
_RE_DATE = re.compile(rf"{_NATURE}(?:n°\s*[\d-]+\s+)?du\s+{RE_DATE_FR.pattern}", re.I)


def own_nature(title: str) -> str:
    """Nature la plus précise par laquelle le titre commence ; "" si elle n'est pas connue."""
    return max((n for n in NATURES if norm(title).startswith(norm(n))), key=len, default="")


def own_number(title: str) -> str:
    """« 2018-287 » ; "" si le texte n'a pas de numéro (arrêtés, circulaires)."""
    m = _RE_NUMBER.match(title)
    return m.group(1) if m else ""


def own_date(title: str) -> str:
    """Date du texte au format AAAA-MM-JJ ; "" si le titre ne la donne pas."""
    m = _RE_DATE.match(title)
    return french_date(m.group(0)) if m else ""


def short_title(title: str) -> str:
    """Partie du titre que la doctrine cite telle quelle : « Ordonnance n° 2016-131 », ou
    « Arrêté du 5 mai 2021 » pour un texte sans numéro ; "" si le titre n'a ni l'un ni l'autre."""
    m = _RE_NUMBER.match(title) or _RE_DATE.match(title)
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""


def covers(title: str, words: str) -> bool:
    """Vrai si le titre contient tous les mots significatifs (4 lettres ou plus) de `words`."""
    wanted = set(re.findall(r"\w{4,}", norm(words)))
    return bool(wanted) and wanted <= set(re.findall(r"\w{4,}", norm(title)))


def matching_texts(cards: list[dict], *, nature: str, numero: str, date: str) -> list[dict]:
    """Textes dont le titre ne contredit aucun des critères donnés (`date` : AAAA-MM-JJ).
    « loi » admet une loi organique, sauf si une loi ordinaire convient aussi."""
    found = [c for c in cards
             if own_nature(c["titre"]).startswith(nature)
             and (not numero or own_number(c["titre"]) == numero)
             and (not date or date == (own_date(c["titre"]) or c["signed"]))]
    return [c for c in found if own_nature(c["titre"]) == nature] or found
