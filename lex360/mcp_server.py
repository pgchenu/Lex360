"""Serveur MCP (Model Context Protocol) pour Lexis 360 Intelligence.

Expose les fonctionnalités de Lexis 360 aux LLM via le protocole MCP d'Anthropic.
Transport : stdio uniquement. Token via LEX_TOKEN env var.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import json
import logging
import re
import sys
import threading
import time
from datetime import UTC, datetime
from typing import Annotated, Literal

import anyio
import anyio.lowlevel
import anyio.to_thread
from mcp.server.fastmcp import FastMCP
from pydantic import Field

from lex360 import disk_cache, legis, update_check
from lex360.client import Lex360Client
from lex360.exceptions import (
    APIError,
    CertificateError,
    FingerprintBlockedError,
    GraphTimeoutError,
    IncompleteResponseError,
    Lex360Error,
    NetworkError,
    ServerError,
    debug_enabled,
    full_traceback,
    redact,
    technical_details,
)
from lex360.legis import format_codes
from lex360.legis.normalize import norm
from lex360.pagination import DEFAULT_CAP, paginate
from lex360.text import parse_paragraph_spec

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# Serveur MCP
# ──────────────────────────────────────────────

mcp = FastMCP(
    "lex360",
    instructions=(
        "Serveur Lexis 360 Intelligence — doctrine juridique française (JurisClasseur, revues), "
        "jurisprudence enrichie, codes annotés, législation et réglementation avec annotations "
        "LexisNexis, navigation inter-documents. Pour une question de fond, commencez par la doctrine : "
        "le fascicule JurisClasseur (`rechercher(type_doc=\"DOCTRINE\")` ou `doctrine_liee`), puis "
        "vérifiez les textes en vigueur (`lire_texte_legal`), la jurisprudence et les revues. Pour lire "
        "un article de code ou un texte de loi, appelez directement `lire_texte_legal`. Commencez par "
        "l'outil `guide` pour le panorama. "
        "Lex360 est la source principale ; si Lexis 360 est indisponible, un serveur MCP OpenLégi "
        "(Légifrance) connecté peut servir de repli pour les textes, en le signalant à l'utilisateur. "
        "En cas d'erreurs répétées (jeton, réseau, lenteurs), appelez `diagnostic` ; pour un "
        "problème persistant, proposez `signaler_probleme` (ticket GitHub pré-rempli)."
    ),
)

_SERVER_STARTED = time.time()  # affiché par `diagnostic` (redémarrage après un nouveau jeton ?)

# ──────────────────────────────────────────────
# Client singleton lazy
# ──────────────────────────────────────────────

_client: Lex360Client | None = None
# Les outils s'exécutent dans des threads (voir `_tool`) : création du client et relecture
# du jeton sous verrou. Les deux sont locales (aucune requête réseau), le verrou est bref.
_client_lock = threading.Lock()


def _get_client() -> Lex360Client:
    """Retourne un client Lex360 prêt à l'emploi (singleton lazy, sûr entre threads).

    À chaque appel, le jeton est relu (variable d'environnement / token.json)
    puis validé localement : un jeton remplacé est pris en compte sans
    redémarrage, et un jeton expiré donne un message explicite avant toute requête.
    """
    global _client
    with _client_lock:
        if _client is None or not _client._started:
            client = Lex360Client()
            client.start()  # lève une AuthError explicite si le jeton est inutilisable
            _client = client
            return client
        _client.refresh_token()
        return _client


# ──────────────────────────────────────────────
# Catalogue d'outils pour le guide
# ──────────────────────────────────────────────

_TOOL_CATALOG = {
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


# ──────────────────────────────────────────────
# Prompt MCP — guide d'orientation utilisateur
# ──────────────────────────────────────────────

_GUIDE_PROMPT_FR = """\
# Guide Lexis 360 Intelligence

Tu disposes du serveur MCP **Lexis 360 Intelligence**, qui donne accès à la
base juridique éditée par LexisNexis France : encyclopédies JurisClasseur,
revues spécialisées, jurisprudence enrichie, codes annotés, textes
législatifs et réglementaires, et navigation inter-documents. Ce guide
explique pourquoi l'utiliser, ce qu'il faut en attendre, et comment
l'interroger sans halluciner.

## Pourquoi mobiliser Lexis 360

- **La doctrine d'abord : le JurisClasseur.** Les fascicules JurisClasseur,
  rédigés et signés par des universitaires et des praticiens reconnus et mis
  à jour régulièrement, donnent la carte d'une matière : textes applicables,
  arrêts de principe, controverses, renvois. C'est l'apport que tu ne
  trouveras nulle part ailleurs. S'y ajoutent les revues de référence (JCP,
  Defrénois, RTD, Procédures, etc.), des synthèses, des fiches pratiques et
  des formules.
- **Les annotations, autre apport exclusif.** Sous chaque article de code ou
  de texte, et autour des décisions, les annotations LexisNexis rassemblent
  le commentaire, les décisions citées et les renvois au JurisClasseur. Le
  texte brut d'un article, lui, existe aussi sur Légifrance.
- **Fiabilité contre les hallucinations.** Toute affirmation appuyée sur
  Lexis 360 doit être traçable jusqu'à un document précis (`doc_id`). Si tu ne
  peux pas citer le document source, tu n'as pas de réponse — tu as une
  intuition. Une réponse sans citation Lexis 360 vérifiable doit être
  considérée comme suspecte et reformulée.
- **Éclairages sur la jurisprudence.** Les décisions sont accompagnées de
  commentaires, de notes critiques et de mises en perspective doctrinales.
- **Traçabilité des sources.** Chaque document a un identifiant stable
  réutilisable d'un outil à l'autre.

## Méthode de recherche

**Question de fond ou consultation (cas par défaut) — JurisClasseur d'abord.**
1. **JurisClasseur.** `rechercher(type_doc="DOCTRINE")` (ou `doctrine_liee`
   si un article est en cause) → choisis le ou les fascicules pertinents
   (collection, n°, date de mise à jour) → `lire_doctrine(doc_id)` (plan) →
   sections utiles. Le fascicule te donne les textes, les arrêts de principe
   et les controverses à vérifier ensuite.
2. **Droit positif.** Lis chaque texte cité dans sa version en vigueur
   (`lire_texte_legal`, avec annotations) : un fascicule peut être antérieur
   à une réforme. Compare sa date de mise à jour aux modifications du texte
   (`historique=True`).
3. **Jurisprudence.** Arrêts cités par le fascicule (`rechercher_decision`,
   `lire_decision`), puis décisions récentes (`jurisprudence_citant`, avec
   `depuis` = date du fascicule).
4. **Reste de la doctrine.** Revues (actualité et commentaires postérieurs au
   fascicule : `rechercher(type_doc="REVUES")`, `doctrine_liee(type_doc="revues")`),
   fiches pratiques, synthèses.

**Question ciblée sur un article précis.** `lire_texte_legal` + annotations,
puis `doctrine_liee` → fascicule JurisClasseur (`lire_doctrine`) AVANT
`jurisprudence_citant` / `lire_decision`.

Le JurisClasseur donne la carte, pas l'état du droit à jour : vérifie
toujours le droit positif et l'actualité postérieure à la date du fascicule.
Cite le fascicule dans ta réponse (collection, n°, auteur, date de mise à jour).

## Outils disponibles

**Doctrine** — point de départ d'une question de fond :
- `rechercher(type_doc="DOCTRINE")` — fascicules JurisClasseur et synthèses,
  avec collection, n°, auteurs, date (« publié le » ou « mis à jour le ») ; `collection="Travail Traité"`
  restreint à une collection (`type_doc="REVUES"` pour les revues).
- `doctrine_liee` — fascicules JurisClasseur (ou revues) qui commentent un
  article ou un texte.
- `lire_doctrine` — fascicule ou article de revue. **ToC-first par défaut** :
  le premier appel renvoie une table des matières JSON (`uid`, `title`,
  `chars`) ; tu sélectionnes ensuite les sections utiles via
  `sections=["s2", "s4.1"]`. Pour un fascicule, le plan donne aussi ses dates
  (première publication, dernière mise à jour) et les § mis à jour ;
  `paragraphes="16-18"` lit des § précis (renvois « V. n° 16 »). Sorties
  paginées (`page=`). `sections=["*"]` (document entier) est à éviter.
- `metadata_document` — métadonnées enrichies de tout document (collection,
  n° de fascicule, auteurs, date de publication ou de dernière mise à jour).

**Législation et réglementation** — on désigne le texte DIRECTEMENT, sans
recherche préalable, avec des champs structurés (`code`, `nature`, `numero`,
`article`, `date`, `nor` ou `id`) :
- `lire_texte_legal` — lit un article de code (version en vigueur ou à une
  `date`), un article de loi/ordonnance/décret/arrêté, une convention
  collective. Annotations LexisNexis : `annotations="plan"` (défaut), `"tout"`,
  `"non"`, `"s3"` ou un mot-clé.
- `plan_texte` — table des matières paresseuse d'un code ou d'un texte
  (on descend nœud par nœud avec `noeud=<id>`).
- `jurisprudence_citant` — décisions qui citent un article ou un texte
  (filtres `juridiction`, `depuis`, `jusqua`, mot-clé `q`).
- `doctrine_liee` — fascicules JurisClasseur et revues sur un article.
- `lister_codes` — les 77 libellés de codes acceptés dans `code`.
  (`lire_article_code` est déprécié : utiliser `lire_texte_legal`.)

**Recherche**
- `rechercher` — recherche full-text avec filtre `type_doc` (DOCTRINE,
  JURISPRUDENCE, REVUES, CODES, LEGISLATION_FRANCAISE, JORF,
  CONVENTION_COLLECTIVE…) et tri.
- `rechercher_decision` — recherche par numéro de pourvoi, JurisData ou RG.

**Jurisprudence**
- `lire_decision` — texte intégral d'une décision de justice.

**Navigation**
- `liens_document` — liens croisés pour la doctrine et la jurisprudence
  (peut échouer sur les articles de code très cités : préférer
  `jurisprudence_citant` / `doctrine_liee`).
- `frise_chronologique` — historique procédural d'une affaire (TGI → CA → Cass.).
- `table_des_matieres` — sommaire d'un document de doctrine.

## Limites à connaître (et quoi faire)

- **Articles très cités** (art. 700 CPC, 1240 C. civ., L. 1235-3 C. trav.,
  art. 37 loi du 10 juillet 1991…) : `jurisprudence_citant` ne peut pas être
  exhaustif (plafond de 10 000 décisions) ; **filtre toujours** par
  `juridiction`, `depuis`/`jusqua` et mot-clé `q`. Lexis ne sait pas toujours
  reconstituer leurs anciennes versions : l'outil le dit alors clairement.
- **Textes non codifiés** (lois, décrets…) : Lexis ne fournit que la
  consolidation courante. Pour une **version ancienne** d'un article, ou pour
  le **droit européen**, utilise un MCP Légifrance / EUR-Lex s'il est
  disponible (l'id Légifrance `LEGIARTI…`/`JORFTEXT…` figure dans la sortie).
- Si une référence est ambiguë, l'outil renvoie des candidats avec leur `id` :
  rappelle l'outil avec `id=`.

## Conventions de doc_id

Le préfixe identifie le type :
- `EN_*` — fascicule JurisClasseur (encyclopédie).
- `PS_*` — article de revue.
- `FP_*` — fiche pratique.
- `LG_SLD-LEGIARTI…` — article de code ; `LG_SLD-LEGISCTA…` — section de code ;
  `LG_FULLTNC-…` — texte non codifié ; `SLD-LEGITEXT…` — code (arbre).
- `CC_*` — convention collective.
- `JP_*` — Cour de cassation et autres ; `JU_*` — cour d'appel ; `JK_*` — autres juridictions.
Les ids Légifrance (LEGIARTI…, LEGISCTA…, JORFTEXT…, LEGITEXT…) sont acceptés
tels quels dans `id`.

## Workflows recommandés

- **Question de fond ou consultation** (voir « Méthode de recherche »).
  `rechercher("…", type_doc="DOCTRINE")` → `lire_doctrine(doc_id)` (ToC) →
  `lire_doctrine(doc_id, sections=[...])` → `lire_texte_legal` sur les textes
  cités → `jurisprudence_citant(…, depuis=<date du fascicule>)` → revues.
- **Article de code ou de loi.**
  `lire_texte_legal(code="Code du travail", article="L. 1234-9")` → lire les
  annotations utiles (`annotations="s4"` ou un mot-clé) → `doctrine_liee` puis
  `lire_doctrine` → `jurisprudence_citant` puis `lire_decision`.
- **Naviguer dans un code.**
  `plan_texte(code="Code de la consommation")` → `plan_texte(code=…, noeud=<id>)`
  → `lire_texte_legal(id=<id article>)`.
- **Analyse jurisprudentielle.**
  `rechercher_decision` ou `rechercher(type_doc="JURISPRUDENCE")` →
  `lire_decision` → `frise_chronologique` et `liens_document(jurisprudence=True)`.

## Économie de tokens

Toutes les sorties sont compactes (~8 000 caractères par défaut, paginées avec
`page=`). Lis les annotations par parties (`annotations="plan"` puis une
section), pas en bloc. Un fascicule fait souvent plus de 100 000 caractères :
lis son plan puis les seules sections utiles (ToC-first de `lire_doctrine`),
jamais le document entier.

## Authentification

L'accès nécessite un token JWT Lexis 360, valide 24 heures, fourni à
l'environnement via `LEX_TOKEN` (ou la configuration `user_config.lex_token`
du bundle `.mcpb`). Si tu reçois une erreur d'authentification, le token doit
être renouvelé côté utilisateur.

## En cas de problème

Erreurs répétées ou lenteurs : appelle `diagnostic` (cause et action à faire).
Problème persistant ou bug : propose `signaler_probleme` (ticket GitHub pré-rempli,
que l'utilisateur relit et soumet lui-même).
"""


def _guide_impl(contexte_juridique: str = "") -> str:
    """Implémentation du guide, sans dépendance au client."""
    contexte_lower = contexte_juridique.lower().strip()
    scored: list[tuple[int, str, dict]] = []

    if contexte_lower:
        for name, group in _TOOL_CATALOG.items():
            score = sum(1 for kw in group["mots_clés"] if kw in contexte_lower)
            if score > 0:
                scored.append((score, name, group))
        scored.sort(key=lambda x: x[0], reverse=True)
        if not scored:
            scored = [(1, "recherche", _TOOL_CATALOG["recherche"])]
    else:
        scored = [(1, name, group) for name, group in _TOOL_CATALOG.items()]

    titre = (
        f"# Guide Lexis 360 — « {contexte_juridique} »\n"
        if contexte_lower
        else "# Guide Lexis 360 — panorama des outils\n"
    )
    parts = [titre]

    parts.append("## Outils recommandés\n")
    for _score, name, group in scored:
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
        "Une réponse commençant par « ⚠️ Lexis 360 ne répond pas : version en cache du … » vient "
        "d'une copie locale déjà consultée : utilisable, mais signalez sa date à l'utilisateur.\n"
    )
    parts.append(
        "## En cas de problème\n"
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


# ──────────────────────────────────────────────
# Gestion d'erreurs
# ──────────────────────────────────────────────


# Indice de repli OpenLégi, ajouté UNIQUEMENT après un échec côté Lexis (panne,
# réseau, certificat, réponse incomplète) — jamais en première intention, ni pour
# les erreurs de jeton, introuvable ou saisie invalide.
_OPENLEGI_HINT = (
    "Si un serveur MCP OpenLégi (Légifrance) est connecté, vous pouvez l'utiliser "
    "pour ce texte en attendant ; précisez alors à l'utilisateur que cette source ne "
    "contient ni la doctrine ni les annotations LexisNexis."
)
_OPENLEGI_NO_DOCTRINE_HINT = (
    "OpenLégi ne contient pas de doctrine : il ne peut pas remplacer Lexis 360 pour "
    "cette recherche ; réessayez dans quelques instants."
)
_DOCTRINE_TOOLS = frozenset({"lire_doctrine", "doctrine_liee"})

# Nom de l'outil MCP en cours, posé par le décorateur `_tool` pour la durée de l'appel
# (dans le thread qui exécute le corps) : `_handle_error` choisit ainsi la variante de
# l'indice sans inspecter la pile d'appels.
_current_tool: contextvars.ContextVar[str | None] = contextvars.ContextVar("lex360_current_tool", default=None)


def _openlegi_fallback_hint(e: Exception, tool_name: str | None = None, doctrine: bool = False) -> str:
    """Indice OpenLégi pour les seules pannes côté Lexis (réseau, 5xx, réponse incomplète).

    Variante « pas de doctrine » pour les outils doctrinaux. Chaîne vide sinon.
    """
    if not isinstance(e, (NetworkError, ServerError, IncompleteResponseError)):
        return ""
    if doctrine or tool_name in _DOCTRINE_TOOLS:
        return _OPENLEGI_NO_DOCTRINE_HINT
    return _OPENLEGI_HINT


def _handle_error(e: Exception, tool_name: str | None = None, doctrine: bool = False) -> str:
    """Message français (sans jeton), détails techniques bruts redactés, puis l'indice OpenLégi.

    `tool_name` : nom de l'outil appelant (par défaut, celui posé par `_tool`) ;
    `doctrine` : recherche restreinte à la doctrine (ex. rechercher(type_doc="DOCTRINE")).
    """
    if debug_enabled():
        print(full_traceback(e), file=sys.stderr, flush=True)
    if tool_name is None:
        tool_name = _current_tool.get()
    if isinstance(e, Lex360Error):
        # Les exceptions Lex360 portent déjà un message utilisateur complet.
        head = f"❌ {redact(e, 1500)}"
    else:
        head = f"❌ Erreur inattendue ({type(e).__name__}) : {redact(e)}"
    details = technical_details(e)
    out = f"{head}\n\nDétails techniques :\n```\n{details}\n```" if details else head
    hint = _openlegi_fallback_hint(e, tool_name, doctrine)
    if hint:
        out = f"{out}\n\n{hint}"
    if _wants_report_hint(e):
        out = f"{out}\n\n{_REPORT_HINT}"
    return out


# Ligne unique (diagnostic + signalement) en fin de message d'erreur, après l'indice
# OpenLégi et avant l'avis de mise à jour. Jamais pour les erreurs que l'utilisateur corrige
# lui-même (jeton absent/expiré/refusé, document introuvable, saisie invalide), ni pour la
# limite connue du graphe de liens (GraphTimeoutError, message dédié).
_REPORT_HINT = (
    "Si le problème persiste : l'outil `diagnostic` en cherche la cause, et "
    "`signaler_probleme` prépare un ticket GitHub pré-rempli (proposez-le à l'utilisateur)."
)
_lexis_failures = 0  # pannes passagères de Lexis vues par ce processus
_lexis_failures_lock = threading.Lock()


def _wants_report_hint(e: Exception) -> bool:
    """Bug probable ou panne persistante : immédiatement pour les erreurs déterministes
    (certificat, client bloqué, réponse ou exception inattendue), à partir de la deuxième
    pour les pannes passagères de Lexis (blocage, réseau, 5xx, réponse incomplète)."""
    global _lexis_failures
    if not isinstance(e, Lex360Error):
        return True  # exception inattendue : bug de Lex360
    if isinstance(e, (CertificateError, FingerprintBlockedError)) or type(e) is APIError:
        return True
    if isinstance(e, GraphTimeoutError):
        return False
    if isinstance(e, (NetworkError, ServerError, IncompleteResponseError)):
        with _lexis_failures_lock:
            _lexis_failures += 1
            return _lexis_failures >= 2
    return False


# ──────────────────────────────────────────────
# Formatage des réponses
# ──────────────────────────────────────────────


def _matricule(encyclo: dict | None, signatures: list | None) -> str:
    """N° de fascicule : `encyclo.matricule`, sinon la signature « {codePublication}|{matricule} »."""
    num = str((encyclo or {}).get("matricule") or "").strip()
    if num:
        return num
    for sig in signatures or []:
        head, sep, tail = str(sig).rpartition("|")
        if sep and head.startswith("ENOI_") and tail.strip():
            return tail.strip()
    return ""


def _authors(names: list | None, limit: int = 3) -> str:
    names = [str(n) for n in names or [] if n]
    return ", ".join(names[:limit]) + (" et al." if len(names) > limit else "")


def _hit_source_line(hit) -> str:
    """Ligne « Collection » (JurisClasseur : collection, n°, auteurs) ou « Revue » d'un résultat ; vide sinon."""
    enc = hit.source.encyclo or {}
    if enc:
        num = _matricule(enc, hit.source.document.get("signatures"))
        kind = "fasc." if str(enc.get("type") or "").upper() == "FASCICULE" else "n°"
        bits = [enc.get("codePublicationLabel") or enc.get("codePublication") or "",
                f"{kind} {num}" if num else "", _authors(enc.get("auteur"))]
        bits = [b for b in bits if b]
        return f"   Collection : {' — '.join(bits)}\n" if bits else ""
    rev = hit.source.revue or {}
    if rev.get("matiere"):
        return f"   Revue : {rev['matiere']}" + (f", n° {rev['numeroLabel']}" if rev.get("numeroLabel") else "") + "\n"
    return ""


def _collection_counts(hits) -> list[tuple[str, int]]:
    """Collections JurisClasseur présentes dans les résultats, les plus fréquentes d'abord."""
    counts: dict[str, int] = {}
    for h in hits:
        label = (h.source.encyclo or {}).get("codePublicationLabel")
        if label:
            counts[label] = counts.get(label, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _format_search_results(response, header: str | None = None) -> str:
    """Formate les résultats de recherche en Markdown.

    Doctrine : collection JurisClasseur, n° de fascicule et auteurs sous le titre, date d'un
    fascicule libellée « publié le » ou « mis à jour le », et les collections représentées en tête.
    """
    hits = response.data.hits
    total = response.data.total

    if not hits:
        return header or "Aucun résultat trouvé."

    parts = [header or f"**{total} résultats** (affichage des {len(hits)} premiers)"]
    collections = _collection_counts(hits)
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


# Écart maximal entre la date d'un fascicule et son intégration chez Lexis (`creationDate`)
# pour une première publication : observé de -5 à +40 jours ; une mise à jour vient des mois
# ou des années après.
_PUBLICATION_WINDOW_MS = 60 * 86_400_000


def _fascicule_date_kind(date_ms: int | None, creation_ms: int | None,
                         first_published: str | None = None) -> str | None:
    """« publication », « update » ou None (inconnu) pour `document.date` d'un fascicule.

    `document.date` est la date affichée en tête du fascicule : la dernière mise à jour s'il y
    en a eu une, sinon la première publication. Vérifié en direct (2026-12-16, 24 fascicules,
    en-tête « Première publication / Dernière mise à jour » du document) :
    - `taxo.contrib_date` (résultats de recherche seulement) est exactement la première
      publication : même jour que `date` = publication, antérieure = mise à jour ;
    - sans lui (métadonnées), `creationDate` (intégration chez Lexis) suit en général la
      première publication de quelques jours ou semaines, mais peut la précéder (5 jours
      observés) : `date` plus de 60 jours après `creationDate` = mise à jour.
    """
    if not date_ms:
        return None
    if first_published:
        try:
            first = datetime.fromisoformat(first_published.replace("Z", "+00:00")).date()
        except ValueError:
            first = None
        if first is not None:
            day = datetime.fromtimestamp(date_ms / 1000, UTC).date()
            return "publication" if day <= first else "update"
    if creation_ms:
        return "publication" if date_ms <= creation_ms + _PUBLICATION_WINDOW_MS else "update"
    return None


def _fascicule_date_label(doc) -> str:
    """Libellé de `document.date` d'un fascicule (métadonnées) : voir `_fascicule_date_kind`."""
    kind = _fascicule_date_kind(doc.date, doc.creation_date)
    return {"publication": "Date de publication", "update": "Dernière mise à jour"}.get(
        kind or "", "Date (publication ou dernière mise à jour)")


def _hit_date_label(hit) -> str:
    """Libellé de la date d'un résultat de recherche : « publié le », « mis à jour le » pour un
    fascicule (même règle que metadata_document, `taxo.contrib_date` en plus), rien sinon."""
    if hit.doc_type != "DOCTRINE_FASCICULE":
        return ""
    doc = hit.source.document
    contrib = (hit.source.taxo or {}).get("contrib_date")
    first = contrib[0] if isinstance(contrib, list) and contrib else contrib
    kind = _fascicule_date_kind(doc.get("date"), doc.get("creationDate"),
                                first if isinstance(first, str) else None)
    return {"publication": "publié le ", "update": "mis à jour le "}.get(kind or "", "")


def _format_metadata(meta) -> str:
    """Formate les métadonnées en Markdown."""
    doc = meta.document
    parts = [f"# {doc.title}\n"]

    # Dates Lexis à minuit UTC : lues en UTC (en heure locale, la veille sous UTC-4, Antilles).
    date = datetime.fromtimestamp(doc.date / 1000, UTC).strftime("%d/%m/%Y") if doc.date else None
    pairs = [
        ("Type", doc.type),
        ("ID", doc.doc_id_stable or meta.id),
        (_fascicule_date_label(doc) if meta.encyclo else "Date", date),
        # `doctrine.thematique` porte le libellé (« Social ») ; `document.thematique` un code (CT_CTFR).
        ("Thématique", (meta.doctrine.thematique if meta.doctrine else "") or doc.thematique),
    ]

    if meta.jurisprudence:
        jp = meta.jurisprudence
        pairs.extend([
            ("Juridiction", jp.classe_juridiction),
            ("Date de décision", jp.date_de_decision),
            ("N° pourvoi", ", ".join(jp.numero_jurisprudence) if jp.numero_jurisprudence else None),
            ("Solution", jp.solution_juridique),
            ("Type de litige", ", ".join(jp.type_litiges) if jp.type_litiges else None),
        ])

    if meta.encyclo:
        enc = meta.encyclo
        label, code = enc.code_publication_label, enc.code_publication
        num = _matricule({"matricule": enc.matricule}, doc.signatures)
        pairs.extend([
            ("Collection", f"{label} ({code})" if label and code else label or code),
            ("Fascicule n°" if enc.type.upper() == "FASCICULE" else "N°", num),
            ("Auteur(s)", ", ".join(enc.auteur) if enc.auteur else None),
            ("Type contribution", enc.type_contribution),
        ])

    if meta.revue:
        rev = meta.revue
        pairs.extend([
            ("Revue", rev.matiere_code),
            ("Numéro", ", ".join(str(n) for n in rev.numero) if rev.numero else rev.numero_label),
            ("Date revue", rev.date),
        ])

    for key, val in pairs:
        if val:
            parts.append(f"- **{key}** : {val}")
    if meta.encyclo and date:
        parts.append("\n_Le fascicule peut précéder une réforme ou des arrêts récents : vérifiez les textes cités "
                     "(`lire_texte_legal`) et la jurisprudence postérieure à cette date._")

    return "\n".join(parts)


def _format_links(sections: list) -> str:
    """Formate les liens de navigation en Markdown."""
    if not sections:
        return "Aucun lien trouvé pour ce document."

    parts = []
    for section in sections:
        parts.append(f"## {section.title}\n")
        for link in section.links[:20]:  # Limiter à 20 par section
            date_str = f" ({link.date_dt.strftime('%d/%m/%Y')})" if link.date_dt else ""
            parts.append(f"- **{link.title}**{date_str}\n  `{link.doc_id}`")
        if len(section.links) > 20:
            parts.append(f"_… et {len(section.links) - 20} autres liens_")
        parts.append("")

    return "\n".join(parts)


def _format_timeline(timeline: dict) -> str:
    """Formate la frise chronologique en Markdown."""
    if not timeline:
        return "Aucune frise chronologique disponible."

    parts = ["# Frise chronologique procédurale\n"]
    for entries in timeline.values():
        if not entries:
            continue
        for entry in entries:
            date_str = ""
            if entry.date:
                date_str = "/".join(str(d) for d in reversed(entry.date))
            juridiction = entry.classe_juridiction or ""
            solution = entry.solution_label or ""
            numeros = ", ".join(entry.numeros) if entry.numeros else ""

            line = f"- **{date_str}** — {juridiction}"
            if solution:
                line += f" — {solution}"
            if numeros:
                line += f" (n° {numeros})"
            if entry.title:
                line += f"\n  {entry.title}"
            line += f"\n  `{entry.doc_id}`"
            parts.append(line)

    return "\n".join(parts)


def _format_toc(toc: dict) -> str:
    """Formate la table des matières en Markdown."""
    if not toc:
        return "Aucune table des matières disponible."

    parts = ["# Table des matières\n"]

    def _walk(nodes, depth=0):
        if isinstance(nodes, list):
            for node in nodes:
                _walk(node, depth)
        elif isinstance(nodes, dict):
            title = nodes.get("title") or nodes.get("label") or ""
            if title:
                indent = "  " * depth
                parts.append(f"{indent}- {title}")
            children = nodes.get("children") or nodes.get("items") or []
            for child in children:
                _walk(child, depth + 1)

    _walk(toc)
    return "\n".join(parts)


# ──────────────────────────────────────────────
# Implémentations des outils (testables sans MCP)
# ──────────────────────────────────────────────

# Valeurs de filtre typeDoc acceptées par l'API (les codes d'agrégation SOURCES_* provoquent une erreur 500).
_TYPE_DOC_ALIASES = {
    "CODE": "CODES", "CODES": "CODES", "SOURCES_CODE": "CODES",
    "LEGISLATION": "LEGISLATION_FRANCAISE", "LÉGISLATION": "LEGISLATION_FRANCAISE",
    "LEGISLATION_FRANCAISE": "LEGISLATION_FRANCAISE", "SOURCES_LEGISLATION": "LEGISLATION_FRANCAISE",
    "JORF": "JORF", "JO": "JORF",
    "CONVENTION_COLLECTIVE": "CONVENTION_COLLECTIVE", "CONVENTIONS_COLLECTIVES": "CONVENTION_COLLECTIVE",
    "SOURCES_CONVCOLL": "CONVENTION_COLLECTIVE", "CONVCOLL": "CONVENTION_COLLECTIVE",
}


def _api_type_doc(type_doc: str) -> str:
    key = type_doc.strip().upper().replace(" ", "_")
    return _TYPE_DOC_ALIASES.get(key, type_doc.strip())


_JCL_PREFIX = re.compile(r"^(juris[\s-]?classeur|jcl)\b\.?\s*")
# Résultats examinés pour le filtre `collection` (filtre local : l'API n'a pas de filtre
# documenté par code de publication d'encyclopédie, voir docs/api-lexis360.md).
_COLLECTION_POOL = 50


def _collection_key(s: str) -> str:
    return _JCL_PREFIX.sub("", norm(s or "")).strip()


def _in_collection(hit, wanted: str) -> bool:
    """Vrai si le résultat appartient à la collection demandée : code exact (ENOI_…) ou
    libellé contenant la saisie (sans accents ni préfixe « JurisClasseur » / « JCl. »)."""
    enc = hit.source.encyclo or {}
    code, label = str(enc.get("codePublication") or ""), str(enc.get("codePublicationLabel") or "")
    if not (code or label):
        return False
    if wanted.strip().upper() == code.upper():
        return True
    key = _collection_key(wanted)
    return bool(key) and key in _collection_key(label)


def _rechercher_impl(
    client: Lex360Client,
    requete: str,
    type_doc: str = "",
    limite: int = 10,
    tri: str = "pertinence",
    collection: str = "",
) -> str:
    """Implémentation de l'outil rechercher.

    `collection` : filtre local (après la requête) sur la collection JurisClasseur ; implique
    type_doc=DOCTRINE si aucun type n'est donné. Les _COLLECTION_POOL premiers résultats sont examinés.
    """
    sort = "SCORE" if tri == "pertinence" else "DOCUMENT_DATE"
    collection = collection.strip()
    if collection and not type_doc:
        type_doc = "DOCTRINE"
    filters = None
    if type_doc:
        filters = [{"name": "typeDoc", "values": [_api_type_doc(type_doc)]}]
    if not collection:
        response = client.search(requete, filters=filters, sort=sort, size=limite)
        return _format_search_results(response)
    response = client.search(requete, filters=filters, sort=sort, size=max(limite, _COLLECTION_POOL))
    seen = response.data.hits
    kept = [h for h in seen if _in_collection(h, collection)]
    response.data.hits = kept[:limite]
    header = (f"**{len(kept)} résultat(s) de la collection « {collection} »** parmi les {len(seen)} premiers "
              f"examinés (sur {response.data.total}) — filtre local")
    if not kept:
        found = _collection_counts(seen)
        return header + ".\n" + ("Collections présentes : " + " ; ".join(f"{k} ({n})" for k, n in found[:8])
                                 if found else "Aucune collection JurisClasseur dans ces résultats.")
    return _format_search_results(response, header=header)


def _rechercher_decision_impl(
    client: Lex360Client,
    numero: str,
    strict: bool = True,
) -> str:
    """Implémentation de l'outil rechercher_decision."""
    response = client.search_by_number(numero, strict=strict)
    return _format_search_results(response)


def _lire_doctrine_impl(
    client: Lex360Client,
    doc_id: str,
    sections: list[str] | None = None,
    paragraphes: str = "",
    page: int = 1,
    max_car: int = DEFAULT_CAP,
) -> str:
    """Implémentation de l'outil lire_doctrine.

    - sections=None  : ToC JSON (économe en tokens, à appeler en premier ; non paginée)
    - sections=[uid] : markdown des sous-arbres demandés (avec breadcrumb)
    - sections=["*"] : markdown complet
    - paragraphes="16-18" : paragraphes « § n » d'un fascicule (prioritaire sur `sections`)
    Le markdown est paginé (~max_car caractères, `page=`).
    """
    if paragraphes.strip():
        nums = parse_paragraph_spec(paragraphes)  # ValueError → message clair (voir l'outil)
        result = client.get_doctrine(doc_id, sections=sections, paragraphs=nums)
    else:
        result = client.get_doctrine(doc_id, sections=sections)
    if isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False, indent=2)
    return paginate(result, max_car, page)


def _lire_decision_impl(client: Lex360Client, doc_id: str) -> str:
    """Implémentation de l'outil lire_decision."""
    return client.get_document(doc_id, format="text")


def _metadata_document_impl(client: Lex360Client, doc_id: str) -> str:
    """Implémentation de l'outil metadata_document."""
    meta = client.get_metadata(doc_id)
    return _format_metadata(meta)


def _liens_document_impl(
    client: Lex360Client,
    doc_id: str,
    jurisprudence: bool = False,
) -> str:
    """Implémentation de l'outil liens_document."""
    legis.guard_links(client, doc_id)
    sections = client.get_links(doc_id, jp=jurisprudence)
    return _format_links(sections)


def _frise_chronologique_impl(client: Lex360Client, doc_id: str) -> str:
    """Implémentation de l'outil frise_chronologique."""
    timeline = client.get_timeline([doc_id])
    return _format_timeline(timeline)


def _table_des_matieres_impl(client: Lex360Client, doc_id: str) -> str:
    """Implémentation de l'outil table_des_matieres."""
    toc = client.get_toc(doc_id)
    return _format_toc(toc)


def _lire_texte_impl(client: Lex360Client, doc_id: str) -> str:
    """Implémentation de l'outil lire_texte."""
    return client.get_document(doc_id, format="auto")


def _lire_texte_legal_impl(client: Lex360Client, **kw) -> str:
    """Implémentation de `lire_texte_legal` (voir lex360.legis.read_legal)."""
    return legis.read_legal(client, **kw)


def _lire_article_code_impl(client: Lex360Client, doc_id: str, annotations: bool = True) -> str:
    """Alias déprécié : redirige vers lire_texte_legal."""
    return legis.read_legal(client, id=doc_id, annotations="plan" if annotations else "non")


def _plan_texte_impl(client: Lex360Client, **kw) -> str:
    return legis.plan(client, **kw)


def _jurisprudence_citant_impl(client: Lex360Client, **kw) -> str:
    return legis.citing_decisions(client, **kw)


def _doctrine_liee_impl(client: Lex360Client, **kw) -> str:
    return legis.related_doctrine(client, **kw)


def _lister_codes_impl(filtre: str = "") -> str:
    return format_codes(filtre)


# ──────────────────────────────────────────────
# Enregistrement des outils MCP
# ──────────────────────────────────────────────

Nature = Literal[
    "loi", "loi organique", "loi constitutionnelle", "ordonnance", "décret", "décret-loi",
    "arrêté", "circulaire", "instruction", "convention collective",
]
_P_CODE = Annotated[str, Field(description="Libellé exact d'un code (voir `lister_codes`), ex. « Code civil », « Code du travail ». Abréviations usuelles acceptées (C. civ., CPC, CSP…).")]
_P_NATURE = Annotated[Nature | None, Field(description="Nature d'un texte non codifié (avec `numero`).")]
_P_NUMERO = Annotated[str, Field(description="Numéro du texte, ex. « 2016-1691 » ; pour une convention collective, son IDCC (« 1486 »).")]
_P_ARTICLE = Annotated[str, Field(description="Numéro d'article, ex. « 1240 », « L. 1234-9 », « R. 123-4 », « 17 ».")]
_P_NOR = Annotated[str, Field(description="Numéro NOR d'un texte, ex. « ECFM1605542L ».")]
_P_ID = Annotated[str, Field(description="Id Lexis (LG_SLD-LEGIARTI…_0WJN, LG_FULLTNC-…) ou id Légifrance (LEGIARTI…, JORFTEXT…, LEGITEXT…) ; prioritaire sur les autres champs.")]
_P_REF = Annotated[str, Field(description="Secours : citation collée telle quelle (« art. 1240 C. civ. »). Préférer les champs structurés.")]

_CIBLE = (
    "Le texte se désigne par champs structurés, SANS recherche préalable : `code` + `article`, ou `nature` + `numero` "
    "(+ `article`), ou `nor`, ou `id`. Si la référence est ambiguë ou introuvable, la réponse liste des candidats avec "
    "leur `id` : rappelez l'outil avec `id=`."
)


def _guarded(fn, *args, **kw) -> str:
    try:
        return fn(*args, **kw)
    except ValueError as e:
        return f"❌ {e}"
    except Exception as e:
        return _handle_error(e)


# Appels d'outils exécutés en même temps vers Lexis (les autres attendent leur tour, sans
# bloquer le serveur). Un client lance rarement plus de 3-5 appels parallèles ; chacun
# enchaîne déjà jusqu'à 4 tentatives et plusieurs requêtes. Au-delà de 4, on ouvrirait des
# connexions simultanées sur un même jeton (429, soupçon d'automatisation) sans gain : le
# temps est dominé par la latence de Lexis, pas par le débit. Voir docs/technique.md.
MAX_CONCURRENT_CALLS = 4

_limiter_state: tuple[object, anyio.CapacityLimiter] | None = None


def _limiter() -> anyio.CapacityLimiter:
    """Limiteur des appels réseau, propre à la boucle d'événements courante (une seule en
    production ; les tests enchaînent plusieurs `asyncio.run`). Toujours appelé depuis la
    boucle, donc sans course entre threads."""
    global _limiter_state
    loop = asyncio.get_running_loop()
    if _limiter_state is None or _limiter_state[0] is not loop:
        _limiter_state = (loop, anyio.CapacityLimiter(MAX_CONCURRENT_CALLS))
    return _limiter_state[1]


def _with_stale_note(result, stale: list[float]):
    """Note « version en cache » EN TÊTE quand une copie périmée a été servie.

    En tête, contrairement à l'avis de mise à jour (en fin) : elle qualifie le contenu
    juridique lui-même et ne doit pas se perdre après une longue page ou une troncature.
    Pas de note sur un message d'erreur (une autre requête de l'outil a échoué sans copie :
    l'erreur et son indice OpenLégi suffisent).
    """
    note = disk_cache.stale_note(stale)
    if not note or not isinstance(result, str) or result.startswith("❌"):
        return result
    return f"{note}\n\n{result}"


def _tool(*, always_notice: bool = False, network: bool = True, notice: bool = True, **kw):
    """`@mcp.tool(...)` exécuté dans un thread, avec l'avis de mise à jour en fin de texte.

    Le corps des outils est synchrone (curl_cffi bloquant, jusqu'à ~25 s). FastMCP appelle
    une fonction synchrone directement dans la boucle d'événements : un appel lent figeait
    tout le serveur (appels parallèles sérialisés, annulations et pings en attente). On
    enregistre donc une coroutine qui délègue le corps à un thread de travail
    (`anyio.to_thread.run_sync`), au plus MAX_CONCURRENT_CALLS à la fois pour les outils
    réseau. `network=False` (guide, lister_codes, diagnostic, signaler_probleme) : pas de file
    d'attente derrière Lexis. `notice=False` : pas d'avis de mise à jour (diagnostic et
    signaler_probleme donnent déjà la version).

    Annulation par le client : le thread va jusqu'au bout (une requête curl ne s'interrompt
    pas) et garde sa place dans le limiteur ; son résultat est ensuite écarté.

    L'avis s'ajoute ici, sur la chaîne renvoyée par l'outil (réussite comme erreur), et non
    dans `FastMCP.call_tool` : le contenu texte et le `structuredContent` ({"result": …})
    restent identiques, sans dépendre d'une API interne de FastMCP. `functools.wraps`
    conserve nom, docstring et signature (schéma des paramètres inchangé).

    Le nom du module reste la fonction synchrone (appel direct, tests, CLI).
    """
    def deco(fn):
        @functools.wraps(fn)
        def call(*args, **kwargs):
            update_check.start()  # no-op si déjà lancé ou désactivé ; ne bloque jamais
            # Posé ici, côté thread de travail : vaut aussi pour l'appel direct (tests, CLI).
            token = _current_tool.set(fn.__name__)
            try:
                with disk_cache.track_stale() as stale:
                    result = fn(*args, **kwargs)
            finally:
                _current_tool.reset(token)
            result = _with_stale_note(result, stale)
            if not notice:  # diagnostic, signaler_probleme : la version y figure déjà
                return result
            return update_check.with_notice(result, always=always_notice)

        @functools.wraps(fn)
        async def run_in_thread(**kwargs):
            result = await anyio.to_thread.run_sync(
                functools.partial(call, **kwargs), limiter=_limiter() if network else None)
            # Annulé pendant le thread : run_sync (protégé jusqu'à la fin du thread) rend
            # quand même le résultat. Sans ce point d'annulation, le SDK MCP tenterait une
            # seconde réponse (« Request already responded to ») et le serveur s'arrêterait.
            await anyio.lowlevel.checkpoint_if_cancelled()
            return result

        mcp.tool(**kw)(run_in_thread)
        return call
    return deco


@_tool(
    always_notice=True,
    network=False,
    description=(
        "Recommande les outils Lexis 360 selon le contexte juridique et liste les codes disponibles. "
        "À appeler en premier. Sans argument, retourne un panorama général des outils. Méthode par "
        "défaut pour une question de fond : fascicule JurisClasseur d'abord, puis textes en vigueur, "
        "jurisprudence, revues."
    ),
)
def guide(contexte_juridique: str = "") -> str:
    """Recommande les outils selon le besoin juridique."""
    return _guide_impl(contexte_juridique)


@_tool(
    description=(
        "Lit un article de code ou de texte (loi, ordonnance, décret, arrêté, circulaire, convention collective) "
        "en droit positif, avec les ANNOTATIONS LexisNexis (commentaire, jurisprudence citée, renvois JurisClasseur). "
        + _CIBLE + " "
        "Exemples : lire_texte_legal(code=\"Code civil\", article=\"1240\") ; "
        "lire_texte_legal(code=\"Code du travail\", article=\"L. 1234-9\", date=\"2015-06-01\") (version à une date, codes seulement) ; "
        "lire_texte_legal(nature=\"loi\", numero=\"2016-1691\", article=\"17\") ; "
        "lire_texte_legal(nature=\"convention collective\", numero=\"1486\"). "
        "`annotations` : \"plan\" (défaut : titres numérotés s1, s2… avec taille), \"tout\", \"non\", \"s3,s5\" (parties du plan) "
        "ou un mot-clé (« référé »). Sans `article`, un texte non codifié renvoie son plan. `historique=True` liste les versions. "
        "Sortie ~8 000 car. max, `page=2` pour la suite. Textes non codifiés : consolidation courante seulement. "
        "Si Lexis ne peut pas fournir une version ancienne (articles très cités : 700 CPC, 1240 C. civ.…), la réponse le dit "
        "et renvoie vers un MCP Légifrance (id Légifrance fourni). "
        "Question de fond : partez du fascicule JurisClasseur (doctrine_liee, rechercher DOCTRINE), puis vérifiez ici "
        "chaque texte cité dans sa version en vigueur."
    ),
)
def lire_texte_legal(
    code: _P_CODE = "", article: _P_ARTICLE = "", nature: _P_NATURE = None, numero: _P_NUMERO = "",
    date: Annotated[str, Field(description="AAAA-MM-JJ : version de l'article de code en vigueur à cette date.")] = "",
    nor: _P_NOR = "", id: _P_ID = "", reference: _P_REF = "",
    annotations: Annotated[str, Field(description="plan | tout | non | s3,s5 | mot-clé")] = "plan",
    historique: Annotated[bool, Field(description="Lister les versions connues de l'article.")] = False,
    max_car: Annotated[int, Field(description="Taille de page en caractères (défaut 8000).")] = 8000,
    page: int = 1,
) -> str:
    """Article de code ou de texte légal avec annotations."""
    def run() -> str:
        client = _get_client()
        return _lire_texte_legal_impl(
            client, code=code, nature=nature or "", numero=numero, article=article, date=date, nor=nor,
            id=id, reference=reference, annotations=annotations, historique=historique, max_car=max_car, page=page)
    return _guarded(run)


@_tool(
    description=(
        "Table des matières PARESSEUSE d'un code ou d'un texte : un niveau à la fois, avec la plage d'articles de chaque "
        "section et les `id` à réutiliser. Sans `noeud` : parties et livres. Avec `noeud` (id d'une section reçu plus haut) : "
        "ses sous-éléments ; `profondeur` (1 à 4) en montre davantage ; 120 lignes max. "
        "Exemples : plan_texte(code=\"Code de la consommation\") ; "
        "plan_texte(code=\"Code de la consommation\", noeud=\"LG_SLD-LEGISCTA000032227021_0WJN\", profondeur=2) ; "
        "plan_texte(nature=\"décret\", numero=\"2019-1333\") pour un texte non codifié. "
        "Les articles du plan se lisent avec lire_texte_legal(id=…)."
    ),
)
def plan_texte(
    code: _P_CODE = "", noeud: Annotated[str, Field(description="Id d'une section (LG_SLD-LEGISCTA…) obtenue par un appel précédent.")] = "",
    profondeur: int = 1, nature: _P_NATURE = None, numero: _P_NUMERO = "", id: _P_ID = "", nor: _P_NOR = "",
) -> str:
    """Plan paresseux d'un code ou d'un texte."""
    def run() -> str:
        client = _get_client()
        ident = id
        if not (code or ident) and (nature or numero or nor):
            res = legis.resolve(client, nature=nature or "", numero=numero, nor=nor)
            if not res.target:
                return legis.format_candidates(res)
            ident = res.target.id
        return _plan_texte_impl(client, code=code, id=ident, noeud=noeud, profondeur=profondeur)
    return _guarded(run)


@_tool(
    description=(
        "Décisions de justice qui CITENT un article ou un texte (le plus récent d'abord), avec filtres. "
        + _CIBLE + " "
        "Exemples : jurisprudence_citant(code=\"Code civil\", article=\"1240\", juridiction=\"Cour de cassation\", depuis=\"2024-01-01\") ; "
        "jurisprudence_citant(code=\"Code de procédure civile\", article=\"700\", juridiction=\"Cour d'appel\", q=\"référé provision\", depuis=\"2025-01-01\") ; "
        "jurisprudence_citant(nature=\"loi\", numero=\"2016-1691\", article=\"17\"). "
        "ATTENTION : les articles très cités (700 CPC, 1240 C. civ., L. 1235-3 C. trav., art. 37 loi 1991…) dépassent le "
        "plafond de 10 000 décisions : la liste n'est alors PAS exhaustive ; restreignez avec `juridiction` (Cour de cassation, "
        "Cour d'appel, Conseil d'État, Tribunal judiciaire, Conseil de prud'hommes…), `depuis`/`jusqua` (AAAA-MM-JJ) et un mot-clé `q`. "
        "`tri` : \"date\" (défaut), \"ancien\", \"pertinence\". Lire une décision : lire_decision(id)."
    ),
)
def jurisprudence_citant(
    code: _P_CODE = "", article: _P_ARTICLE = "", nature: _P_NATURE = None, numero: _P_NUMERO = "",
    nor: _P_NOR = "", id: _P_ID = "", reference: _P_REF = "",
    juridiction: Annotated[str, Field(description="Libellé de juridiction (« Cour de cassation », « Cour d'appel »…) ; abréviations Cass., CA, CE acceptées.")] = "",
    depuis: Annotated[str, Field(description="AAAA-MM-JJ")] = "", jusqua: Annotated[str, Field(description="AAAA-MM-JJ")] = "",
    q: Annotated[str, Field(description="Mot-clé à retrouver dans les décisions citantes.")] = "",
    page: int = 1, taille: int = 10, tri: str = "date",
) -> str:
    """Décisions citant un article ou un texte."""
    def run() -> str:
        client = _get_client()
        return _jurisprudence_citant_impl(
            client, code=code, nature=nature or "", numero=numero, article=article, nor=nor, id=id, reference=reference,
            juridiction=juridiction, depuis=depuis, jusqua=jusqua, q=q, page=page, taille=taille, tri=tri)
    return _guarded(run)


@_tool(
    description=(
        "Doctrine qui commente un article ou un texte : fascicules JurisClasseur (collection, n° de fascicule) ou, avec "
        "type_doc=\"revues\", articles de revue. Pour un article, c'est la voie vers le fascicule qui le commente : "
        "à consulter AVANT la jurisprudence. Les résultats qui citent expressément l'article sont marqués ✓ et classés en tête. "
        + _CIBLE + " "
        "Exemples : doctrine_liee(code=\"Code de commerce\", article=\"L. 442-1\") ; "
        "doctrine_liee(code=\"Code civil\", article=\"1240\", type_doc=\"revues\") ; "
        "doctrine_liee(nature=\"loi\", numero=\"2016-1691\"). Lire ensuite : lire_doctrine(id) (table des matières d'abord)."
    ),
)
def doctrine_liee(
    code: _P_CODE = "", article: _P_ARTICLE = "", nature: _P_NATURE = None, numero: _P_NUMERO = "",
    nor: _P_NOR = "", id: _P_ID = "", reference: _P_REF = "",
    type_doc: Annotated[str, Field(description="fascicules (défaut) ou revues")] = "fascicules",
    page: int = 1, taille: int = 10,
) -> str:
    """Doctrine liée à un article ou un texte."""
    def run() -> str:
        client = _get_client()
        return _doctrine_liee_impl(
            client, code=code, nature=nature or "", numero=numero, article=article, nor=nor, id=id, reference=reference,
            type_doc=type_doc, page=page, taille=taille)
    return _guarded(run)


@_tool(
    network=False,
    description=(
        "Liste des codes juridiques disponibles (77 libellés Lexis) avec abréviations usuelles. "
        "Le libellé exact se passe dans le paramètre `code` des outils de législation. "
        "Exemples : lister_codes() ; lister_codes(filtre=\"travail\")."
    ),
)
def lister_codes(filtre: str = "") -> str:
    """Libellés des codes acceptés."""
    return _lister_codes_impl(filtre)


@_tool(
    description=(
        "Recherche full-text dans Lexis 360. Retourne titre, type, date et doc_id. "
        "Utilisez type_doc pour filtrer : DOCTRINE, JURISPRUDENCE, REVUES, FICHES_PRATIQUES, "
        "CODES (articles de codes), LEGISLATION_FRANCAISE (lois, décrets, arrêtés…), JORF (Journal officiel brut), "
        "CONVENTION_COLLECTIVE. Tri par 'pertinence' (défaut) ou 'date'. "
        "Exemples : rechercher(\"licenciement économique\", type_doc=\"DOCTRINE\") ; "
        "rechercher(\"IDCC 1486\", type_doc=\"CONVENTION_COLLECTIVE\"). "
        "Question de fond : commencez par type_doc=\"DOCTRINE\" pour trouver le fascicule JurisClasseur ; chaque "
        "résultat de doctrine donne sa collection, son n° de fascicule, ses auteurs et sa date (« publié le » ou « mis à jour le »). "
        "`collection` (ex. \"Travail Traité\", \"JCl. Civil Code\" ou un code ENOI_…) ne garde que cette collection "
        "(filtre local sur les 50 premiers résultats). "
        "Pour lire un article de code ou un texte de loi déjà identifié, préférez lire_texte_legal (pas de recherche préalable)."
    ),
)
def rechercher(
    requete: str,
    type_doc: str = "",
    limite: int = 10,
    tri: str = "pertinence",
    collection: Annotated[str, Field(description="Collection JurisClasseur (libellé, même partiel, ou code ENOI_…) ; implique type_doc=DOCTRINE.")] = "",
) -> str:
    """Recherche full-text sur Lexis 360."""
    try:
        client = _get_client()
        return _rechercher_impl(client, requete, type_doc=type_doc, limite=limite, tri=tri, collection=collection)
    except Exception as e:
        return _handle_error(e, doctrine=bool(collection.strip()) or _api_type_doc(type_doc).strip().upper() == "DOCTRINE")


@_tool(
    description=(
        "Recherche une décision de justice par numéro : pourvoi (22-84.760), "
        "JurisData (2025-017611), RG (19/01466). "
        "strict=True ne retourne que les décisions portant ce numéro."
    ),
)
def rechercher_decision(numero: str, strict: bool = True) -> str:
    """Recherche par numéro de décision."""
    try:
        client = _get_client()
        return _rechercher_decision_impl(client, numero, strict=strict)
    except Exception as e:
        return _handle_error(e)


@_tool(
    description=(
        "Lit un fascicule de doctrine ou article de revue (EN_*, PS_*, FP_*). "
        "Le fascicule JurisClasseur est la lecture de première intention d'une question de fond. "
        "Sans `sections` : retourne la table des matières JSON "
        "(uid hiérarchiques s1/s1.1/s2…, title, chars, children) — économe "
        "en tokens, à appeler en premier sur un long document. "
        "Avec `sections=[\"s2\",\"s4.1\"]` : retourne le markdown des "
        "sous-arbres demandés (chaque section inclut ses descendants et est "
        "préfixée par un commentaire breadcrumb). "
        "Avec `sections=[\"*\"]` : retourne le document entier en Markdown (à éviter : un fascicule dépasse "
        "souvent 100 000 caractères). Pour un fascicule, la table des matières indique aussi la première "
        "publication, la dernière mise à jour, la plage des paragraphes et les § mis à jour ; "
        "`paragraphes=\"16-18\"` (ou \"16,22\") lit des § précis, avec leurs notes de mise à jour "
        "(utile pour un renvoi « V. n° 16 »). Markdown paginé : ~8 000 caractères (`max_car`), "
        "`page=2` pour la suite. Fast-path : un document court ou sans titres retourne directement "
        "le markdown complet."
    ),
)
def lire_doctrine(
    doc_id: str,
    sections: list[str] | None = None,
    paragraphes: Annotated[str, Field(description="Paragraphes « § » d'un fascicule : « 16 », « 16-18 », « 16,22 » (40 au plus).")] = "",
    page: int = 1,
    max_car: Annotated[int, Field(description="Taille de page en caractères (défaut 8000).")] = 8000,
) -> str:
    """ToC JSON par défaut, ou markdown des sections ou paragraphes demandés."""
    try:
        client = _get_client()
        return _lire_doctrine_impl(client, doc_id, sections=sections, paragraphes=paragraphes,
                                   page=page, max_car=max_car)
    except ValueError as e:
        return f"❌ {e}"
    except Exception as e:
        return _handle_error(e)


@_tool(
    description=(
        "Lit le texte d'une décision de justice (texte brut). "
        "Pour : arrêts de cassation (JP_*), cours d'appel (JU_*), "
        "autres juridictions (JK_*). Les ids viennent de jurisprudence_citant, rechercher ou rechercher_decision."
    ),
)
def lire_decision(doc_id: str) -> str:
    """Texte d'une décision de justice."""
    try:
        client = _get_client()
        return _lire_decision_impl(client, doc_id)
    except Exception as e:
        return _handle_error(e)


@_tool(
    description=(
        "Métadonnées enrichies d'un document : titre, type, date, auteur, "
        "juridiction, solution, thématique ; pour un fascicule JurisClasseur : collection, n° de fascicule, "
        "auteurs, date de dernière mise à jour. Fonctionne pour tous types de documents."
    ),
)
def metadata_document(doc_id: str) -> str:
    """Métadonnées d'un document."""
    try:
        client = _get_client()
        return _metadata_document_impl(client, doc_id)
    except Exception as e:
        return _handle_error(e)


@_tool(
    description=(
        "Liens croisés d'une décision ou d'un document de doctrine : doctrine citant, décisions liées, "
        "textes visés dans les motifs. jurisprudence=True active le mode JP (commentaires, décisions dans le même sens). "
        "Peut échouer (délai dépassé côté Lexis) sur les articles de code très cités : pour un article, "
        "utilisez jurisprudence_citant et doctrine_liee."
    ),
)
def liens_document(doc_id: str, jurisprudence: bool = False) -> str:
    """Liens de navigation d'un document."""
    try:
        client = _get_client()
        return _liens_document_impl(client, doc_id, jurisprudence=jurisprudence)
    except Exception as e:
        return _handle_error(e)


@_tool(
    description=(
        "Frise chronologique procédurale d'une décision : parcours de l'affaire "
        "à travers les instances (TGI → CA → Cass.), avec dates, solutions et numéros."
    ),
)
def frise_chronologique(doc_id: str) -> str:
    """Historique procédural d'une décision."""
    try:
        client = _get_client()
        return _frise_chronologique_impl(client, doc_id)
    except Exception as e:
        return _handle_error(e)


@_tool(
    description=(
        "Table des matières d'un document de doctrine (fascicule, fiche pratique). "
        "Pour lire un fascicule JurisClasseur, préférez lire_doctrine(doc_id) : plan avec uid et tailles, puis "
        "sections choisies. Pour un code ou un texte législatif, utilisez plan_texte."
    ),
)
def table_des_matieres(doc_id: str) -> str:
    """Table des matières d'un document."""
    try:
        client = _get_client()
        return _table_des_matieres_impl(client, doc_id)
    except Exception as e:
        return _handle_error(e)


@_tool(
    description=(
        "DÉPRÉCIÉ (supprimé dans une prochaine version) : utilisez lire_texte_legal, qui accepte `code` + `article` "
        "sans id préalable (ex. lire_texte_legal(code=\"Code civil\", article=\"1240\")). "
        "Cet alias lit un article à partir de son id (LG_SLD-LEGIARTI…_0WJN) ; annotations=True donne le plan des annotations."
    ),
)
def lire_article_code(doc_id: str, annotations: bool = True) -> str:
    """Alias déprécié de lire_texte_legal(id=…)."""
    def run() -> str:
        client = _get_client()
        return _lire_article_code_impl(client, doc_id, annotations=annotations)
    return _guarded(run)


@_tool(
    description=(
        "Lit un document brut non couvert par lire_doctrine ou lire_decision (publications officielles, "
        "documents JORF, annexes). Pour un article de code, une loi, un décret : préférez lire_texte_legal."
    ),
)
def lire_texte(doc_id: str) -> str:
    """Lecture d'un document brut."""
    try:
        client = _get_client()
        return _lire_texte_impl(client, doc_id)
    except Exception as e:
        return _handle_error(e)


def _in_flight() -> tuple[int, int] | None:
    """Appels réseau en cours / plafond (lecture d'un compteur, depuis n'importe quel thread)."""
    state = _limiter_state
    if state is None:
        return (0, MAX_CONCURRENT_CALLS)
    return (int(state[1].borrowed_tokens), MAX_CONCURRENT_CALLS)


@_tool(
    network=False,  # hors du limiteur : le diagnostic doit répondre même si 4 appels sont bloqués
    notice=False,
    description=(
        "Diagnostic de Lex360, à appeler quand les outils échouent de façon répétée, sont lents ou "
        "quand l'utilisateur le demande (« lance le diagnostic Lex360 »). Rapport Markdown : version "
        "et mise à jour disponible, certificats, état du jeton (présence, source, expiration — jamais "
        "le jeton), test de connexion en direct à Lexis 360 (durées DNS/TLS/premier octet, ≤ 6 s), "
        "statistiques des dernières requêtes (succès, durées, blocages), cache disque, réglages, et "
        "une interprétation avec les actions à faire. Sans secret ni identifiant de document : "
        "l'utilisateur peut le transmettre au développeur. `test_reseau=False` : sans requête. "
        "`vider_cache` et `effacer_journal` suppriment des données locales : ne les mettre à True "
        "QUE si l'utilisateur le demande explicitement."
    ),
)
def diagnostic(
    test_reseau: Annotated[bool, Field(description="Tester la connexion à Lexis 360 (une requête légère, ≤ 6 s).")] = True,
    vider_cache: Annotated[bool, Field(description="Vider le cache disque des documents. Uniquement sur demande explicite de l'utilisateur.")] = False,
    effacer_journal: Annotated[bool, Field(description="Effacer le journal des requêtes. Uniquement sur demande explicite de l'utilisateur.")] = False,
) -> str:
    """Diagnostic (jeton, réseau, certificats, journal, cache) ou maintenance explicite."""
    from lex360 import diagnostic as diag

    try:
        if vider_cache or effacer_journal:
            done = diag.maintenance(vider_cache=vider_cache, effacer_journal=effacer_journal)
            return f"{done}\n\nRelancez `diagnostic` pour un nouvel état."
        return diag.run(network=test_reseau, in_flight=_in_flight(), started=_SERVER_STARTED)
    except Exception as e:  # pragma: no cover - garde-fou
        return f"❌ Diagnostic impossible ({type(e).__name__}) : {redact(e)}"


@_tool(
    network=False,
    notice=False,
    description=(
        "Prépare un ticket GitHub pré-rempli pour signaler un problème de Lex360 au développeur : "
        "renvoie un lien à donner à l'utilisateur (rien n'est envoyé ; il relit et soumet lui-même, "
        "compte GitHub requis) et un aperçu. Le ticket contient le diagnostic (sans secret) et le "
        "message d'erreur (jeton et identifiants de documents masqués). À proposer quand une erreur "
        "persiste ou semble être un bug, ou sur demande. `description` : résumé TECHNIQUE de ce "
        "qui s'est passé (outil, symptôme, fréquence) ; n'y mettez JAMAIS d'élément confidentiel "
        "(noms de parties, faits d'une affaire, termes de recherche, identifiants de documents) "
        "sauf si l'utilisateur l'a lui-même écrit pour le ticket."
    ),
)
def signaler_probleme(
    description: Annotated[str, Field(description="Résumé technique du problème, sans élément confidentiel.")] = "",
    outil_concerne: Annotated[str, Field(description="Nom de l'outil Lex360 en échec, ex. « lire_decision ».")] = "",
    message_erreur: Annotated[str, Field(description="Message d'erreur reçu (copié tel quel ; il sera nettoyé).")] = "",
) -> str:
    """Lien GitHub « nouvelle issue » pré-rempli, avec le diagnostic."""
    from lex360 import issue_report

    try:
        return issue_report.run(description, outil_concerne, message_erreur)
    except Exception as e:  # pragma: no cover - garde-fou
        return f"❌ Signalement impossible ({type(e).__name__}) : {redact(e)}"


# ──────────────────────────────────────────────
# Prompt MCP (slash command côté client)
# ──────────────────────────────────────────────


@mcp.prompt(
    name="guide_lexis360",
    description=(
        "Guide d'orientation Lexis 360 : pourquoi mobiliser cette source, "
        "ce qu'elle apporte, et comment l'interroger sans hallucination. "
        "À invoquer en début de session juridique."
    ),
)
def guide_lexis360() -> str:
    """Message d'orientation injecté par l'utilisateur via le client MCP."""
    return _GUIDE_PROMPT_FR


# ──────────────────────────────────────────────
# Point d'entrée
# ──────────────────────────────────────────────


def main():
    """Lance le serveur MCP en mode stdio."""
    update_check.start()  # thread démon : le résultat est prêt avant le premier appel d'outil
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
