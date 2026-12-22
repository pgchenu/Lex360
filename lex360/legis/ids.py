"""Identifiants Lexis (LG_SLD-…, LG_FULLTNC-…) et Légifrance (LEGIARTI…, JORFTEXT…)."""

from __future__ import annotations

import re

RE_LEGI = re.compile(r"(?<![A-Za-z0-9])(LEGIARTI|LEGITEXT|LEGISCTA|JORFTEXT|JORFARTI|JORFSCTA)(\d{12})(?!\d)")
RE_LEXIS_ID = re.compile(r"^(?:LG_|JP_|JU_|JK_|JA_|EN_|PS_|FP_|JF_|CC_|KC_|IP_|EU_|SLD-)\S+$")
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
    """Accepte un id Lexis (tel quel) ou Légifrance (converti). None si inintelligible."""
    raw = (raw or "").strip()
    if not raw:
        return None
    m = RE_LEGI.fullmatch(raw)
    if m:
        return lexis_id_from_legi(raw)
    if RE_LEXIS_ID.match(raw):
        return raw
    m = RE_LEGI.search(raw)
    return lexis_id_from_legi(m.group(0)) if m else None


def kind_of_id(docid: str) -> str:
    if docid.startswith("LG_SLD-LEGIARTI"):
        return "article"
    if docid.startswith("LG_SLD-LEGISCTA"):
        return "section"
    if docid.startswith("SLD-LEGITEXT"):
        return "code"
    if docid.startswith("LG_FULLTNC"):
        return "texte"
    if docid.startswith(("CC_", "KC_")):
        return "convention"
    return "autre"
