"""Analyse d'une citation collée telle quelle (« art. 1240 C. civ. ») en champs structurés."""

from __future__ import annotations

import re

from lex360.legis.codes import code_aliases
from lex360.legis.ids import RE_LEGI, RE_NOR, lexis_id_from_legi, normalize_id
from lex360.legis.normalize import RE_DATE_FR, norm, norm_article

_RE_ARTICLE = re.compile(r"\bart(?:icles?|\.)?\s*([LRDA]?\.?\s*\d+(?:-\d+)*)", re.I)
# Fin d'une citation comme « art. L. 1234-9 » ou « D. 123-4 » : le premier nombre n'est pas une année.
_RE_ARTICLE_NUMBER = re.compile(r"(?:\bart(?:icles?|\.)?\s*[LD]\.\s*[\d-]+|\b[LD]\.\s*(?!(?:19|20)\d\d-)\d{3,4}-\d+)$", re.I)
# Ordre significatif : les natures composées avant « loi » et « décret ».
_NATURES_RX = [
    ("loi organique", r"loi\s+organique|l\.\s*org\.?|lo"), ("loi constitutionnelle", r"loi\s+constitutionnelle"),
    ("ordonnance", r"ordonnance|ord\."), ("décret-loi", r"d[ée]cret-loi"),
    ("décret", r"d[ée]cret|d[ée]cr\.|d\."), ("arrêté", r"arr[êe]t[ée]|arr\."), ("loi", r"loi|l\."),
    ("circulaire", r"circulaire|circ\."), ("instruction", r"instruction"),
]


def parse_reference(text: str) -> dict[str, str]:
    """Repli facultatif : analyse une citation collée telle quelle (« art. 1240 C. civ. »,
    « loi n° 2016-1691 art. 17 », un NOR, un id). Retourne des champs structurés
    (id, nor, code, nature, numero, article, date_texte ou titre)."""
    t = (text or "").strip()
    if not t:
        return {}
    return (_parse_id(t) or _parse_nor(t) or _parse_numbered_text(t) or _parse_dated_text(t)
            or _parse_code_article(t) or {"titre": t})


def _parse_id(t: str) -> dict[str, str] | None:
    """Id Lexis ou Légifrance, seul ou au milieu d'un texte (URL Légifrance…)."""
    nid = normalize_id(t)
    if nid and not RE_NOR.match(t) and " " not in t:
        return {"id": nid}
    m = RE_LEGI.search(t)
    return {"id": lexis_id_from_legi(m.group(0)) or ""} if m else None


def _parse_nor(t: str) -> dict[str, str] | None:
    for token in re.findall(r"\b[A-Z0-9]{10,12}\b", t):
        if RE_NOR.match(token):
            return {"nor": token, **_article_field(t)}
    return None


def _parse_numbered_text(t: str) -> dict[str, str] | None:
    """« loi n° 2016-1691 du 9 décembre 2016, art. 17 »."""
    has_code = _find_code_alias(t, min_length=3) is not None
    for nature, rx in _NATURES_RX:
        m = re.search(rf"(?<![\w-])(?:{rx})\s*(?:n°|no|nº|num\.?)?\s*(\d{{2,4}}-\d{{1,5}})\b", t, re.I)
        # « L. 1234-9 » ou « D. 123-4 » suivis d'un nom de code : un article, pas une loi.
        if not m or (nature in ("décret", "loi") and (has_code or _RE_ARTICLE_NUMBER.search(t[:m.end()]))):
            continue
        out = {"nature": nature, "numero": m.group(1), **_article_field(t[m.end():])}
        d = RE_DATE_FR.search(t)
        if d:
            out["date_texte"] = d.group(0)
        return out
    return None


def _parse_dated_text(t: str) -> dict[str, str] | None:
    """« arrêté du 12 mars 2020 relatif à… » : textes le plus souvent cités sans numéro.
    `titre` : l'objet du texte, après sa date ("" s'il n'est pas donné)."""
    d = RE_DATE_FR.search(t)
    if not d:
        return None
    for nature, rx in _NATURES_RX:
        if nature in ("arrêté", "circulaire", "instruction") and re.search(rf"(?<!\w)(?:{rx})\s+du\s", t, re.I):
            subject = t[d.end():].strip(" ,;.")
            # « art. 3 de l'arrêté du … » ou « arrêté du …, art. 3 » ; plus loin, l'article est celui d'un autre texte.
            after = _RE_ARTICLE.match(subject)
            article = _article_field(t[:d.start()]) or _article_field(after.group(0) if after else "")
            return {"nature": nature, "date_texte": d.group(0),
                    "titre": subject[after.end() if after else 0:].strip(" ,;."), **article}
    return None


def _parse_code_article(t: str) -> dict[str, str] | None:
    """« art. L. 1234-9 du code du travail », « 1240 c. civ. »."""
    alias = _find_code_alias(t)
    if alias is None:
        return None
    out = {"code": alias}
    m = re.search(r"\b(?:art(?:icle|\.)? )?((?:[lrda] ?)?\d+(?:-\d+)*)\b", _padded(t).replace(alias, " ", 1))
    if m:
        number = m.group(1)
        out["article"] = norm_article(number.replace(" ", "") if re.match(r"^[lrda] ?\d", number) else number)
    return out


def _article_field(t: str) -> dict[str, str]:
    m = _RE_ARTICLE.search(t)
    return {"article": norm_article(m.group(1))} if m else {}


def _padded(t: str) -> str:
    return " " + norm(t) + " "


def _find_code_alias(t: str, min_length: int = 1) -> str | None:
    """Alias de code le plus long présent dans la citation."""
    low = _padded(t)
    for alias in sorted(code_aliases(), key=len, reverse=True):
        if len(alias) >= min_length and re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", low):
            return alias
    return None
