"""Contenu de l'outil `guide` et du prompt `guide_lexis360`."""

from __future__ import annotations

from pathlib import Path

from lex360.legis import format_codes

PROMPT_PATH = Path(__file__).resolve().parent.parent / "data" / "guide.md"


def prompt() -> str:
    """Guide complet injecté par le prompt MCP (texte dans lex360/data/guide.md)."""
    return PROMPT_PATH.read_text(encoding="utf-8")


# ── outil `guide` ──

TOOL_CATALOG: dict[str, dict] = {
    "doctrine": {
        "outils": [
            "rechercher (type_doc='DOCTRINE')", "doctrine_liee (fascicules sur un article)",
            "lire_doctrine (plan, puis sections)", "metadata_document",
        ],
        "description": (
            "Point de départ d'une question de fond : le fascicule JurisClasseur donne la carte de la "
            "matière (textes applicables, arrêts de principe, controverses) ; puis revues, synthèses"
        ),
        "mots_clés": [
            "doctrine", "fascicule", "jurisclasseur", "jcl", "revue", "commentaire",
            "auteur", "analyse", "encyclopédie", "synthèse", "consultation", "régime",
        ],
    },
    "législation_et_réglementation": {
        "outils": [
            "lire_texte_legal (code + article, ou nature + numero, ou nor, ou id)",
            "plan_texte", "jurisprudence_citant", "doctrine_liee", "lister_codes",
        ],
        "description": (
            "Articles de codes (avec annotations LexisNexis et versions datées), lois, ordonnances, "
            "décrets, arrêtés, circulaires, conventions collectives : on désigne le texte directement "
            "par des champs structurés, sans recherche préalable"
        ),
        "mots_clés": [
            "code", "article", "loi", "décret", "ordonnance", "législation", "arrêté", "circulaire",
            "réglementation", "texte", "légifrance", "code civil", "code pénal", "code du travail",
            "annoté", "annotation", "convention collective", "idcc", "nor", "version", "abrogé",
            "sapin", "cpc", "c. civ", "c. trav", "c. com", "plan", "livre", "titre",
        ],
    },
    "jurisprudence": {
        "outils": [
            "jurisprudence_citant (décisions citant un article)", "rechercher_decision",
            "rechercher (type_doc='JURISPRUDENCE')", "lire_decision", "frise_chronologique",
        ],
        "description": "Décisions citant un texte, recherche par numéro, historique procédural d'une affaire",
        "mots_clés": [
            "chronologie", "frise", "procédure", "historique", "pourvoi", "appel", "cassation",
            "renvoi", "parcours", "instance", "décision", "arrêt", "jugement", "jurisprudence", "citant",
        ],
    },
    "navigation": {
        "outils": ["liens_document", "table_des_matieres", "metadata_document"],
        "description": "Liens croisés entre documents de doctrine ou de jurisprudence, sommaire d'un document",
        "mots_clés": [
            "lien", "cité", "vise", "visé", "référence", "connexe",
            "table des matières", "sommaire", "structure",
        ],
    },
    "recherche": {
        "outils": ["rechercher", "rechercher_decision"],
        "description": "Recherche full-text (doctrine, jurisprudence, JORF, conventions collectives…) et par numéro de décision",
        "mots_clés": ["chercher", "trouver", "recherche", "quel", "existe", "journal officiel", "jorf"],
    },
}


def build_guide(contexte_juridique: str = "") -> str:
    """Outils recommandés pour un contexte (les plus pertinents d'abord), méthode, codes acceptés."""
    contexte_lower = contexte_juridique.lower().strip()
    titre = (
        f"# Guide Lexis 360 — « {contexte_juridique} »\n"
        if contexte_lower
        else "# Guide Lexis 360 — panorama des outils\n"
    )
    parts = [titre]

    parts.append("## Outils recommandés\n")
    for name in _relevant_groups(contexte_lower):
        group = TOOL_CATALOG[name]
        parts.append(f"### {name.replace('_', ' ').title()}")
        parts.append(f"{group['description']}\n")
        parts.append("Séquence d'appel :")
        for i, outil in enumerate(group["outils"], 1):
            parts.append(f"  {i}. `{outil}`")
        parts.append("")

    parts.append("## Méthode\n")
    parts.append(
        "**Question de fond (défaut) : JurisClasseur d'abord.** 1) Fascicule JurisClasseur "
        "(`rechercher(type_doc=\"DOCTRINE\")` ou `doctrine_liee`, puis `lire_doctrine` : plan, puis "
        "sections) : la carte de la matière (textes, arrêts de principe, controverses). 2) Textes cités, "
        "en vigueur (`lire_texte_legal`) : le fascicule peut précéder une réforme. 3) Jurisprudence : "
        "arrêts cités, puis récents (`jurisprudence_citant`, `depuis` = date du fascicule). 4) Revues, "
        "fiches pratiques, synthèses. **Article précis :** `lire_texte_legal` → `doctrine_liee` → "
        "`jurisprudence_citant`. Citez le fascicule (collection, n°, auteur, date de mise à jour).\n"
    )
    parts.append("## Apport de Lexis 360\n")
    parts.append(
        "**Doctrine** (fascicules JurisClasseur signés et mis à jour, revues), **codes annotés** "
        "(annotations LexisNexis : commentaire, décisions citées, renvois JurisClasseur), jurisprudence "
        "commentée, frises chronologiques procédurales. Pour la législation, on désigne le texte "
        "directement : `lire_texte_legal(code=\"Code civil\", article=\"1240\")`, "
        "`lire_texte_legal(nature=\"loi\", numero=\"2016-1691\", article=\"17\")`. "
        "Articles très cités : toujours filtrer `jurisprudence_citant`. "
        "Versions anciennes impossibles à reconstituer ou droit européen : "
        "utiliser un MCP Légifrance / EUR-Lex.\n"
    )
    parts.append(
        "## Source principale et repli\n"
        "Lex360 est la source principale. Si Lexis 360 échoue (panne, réseau), un serveur MCP "
        "**OpenLégi** (Légifrance) connecté peut servir de repli pour les textes — en le signalant "
        "à l'utilisateur, car OpenLégi ne fournit ni doctrine ni annotations LexisNexis. "
        "Une réponse commençant par « ⚠ Anomalie : Lexis 360 ne répond pas : version en cache du … » vient "
        "d'une copie locale déjà consultée : utilisable, mais signalez sa date à l'utilisateur.\n"
    )
    parts.append(
        "## En cas de problème\n"
        "Une ligne « ⚠ Anomalie : … » en tête d'une réponse, ou un résultat qui paraît faux ou incomplet : "
        "dites-le clairement à l'utilisateur, sans l'ignorer ni le contourner en silence. "
        "Erreurs répétées, lenteurs, jeton refusé : `diagnostic` en donne la cause et l'action à "
        "faire. Problème persistant ou bug : proposez `signaler_probleme` (ticket GitHub "
        "pré-rempli que l'utilisateur relit et soumet).\n"
    )
    if not contexte_lower or any(k in contexte_lower for k in ("code", "article", "loi", "décret", "ordonnance", "codes")):
        parts.append("## Codes acceptés dans `code`\n")
        parts.append(format_codes(compact=True) + "\n")
    parts.append("## Obtenir un doc_id\n")
    parts.append(
        "Pour la législation : directement via `lire_texte_legal` / `plan_texte` (l'id est dans la sortie). "
        "Pour le reste : `rechercher`, `rechercher_decision`, `jurisprudence_citant`, `doctrine_liee`. "
        "Format : `{PREFIX}_{KID}_{SUFFIX}` — ex. `EN_KEJC-238100_0KR8` (fascicule), "
        "`JP_KODCASS-0519779_0KRH` (Cass.), `LG_SLD-LEGIARTI..._0WJN` (article de code)."
    )

    return "\n".join(parts)


def _relevant_groups(contexte: str) -> list[str]:
    """Groupes d'outils dont des mots-clés figurent dans le contexte ; tous s'il est vide."""
    if not contexte:
        return list(TOOL_CATALOG)
    scores = {name: sum(1 for kw in group["mots_clés"] if kw in contexte) for name, group in TOOL_CATALOG.items()}
    ranked = sorted((name for name, score in scores.items() if score), key=lambda name: -scores[name])
    return ranked or ["recherche"]
