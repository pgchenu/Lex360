"""Mise en forme des résultats de recherche : collection, auteurs, nature de la date d'un fascicule."""

from __future__ import annotations

from lex360.notices import anomaly
from lex360.server.format_fascicule import fascicule_date_kind, matricule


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


def _results_header(data) -> str:
    if data.examined is None:
        return f"**{data.total} résultats** (affichage des {len(data.hits)} premiers)"
    return (f"**{len(data.hits)} résultats du type demandé** parmi les {data.examined} premiers examinés "
            f"(sur {data.total}, tous types confondus) — filtre local")


def _no_result(data) -> str:
    """Aucun résultat, ou des résultats que l'on ne peut pas montrer (à ne pas confondre)."""
    if data.examined:
        return anomaly(f"aucun résultat du type demandé parmi les {data.examined} premiers examinés, mais Lexis en "
                       f"annonce {data.total} tous types confondus : précisez la requête ou élargissez `type_doc`.")
    if data.total:
        return anomaly(f"Lexis annonce {data.total} résultat(s) mais n'en a renvoyé aucun : réessayez.")
    return "Aucun résultat trouvé."


def format_search_results(response, header: str | None = None) -> str:
    """Formate les résultats de recherche en Markdown.

    Doctrine : collection JurisClasseur, n° de fascicule et auteurs sous le titre, date d'un
    fascicule libellée « publié le » ou « mis à jour le », et les collections représentées en tête.
    """
    hits = response.data.hits
    if not hits:
        return header or _no_result(response.data)

    parts = [header or _results_header(response.data)]
    collections = collection_counts(hits)
    if len(collections) > 1:
        parts.append("Collections : " + " ; ".join(f"{k} ({n})" for k, n in collections[:6]))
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

    return "\n".join(parts)
