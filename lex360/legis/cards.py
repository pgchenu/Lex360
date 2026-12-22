"""Cartes : résumé homogène d'un document législatif, tiré d'une recherche ou de ses métadonnées."""

from __future__ import annotations

import re
import time

from lex360.legis.codes import code_by_nc
from lex360.legis.ids import kind_of_id, legi_of
from lex360.legis.normalize import NO_END_MS, ms_date
from lex360.models import LegisTarget


def card_from_metadata(docid: str, m: dict) -> dict:
    """Carte d'un document à partir de `m` = {"document": …, "legislation": …}."""
    d, leg = m.get("document") or {}, m.get("legislation") or {}
    nor, signed = _nor_and_date(d)
    # Les métadonnées d'un article ne donnent que la clé NC_… de son code (ni libellé, ni arbre).
    code = code_by_nc(leg.get("nomCode") or "") or {}
    return {
        "id": docid, "titre": d.get("title") or "", "type": d.get("type"), "date": ms_date(d.get("date")),
        "statut": leg.get("statutJuridique"), "debut": ms_date(leg.get("dateDebutValidite")),
        "fin": ms_date(leg.get("dateFinValidite")), "debut_ms": leg.get("dateDebutValidite"),
        "fin_ms": leg.get("dateFinValidite"), "nc": leg.get("nomCode"),
        "code_label": leg.get("nomCodeLabel") or code.get("label"), "toc": leg.get("tocId") or code.get("toc"),
        "article": leg.get("numeroArticle"), "legi": legi_of(docid), "leg_type": leg.get("type"),
        "nor": nor, "signed": signed,
    }


def hit_card(h: dict) -> dict:
    """Carte d'un résultat de recherche (avec l'IDCC d'une convention collective)."""
    source = h.get("source") or {}
    return {**card_from_metadata(h["id"], source), "idcc": _idcc(source.get("document") or {})}


def fetch_card(client, docid: str) -> dict:
    """Carte d'un document, lue dans ses métadonnées (1 requête)."""
    return card_from_metadata(docid, client.transport.get(f"/api/document/metadata/{docid}"))


def _nor_and_date(d: dict) -> tuple[str, str]:
    """(NOR, date AAAA-MM-JJ) d'un texte, lus dans sa signature « 15#2016-02-10|TT_LORDO|JUSC1522466R »."""
    for sig in d.get("signatures") or []:
        m = re.fullmatch(r"\d+#(\d{4}-\d\d-\d\d)\|TT_[^|]*\|([A-Z0-9]*)", sig)
        if m:
            return m.group(2), m.group(1)
    return "", ""


def _idcc(d: dict) -> str | None:
    for sig in d.get("signatures") or []:
        m = re.fullmatch(r"\d+#TT_LCCOLNAT\|(\d{1,5})", sig)
        if m:
            return m.group(1).lstrip("0")
    return None


def card_label(c: dict) -> str:
    if c.get("nc") and c.get("article"):
        return f"{c.get('code_label') or c['nc']}, art. {c['article']}"
    return (c.get("titre") or c["id"]).strip()


def card_line(c: dict) -> str:
    """Ligne Markdown d'un candidat proposé à l'agent."""
    extra = []
    if c.get("debut"):
        extra.append(f"en vigueur depuis {c['debut']}" if not c.get("fin") else f"{c['debut']} → {c['fin']}")
    elif c.get("date"):
        extra.append(c["date"])
    if c.get("idcc"):
        extra.insert(0, f"IDCC {c['idcc']}")
    return f"- {card_label(c)} — `{c['id']}`" + (f" ({'; '.join(extra)})" if extra else "")


def is_ended(t: LegisTarget) -> bool:
    """Vrai si la version visée a une date de fin réelle, passée ou déjà connue (abrogée ou remplacée)."""
    return bool(t.fin and t.fin_ms and t.fin_ms < NO_END_MS)


def is_past(t: LegisTarget) -> bool:
    """Vrai si la version visée n'est plus en vigueur aujourd'hui."""
    return is_ended(t) and (t.fin_ms or 0) <= time.time() * 1000


def target_from_card(c: dict, kind: str | None = None, **kw) -> LegisTarget:
    return LegisTarget(
        kind=kind or kind_of_id(c["id"]), id=c["id"], label=card_label(c), legi=c.get("legi"),
        nc=c.get("nc"), code_label=c.get("code_label"), toc=c.get("toc"), article=c.get("article"),
        debut=c.get("debut"), fin=c.get("fin"), statut=c.get("statut"),
        debut_ms=c.get("debut_ms"), fin_ms=c.get("fin_ms"), **kw,
    )
