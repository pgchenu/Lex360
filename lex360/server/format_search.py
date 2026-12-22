"""Mise en forme des résultats de recherche : collection, auteurs, nature de la date d'un fascicule."""

from __future__ import annotations

from lex360.notices import anomaly
from lex360.search import SEARCH_CAP, total_label
from lex360.server.format_fascicule import fascicule_date_kind, matricule
from lex360.wording import abridged, counted, first_shown

MAX_RESULTS = 50  # valeur maximale de `limite`


def _hit_date_label(hit) -> str:
    """Libellé de la date d'un résultat de recherche : « publié le », « mis à jour le » pour un
    fascicule (même règle que metadata_document, `taxo.contrib_date` en plus), rien sinon."""
    if hit.doc_type != "DOCTRINE_FASCICULE":
        return ""
    doc = hit.source.document
    contrib = (hit.source.taxo or {}).get("contrib_date")
    first = contrib[0] if isinstance(contrib, list) and contrib else contrib
    kind = fascicule_date_kind(doc.get("date"), doc.get("creationDate"),
                               first if isinstance(first, str) else None)
    return {"publication": "publié le ", "update": "mis à jour le "}.get(kind or "", "")


def _authors(names: list | None, limit: int = 3) -> str:
    names = [str(n) for n in names or [] if n]
    return ", ".join(names[:limit]) + (" et al." if len(names) > limit else "")


def _hit_source_line(hit) -> str:
    """Ligne « Collection » (JurisClasseur : collection, n°, auteurs) ou « Revue » d'un résultat ; vide sinon."""
    enc = hit.source.encyclo or {}
    if enc:
        num = matricule(enc, hit.source.document.get("signatures"))
        kind = "fasc." if str(enc.get("type") or "").upper() == "FASCICULE" else "n°"
        bits = [enc.get("codePublicationLabel") or enc.get("codePublication") or "",
                f"{kind} {num}" if num else "", _authors(enc.get("auteur"))]
        bits = [b for b in bits if b]
        return f"   Collection : {' — '.join(bits)}\n" if bits else ""
    rev = hit.source.revue or {}
    if rev.get("matiere"):
        return f"   Revue : {rev['matiere']}" + (f", n° {rev['numeroLabel']}" if rev.get("numeroLabel") else "") + "\n"
    return ""


def collection_counts(hits) -> list[tuple[str, int]]:
    """Collections JurisClasseur présentes dans les résultats, les plus fréquentes d'abord."""
    counts: dict[str, int] = {}
    for h in hits:
        label = (h.source.encyclo or {}).get("codePublicationLabel")
        if label:
            counts[label] = counts.get(label, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def collections_line(counts: list[tuple[str, int]], limit: int) -> str:
    return abridged([f"{label} ({n})" for label, n in counts], limit, " ; ")


def _results_header(data) -> str:
    if data.examined is None:
        return f"**{total_label(data.total)}** ({first_shown(len(data.hits))})"
    shown = f" ({first_shown(len(data.hits))})" if len(data.hits) < data.matched else ""
    return (f"**{counted(data.matched, 'résultat')} du type demandé**{shown} parmi les {data.examined} premiers examinés "
            f"(sur {data.total}, tous types confondus) — filtre local")


def _rest_line(known: int, shown: int) -> str:
    """Dernière ligne d'une liste abrégée : résultats non montrés, et comment les obtenir."""
    if known <= shown:
        return ""
    count = "D'autres résultats existent" if known >= SEARCH_CAP else f"… {counted(known - shown, 'autre résultat')}"
    larger = f"`limite` plus grand ({MAX_RESULTS} au plus) ou " if shown < MAX_RESULTS else ""
    return f"\n_{count} : {larger}requête plus précise._"


def missing_results_notice(data) -> str:
    """Avis si Lexis a renvoyé moins de résultats qu'il n'en annonce pour cette demande ; s'il n'en a
    renvoyé aucun, ou aucun du type demandé, `_no_result` donne déjà un avis."""
    if not (data.received and data.missing) or data.matched == 0:
        return ""
    return anomaly(f"Lexis n'a renvoyé que {counted(data.received, 'résultat')} sur les {data.received + data.missing} qu'il annonce "
                   "pour cette demande : liste incomplète, à redemander.")


def _no_result(data) -> str:
    """Aucun résultat, ou des résultats que l'on ne peut pas montrer (à ne pas confondre)."""
    if data.examined:
        return anomaly(f"aucun résultat du type demandé parmi les {data.examined} premiers examinés, mais Lexis en "
                       f"annonce {data.total} tous types confondus : précisez la requête ou élargissez `type_doc`.")
    if data.total:
        return anomaly(f"Lexis annonce {counted(data.total, 'résultat')} mais n'en a renvoyé aucun : réessayez.")
    return "Aucun résultat trouvé."


def format_search_results(response, header: str | None = None, known: int | None = None) -> str:
    """Formate les résultats de recherche en Markdown.

    Doctrine : collection JurisClasseur, n° de fascicule et auteurs sous le titre, date d'un
    fascicule libellée « publié le » ou « mis à jour le », et les collections représentées en tête.
    `known` : résultats qui répondent à la demande, montrés ou non (par défaut, d'après la réponse).
    """
    data, hits = response.data, response.data.hits
    if not hits:
        return header or _no_result(data)

    parts = [header or _results_header(data)]
    collections = collection_counts(hits)
    if len(collections) > 1:
        parts.append("Collections : " + collections_line(collections, 6))
    parts[-1] += "\n"
    for i, hit in enumerate(hits, 1):
        date_str = ""
        if hit.date_dt:
            date_str = f" — {_hit_date_label(hit)}{hit.date_dt.strftime('%d/%m/%Y')}"
        parts.append(
            f"{i}. **{hit.title}**\n"
            f"   Type : `{hit.doc_type}`{date_str}\n"
            f"{_hit_source_line(hit)}"
            f"   ID : `{hit.id}`"
        )

    if known is None:
        known = data.total if data.matched is None else data.matched
    return "\n".join(parts) + _rest_line(known, len(hits))
