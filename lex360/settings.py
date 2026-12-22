"""Dossier local de l'utilisateur et lecture des variables d'environnement `LEX360_*`."""

from __future__ import annotations

import math
import os
from pathlib import Path

# Jeton, journal des requêtes, cache SQLite, arbres de codes, avis de mise à jour.
USER_DIR = Path.home() / ".lex360"


def env_flag(name: str) -> bool:
    """Vrai si la variable d'environnement est définie (toute valeur sauf 0/false/no/off)."""
    value = os.environ.get(name, "").strip().lower()
    return value not in ("", "0", "false", "no", "off")


def env_float(name: str, default: float, lo: float, hi: float) -> float:
    """Valeur numérique bornée à [lo, hi] ; `default` si la variable est absente ou illisible."""
    try:
        value = float(os.environ.get(name, "") or default)
    except ValueError:
        return default
    return default if math.isnan(value) else min(hi, max(lo, value))
