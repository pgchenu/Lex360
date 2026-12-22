"""Résolution d'une référence (code + article, nature + numéro, NOR, id) vers un document Lexis."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from lex360.exceptions import NotFoundError
from lex360.legis.cards import card_line, fetch_card, hit_card, target_from_card
from lex360.legis.codes import find_code, load_codes
from lex360.legis.ids import kind_of_id, legi_of, normalize_id
from lex360.legis.normalize import article_key, french_date, norm_article
from lex360.legis.reference import parse_reference
from lex360.legis.search import F_CC, F_CODES, F_LEGIS, hits, raw_search
from lex360.legis.titles import NATURES, covers, matching_texts
from lex360.models import LegisTarget
from lex360.notices import anomaly, prepend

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

    `target` est renseigné si un document et un seul répond à la référence ; sinon `candidates`
    (cartes {id, titre, …}) et `message` guident le nouvel appel de l'agent. `doubt` dit ce que
    l'agent doit vérifier ou savoir : il est toujours affiché, en anomalie, avec le document.
    """
    target: LegisTarget | None = None
    candidates: list[dict] = field(default_factory=list)
    message: str = ""
    code: dict | None = None
    doubt: str = ""

    @property
    def notices(self) -> list[str]:
        return [anomaly(self.doubt)] if self.doubt else []


def failure_message(res: Resolution) -> str:
    """Réponse d'un outil quand la référence n'est pas résolue : le message et les candidats."""
    return prepend(res.notices, "\n".join([res.message, *map(card_line, res.candidates)]))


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
        return bool(re.fullmatch(r"\d{3,4}", self.numero))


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
    if ref.code:
        return replace(_resolve_code(client, ref.code, ref.article), doubt=_ignored_with_code(ref))
    if ref.is_convention:
        return _resolve_convention(client, ref.numero)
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
    return replace(ref, nature=_NATURE_ALIASES.get(ref.nature, ref.nature),
                   numero=re.sub(r"^(?:n[°ºo]\.?|idcc)\s*", "", ref.numero, flags=re.I))


def _ignored_with_code(ref: _Fields) -> str:
    """`code` l'emporte sur les champs d'un texte non codifié, à condition de le dire."""
    ignored = [f"`{name}`" for name in ("nature", "numero", "nor") if getattr(ref, name)]
    return f"`code` désigne un code, pas un texte non codifié : {', '.join(ignored)} ignoré(s)." if ignored else ""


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
    target = target_from_card(card, kind, article_req=article or None)
    if kind == "article" and article and target.article and article_key(article) != article_key(target.article):
        return Resolution(target=target, doubt=(f"l'id `{nid}` est celui de l'article {target.article}, pas de l'article {article} demandé : "
                                                f"c'est l'article {target.article} qui est rendu."))
    return Resolution(target=target)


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
    cards = [hit_card(h) for h in hits(raw_search(client, nor, [F_LEGIS], size=5))]
    if not cards:
        return Resolution(message=f"Aucun texte pour le NOR {nor}.")
    same_nor = next((c for c in cards if c["nor"] == nor.upper()), None)
    if same_nor:
        return Resolution(target=target_from_card(same_nor, "texte"))
    return Resolution(candidates=cards, message=f"Aucun texte trouvé avec le NOR {nor}. Textes proches, à vérifier (rappelez avec `id`) :")


def _resolve_text(client, ref: _Fields) -> Resolution:
    """Loi, décret, arrêté… : recherche, puis choix d'après le titre (nature, numéro, date)."""
    if not (ref.numero or ref.date_texte or ref.titre):
        return Resolution(message=f"« {ref.nature} » ne suffit pas à désigner un texte. Précisez `numero` (ex. \"2016-1691\"), "
                                  "`nor`, ou `reference` avec sa date (ex. « arrêté du 12 mars 2020 »).")
    parts = [ref.nature, f"n° {ref.numero}", ref.date_texte] if ref.numero else [ref.nature, ref.date_texte, ref.titre]
    q = " ".join(p for p in parts if p)
    cards = [hit_card(h) for h in hits(raw_search(client, q, [F_LEGIS], size=10))]
    if not cards:
        return Resolution(message=f"Aucun texte pour « {q} ».")
    matches = matching_texts(cards, nature=ref.nature, numero=ref.numero, date=french_date(ref.date_texte))
    if len(matches) == 1 and ref.numero:
        return Resolution(target=target_from_card(matches[0], "texte"))
    if ref.date_texte and not ref.numero:
        return _resolve_by_date(matches, cards, ref, q)
    return _ambiguous(matches or cards, q)


def _resolve_by_date(matches: list[dict], cards: list[dict], ref: _Fields, q: str) -> Resolution:
    """Texte cité sans numéro : plusieurs textes de même nature sont signés le même jour,
    seul l'objet (« relatif à… ») les distingue."""
    if ref.titre:
        same_subject = [c for c in matches if covers(c["titre"], ref.titre)]
        if len(same_subject) == 1:
            return Resolution(target=target_from_card(same_subject[0], "texte"))
    elif len(matches) == 1:
        return Resolution(
            target=target_from_card(matches[0], "texte"),
            doubt=(f"référence incertaine : « {ref.nature} du {ref.date_texte} » ne donne ni numéro ni objet, et d'autres textes "
                   "peuvent porter la même date. Vérifiez que le titre ci-dessous est bien celui du texte cherché."))
    return _ambiguous(matches or cards, q)


def _ambiguous(cards: list[dict], q: str) -> Resolution:
    return Resolution(candidates=cards[:5], message=f"Référence ambiguë ou introuvable ({q}). Candidats (rappelez avec `id`) :")


# ── conventions collectives ──

def _resolve_convention(client, idcc: str) -> Resolution:
    if not idcc:
        return Resolution(message="Précisez l'IDCC de la convention collective dans `numero` (ex. \"1486\"), "
                                  "ou cherchez-la avec `rechercher`, type_doc=\"CONVENTION_COLLECTIVE\".")
    cards = [hit_card(h) for h in hits(raw_search(client, f"IDCC {idcc}", [F_CC], size=8))]
    fiches = [c for c in cards if c["id"].startswith("CC_SCC")]
    same_idcc = [c for c in fiches if c["idcc"] == idcc.lstrip("0")]
    if len(same_idcc) == 1:
        return Resolution(target=target_from_card(same_idcc[0], "convention"))
    if not cards:
        return Resolution(message=f"Aucune convention collective pour l'IDCC {idcc}.")
    return Resolution(candidates=(same_idcc or fiches or cards)[:6],
                      message=(f"IDCC {idcc} : " + ("plusieurs fiches" if same_idcc else "aucune fiche à cet IDCC ; conventions proches, à vérifier")
                               + " (rappelez avec `id`, de préférence la fiche `CC_SCC-…`) :"))
