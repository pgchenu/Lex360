"""Mise en forme des métadonnées, liens, frises et sommaires d'un document."""

from __future__ import annotations

from lex360.models import ms_to_datetime
from lex360.notices import anomaly
from lex360.server.format_fascicule import fascicule_date_kind, matricule

_LINKS_PER_SECTION = 20


# ── métadonnées ──

def format_metadata(meta) -> str:
    """Formate les métadonnées en Markdown."""
    doc = meta.document
    if not (doc.title or doc.type):
        return anomaly("Lexis a renvoyé des métadonnées vides pour ce document.")
    date = _day(doc.date)
    pairs = [
        ("Type", doc.type),
        ("ID", doc.doc_id_stable or meta.id),
        (_fascicule_date_label(doc) if meta.encyclo else "Date", date),
        # `doctrine.thematique` porte le libellé (« Social ») ; `document.thematique` un code (CT_CTFR).
        ("Thématique", (meta.doctrine.thematique if meta.doctrine else "") or doc.thematique),
    ]
    if meta.jurisprudence:
        pairs += _decision_fields(meta.jurisprudence)
    if meta.encyclo:
        pairs += _fascicule_fields(meta.encyclo, doc.signatures)
    if meta.revue:
        pairs += _review_fields(meta.revue)

    parts = [f"# {doc.title}\n", *(f"- **{key}** : {val}" for key, val in pairs if val)]
    if meta.encyclo and date:
        parts.append("\n_Le fascicule peut précéder une réforme ou des arrêts récents : vérifiez les textes cités "
                     "(`lire_texte_legal`) et la jurisprudence postérieure à cette date._")
    return "\n".join(parts)


def _day(ms: int | None) -> str:
    """Date de Lexis (minuit UTC, en millisecondes) → « 28/06/2024 » ; "" si absente."""
    day = ms_to_datetime(ms)
    return day.strftime("%d/%m/%Y") if day else ""


def _decision_fields(jp) -> list[tuple]:
    return [
        ("Juridiction", jp.classe_juridiction),
        ("Date de décision", _day(jp.date_de_decision)),
        ("N° pourvoi", ", ".join(jp.numero_jurisprudence or [])),
        ("Solution", jp.solution_juridique_label or jp.solution_juridique),  # libellé, sinon code SO_…
        ("Type de litige", ", ".join(jp.type_litiges or [])),
    ]


def _fascicule_fields(enc, signatures: list | None) -> list[tuple]:
    label, code = enc.code_publication_label, enc.code_publication
    return [
        ("Collection", f"{label} ({code})" if label and code else label or code),
        ("Fascicule n°" if enc.type.upper() == "FASCICULE" else "N°",
         matricule({"matricule": enc.matricule}, signatures)),
        ("Auteur(s)", ", ".join(enc.auteur or [])),
        ("Type contribution", enc.type_contribution),
    ]


def _review_fields(rev) -> list[tuple]:
    return [
        ("Revue", rev.matiere or rev.matiere_code),  # titre de la revue, sinon code PNO_…
        ("Numéro", ", ".join(str(n) for n in rev.numero) if rev.numero else rev.numero_label),
        ("Date revue", _day(rev.date)),
    ]


def _fascicule_date_label(doc) -> str:
    """Libellé de `document.date` d'un fascicule (métadonnées) : voir `fascicule_date_kind`."""
    kind = fascicule_date_kind(doc.date, doc.creation_date)
    return {"publication": "Date de publication", "update": "Dernière mise à jour"}.get(
        kind or "", "Date (publication ou dernière mise à jour)")


# ── navigation ──

def format_links(sections: list) -> str:
    """Formate les liens de navigation en Markdown."""
    if not sections:
        return "Aucun lien trouvé pour ce document."

    parts = []
    for section in sections:
        parts.append(f"## {section.title}\n")
        for link in section.links[:_LINKS_PER_SECTION]:
            date_str = f" ({link.date_dt.strftime('%d/%m/%Y')})" if link.date_dt else ""
            parts.append(f"- **{link.title}**{date_str}\n  `{link.doc_id}`")
        if len(section.links) > _LINKS_PER_SECTION:
            parts.append(f"_… et {len(section.links) - _LINKS_PER_SECTION} autres liens_")
        parts.append("")
    return "\n".join(parts)


def format_timeline(timeline: dict) -> str:
    """Formate la frise chronologique en Markdown."""
    if not timeline:
        return "Aucune frise chronologique disponible."
    return "\n".join(["# Frise chronologique procédurale\n",
                      *(_timeline_entry(entry) for entries in timeline.values() for entry in entries or [])])


def _timeline_entry(entry) -> str:
    date_str = "/".join(str(d) for d in reversed(entry.date or []))
    line = f"- **{date_str}** — {entry.classe_juridiction or ''}"
    if entry.solution_label:
        line += f" — {entry.solution_label}"
    if entry.numeros:
        line += f" (n° {', '.join(entry.numeros)})"
    if entry.title:
        line += f"\n  {entry.title}"
    return line + (f"\n  `{entry.doc_id}`" if entry.doc_id else "\n  _(décision absente de Lexis)_")


def format_toc(toc: dict) -> str:
    """Formate la table des matières en Markdown : `{"title": …, "root": [{"title": …, "children": […]}]}`."""
    title, root = (toc.get("title") or "").strip(), toc.get("root")
    if root == [] and title:  # une décision, par exemple : réponse normale
        return f"« {title} » n'a pas de table des matières : lisez-le en entier."
    lines = _toc_lines(root or [], 0)
    if not lines:
        return anomaly("Lexis n'a renvoyé aucune table des matières pour ce document : essayez `lire_doctrine(doc_id)`.")
    return "\n".join([f"# Table des matières — {title}\n" if title else "# Table des matières\n", *lines])


def _toc_lines(nodes: list[dict], depth: int) -> list[str]:
    lines = []
    for node in nodes:
        title = (node.get("title") or "").strip()
        lines += [f"{'  ' * depth}- {title}"] if title else []
        lines += _toc_lines(node.get("children") or [], depth + 1)
    return lines
