"""Résolution d'une référence (code + article, nature + numéro, NOR, id) vers un document Lexis."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from lex360.exceptions import NotFoundError
from lex360.legis.cards import card_line, fetch_card, hit_card, target_from_card
from lex360.legis.codes import find_code, load_codes
from lex360.legis.ids import kind_of_id, legi_of, normalize_id
from lex360.legis.normalize import article_key, norm, norm_article
from lex360.legis.reference import RE_DATE_FR, parse_reference
from lex360.legis.search import F_CC, F_CODES, F_LEGIS, hits, raw_search
from lex360.models import LegisTarget

NATURES = [
    "loi", "loi organique", "loi constitutionnelle", "ordonnance", "décret",
    "décret-loi", "arrêté", "circulaire", "instruction", "convention collective",
]
_NATURE_ALIASES = {
    "lo": "loi organique", "loi org.": "loi organique", "l. org.": "loi organique",
    "decret": "décret", "décr.": "décret", "decr.": "décret",
    "arrete": "arrêté", "arr.": "arrêté", "ord.": "ordonnance", "ord": "ordonnance",
    "cc": "convention collective", "idcc": "convention collective",
    "convention": "convention collective", "ccn": "convention collective",
}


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


def format_candidates(res: Resolution) -> str:
    lines = [res.message] if res.message else []
    lines += [card_line(c) for c in res.candidates]
    return "\n".join(lines)


def failure_message(res: Resolution) -> str:
    """Réponse d'un outil quand la référence n'est pas résolue."""
    return format_candidates(res) or res.message or "Référence introuvable."


@dataclass(frozen=True)
class _Fields:
    """Champs structurés d'une référence, nettoyés ("" si absent)."""
    id: str = ""
    code: str = ""
    nature: str = ""
    numero: str = ""
    article: str = ""
    nor: str = ""
    titre: str = ""
    date_texte: str = ""

    @property
    def designates_text(self) -> bool:
        return bool(self.id or self.code or self.nature or self.numero or self.nor)

    @property
    def is_convention(self) -> bool:
        """Convention collective, ou IDCC donné seul (« 1486 »)."""
        if self.nature:
            return self.nature == "convention collective"
        return bool(not self.code and re.fullmatch(r"\d{3,4}", self.numero))


def resolve(client, *, code: str = "", nature: str = "", numero: str = "", article: str = "",
            nor: str = "", id: str = "", reference: str = "") -> Resolution:
    """Résout les champs structurés vers une cible Lexis. Aucun champ n'est obligatoire
    individuellement : `id` seul, `code`(+`article`), `nature`+`numero`, ou `nor`.
    `reference` (citation libre) ne sert que si aucun d'eux n'est donné."""
    ref = _read_fields(reference, id=id, code=code, nature=nature, numero=numero, article=article, nor=nor)
    if ref.nature and ref.nature not in NATURES:
        return Resolution(message=f"Nature « {ref.nature} » inconnue. Valeurs : {', '.join(NATURES)}.")
    if ref.id:
        return _resolve_id(client, ref.id, ref.article)
    if ref.is_convention:
        return _resolve_convention(client, ref.numero, ref.titre)
    if ref.code and not ref.nature:
        return _resolve_code(client, ref.code, ref.article)
    if not (ref.nor or ref.nature or ref.numero or ref.titre):
        return Resolution(message=("Précisez `code` + `article`, ou `nature` + `numero` (ex. nature=\"loi\", numero=\"2016-1691\"), "
                                   "ou `nor`, ou `id`."))
    res = _resolve_nor(client, ref.nor) if ref.nor else _resolve_text(client, ref)
    if res.target and ref.article:
        res.target.article_req = ref.article
    return res


def _read_fields(reference: str, **fields: str) -> _Fields:
    """Nettoie les champs reçus ; à défaut de champs utiles, les tire de la citation libre."""
    ref = _Fields(**{k: (v or "").strip() for k, v in fields.items()})
    ref = replace(ref, nature=ref.nature.lower())
    reference = (reference or "").strip()
    if reference and not ref.designates_text:
        ref = replace(ref, **parse_reference(reference))
    return replace(ref, nature=_NATURE_ALIASES.get(ref.nature, ref.nature))


# ── par identifiant ──

def _resolve_id(client, raw_id: str, article: str) -> Resolution:
    nid = normalize_id(raw_id)
    if not nid:
        return Resolution(message=f"Identifiant « {raw_id} » non reconnu (attendu : id Lexis `LG_SLD-LEGIARTI…_0WJN`, `LG_FULLTNC-…`, `SLD-LEGITEXT…`, ou id Légifrance LEGIARTI/LEGISCTA/JORFTEXT/LEGITEXT).")
    if nid.startswith("SLD-LEGITEXT"):
        code = next((c for c in load_codes() if c.get("toc") == nid), None)
        known = code or {}
        return Resolution(target=LegisTarget(kind="code", id=nid, label=known.get("label", nid), legi=legi_of(nid),
                                             nc=known.get("nc"), code_label=known.get("label"), toc=nid), code=code)
    kind = kind_of_id(nid)
    if kind not in ("article", "section", "texte"):
        return Resolution(target=LegisTarget(kind=kind, id=nid, label=nid, legi=legi_of(nid)))
    try:
        card = fetch_card(client, nid)
    except NotFoundError:
        return Resolution(message=f"Aucun document Lexis pour l'id « {nid} ». (Les anciennes versions d'articles ne sont pas toujours indexées.)")
    return Resolution(target=target_from_card(card, kind, article_req=article or None))


# ── codes ──

def _resolve_code(client, text: str, article: str) -> Resolution:
    code, candidates = find_code(text)
    if not code:
        lines = [f"Code « {text} » non reconnu. Voir `lister_codes`."]
        if candidates:
            lines.append("Libellés proches : " + " ; ".join(c["label"] for c in candidates))
        return Resolution(message=" ".join(lines))
    if not article:
        return Resolution(target=LegisTarget(kind="code", id=code.get("toc") or "", label=code["label"], nc=code["nc"],
                                             code_label=code["label"], toc=code.get("toc")), code=code)
    return _resolve_code_article(client, code, article)


def _resolve_code_article(client, code: dict, article: str) -> Resolution:
    art = norm_article(article)
    resp = raw_search(client, f"{code['label']} {art}", [F_CODES, {"name": "code", "values": [code["label"]]}], size=8)
    cards = [hit_card(h) for h in hits(resp)]
    exact = [c for c in cards if c["nc"] == code["nc"] and article_key(c["article"]) == article_key(art)
             and c.get("leg_type", "ARTICLE") == "ARTICLE"]
    if exact:
        return Resolution(target=target_from_card(exact[0], "article"), code=code)
    near = [c for c in cards if c.get("leg_type") == "ARTICLE"][:5]
    return Resolution(
        candidates=near, code=code,
        message=(f"Article « {art} » introuvable dans {code['label']}. "
                 + ("Articles voisins trouvés (rappelez avec `id`) :" if near else
                    "Vérifiez le numéro (format « L. 1234-9 », « R. 123-4 », « 1240 »).")))


# ── textes non codifiés ──

def _resolve_nor(client, nor: str) -> Resolution:
    found = hits(raw_search(client, nor, [F_LEGIS], size=3))
    if found:
        return Resolution(target=target_from_card(hit_card(found[0]), "texte"))
    return Resolution(message=f"Aucun texte pour le NOR {nor}.")


def _resolve_text(client, ref: _Fields) -> Resolution:
    """Loi, décret, arrêté… : recherche, puis choix d'après le titre (nature, numéro, date)."""
    parts = [ref.nature, f"n° {ref.numero}", ref.date_texte] if ref.numero else [ref.nature, ref.date_texte, ref.titre]
    q = " ".join(p for p in parts if p).strip()
    cards = [hit_card(h) for h in hits(raw_search(client, q, [F_LEGIS], size=10))]
    if not cards:
        return Resolution(message=f"Aucun texte pour « {q} ».")
    scored = sorted(((_title_score(c, ref), c) for c in cards), key=lambda x: -x[0])
    chosen = _certain_match(scored, bool(ref.numero))
    if chosen:
        return Resolution(target=target_from_card(chosen, "texte"))
    top = [c for s, c in scored if s >= 2] or [c for _, c in scored]
    return Resolution(candidates=top[:5], message=f"Référence ambiguë ou introuvable ({q}). Candidats (rappelez avec `id`) :")


def _certain_match(scored: list[tuple[int, dict]], by_number: bool) -> dict | None:
    """Le texte visé si le meilleur score (en tête de liste) ne laisse pas de doute."""
    best, card = scored[0]
    if not by_number:
        return card if best >= 2 else None
    runner_up = scored[1][0] if len(scored) > 1 else -1
    # Nature et numéro concordent, sans ex æquo ; à défaut, seul titre à concorder en partie.
    if (best >= 4 and best > runner_up) or (best >= 2 and runner_up < 2):
        return card
    return None


def _title_score(c: dict, ref: _Fields) -> int:
    """Concordance du titre avec la référence : numéro (2), nature (2), date (1)."""
    title = c.get("titre") or ""
    score = 0
    if ref.numero and re.search(rf"n°\s*{re.escape(ref.numero)}\b", title):
        score += 2
    if ref.nature and norm(title).startswith(norm(ref.nature)) and not (
            ref.nature == "loi" and norm(title).startswith("loi organique")):
        score += 2
    d = RE_DATE_FR.search(ref.date_texte)
    if d and _has_date(title, *d.groups()):
        score += 1
    return score


def _has_date(title: str, day: str, month: str, year: str) -> bool:
    return month.lower() in title.lower() and year in title and day.replace("1er", "1") in title.replace("1er", "1")


# ── conventions collectives ──

def _resolve_convention(client, numero: str, titre: str) -> Resolution:
    q = " ".join(x for x in [f"IDCC {numero}" if numero else "", titre] if x)
    cards = [hit_card(h) for h in hits(raw_search(client, q, [F_CC], size=8))]
    fiches = [c for c in cards if c["id"].startswith("CC_SCC")]
    if numero:
        same_idcc = [c for c in fiches if c.get("idcc") == numero.lstrip("0")]
        if len(same_idcc) == 1:
            return Resolution(target=target_from_card(same_idcc[0], "convention"))
    if len(fiches) == 1:
        return Resolution(target=target_from_card(fiches[0], "convention"))
    return Resolution(candidates=(fiches or cards)[:6],
                      message="Conventions collectives trouvées (rappelez avec `id`, de préférence la fiche `CC_SCC-…`) :")
