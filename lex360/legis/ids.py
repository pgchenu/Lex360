"""Identifiants Lexis (LG_SLD-…, LG_FULLTNC-…) et Légifrance (LEGIARTI…, JORFTEXT…)."""

from __future__ import annotations

import re

from lex360 import doc_ids
from lex360.exceptions import UserInputError

RE_LEGI = re.compile(r"(?<![A-Za-z0-9])(LEGIARTI|LEGITEXT|LEGISCTA|JORFTEXT|JORFARTI|JORFSCTA)([0-9]{12})(?![0-9])")
RE_NOR = re.compile(r"^[A-Z]{3,4}[A-Z]?\d{7}[A-Z]$")


def legi_of(docid: str | None) -> str | None:
    """Id Légifrance (LEGIARTI…, LEGISCTA…, JORFTEXT…, LEGITEXT…) contenu dans un id Lexis."""
    m = RE_LEGI.search(docid or "")
    return m.group(1) + m.group(2) if m else None


def lexis_id_from_legi(legi: str) -> str | None:
    """Mapping calculable (vérifié) : id Légifrance -> id Lexis.

    LEGIARTI/LEGISCTA -> LG_SLD-<id>_0WJN ; JORFTEXT -> LG_FULLTNC-SLD-<id>_0Y6X ;
    LEGITEXT (code) -> SLD-<id> (id d'arbre).
    """
    if legi.startswith(("LEGIARTI", "LEGISCTA")):
        return f"LG_SLD-{legi}_0WJN"
    if legi.startswith("JORFTEXT"):
        return f"LG_FULLTNC-SLD-{legi}_0Y6X"
    if legi.startswith("LEGITEXT"):
        return f"SLD-{legi}"
    return None


def normalize_id(raw: str) -> str | None:
    """Accepte un id Lexis (tel quel) ou Légifrance (converti, même au milieu d'une adresse).
    None si inintelligible."""
    text = doc_ids.clean(raw)
    if doc_ids.is_lexis_id(text):
        return text
    legi = legi_of(text)
    return lexis_id_from_legi(legi) if legi else None


def require_id(raw: str) -> str:
    """Identifiant utilisable dans un chemin de l'API ; UserInputError sinon.

    Passage obligé de tout identifiant reçu d'un client MCP : « ../../user/whoami » atteindrait
    un autre point d'accès de Lexis avec le jeton de l'utilisateur.
    """
    doc_id = normalize_id(raw)
    if doc_id is None:
        raise UserInputError(unknown_id(raw))
    return doc_id


def unknown_id(raw: str) -> str:
    """Message d'un identifiant refusé (valeur citée tronquée)."""
    shown = raw if len(raw) <= 80 else raw[:79] + "…"
    return (f"Identifiant « {shown} » non reconnu. Attendu : un id Lexis donné par une recherche "
            "(`EN_…`, `PS_…`, `JP_…`, `LG_SLD-LEGIARTI…_0WJN`, `LG_FULLTNC-…`, `SLD-LEGITEXT…`), "
            "ou un id Légifrance (LEGIARTI, LEGISCTA, JORFTEXT ou LEGITEXT suivi de 12 chiffres).")


def kind_of_id(docid: str) -> str:
    if docid.startswith("LG_SLD-LEGIARTI"):
        return "article"
    if docid.startswith("LG_SLD-LEGISCTA"):
        return "section"
    if docid.startswith("SLD-LEGITEXT"):
        return "code"
    if docid.startswith("LG_FULLTNC"):
        return "texte"
    if docid.startswith("CC_"):
        return "convention"
    return "autre"
