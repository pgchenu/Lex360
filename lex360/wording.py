"""Nombres et limites affichés : accords (« 1 résultat », « 2 résultats ») et réponses abrégées.

Règle du projet : une liste ou une valeur que Lex360 limite dit toujours ce qui manque. Une limite
voulue se signale par une ligne ordinaire ; ce que Lexis n'a pas renvoyé, par `notices.anomaly`.
"""

from __future__ import annotations

from collections.abc import Sequence


def agree(n: int, words: str) -> str:
    """`words` accordé à `n` : au pluriel, chaque mot prend un « s » (« entrée supprimée » →
    « entrées supprimées »). 0 est au singulier."""
    return words if n < 2 else " ".join(f"{word}s" for word in words.split())


def counted(n: int, words: str) -> str:
    """« 1 résultat », « 2 résultats »."""
    return f"{n} {agree(n, words)}"


def first_shown(n: int) -> str:
    return "affichage du premier" if n == 1 else f"affichage des {n} premiers"


def abridged(items: Sequence[str], limit: int, sep: str) -> str:
    """Les `limit` premiers éléments, puis le nombre de ceux qui manquent : « a, b, … et 3 autres »."""
    rest = len(items) - limit
    return sep.join([*items[:limit], *([f"… et {counted(rest, 'autre')}"] if rest > 0 else [])])


def limited(name: str, value: int, highest: int) -> tuple[int, str]:
    """(paramètre ramené entre 1 et `highest`, ligne qui le dit ; "" s'il n'a pas changé)."""
    used = max(1, min(int(value), highest))
    return used, "" if used == value else f"_`{name}` : {used} au lieu de {value} (de 1 à {highest})._"
