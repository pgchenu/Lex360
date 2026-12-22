"""Identifiants de documents : forme acceptée et familles par préfixe.

Seule source de Lex360 à ce sujet : validation des paramètres d'outils (`legis.ids.require_id`),
masquage dans les tickets GitHub (`issue_report`), durée de cache (`disk_cache`) et rendu
Markdown ou texte (`client`).

Forme relevée sur 8 655 identifiants réels (corpus local, 18 préfixes) : deux majuscules, « _ »,
puis lettres, chiffres, « _ » et « - » (`EN_KEJC-238100_0KR8`, `PS_SJS_202435SOMMAIREPS_2_0KU2`) ;
un code entier est `SLD-LEGITEXT…`. La forme ne se limite pas aux préfixes connus : Lexis en a
d'autres, et un préfixe inconnu ne présente aucun risque (ni « / », ni « . », ni « ? »).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_TAIL = r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}"
_LEXIS_ID_RE = re.compile(rf"(?:[A-Z]{{2}}_|SLD-){_TAIL}")
LEGIFRANCE_PREFIXES = ("LEGI", "JORF", "KALI", "CNIL", "JURI", "CETA", "CONS")

# Masquage : un chiffre est exigé, ce qu'a tout identifiant réel, pour laisser lisibles les noms
# comme LEX360_NO_CACHE ou NO_PROXY.
_MASK_RE = re.compile(
    rf"(?<![A-Za-z0-9])(?:[A-Z]{{2}}_|SLD-)(?=[A-Za-z0-9_-]*[0-9]){_TAIL}"
    rf"|(?:{'|'.join(LEGIFRANCE_PREFIXES)})[A-Z]{{2,6}}[0-9]{{6,}}[A-Za-z0-9_-]*")


@dataclass(frozen=True)
class Family:
    cache: str  # catégorie de disk_cache.KINDS
    markdown: bool = False  # contenu structuré par des titres : rendu en Markdown


_DOCTRINE = Family("doctrine", markdown=True)
_DECISION = Family("decision")
_LEGIS = Family("legis")
FAMILIES = {
    "EN_": _DOCTRINE,  # fascicule JurisClasseur
    "EF_": _DOCTRINE,  # synthèse
    "PS_": _DOCTRINE,  # article de revue
    "FP_": _DOCTRINE,  # fiche pratique
    "FO_": _DOCTRINE,  # formule
    "KC_": _DOCTRINE,  # actualité
    "JP_": _DECISION, "JU_": _DECISION, "JK_": _DECISION,
    "JA_": _DECISION, "JS_": _DECISION,  # analyses et sommaires JurisData
    "CE_": _DECISION,  # Cour européenne des droits de l'homme
    # Une publication au Journal officiel ne change pas plus qu'une décision.
    "JO_": _DECISION, "JF_": _DECISION,
    "EU_": _LEGIS,  # Union européenne : textes et décisions
    "LG_": Family("legis", markdown=True),  # article ou texte de loi
    "CC_": Family("legis", markdown=True),  # convention collective
    "SLD-": _LEGIS,  # code entier
    "BF_": _LEGIS, "BO_": _LEGIS,  # BOFiP, bulletins officiels
    "RA_": _LEGIS, "RM_": _LEGIS, "IP_": _LEGIS,
}


def family(doc_id: str) -> Family:
    """Famille d'un document d'après son préfixe (inconnu : durée de cache la plus courte, texte brut)."""
    return FAMILIES.get(doc_id[:4] if doc_id.startswith("SLD-") else doc_id[:3], _LEGIS)


def is_lexis_id(text: str) -> bool:
    return bool(_LEXIS_ID_RE.fullmatch(text))


def clean(raw: str) -> str:
    """Identifiant débarrassé de ce qu'un copier-coller ajoute autour (espaces, `…`, « … », "…")."""
    return (raw or "").strip(" \t\r\n\u00a0\u202f`'\"«»")


def mask(text: str) -> str:
    """Texte dont tous les identifiants de documents, Lexis ou Légifrance, sont masqués."""
    return _MASK_RE.sub("[id masqué]", text)
