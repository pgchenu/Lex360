"""Table des 77 codes : libellés Lexis, abréviations usuelles, recherche approchée."""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

from lex360 import settings
from lex360.legis.normalize import norm
from lex360.wording import counted

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Abréviations usuelles -> clé Lexis NC_… (le reste vient des libellés Lexis).
ABBR = {
    "c civ": "NC_CCIVIL", "cciv": "NC_CCIVIL", "cc": "NC_CCIVIL",
    "c com": "NC_CCOMMER", "ccom": "NC_CCOMMER", "c trav": "NC_CTRAV", "ct": "NC_CTRAV",
    "cpc": "NC_CPROCV", "c pr civ": "NC_CPROCV", "c proc civ": "NC_CPROCV",
    "cpp": "NC_CPROPEN", "c pr pen": "NC_CPROPEN", "c proc pen": "NC_CPROPEN",
    "c pen": "NC_CPENAL", "cp": "NC_CPENAL", "c consom": "NC_CCONSO", "c conso": "NC_CCONSO",
    "c cons": "NC_CCONSO", "css": "NC_CSECU", "c secu soc": "NC_CSECU", "cgi": "NC_CIMPOT",
    "lpf": "NC_CPRFISC", "cmf": "NC_CMOFIN", "c mon fin": "NC_CMOFIN", "cpi": "NC_CPROINT",
    "csp": "NC_CSANTE", "c sante publ": "NC_CSANTE", "casf": "NC_CACTSOC", "cch": "NC_CCONSTR",
    "c urb": "NC_CURBA", "c env": "NC_CENV", "cgct": "NC_CCOLTER", "cja": "NC_CJUSAM",
    "coj": "NC_CORGJUD", "cpce": "NC_CPCEXEC", "crpa": "NC_CCRPA", "ceseda": "NC_CETRANG",
    "cgfp": "NC_CGEFONPU", "c assur": "NC_CASSUR", "c educ": "NC_CEDU", "crpm": "NC_CRURAL",
    "c rur": "NC_CRURAL", "c route": "NC_CROUTE", "c transp": "NC_CTRANSPORT",
    "c sport": "NC_CSPORT", "c patr": "NC_CPATRI", "ccp": "NC_CCOPUBL", "c mut": "NC_CMUTUAL",
    "csi": "NC_CSECUINT", "c energie": "NC_CENERGIE", "c douanes": "NC_CDOUANE",
    "cjf": "NC_CJURFIN", "cjpm": "NC_CJUSPENMI", "c defense": "NC_CDEFENS",
    "cgppp": "NC_CGPPP", "c elect": "NC_CELECT", "c tourisme": "NC_CTOURISM",
    "c rech": "NC_CRECHERCHE", "c penit": "NC_CPENIT", "c exprop": "NC_CEXPRO",
}

_codes_cache: list[dict] | None = None


def load_codes(force: bool = False) -> list[dict]:
    """[{nc, label, count, toc}] : cache utilisateur s'il existe, sinon l'instantané livré."""
    global _codes_cache
    if _codes_cache is not None and not force:
        return _codes_cache
    for p in (settings.USER_DIR / "codes.json", DATA_DIR / "codes.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                _codes_cache = data
                return data
        except (OSError, ValueError):
            continue
    _codes_cache = []
    return _codes_cache


def _label_variants(label: str) -> set[str]:
    base = re.sub(r"\s*\(.*?\)", "", label)
    return {norm(label), norm(base)}


def code_aliases() -> dict[str, str]:
    """alias normalisé -> NC_ (libellés Lexis, libellés sans parenthèses, abréviations)."""
    codes = load_codes()
    known = {c["nc"] for c in codes}
    al = {k: v for k, v in ABBR.items() if v in known or not known}
    for c in codes:
        for v in _label_variants(c["label"]):
            al[v] = c["nc"]
    return al


def code_by_nc(nc: str) -> dict | None:
    return next((c for c in load_codes() if c["nc"] == nc), None)


def find_code(text: str) -> tuple[dict | None, list[dict]]:
    """Résout un code (libellé exact, abréviation, saisie approchée).

    Retourne (code, candidats). `code` est None si ambigu ou inconnu ; `candidats`
    contient alors les libellés les plus proches.
    """
    t = norm(text)
    if not t:
        return None, []
    al = code_aliases()
    nc = al.get(t) or (al.get(t.replace("code ", "code de ", 1)) if t.startswith("code ") else None)
    if nc:
        return code_by_nc(nc), []
    codes = load_codes()
    sub = [c for c in codes if t in norm(c["label"])]
    if len(sub) == 1:
        return sub[0], []
    pool = sub or codes
    labs = {norm(c["label"]): c for c in pool}
    # Tous les libellés qui contiennent la saisie ; à défaut, les cinq qui lui ressemblent le plus.
    close = difflib.get_close_matches(t, list(labs), n=len(sub) or 5, cutoff=0.5 if not sub else 0.0)
    return None, [labs[k] for k in close]


def format_codes(filtre: str = "", compact: bool = False) -> str:
    codes = sorted(load_codes(), key=lambda c: c["label"])
    if filtre:
        f = norm(filtre)
        codes = [c for c in codes if f in norm(c["label"]) or ABBR.get(f) == c["nc"]]
    if not codes:
        return f"Aucun code ne correspond à « {filtre} »."
    if compact:
        return " ; ".join(c["label"] for c in codes)
    rev: dict[str, list[str]] = {}
    for ab, nc in ABBR.items():
        rev.setdefault(nc, []).append(ab)
    lines = [f"{counted(len(codes), 'code')}. Passez le **libellé exact** dans `code` (les abréviations usuelles sont aussi acceptées).\n"]
    for c in codes:
        abbr = ", ".join(sorted(rev.get(c["nc"], []), key=len))
        lines.append(f"- {c['label']}" + (f"  (abrév. : {abbr})" if abbr else ""))
    return "\n".join(lines)
