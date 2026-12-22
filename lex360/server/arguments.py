"""Arguments refusés par le schéma d'un outil : message français, qui dit quoi corriger."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

_TYPES = {"int": "un nombre entier", "bool": "`true` ou `false`", "list": "une liste", "string": "un texte",
          "float": "un nombre", "dict": "un objet"}


def invalid_arguments(tool: str, error: ValidationError) -> str:
    """Message d'un appel dont les arguments ne respectent pas le schéma de l'outil."""
    problems = dict.fromkeys(_problem(e) for e in error.errors(include_url=False))
    return f"Appel de `{tool}` refusé, l'outil n'a pas été exécuté. {' '.join(problems)}"


def _problem(error: Any) -> str:
    name, kind, context = f"`{error['loc'][0]}`" if error["loc"] else "Arguments", error["type"], error.get("ctx") or {}
    if kind == "missing":
        return f"{name} est obligatoire."
    value = str(error.get("input"))
    given = f"{name} : « {value if len(value) <= 80 else value[:79] + '…'} » n'est pas accepté"
    if kind == "literal_error":
        return f"{given}. Valeurs : {context['expected'].replace(' or ', ', ')}."
    if kind == "greater_than_equal":
        return f"{given} (minimum {context['ge']})."
    if kind == "less_than_equal":
        return f"{given} (maximum {context['le']})."
    expected = _TYPES.get(kind.split("_")[0])
    return f"{given} : il faut {expected}." if expected else f"{given} ({error['msg']})."
