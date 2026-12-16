"""Législation et réglementation françaises via Lexis 360.

Résolution de références structurées (code + article, nature + numéro, NOR, id),
lecture d'articles et de textes avec annotations LexisNexis, plan paresseux,
décisions et doctrine citantes. Tout passe par `client.transport` (JSON/SSE) et
n'utilise JAMAIS `/api/navigation/links` pour l'essentiel : cet endpoint
(graphe interne de Lexis) échoue de façon déterministe sur les articles très cités.

Les fonctions publiques retournent du Markdown compact (français) destiné à un LLM.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import difflib
import itertools
import json
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup

from lex360 import disk_cache
from lex360.exceptions import GRAPH_UNCOMPUTABLE_THRESHOLD, Lex360Error, NotFoundError
from lex360.models import LegisTarget, LegisVersion
from lex360.private_files import restrict, write_private
from lex360.text import document_html, flat_text

try:  # nouvelles classes du transport (peuvent arriver après ce module)
    from lex360.exceptions import GraphTimeoutError
except ImportError:  # pragma: no cover
    class GraphTimeoutError(Lex360Error):  # type: ignore[no-redef]
        pass

DATA_DIR = Path(__file__).parent / "data"
USER_DIR = Path.home() / ".lex360"
DEFAULT_CAP = 8000
HOT_THRESHOLD = 5000  # au-delà : article « très cité », on n'appelle jamais /links

NATURES = [
    "loi", "loi organique", "loi constitutionnelle", "ordonnance", "décret",
    "décret-loi", "arrêté", "circulaire", "instruction", "convention collective",
]


# ──────────────────────────────────────────────
# Normalisation
# ──────────────────────────────────────────────

def norm(s: str) -> str:
    """Minuscules, sans accents ni ponctuation (pour comparer des libellés)."""
    s = unicodedata.normalize("NFKD", (s or "").lower().replace(" ", " "))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[’'`]", " ", s)
    s = re.sub(r"[^a-z0-9 -]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_article(a: str) -> str:
    """« l1234-9 » / « L 1234-9 » -> « L. 1234-9 » ; « 1240 » inchangé."""
    a = re.sub(r"^\s*(?:art(?:icles?|\.)?)\s*", "", (a or "").replace(" ", " "), flags=re.I).strip()
    m = re.match(r"^([LRDAlrda])\.?\s*(\d.*)$", a)
    if m:
        rest = re.sub(r"\s+", " ", m.group(2)).strip()
        return f"{m.group(1).upper()}. {rest}"
    return re.sub(r"\s+", " ", a)


def _akey(a: str) -> str:
    """Clé de comparaison d'un numéro d'article (sans espaces ni points)."""
    return re.sub(r"[\s.]", "", (a or "")).lower()


def ms_date(t: int | None) -> str | None:
    if t is None:
        return None
    if t > 3e13:
        return None  # « sans fin »
    return dt.datetime.fromtimestamp(t / 1000, dt.UTC).strftime("%Y-%m-%d")


def iso_to_ms(d: str) -> int:
    return int(dt.datetime.fromisoformat(d).replace(tzinfo=dt.UTC).timestamp() * 1000)


def check_date(d: str) -> str:
    try:
        dt.date.fromisoformat(d)
    except ValueError as e:
        raise ValueError(f"Date invalide « {d} » : utilisez le format ISO AAAA-MM-JJ (ex. 2019-01-01).") from e
    return d


# ──────────────────────────────────────────────
# Identifiants
# ──────────────────────────────────────────────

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


# ──────────────────────────────────────────────
# Table des codes (libellés Lexis + abréviations)
# ──────────────────────────────────────────────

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
    for p in (USER_DIR / "codes.json", DATA_DIR / "codes.json"):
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
    close = difflib.get_close_matches(t, list(labs), n=5, cutoff=0.5 if not sub else 0.0)
    return None, [labs[k] for k in close][:5]


def format_codes(filtre: str = "", compact: bool = False) -> str:
    codes = sorted(load_codes(), key=lambda c: c["label"])
    if filtre:
        f = norm(filtre)
        codes = [c for c in codes if f in norm(c["label"])]
    if not codes:
        return f"Aucun code ne correspond à « {filtre} »."
    if compact:
        return " ; ".join(c["label"] for c in codes)
    rev: dict[str, list[str]] = {}
    for ab, nc in ABBR.items():
        rev.setdefault(nc, []).append(ab)
    lines = [f"{len(codes)} code(s). Passez le **libellé exact** dans `code` (les abréviations usuelles sont aussi acceptées).\n"]
    for c in codes:
        abbr = ", ".join(sorted(rev.get(c["nc"], []), key=len)[:3])
        lines.append(f"- {c['label']}" + (f"  (abrév. : {abbr})" if abbr else ""))
    return "\n".join(lines)


def refresh_codes(client) -> list[dict]:
    """Reconstruit la table depuis Lexis (agrégat CODE + un hit par code pour l'id d'arbre).

    Écrit ~/.lex360/codes.json (prioritaire sur l'instantané livré). ~80 requêtes.
    """
    body = _search_body("", [{"name": "typeDoc", "values": ["CODES"]}], size=0, aggregations=["CODE"])
    data = client.transport.post("/api/recherche//aggregate", body)
    buckets: list[dict] = []
    for agg in data if isinstance(data, list) else []:
        if str(agg.get("key", "")).lower() == "code":
            buckets = agg.get("buckets", [])
    out = []
    for b in buckets:
        nc, label = b.get("code"), b.get("key")
        if not nc or nc == "NC_" or not label or nc == "NC_CFORET":
            continue
        toc = None
        try:
            r = _raw_search(client, "", [{"name": "typeDoc", "values": ["CODES"]}, {"name": "code", "values": [label]}], size=1)
            for h in r["data"].get("hits", []):
                toc = (h["source"].get("legislation") or {}).get("tocId") or toc
        except Lex360Error:
            pass
        out.append({"nc": nc, "label": label, "count": b.get("count"), "toc": toc})
    if out:
        with contextlib.suppress(OSError):
            write_private(USER_DIR / "codes.json", json.dumps(out, ensure_ascii=False, indent=1))
        global _codes_cache
        _codes_cache = out
    return out


# ──────────────────────────────────────────────
# Recherche brute
# ──────────────────────────────────────────────

def _search_body(q, filters, *, size=10, offset=0, sort="SCORE", order="DESC",
                 date_from: int | str = 0, date_to: int | str | None = None, aggregations=None) -> dict:
    return {
        "q": q, "project": "all", "highlight": False, "offset": offset, "size": size,
        "from": str(date_from), "to": str(date_to if date_to is not None else int(time.time() * 1000)),
        "filters": filters or [], "sorts": [{"field": sort, "order": order}],
        "aggregations": aggregations or [], "relevanceProfile": None, "combining": None, "fields": None,
    }


def _raw_search(client, q, filters, *, cache_kind: str = "legis", **kw) -> dict:
    """Recherche interne. Cache disque : « legis » (résolution d'un code, d'un texte : 1 jour,
    copie périmée servie si Lexis est en panne), « graph » pour les listes citantes."""
    with disk_cache.kind_override(cache_kind):
        return client.transport.post("/api/recherche//search", _search_body(q, filters, **kw))


def _hits(resp: dict) -> list[dict]:
    return (resp.get("data") or {}).get("hits") or []


F_CODES = {"name": "typeDoc", "values": ["CODES"]}
F_LEGIS = {"name": "typeDoc", "values": ["LEGISLATION_FRANCAISE"]}
F_CC = {"name": "typeDoc", "values": ["CONVENTION_COLLECTIVE"]}


def hit_card(h: dict) -> dict:
    s = h.get("source") or {}
    d, leg = s.get("document") or {}, s.get("legislation") or {}
    return {
        "id": h["id"], "titre": d.get("title") or "", "type": d.get("type"),
        "date": ms_date(d.get("date")), "statut": leg.get("statutJuridique"),
        "debut": ms_date(leg.get("dateDebutValidite")), "fin": ms_date(leg.get("dateFinValidite")),
        "debut_ms": leg.get("dateDebutValidite"), "fin_ms": leg.get("dateFinValidite"),
        "nc": leg.get("nomCode"), "code_label": leg.get("nomCodeLabel"), "toc": leg.get("tocId"),
        "article": leg.get("numeroArticle"), "legi": legi_of(h["id"]),
        "leg_type": leg.get("type"), "idcc": _idcc(d),
    }


def _idcc(d: dict) -> str | None:
    for sig in d.get("signatures") or []:
        m = re.fullmatch(r"\d+#TT_LCCOLNAT\|(\d{3,5})", sig)
        if m:
            return m.group(1)
    return None


def card_label(c: dict) -> str:
    if c.get("nc") and c.get("article"):
        return f"{c.get('code_label') or c['nc']}, art. {c['article']}"
    return (c.get("titre") or c["id"]).strip()


def _card_line(c: dict) -> str:
    extra = []
    if c.get("debut"):
        extra.append(f"en vigueur depuis {c['debut']}" if not c.get("fin") else f"{c['debut']} → {c['fin']}")
    elif c.get("date"):
        extra.append(c["date"])
    if c.get("idcc"):
        extra.insert(0, f"IDCC {c['idcc']}")
    return f"- {card_label(c)} — `{c['id']}`" + (f" ({'; '.join(extra)})" if extra else "")


# ──────────────────────────────────────────────
# Résolution
# ──────────────────────────────────────────────

@dataclass
class Resolution:
    """Résultat de la résolution d'une référence.

    `target` est renseigné si la résolution est certaine ; sinon `candidates`
    (cartes {id, titre, …}) et `message` guident le nouvel appel de l'agent.
    """
    target: LegisTarget | None = None
    candidates: list[dict] = field(default_factory=list)
    message: str = ""
    code: dict | None = None


RE_DATE_FR = re.compile(
    r"(\d{1,2}|1er)\s+(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+(\d{4})", re.I)
_NAT_RX = [
    ("loi organique", r"loi\s+organique|l\.\s*org\.?|lo"), ("loi constitutionnelle", r"loi\s+constitutionnelle"),
    ("ordonnance", r"ordonnance|ord\."), ("décret-loi", r"d[ée]cret-loi"),
    ("décret", r"d[ée]cret|d[ée]cr\.|d\."), ("arrêté", r"arr[êe]t[ée]|arr\."), ("loi", r"loi|l\."),
    ("circulaire", r"circulaire|circ\."), ("instruction", r"instruction"),
]


def parse_reference(text: str) -> dict:
    """Repli facultatif : analyse une citation collée telle quelle (« art. 1240 C. civ. »,
    « loi n° 2016-1691 art. 17 », un NOR, un id). Retourne des champs structurés."""
    t = (text or "").strip()
    out: dict[str, str] = {}
    if not t:
        return out
    nid = normalize_id(t)
    if nid and not RE_NOR.match(t) and " " not in t:
        return {"id": nid}
    m = RE_LEGI.search(t)
    if m:
        out["id"] = lexis_id_from_legi(m.group(0)) or ""
        return out
    for tok in re.findall(r"\b[A-Z0-9]{10,12}\b", t):
        if RE_NOR.match(tok):
            out["nor"] = tok
            am = re.search(r"\bart(?:icles?|\.)?\s*([LRDA]?\.?\s*\d+(?:-\d+)*)", t, re.I)
            if am:
                out["article"] = norm_article(am.group(1))
            return out
    low = " " + norm(t) + " "
    has_code = None
    for a in sorted(code_aliases(), key=len, reverse=True):
        if len(a) > 2 and re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low):
            has_code = a
            break
    for nat, rx in _NAT_RX:
        mm = re.search(rf"(?<![\w-])(?:{rx})\s*(?:n°|no|nº|num\.?)?\s*(\d{{2,4}}-\d{{1,5}})\b", t, re.I)
        if mm and not (nat in ("décret", "loi") and has_code):
            out.update(nature=nat, numero=mm.group(1))
            am = re.search(r"\bart(?:icles?|\.)?\s*([LRDA]?\.?\s*\d+(?:-\d+)*)", t[mm.end():], re.I)
            if am:
                out["article"] = norm_article(am.group(1))
            d = RE_DATE_FR.search(t)
            if d:
                out["date_texte"] = d.group(0)
            return out
    d = RE_DATE_FR.search(t)
    for nat, rx in _NAT_RX:
        if nat in ("arrêté", "circulaire", "instruction") and d and re.search(rf"(?<!\w)(?:{rx})\s+du\s", t, re.I):
            return {"nature": nat, "date_texte": d.group(0), "titre": t}
    for a in sorted(code_aliases(), key=len, reverse=True):
        if re.search(rf"(?<![a-z0-9]){re.escape(a)}(?![a-z0-9])", low):
            rest = low.replace(a, " ", 1)
            mm = re.search(r"\b(?:art(?:icle|\.)? )?((?:[lrda] ?)?\d+(?:-\d+)*)\b", rest)
            out["code"] = a
            if mm:
                out["article"] = norm_article(mm.group(1).replace(" ", "") if re.match(r"^[lrda] ?\d", mm.group(1)) else mm.group(1))
            return out
    return {"titre": t}


def _meta(client, docid: str) -> dict:
    return client.transport.get(f"/api/document/metadata/{docid}")


def card_from_metadata(docid: str, m: dict) -> dict:
    d, leg = m.get("document") or {}, m.get("legislation") or {}
    return {
        "id": docid, "titre": d.get("title") or "", "type": d.get("type"), "date": ms_date(d.get("date")),
        "statut": leg.get("statutJuridique"), "debut": ms_date(leg.get("dateDebutValidite")),
        "fin": ms_date(leg.get("dateFinValidite")), "debut_ms": leg.get("dateDebutValidite"),
        "fin_ms": leg.get("dateFinValidite"), "nc": leg.get("nomCode"), "code_label": leg.get("nomCodeLabel"),
        "toc": leg.get("tocId"), "article": leg.get("numeroArticle"), "legi": legi_of(docid),
        "leg_type": leg.get("type"),
    }


def _target_from_card(c: dict, kind: str | None = None, **kw) -> LegisTarget:
    return LegisTarget(
        kind=kind or kind_of_id(c["id"]), id=c["id"], label=card_label(c), legi=c.get("legi"),
        nc=c.get("nc"), code_label=c.get("code_label"), toc=c.get("toc"), article=c.get("article"),
        debut=c.get("debut"), fin=c.get("fin"), statut=c.get("statut"),
        debut_ms=c.get("debut_ms"), fin_ms=c.get("fin_ms"), **kw,
    )


def resolve_code_article(client, code: dict, article: str) -> Resolution:
    art = norm_article(article)
    q = f"{code['label']} {art}"
    resp = _raw_search(client, q, [F_CODES, {"name": "code", "values": [code["label"]]}], size=8)
    cards = [hit_card(h) for h in _hits(resp)]
    exact = [c for c in cards if c["nc"] == code["nc"] and _akey(c["article"]) == _akey(art) and c.get("leg_type", "ARTICLE") == "ARTICLE"]
    if exact:
        return Resolution(target=_target_from_card(exact[0], "article"), code=code)
    near = [c for c in cards if c.get("leg_type") == "ARTICLE"][:5]
    return Resolution(
        candidates=near, code=code,
        message=(f"Article « {art} » introuvable dans {code['label']}. "
                 + ("Articles voisins trouvés (rappelez avec `id`) :" if near else
                    "Vérifiez le numéro (format « L. 1234-9 », « R. 123-4 », « 1240 »).")))


def _title_score(c: dict, nature: str, numero: str | None, date_txt: str | None) -> int:
    t = c.get("titre") or ""
    s = 0
    if numero and re.search(rf"n°\s*{re.escape(numero)}\b", t):
        s += 2
    if nature and norm(t).startswith(norm(nature)) and not (nature == "loi" and norm(t).startswith("loi organique")):
        s += 2
    if date_txt:
        d = RE_DATE_FR.search(date_txt)
        if d and d.group(2).lower() in t.lower() and d.group(3) in t and d.group(1).replace("1er", "1") in t.replace("1er", "1"):
            s += 1
    return s


def resolve_text(client, nature: str, numero: str | None, date_txt: str | None = None,
                 titre: str | None = None, nor: str | None = None) -> Resolution:
    if nor:
        resp = _raw_search(client, nor, [F_LEGIS], size=3)
        cards = [hit_card(h) for h in _hits(resp)]
        if cards:
            return Resolution(target=_target_from_card(cards[0], "texte"))
        return Resolution(message=f"Aucun texte pour le NOR {nor}.")
    if nature == "convention collective":
        return resolve_convention(client, numero, titre)
    parts = [nature or "", f"n° {numero}" if numero else "", date_txt or "", titre if not numero else ""]
    q = " ".join(p for p in parts if p).strip()
    if not q:
        return Resolution(message="Précisez au moins `numero`, `nor`, ou `reference`.")
    resp = _raw_search(client, q, [F_LEGIS], size=10)
    scored = sorted(((_title_score(hit_card(h), nature, numero, date_txt), hit_card(h)) for h in _hits(resp)),
                    key=lambda x: -x[0])
    need = 4 if numero else 2
    if scored and scored[0][0] >= need and (len(scored) < 2 or scored[0][0] > scored[1][0] or not numero):
        return Resolution(target=_target_from_card(scored[0][1], "texte"))
    top = [c for s, c in scored if s >= 2][:5] or [c for _, c in scored[:5]]
    if numero and len(top) == 1 and scored[0][0] >= 2:
        return Resolution(target=_target_from_card(top[0], "texte"))
    return Resolution(candidates=top, message=(
        f"Référence ambiguë ou introuvable ({q}). Candidats (rappelez avec `id`) :" if top else f"Aucun texte pour « {q} »."))


def resolve_convention(client, numero: str | None, titre: str | None) -> Resolution:
    q = " ".join(x for x in [f"IDCC {numero}" if numero else "", titre or ""] if x)
    resp = _raw_search(client, q, [F_CC], size=8)
    cards = [hit_card(h) for h in _hits(resp)]
    fiches = [c for c in cards if c["id"].startswith("CC_SCC")]
    if numero:
        hit = [c for c in fiches if c.get("idcc") == numero.lstrip("0")]
        if len(hit) == 1:
            return Resolution(target=_target_from_card(hit[0], "convention"))
    if len(fiches) == 1:
        return Resolution(target=_target_from_card(fiches[0], "convention"))
    return Resolution(candidates=(fiches or cards)[:6],
                      message="Conventions collectives trouvées (rappelez avec `id`, de préférence la fiche `CC_SCC-…`) :")


def resolve(client, *, code: str = "", nature: str = "", numero: str = "", article: str = "",
            date: str = "", nor: str = "", id: str = "", reference: str = "", titre: str = "") -> Resolution:
    """Résout les champs structurés vers une cible Lexis. Aucun champ n'est obligatoire
    individuellement : `id` seul, `code`(+`article`), `nature`+`numero`, ou `nor`."""
    code, nature, numero, article = (code or "").strip(), (nature or "").strip().lower(), (numero or "").strip(), (article or "").strip()
    nor, id, reference, titre = (nor or "").strip(), (id or "").strip(), (reference or "").strip(), (titre or "").strip()
    date_txt = None
    if reference and not (id or code or nature or numero or nor):
        p = parse_reference(reference)
        id = p.get("id", id)
        code = p.get("code", code)
        nature = p.get("nature", nature)
        numero = p.get("numero", numero)
        article = p.get("article", article)
        nor = p.get("nor", nor)
        titre = p.get("titre", titre)
        date_txt = p.get("date_texte")
    if date and re.match(r"^\d{1,2}\s", date):  # date littérale d'un texte (« 9 décembre 2016 »)
        date_txt, date = date, ""
    if nature in ("lo", "loi org.", "l. org."):
        nature = "loi organique"
    if nature in ("decret", "décr.", "decr."):
        nature = "décret"
    if nature in ("arrete", "arr."):
        nature = "arrêté"
    if nature in ("ord.", "ord"):
        nature = "ordonnance"
    if nature in ("cc", "idcc", "convention", "ccn"):
        nature = "convention collective"
    if nature and nature not in NATURES:
        return Resolution(message=f"Nature « {nature} » inconnue. Valeurs : {', '.join(NATURES)}.")

    if id:
        nid = normalize_id(id)
        if not nid:
            return Resolution(message=f"Identifiant « {id} » non reconnu (attendu : id Lexis `LG_SLD-LEGIARTI…_0WJN`, `LG_FULLTNC-…`, `SLD-LEGITEXT…`, ou id Légifrance LEGIARTI/LEGISCTA/JORFTEXT/LEGITEXT).")
        if nid.startswith("SLD-LEGITEXT"):
            codes = load_codes()
            c = next((c for c in codes if c.get("toc") == nid), None)
            return Resolution(target=LegisTarget(kind="code", id=nid, label=(c or {}).get("label", nid), legi=legi_of(nid),
                                                 nc=(c or {}).get("nc"), code_label=(c or {}).get("label"), toc=nid), code=c)
        kind = kind_of_id(nid)
        if kind in ("article", "section", "texte"):
            try:
                card = card_from_metadata(nid, _meta(client, nid))
            except NotFoundError:
                return Resolution(message=f"Aucun document Lexis pour l'id « {nid} ». (Les anciennes versions d'articles ne sont pas toujours indexées.)")
            return Resolution(target=_target_from_card(card, kind, article_req=article or None))
        return Resolution(target=LegisTarget(kind=kind, id=nid, label=nid, legi=legi_of(nid)))

    if nature == "convention collective" or (not nature and not code and numero and re.fullmatch(r"\d{3,4}", numero)):
        return resolve_convention(client, numero, titre)

    if code and not nature:
        c, cands = find_code(code)
        if not c:
            lines = [f"Code « {code} » non reconnu. Voir `lister_codes`."]
            if cands:
                lines.append("Libellés proches : " + " ; ".join(x["label"] for x in cands))
            return Resolution(message=" ".join(lines))
        if not article:
            return Resolution(target=LegisTarget(kind="code", id=c.get("toc") or "", label=c["label"], nc=c["nc"],
                                                 code_label=c["label"], toc=c.get("toc")), code=c)
        r = resolve_code_article(client, c, article)
        return r

    if nor:
        r = resolve_text(client, nature, None, nor=nor)
    elif nature or numero or titre:
        r = resolve_text(client, nature, numero or None, date_txt, titre or None)
    else:
        return Resolution(message=("Précisez `code` + `article`, ou `nature` + `numero` (ex. nature=\"loi\", numero=\"2016-1691\"), "
                                   "ou `nor`, ou `id`."))
    if r.target and article:
        r.target.article_req = article
    return r


def format_candidates(res: Resolution) -> str:
    lines = [res.message] if res.message else []
    for c in res.candidates:
        lines.append(_card_line(c))
    return "\n".join(lines)


# ──────────────────────────────────────────────
# Contenu : récupération et nettoyage
# ──────────────────────────────────────────────

_html_cache: OrderedDict[str, str] = OrderedDict()  # LRU : une lecture remet en tête
_HTML_CACHE_MAX = 13
# Outils exécutés en parallèle (threads) : lecture, insertion et éviction sous verrou (sinon
# KeyError ou « dictionary changed size during iteration »). La requête reste hors verrou.
_html_lock = threading.Lock()


def fetch_html(client, docid: str) -> str:
    """HTML d'un document (SSE `records`), sans le JSON de liens qui suit (événements suivants)."""
    with _html_lock:
        cached = _html_cache.get(docid)
        if cached is not None:
            _html_cache.move_to_end(docid)
            return cached
    # Copie périmée servie par le cache disque (Lexis indisponible) : pas gardée en mémoire,
    # sinon elle serait resservie ensuite sans la note « version en cache ».
    stale_before = disk_cache.stale_count()
    # Pas de boucle ici : le transport rejoue déjà les requêtes ignorées par Lexis
    # (4 tentatives sous un budget de 25 s) ; rejouer encore doublait l'attente.
    raw = client.transport.get_text(f"/api/document/records/{docid}")
    html = document_html(raw, docid)  # IncompleteResponseError sans contenu
    if disk_cache.stale_count() > stale_before:
        return html
    with _html_lock:
        _html_cache[docid] = html  # deux threads ont pu charger le même document
        _html_cache.move_to_end(docid)
        while len(_html_cache) > _HTML_CACHE_MAX:
            _html_cache.popitem(last=False)
    return html


def _clean(s: str) -> str:
    s = s.replace(" ", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", s)).strip()


def _para_text(el) -> str:
    return _clean(el.get_text(" ", strip=True)).replace(" .", ".").replace(" ,", ",").replace(" )", ")").replace("( ", "(")


def parse_article_html(html: str) -> dict:
    """Extrait bandeau de version, texte et annotations (sections) d'un article de code."""
    soup = BeautifulSoup(html, "html.parser")
    meta = {m.get("name"): m.get("content") for m in soup.find_all("meta") if m.get("name") and m.get("name") != "selector"}
    banner = soup.select_one("div.enteteCodeCommentes")
    banner_lines = [_para_text(p) for p in banner.find_all("p")] if banner else []
    ab = soup.select_one("div.articleBlock")
    corps, liens = "", []
    if ab:
        for x in ab.select("div.moreLinksBlock"):
            liens.append(_para_text(x))
            x.decompose()
        for p in ab.select("p.titleLvl2, p.titleLvl1, p.titleLvl3, p.grayPara"):
            p.decompose()
        paras = [_para_text(p) for p in ab.find_all("p") if p.get_text(strip=True)]
        paras = [p for p in paras if not p.startswith("© Direction")]
        corps = "\n\n".join(paras)
    sections = parse_annotations(soup)
    upd = soup.select_one("span.annotationUpdateDate")
    auth = soup.select_one("div.codeAnnote")
    return {
        "meta": meta, "banner": banner_lines, "corps": corps, "related": liens,
        "annotations": sections, "ann_updated": flat_text(upd) if upd else None,
        "ann_author": _para_text(auth) if auth else None,
    }


def parse_annotations(soup) -> list[dict]:
    """Annotations LexisNexis -> sections [{n, path, level, text}] (une section par titre)."""
    body = soup.select_one("div.annotationBody")
    if not body:
        return []
    sections: list[dict] = []
    stack: dict[int, str] = {}
    cur: dict | None = None
    for tag in body.select("a.paraNum"):
        tag.decompose()
    for p in body.find_all("p"):  # le HTML Lexis imbrique des <h2> dans des <p> : on les sort
        h = p.find("h2")
        if h is not None:
            p.insert_before(h.extract())
    for el in body.find_all(["h2", "p", "li"]):
        if el.name == "h2" and any(c.startswith("titleLvl") for c in (el.get("class") or [])):
            lvl = next(int(c[-1]) for c in el["class"] if c.startswith("titleLvl"))
            title = _para_text(el)
            stack = {k: v for k, v in stack.items() if k < lvl}
            stack[lvl] = title
            cur = {"n": len(sections) + 1, "level": lvl, "title": title, "depth": len(stack) - 1,
                   "path": " › ".join(stack[k] for k in sorted(stack)), "text": []}
            sections.append(cur)
            continue
        if el.name == "p" and el.find_parent("li") is not None:
            continue
        tx = _para_text(el)
        if not tx:
            continue
        if cur is None:
            cur = {"n": len(sections) + 1, "level": 0, "title": "(introduction)", "path": "(introduction)", "depth": 0, "text": []}
            sections.append(cur)
        cur["text"].append(("• " if el.name == "li" else "") + tx)
    for s in sections:
        s["text"] = "\n".join(s["text"])
        s["chars"] = len(s["text"])
    return [s for s in sections if s["text"] or s["level"] in (1, 2)]


def format_annotations(sections: list[dict], mode: str, updated: str | None = None, author: str | None = None) -> str:
    """mode : « non », « plan », « tout », « s3,s5 » (numéros du plan) ou mot-clé."""
    mode = (mode or "plan").strip()
    if mode.lower() in ("non", "aucune", "no", "none", "false") or not sections:
        return "" if mode.lower() in ("non", "aucune", "no", "none", "false") else "_Pas d'annotation LexisNexis pour cette version._"
    total = sum(s["chars"] for s in sections)
    head = f"### Annotations LexisNexis ({total} car." + (f", {updated.lower()}" if updated else "") + ")"
    if author:
        head += f"\n_{author}_"
    if mode.lower() == "plan":
        lines = [head, "Plan (demandez une partie avec `annotations=\"s3\"`, `\"s3,s5\"`, un mot-clé, ou `\"tout\"`) :"]
        for s in sections:
            ind = "  " * s.get("depth", 0)
            lines.append(f"{ind}- s{s['n']} {s['title']} ({s['chars']} car.)" if s["chars"] else f"{ind}- s{s['n']} {s['title']}")
        return "\n".join(lines)
    if mode.lower() == "tout":
        chosen = sections
    elif re.fullmatch(r"\s*s\d+(\s*,\s*s\d+)*\s*", mode, re.I):
        wanted = {int(x) for x in re.findall(r"\d+", mode)}
        chosen = [s for s in sections if s["n"] in wanted]
    else:
        kw = norm(mode)
        chosen = [s for s in sections if kw in norm(s["path"]) or kw in norm(s["text"])]
        if not chosen:
            return head + f"\nAucune section d'annotation ne contient « {mode} » (essayez `annotations=\"plan\"`)."
        head += f" — filtre « {mode} » : {len(chosen)} section(s)"
    out = [head]
    for s in chosen:
        out.append(f"\n**s{s['n']} {s['path']}**\n{s['text']}" if s["text"] else f"\n**s{s['n']} {s['path']}**")
    return "\n".join(out)


# Lignes qui annoncent la suite (titre, en-tête de § ou de section, séparateur, ligne vide) :
# jamais en fin de page, reportées en tête de la page suivante avec ce qu'elles annoncent.
_LEADING_LINE_RE = re.compile(r"^(?:#{1,6}\s|<!--.*-->\s*$|---\s*$|\s*$)")


def _split_pages(text: str, cap: int) -> list[str]:
    pages: list[str] = []
    cur: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal cur, size
        carry: list[str] = []
        while len(cur) > 1 and _LEADING_LINE_RE.match(cur[-1]):
            carry.insert(0, cur.pop())
        if any(not _LEADING_LINE_RE.match(x) for x in cur):
            pages.append("\n".join(cur).rstrip("\n"))
        else:  # page faite seulement d'en-têtes : gardée telle quelle
            pages.append("\n".join(cur + carry).rstrip("\n"))
            carry = []
        while carry and not carry[0].strip():  # pas de ligne vide en tête de page
            carry.pop(0)
        cur, size = carry, sum(len(x) + 1 for x in carry)

    for line in text.split("\n"):
        if len(line) > cap:  # ligne géante : coupée net, après les en-têtes reportés
            if cur:
                flush()
            head = "\n".join(cur)
            room = max(cap - len(head) - 1, cap // 2) if cur else cap
            pages.append((head + "\n" if cur else "") + line[:room])
            line, cur, size = line[room:], [], 0
            while len(line) > cap:
                pages.append(line[:cap])
                line = line[cap:]
        if size + len(line) + 1 > cap and cur:
            flush()
        cur.append(line)
        size += len(line) + 1
    if cur:
        pages.append("\n".join(cur).rstrip("\n"))
    return [p for p in pages if p.strip()] or [text[:cap]]


def paginate(text: str, cap: int, page: int) -> str:
    """Découpe en pages de ~cap caractères (coupure sur saut de ligne) avec pied de page.

    Une page ne se termine jamais par un titre ou un en-tête (`<!-- § 6 — … -->`) dont le
    texte serait sur la page suivante. Une page inexistante donne un message explicite.
    """
    cap = max(1000, min(int(cap), 60000))
    page = max(1, int(page))
    pages = [text] if len(text) <= cap else _split_pages(text, cap)
    if page > len(pages):
        total = "1 page" if len(pages) == 1 else f"{len(pages)} pages"
        return (f"_Page {page} inexistante : {total} au total"
                + (f" (`page=1` à `page={len(pages)}`)." if len(pages) > 1 else " (`page=1`).") + "_")
    if len(pages) == 1:
        return text
    foot = f"\n\n_[page {page}/{len(pages)}"
    if page < len(pages):
        foot += f" — suite : même appel avec `page={page + 1}`"
    return pages[page - 1] + foot + "]_"


# ──────────────────────────────────────────────
# Versions d'un article de code
# ──────────────────────────────────────────────

_links_failed: set[str] = set()
# Articles cités plus de GRAPH_UNCOMPUTABLE_THRESHOLD fois : /links ne réussit jamais, on ne l'appelle plus.
_links_permanent: set[str] = set()
# Plafond de ces mémos (processus Desktop de longue durée) : au-delà, le mémo repart de zéro,
# ce qui ne coûte qu'un nouvel essai de /links par article.
_LINKS_MEMO_MAX = 1000


def _memo_add(memo: set[str], docid: str) -> None:
    if len(memo) >= _LINKS_MEMO_MAX:
        memo.clear()
    memo.add(docid)


def citing_count(client, docid: str) -> int:
    """Nombre exact de décisions citant l'article : 1 requête `aggregate` légère (25-150 ms).

    Le `search` plafonne `total` à 10 000 ; l'agrégat TYPEDOC donne le compte réel.
    Repli sur `search` (plafonné) si la forme de la réponse n'est pas celle attendue.
    """
    filters = [{"name": "typeDoc", "values": ["JURISPRUDENCE"]}, {"name": "legiFiltre", "values": [docid]}]
    data = client.transport.post("/api/recherche//aggregate",
                                 _search_body("", filters, size=0, aggregations=["TYPEDOC"]))
    if isinstance(data, list):
        for agg in data:
            if str(agg.get("key", "")).lower() == "typedoc":
                return sum(int(b.get("count") or 0) for b in agg.get("buckets", [])
                           if b.get("code") == "JURISPRUDENCE")
        return 0
    resp = _raw_search(client, "", filters, size=0)
    return int((resp.get("data") or {}).get("total") or 0)


def links_skipped(docid: str, count: int | None) -> bool:
    """Vrai (et mémorisé) si l'article est cité au-delà du seuil : /links ne doit pas être appelé."""
    if docid in _links_permanent:
        return True
    if count is not None and count >= GRAPH_UNCOMPUTABLE_THRESHOLD:
        _memo_add(_links_permanent, docid)
        return True
    return False


def guard_links(client, docid: str) -> None:
    """Avant un appel direct à /links : lève GraphTimeoutError(permanent=True) sans l'appeler
    si l'article de code est cité plus d'~1 million de fois. Les autres ids (décisions,
    doctrine) ne passent pas par là : pas de requête en plus."""
    if not docid.startswith("LG_SLD-LEGIARTI"):
        return
    count: int | None = None
    if docid not in _links_permanent:
        try:
            count = citing_count(client, docid)  # 25-150 ms, évite un appel voué à l'échec (~14 s)
        except Lex360Error:
            count = None
    if links_skipped(docid, count):
        raise GraphTimeoutError(permanent=True, status_code=None)  # aucune requête /links : pas de statut HTTP


def _versions_from_links(client, docid: str) -> list[LegisVersion]:
    data = client.transport.get(f"/api/navigation/links/{docid}", {"jp": "false"})
    out: list[LegisVersion] = []
    for sec in data if isinstance(data, list) else []:
        if sec.get("qualif") == "COMBINING":
            for lk in sec.get("links", []):
                leg = ((lk.get("metas") or {}).get("legislation")) or {}
                out.append(LegisVersion(id=lk["docId"], debut_ms=lk.get("date") or leg.get("dateDebutValidite"),
                                        fin_ms=leg.get("dateFinValidite"), statut=leg.get("statutJuridique")))
    return out


def _versions_from_siblings(client, branch_id: str, nc: str, article: str, limit: int = 10) -> list[LegisVersion]:
    """Sondage des ids LEGIARTI consécutifs à partir de la 1re version (`lnf-branchversion`).

    Les versions chargées en bloc par Lexis portent des ids consécutifs ; les versions
    postérieures (ids isolés) restent hors d'atteinte -> trous détectés par l'appelant.
    """
    m = re.fullmatch(r"LEGIARTI(\d{12})", branch_id or "")
    if not m:
        return []
    base = int(m.group(1))
    out: list[LegisVersion] = []
    for k in range(limit):
        vid = f"LG_SLD-LEGIARTI{base + k:012d}_0WJN"
        try:
            c = card_from_metadata(vid, _meta(client, vid))
        except NotFoundError:
            break
        except Lex360Error:
            break
        if c["nc"] != nc or _akey(c["article"]) != _akey(article):
            break
        out.append(LegisVersion(id=vid, debut_ms=c["debut_ms"], fin_ms=c["fin_ms"], statut=c["statut"]))
    return out


@dataclass
class VersionLookup:
    versions: list[LegisVersion]
    method: str  # « liens », « ids consécutifs », « aucune »
    note: str = ""
    hot: bool = False
    permanent: bool = False  # cité plus d'~1 million de fois : limite connue de Lexis


def _contiguous(vs: dict[str, LegisVersion]) -> bool:
    """Vrai si les versions connues couvrent sans trou la période jusqu'à la version en vigueur."""
    ordered = sorted(vs.values(), key=lambda v: v.debut_ms or 0)
    return all(a.fin_ms is not None and b.debut_ms is not None and a.fin_ms == b.debut_ms
               for a, b in itertools.pairwise(ordered))


def collect_versions(client, head: LegisTarget, branch_id: str | None) -> VersionLookup:
    """Versions connues d'un article : tête + anciennes, sans dépendre de /links.

    1. Sondage des ids LEGIARTI consécutifs depuis la 1re version (`lnf-branchversion`) :
       robuste, 1 requête `metadata` par version.
    2. Si l'historique n'est pas complet (trou ; complet, il couvre toute date depuis la
       1re version), dernier recours : /links (COMBINING). Il échoue de façon déterministe sur les
       articles très cités (plafond de 10 000 décisions) ; l'échec est mémorisé et ne coûte
       qu'une fois. Compte des décisions citantes (1 `search` légère) pour qualifier l'article.
    """
    versions: dict[str, LegisVersion] = {head.id: LegisVersion(id=head.id, debut_ms=head.debut_ms, fin_ms=head.fin_ms, statut=head.statut)}
    method = "aucune"
    if branch_id:
        for v in _versions_from_siblings(client, branch_id, head.nc or "", head.article or ""):
            versions.setdefault(v.id, v)
        if len(versions) > 1:
            method = "ids consécutifs"

    complete = bool(branch_id and any(branch_id in v.id for v in versions.values())) and _contiguous(versions)
    hot = permanent = False
    if not complete and head.id not in _links_failed and head.id not in _links_permanent:
        count: int | None
        try:
            count = citing_count(client, head.id)  # exact (agrégat), déjà là pour qualifier l'article
        except Lex360Error:
            count = None
        hot = count is not None and count >= HOT_THRESHOLD
        if links_skipped(head.id, count):  # > ~1 M de décisions : /links échoue toujours, on ne l'appelle pas
            hot = permanent = True
        else:
            try:
                for v in _versions_from_links(client, head.id):
                    versions.setdefault(v.id, v)
                method = "liens" if method == "aucune" else "ids consécutifs + liens"
            except Lex360Error:  # GraphTimeoutError et autres 5xx : mémorisé, jamais bloquant
                _memo_add(_links_failed, head.id)
                hot = True
    elif head.id in _links_failed or head.id in _links_permanent:
        hot = True
        permanent = head.id in _links_permanent
    for v in versions.values():
        if v.fin_ms is None or v.statut is None:
            try:
                c = card_from_metadata(v.id, _meta(client, v.id))
                v.debut_ms, v.fin_ms, v.statut = c["debut_ms"] or v.debut_ms, c["fin_ms"], c["statut"]
            except Lex360Error:
                pass
    return VersionLookup(sorted(versions.values(), key=lambda v: v.debut_ms or 0), method, "", hot, permanent)


def version_at(vl: VersionLookup, date_iso: str) -> tuple[LegisVersion | None, str]:
    """Version en vigueur à `date_iso` parmi les versions connues, ou (None, explication)."""
    ms = iso_to_ms(date_iso)
    for v in vl.versions:
        if (v.debut_ms or 0) <= ms < (v.fin_ms or 4e13):
            return v, ""
    first = vl.versions[0].debut_ms if vl.versions else None
    if first and ms < first:
        return None, "date antérieure à la première version connue"
    return None, "la version en vigueur à cette date n'est pas récupérable"


def format_versions(vl: VersionLookup, read_id: str | None = None) -> str:
    lines = []
    prev = None
    for v in vl.versions:
        if prev is not None and prev.fin_ms and v.debut_ms and prev.fin_ms < v.debut_ms:
            lines.append(f"- ⚠ {ms_date(prev.fin_ms)} → {ms_date(v.debut_ms)} : version(s) NON récupérable(s) via Lexis")
        fin = ms_date(v.fin_ms) or "en vigueur"
        mark = " ← lue" if v.id == read_id else ""
        lines.append(f"- {ms_date(v.debut_ms) or '?'} → {fin} `{v.id}`{mark}")
        prev = v
    return "\n".join(lines)


LEGIFRANCE_HINT = ("Pour le texte exact à cette date, utilisez un MCP Légifrance (article + historique des versions) "
                   "ou consultez legifrance.gouv.fr.")


# ──────────────────────────────────────────────
# Textes non codifiés
# ──────────────────────────────────────────────

def _html_block_text(fragment: str) -> str:
    """Texte d'un fragment HTML : paragraphes et <br> -> sauts de ligne, le reste en ligne."""
    frag = re.sub(r"<br\s*/?>", "\n", fragment)
    frag = re.sub(r"</p>|</div>", "\n", frag)
    txt = BeautifulSoup(frag, "html.parser").get_text(" ")
    txt = txt.replace("\u00a0", " ")
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\s*\n\s*", "\n", txt).strip()
    txt = re.sub(r"^(Article\s+\S+)\s*\n\.-\s*", r"\1 .- ", txt)
    return re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", re.sub(r"\s+([.,;:])", r"\1", txt)))


def _split_articles(html: str) -> tuple[dict[str, str], list[str]]:
    """(articles {numéro: texte}, plan [lignes]) d'un texte non codifié."""
    parts = re.split(r'(?=<span class="bold textAlignCenter"><a name="article_)', html)
    arts: dict[str, str] = {}
    for p in parts[1:]:
        m = re.match(r'<span class="bold textAlignCenter"><a name="article_([^"]+)"', p)
        if not m:
            continue
        p = re.split(r'<div class="marginTopBottom14"><p class="textAlignCenter"><div class="bold textAlignCenter">', p)[0]
        arts[m.group(1)] = _html_block_text(p)
    return arts, _outline(html)


def _outline(html: str) -> list[str]:
    out: list[tuple[str, str]] = []
    for m in re.finditer(r'<div class="bold textAlignCenter">([^<]+)<a id="etl_title_\d+"|<a name="article_([^"]+)"', html):
        out.append(("T", m.group(1).strip()) if m.group(1) else ("A", m.group(2)))
    lines: list[str] = []
    cur = first = last = None
    for k, v in out:
        if k == "T":
            if cur:
                lines.append(f"- {cur}" + (f" (art. {first}–{last})" if first and first != last else (f" (art. {first})" if first else "")))
            cur, first, last = v, None, None
        else:
            first = first or v
            last = v
    if cur:
        lines.append(f"- {cur}" + (f" (art. {first}–{last})" if first and first != last else (f" (art. {first})" if first else "")))
    return lines


def _text_header(html: str) -> tuple[dict, str]:
    soup = BeautifulSoup(html, "html.parser")
    meta = {m.get("name"): m.get("content") for m in soup.find_all("meta") if m.get("name")}
    first = soup.select_one("div#Legislation div.textAlignCenter")
    head = _para_text(first) if first else ""
    return meta, head


def _find_article(arts: dict[str, str], wanted: str) -> tuple[str | None, str | None]:
    """(clé, texte) de l'article demandé (« 17 », « L. 123-4 », « 3-1 », « premier »)."""
    w = re.sub(r"[^a-z0-9-]", "", norm(wanted).replace("premier", "1").replace("1er", "1"))
    for k, v in arts.items():
        if re.sub(r"[^a-z0-9-]", "", k.lower()) == w:
            return k, v
    w2 = re.sub(r"^[a-z]", "", w) if re.match(r"^[lrda]\d", w) else w
    for k, v in arts.items():
        if re.sub(r"[^a-z0-9-]", "", k.lower()).lstrip("lrda") == w2:
            return k, v
    return None, None


# ──────────────────────────────────────────────
# Outils (implémentations testables)
# ──────────────────────────────────────────────

def _fail(res: Resolution) -> str:
    return format_candidates(res) or res.message or "Référence introuvable."


def read_legal(client, *, code="", nature="", numero="", article="", date="", nor="", id="", reference="",
               annotations="plan", historique=False, max_car=DEFAULT_CAP, page=1) -> str:
    """Implémentation de `lire_texte_legal`."""
    if date:
        check_date(date)
    res = resolve(client, code=code, nature=nature, numero=numero, article=article, date=date,
                  nor=nor, id=id, reference=reference)
    if not res.target:
        return _fail(res)
    t = res.target
    if t.kind == "code":
        return (f"**{t.label}** — c'est un code entier. Parcourez-le avec `plan_texte(code=\"{t.label}\")` "
                f"puis lisez un article avec `lire_texte_legal(code=\"{t.label}\", article=\"…\")`.")
    if t.kind == "article":
        return _read_code_article(client, t, date, annotations, historique, max_car, page)
    if t.kind == "section":
        return (f"`{t.id}` est une section de code ({t.label}). Utilisez `plan_texte(noeud=\"{t.id}\", code=\"{t.code_label or ''}\")` "
                "pour la parcourir.")
    if t.kind == "texte":
        return _read_text(client, t, article or t.article_req or "", max_car, page, date)
    if t.kind == "convention":
        html = fetch_html(client, t.id)
        from lex360.text import html_to_markdown
        md = html_to_markdown(html)
        return paginate(f"## {t.label}\n`{t.id}`\n\n{md}", max_car, page)
    return "Type de document non géré ici : utilisez `lire_doctrine`, `lire_decision` ou `lire_texte` avec cet id."


def _read_code_article(client, t: LegisTarget, date, annotations, historique, max_car, page) -> str:
    head_html = fetch_html(client, t.id)
    parsed = parse_article_html(head_html)
    notes: list[str] = []
    vl: VersionLookup | None = None
    use_id, use_parsed = t.id, parsed  # le libellé (t.label) est le même pour toutes les versions
    need_versions = bool(historique or (date and t.debut_ms and iso_to_ms(date) < t.debut_ms))
    if need_versions:
        branch = (parsed["meta"].get("lnf-branchversion") or parsed["meta"].get("id-groupe"))
        vl = collect_versions(client, t, branch)
    if date and t.debut_ms and iso_to_ms(date) < t.debut_ms:
        assert vl is not None
        v, why = version_at(vl, date)
        if v and v.id != t.id:
            use_id = v.id
            use_parsed = parse_article_html(fetch_html(client, v.id))
        elif v is None:
            if vl.permanent:
                hot = (" (article cité plus d’un million de fois : limite connue de Lexis, qui ne sait pas "
                       "calculer l’historique de tels articles ; `/links` n’a pas été appelé)")
            else:
                hot = " (article très cité : Lexis ne sait pas calculer son historique)" if vl.hot else ""
            notes.append(
                f"⚠ **Version au {date} non récupérable{hot}** : {why}. "
                f"Texte en vigueur aujourd'hui (depuis {t.debut}) ci-dessous, à ne PAS utiliser comme texte applicable au {date}. "
                + LEGIFRANCE_HINT + (f" Id Légifrance de la version courante : {t.legi}." if t.legi else ""))
    elif date and t.fin and t.fin_ms and t.fin_ms < 3e13 and iso_to_ms(date) >= t.fin_ms:
        notes.append(f"⚠ Cette version est abrogée/remplacée depuis {t.fin}.")
    out = [f"## {t.label} — `{use_id}`" + (f" (Légifrance {legi_of(use_id)})" if legi_of(use_id) else "")]
    for b in use_parsed["banner"]:
        out.append(f"_{b}_")
    out += notes
    out += ["", use_parsed["corps"] or "_(texte vide)_"]
    if use_parsed["related"] and annotations.strip().lower() in ("tout",):
        out += ["", "**Liens relatifs** : " + " / ".join(use_parsed["related"])[:600]]
    ann = format_annotations(use_parsed["annotations"], annotations, use_parsed["ann_updated"], use_parsed["ann_author"])
    if ann:
        out += ["", ann]
    if vl and (historique or len(vl.versions) > 1):
        extra = ""
        if vl.method == "ids consécutifs":
            extra = " _(historique partiel : versions retrouvées par ids consécutifs ; des versions intermédiaires peuvent manquer)_"
        out += ["", f"### Versions connues ({len(vl.versions)}){extra}", format_versions(vl, use_id)]
    out += ["", f"_Suite : `jurisprudence_citant(id=\"{t.id}\")`, `doctrine_liee(id=\"{t.id}\")`._"]
    return paginate("\n".join(out), max_car, page)


def _read_text(client, t: LegisTarget, article: str, max_car: int, page: int, date: str) -> str:
    html = fetch_html(client, t.id)
    meta, head = _text_header(html)
    arts, outline = _split_articles(html)
    ent = ""
    lab = meta.get("combining-label")
    if lab:
        ent = f"_Consolidation : {lab}. Les textes non codifiés n'ont pas de version datée dans Lexis._"
    title = t.label[:300] if t.label else head[:300]
    out = [f"## {title}", f"`{t.id}` (Légifrance {t.legi or legi_of(t.id) or '?'})" + (f" — NOR {meta['nor']}" if meta.get("nor") else ""), ent]
    if date:
        out.append(f"⚠ `date` ignorée : Lexis ne donne que la consolidation courante des textes non codifiés. {LEGIFRANCE_HINT}")
    if article:
        k, txt = _find_article(arts, article)
        if txt is None or k is None:
            sample = ", ".join(list(arts)[:12])
            out.append(f"Article « {article} » introuvable dans ce texte ({len(arts)} articles : {sample}…).")
            out.append("\n".join(outline[:40]))
        else:
            out += ["", txt]
            nxt = list(arts)
            i = nxt.index(k)
            nav = [f"précédent : {nxt[i - 1]}" if i > 0 else "", f"suivant : {nxt[i + 1]}" if i + 1 < len(nxt) else ""]
            out.append("\n_" + " — ".join(x for x in nav if x) + "_")
    else:
        out += ["", f"{len(arts)} article(s). Plan (précisez `article=\"…\"` pour lire un article) :", *outline[:80]]
        if not outline and arts:
            out.append("Articles : " + ", ".join(list(arts)[:60]))
    return paginate("\n".join(x for x in out if x is not None), max_car, page)


# ──────────────────────────────────────────────
# Plan (arborescence paresseuse)
# ──────────────────────────────────────────────

_TREE_TTL = 7 * 86400
_TREE_MEM_MAX = 8  # arbres gardés en mémoire (~2 à 4 Mo chacun une fois chargés)
_TREE_FILES_MAX = 20  # fichiers tree_*.json gardés sur disque (~0,4 Mo chacun)
_tree_mem: OrderedDict[str, dict] = OrderedDict()
_tree_lock = threading.Lock()


def _tree_dir() -> Path:
    return USER_DIR / "cache"


def _tree_remember(toc: str, tree: dict) -> None:
    with _tree_lock:
        _tree_mem[toc] = tree
        _tree_mem.move_to_end(toc)
        while len(_tree_mem) > _TREE_MEM_MAX:
            _tree_mem.popitem(last=False)


def _tree_files() -> list[Path]:
    try:
        return list(_tree_dir().glob("tree_*.json"))
    except OSError:
        return []


def clear_tree_cache() -> int:
    """Supprime les arbres de codes (mémoire et fichiers) ; nombre de fichiers supprimés."""
    with _tree_lock:
        _tree_mem.clear()
    n = 0
    for p in _tree_files():
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n


def _tree_prune() -> None:
    """Ne garde que les _TREE_FILES_MAX fichiers les plus récents."""
    dated = []
    for p in _tree_files():
        with contextlib.suppress(OSError):
            dated.append((p.stat().st_mtime, p))
    dated.sort(reverse=True)
    for _, p in dated[_TREE_FILES_MAX:]:
        with contextlib.suppress(OSError):
            p.unlink()


def code_tree(client, toc: str) -> dict:
    """Arbre complet d'un code (1 appel, ~0,4 Mo ; cache mémoire LRU + disque 7 j). Jamais envoyé tel quel au LLM.

    Avec LEX360_NO_CACHE, aucun fichier n'est lu ni écrit (seule la mémoire du processus).
    """
    with _tree_lock:
        cached = _tree_mem.get(toc)
        if cached is not None:
            _tree_mem.move_to_end(toc)
            return cached
    use_disk = not disk_cache.disabled()
    f = _tree_dir() / f"tree_{toc}.json"
    if use_disk:
        try:
            if f.exists() and time.time() - f.stat().st_mtime < _TREE_TTL:
                # Arbre et dossier écrits en 0644/0755 par une version antérieure.
                restrict(f.parent, 0o700)
                restrict(f)
                tree = json.loads(f.read_text(encoding="utf-8"))
                _tree_remember(toc, tree)
                return tree
        except (OSError, ValueError):
            pass
    tree = client.transport.get(f"/api/navigation/codes/{toc}")
    if isinstance(tree, dict) and tree.get("root"):
        _tree_remember(toc, tree)
        if use_disk:
            # Dossier 0700, fichier 0600, remplacement atomique : un appel parallèle ne
            # lit jamais un JSON à moitié écrit.
            with contextlib.suppress(OSError):
                write_private(f, json.dumps(tree, ensure_ascii=False))
            _tree_prune()
    return tree if isinstance(tree, dict) else {}


def _find_node(nodes: list[dict], nid: str) -> dict | None:
    for n in nodes:
        if n.get("doc_id_stable") == nid:
            return n
        r = _find_node(n.get("children") or [], nid)
        if r:
            return r
    return None


def _node_label(n: dict) -> str:
    title = (n.get("title") or "").strip()
    ind = n.get("indice") or []
    if ind and isinstance(ind, list) and len(ind) >= 2 and isinstance(ind[0], dict):
        a = ind[0].get("title", "").replace("Article ", "").strip()
        b = ind[-1].get("title", "").replace("Article ", "").strip()
        return f"{title} [{a} → {b}]"
    return title


def plan(client, *, code="", id="", noeud="", profondeur=1, cap=120) -> str:
    """Implémentation de `plan_texte` : codes (arbre élagué) ou textes non codifiés (titres)."""
    profondeur = max(1, min(int(profondeur or 1), 4))
    res = resolve(client, code=code, id=id) if (code or id) else Resolution(message="Précisez `code` (libellé) ou `id`.")
    if not res.target:
        return _fail(res)
    t = res.target
    if t.kind == "texte":
        html = fetch_html(client, t.id)
        arts, outline = _split_articles(html)
        head = f"## Plan — {t.label}\n`{t.id}` — {len(arts)} article(s). Lire : `lire_texte_legal(id=\"{t.id}\", article=\"…\")`.\n"
        return head + ("\n".join(outline[:cap]) or "Aucun intertitre : articles " + ", ".join(list(arts)[:60]))
    toc = t.toc if t.kind == "code" else None
    if t.kind in ("article", "section") and t.toc:
        toc = t.toc
    if not toc:
        return "Cet identifiant n'a pas d'arborescence. Passez un `code` (voir `lister_codes`) ou l'id d'un texte `LG_FULLTNC-…`."
    tree = code_tree(client, toc)
    roots = tree.get("root") or []
    if not roots:
        return f"Plan indisponible pour « {t.label} » (arbre vide côté Lexis)."
    if noeud:
        nid = normalize_id(noeud) or noeud
        node = _find_node(roots, nid) or _find_node(roots, noeud)
        if not node:
            return f"Nœud « {noeud} » introuvable dans {t.label}. Repartez de `plan_texte(code=\"{t.label}\")`."
        nodes = node.get("children") or []
        title = f"{t.label} › {_node_label(node)}"
    else:
        nodes, title = roots, t.label
    lines: list[str] = []

    def walk(ns: list[dict], d: int) -> bool:
        for n in ns:
            if len(lines) >= cap or sum(len(x) for x in lines) > 7000:
                lines.append("… (tronqué : précisez `noeud=<id>` d'une sous-section pour descendre)")
                return False
            kids = n.get("children") or []
            nid = n.get("doc_id_stable") or ""
            is_art = nid.startswith("LG_SLD-LEGIARTI")
            lab = (n.get("title") or "").strip() if is_art else _node_label(n)
            more = f" — {len(kids)} sous-éléments" if kids and d + 1 >= profondeur else ""
            lines.append(f"{'  ' * d}- {lab} `{nid}`{more}")
            if kids and d + 1 < profondeur and not walk(kids, d + 1):
                return False
        return True

    walk(nodes, 0)
    return (f"## Plan — {title}\n_Descendre : `plan_texte(code=\"{t.label}\", noeud=\"<id>\")` ; "
            f"lire un article : `lire_texte_legal(id=\"<id article>\")`._\n" + "\n".join(lines))


# ──────────────────────────────────────────────
# Jurisprudence et doctrine citantes
# ──────────────────────────────────────────────

JURIDICTIONS = {
    "cass": "Cour de cassation", "cass.": "Cour de cassation", "cour de cassation": "Cour de cassation",
    "ca": "Cour d'appel", "cour d'appel": "Cour d'appel", "ce": "Conseil d'État", "conseil d'etat": "Conseil d'État",
    "conseil d'état": "Conseil d'État", "cc": "Conseil constitutionnel", "cph": "Conseil de prud'hommes",
    "prud'hommes": "Conseil de prud'hommes", "tj": "Tribunal judiciaire", "tc": "Tribunal de commerce",
    "caa": "Cour administrative d'appel", "ta": "Tribunal administratif",
}


def juridiction_label(j: str) -> str:
    return JURIDICTIONS.get((j or "").strip().lower(), (j or "").strip())


def _target_article_id(client, **kw) -> tuple[LegisTarget | None, str]:
    res = resolve(client, **kw)
    if not res.target:
        return None, _fail(res)
    return res.target, ""


def citing_decisions(client, *, code="", nature="", numero="", article="", nor="", id="", reference="",
                     juridiction="", depuis="", jusqua="", q="", page=1, taille=10, tri="date") -> str:
    """Implémentation de `jurisprudence_citant`."""
    t, err = _target_article_id(client, code=code, nature=nature, numero=numero, article=article, nor=nor, id=id, reference=reference)
    if not t:
        return err
    if t.kind not in ("article", "texte"):
        return "Indiquez un article précis (`code` + `article`) ou un texte (`nature` + `numero`)."
    taille = max(1, min(int(taille), 25))
    page = max(1, int(page))
    filters = [{"name": "typeDoc", "values": ["JURISPRUDENCE"]}, {"name": "legiFiltre", "values": [t.id]}]
    if juridiction:
        filters.append({"name": "classeJuridiction", "values": [juridiction_label(juridiction)]})
    frm = iso_to_ms(check_date(depuis)) if depuis else 0
    to = (iso_to_ms(check_date(jusqua)) + 86399999) if jusqua else None
    sort, order = ("DOCUMENT_DATE", "DESC") if tri != "pertinence" else ("SCORE", "DESC")
    if tri == "ancien":
        order = "ASC"
    resp = _raw_search(client, q or "", filters, size=taille, offset=(page - 1) * taille, sort=sort, order=order,
                       date_from=frm, date_to=to, cache_kind="graph")
    data = resp.get("data") or {}
    total, hits = int(data.get("total") or 0), _hits(resp)
    capped = total >= 10000 or (str(data.get("totalText", "")).startswith("+") and total >= 10000)
    crit = ", ".join(x for x in [juridiction_label(juridiction) if juridiction else "", f"depuis {depuis}" if depuis else "",
                                 f"jusqu'au {jusqua}" if jusqua else "", f"mot-clé « {q} »" if q else ""] if x)
    head = f"## Décisions citant {t.label}" + (f" ({crit})" if crit else "")
    if t.kind == "article" and t.fin and t.fin_ms and t.fin_ms < 3e13:
        head += f"\n_Version abrogée le {t.fin} : seules les décisions visant cette version sont listées._"
    if capped:
        head += ("\n**≥ 10 000 décisions (plafond Lexis, liste NON exhaustive).** Cet article est cité par une très grande part de la "
                 "jurisprudence : restreignez avec `juridiction`, `depuis`/`jusqua` et surtout un mot-clé `q` (ex. q=\"référé provision\").")
    else:
        head += f"\n{total} décision(s)" + (" — page " + str(page)) if total else "\nAucune décision."
    if not hits:
        return head
    seen: set[str] = set()
    rows = []
    for h in hits:
        s = h["source"]
        d = s.get("document") or {}
        j = s.get("jurisprudence") or {}
        title = re.sub(r"\s+", " ", d.get("title") or "")
        analyse = "_1_" in h["id"] or j.get("typeJp", "").upper().startswith("ANALYSE")
        key = re.sub(r"[^a-z0-9]", "", norm(title))
        if key in seen:
            continue
        seen.add(key)
        pub = j.get("codePublication") or d.get("codePublication")
        rows.append(f"- {title} — `{h['id']}`" + (" [analyse JurisData]" if analyse else "") + (f" [{pub}]" if pub and "BULL" in str(pub) else ""))
    nxt = ""
    if total > page * taille and (page * taille) < 10000:
        nxt = f"\n_Suite : même appel avec `page={page + 1}`. Lire une décision : `lire_decision(id)`._"
    return head + "\n" + "\n".join(rows) + nxt


def related_doctrine(client, *, code="", nature="", numero="", article="", nor="", id="", reference="",
                     type_doc="fascicules", page=1, taille=10) -> str:
    """Implémentation de `doctrine_liee` (recherche plein texte, jamais /links)."""
    t, err = _target_article_id(client, code=code, nature=nature, numero=numero, article=article, nor=nor, id=id, reference=reference)
    if not t:
        return err
    taille = max(1, min(int(taille), 20))
    if t.kind == "article" and t.code_label and t.article:
        q = f'"{t.article}" "{t.code_label.lower()}"'
        art_num = t.article
    elif t.kind == "texte":
        m = re.search(r"((?:LOI|Loi|loi|ORDONNANCE|DÉCRET|Décret|décret)[^()]{0,40}?n°\s*\d{2,4}-\d+)", t.label)
        q = f'"{m.group(1)}"' if m else f'"{t.label[:80]}"'
        art_num = None
    else:
        return "Indiquez un article (`code` + `article`) ou un texte (`nature` + `numero`)."
    dtype = "REVUES" if type_doc == "revues" else "DOCTRINE"
    resp = _raw_search(client, q, [{"name": "typeDoc", "values": [dtype]}], size=taille * 2,
                       offset=(max(1, page) - 1) * taille * 2, cache_kind="graph")
    data = resp.get("data") or {}
    rows = []
    for h in _hits(resp):
        s = h["source"]
        d, e, tx = s.get("document") or {}, s.get("encyclo") or {}, s.get("taxo") or {}
        cited = tx.get("leg_refcited_article") or []
        cites = bool(art_num and (art_num in cited or art_num.split(". ", 1)[-1] in cited))
        ttl = re.sub(r"\s+", " ", d.get("title") or "")[:200]
        day = ms_date(d.get("date"))
        rows.append((0 if cites else 1, f"- {ttl} — `{h['id']}`"
                     + (f" [{e.get('codePublicationLabel')}]" if e.get("codePublicationLabel") else "")
                     + (f" ({day[:4]})" if day else "")
                     + (" ✓ cite l'article" if cites else "")))
    rows.sort(key=lambda r: r[0])
    head = f"## Doctrine liée à {t.label}\n{data.get('total', 0)} résultat(s) plein texte (✓ = l'article figure dans les références citées du document)."
    if not rows:
        return head + "\nAucun résultat."
    return head + "\n" + "\n".join(r for _, r in rows[:taille]) + "\n_Lire : `lire_doctrine(id)` (table des matières d'abord)._"
