"""Typographie des saisies : un agent écrit souvent « Cour d’appel » ou « L. 1234‑9 », Lexis
« Cour d'appel » et « L. 1234-9 »."""

from __future__ import annotations

import re

_VARIANTS = str.maketrans({**dict.fromkeys("’‘ʼ´`′", "'"), **dict.fromkeys("‐‑‒–—−", "-"),
                           **dict.fromkeys("“”«»", '"')})


def clean(s: str | None) -> str:
    """Saisie telle que Lexis l'écrit : apostrophe droite, trait d'union simple, guillemets droits,
    espaces ordinaires (insécables compris) et sans doublon. Casse et accents inchangés."""
    return re.sub(r"\s+", " ", (s or "").translate(_VARIANTS)).strip()
