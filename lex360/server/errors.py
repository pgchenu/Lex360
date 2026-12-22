"""Messages d'erreur des outils : cause, détails techniques sans jeton, conseils de repli."""

from __future__ import annotations

import contextvars
import sys
import threading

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
_DOCTRINE_TOOLS = frozenset({"lire_doctrine", "doctrine_liee", "table_des_matieres"})
# Propres à Lexis (liens entre documents, frise d'une affaire) : aucun repli possible.
_LEXIS_ONLY_TOOLS = frozenset({"liens_document", "frise_chronologique"})

# Nom de l'outil MCP en cours, posé par le décorateur `tool` pour la durée de l'appel
# (dans le thread qui exécute le corps) : `handle_error` choisit ainsi la variante de
# l'indice sans inspecter la pile d'appels.
current_tool: contextvars.ContextVar[str | None] = contextvars.ContextVar("lex360_current_tool", default=None)


def _openlegi_fallback_hint(e: Exception, tool_name: str | None = None, doctrine: bool = False) -> str:
    """Indice OpenLégi pour les seules pannes côté Lexis (réseau, 5xx, réponse incomplète).

    Variante « pas de doctrine » pour les outils doctrinaux. Chaîne vide sinon.
    """
    if tool_name in _LEXIS_ONLY_TOOLS or not isinstance(e, (NetworkError, ServerError, IncompleteResponseError)):
        return ""
    if doctrine or tool_name in _DOCTRINE_TOOLS:
        return _OPENLEGI_NO_DOCTRINE_HINT
    return _OPENLEGI_HINT


def handle_error(e: Exception, tool_name: str | None = None, doctrine: bool = False) -> str:
    """Message français (sans jeton), détails techniques bruts redactés, puis l'indice OpenLégi.

    `tool_name` : nom de l'outil appelant (par défaut, celui posé par le décorateur `tool`) ;
    `doctrine` : recherche restreinte à la doctrine (ex. rechercher(type_doc="DOCTRINE")).
    """
    if debug_enabled():
        print(full_traceback(e), file=sys.stderr, flush=True)
    if tool_name is None:
        tool_name = current_tool.get()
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
        out = f"{out}\n\n{REPORT_HINT}"
    return out


# Ligne unique (diagnostic + signalement) en fin de message d'erreur, après l'indice
# OpenLégi et avant l'avis de mise à jour. Jamais pour les erreurs que l'utilisateur corrige
# lui-même (jeton absent/expiré/refusé, document introuvable, saisie invalide), ni pour la
# limite connue du graphe de liens (GraphTimeoutError, message dédié).
REPORT_HINT = (
    "Si le problème persiste : l'outil `diagnostic` en cherche la cause, et "
    "`signaler_probleme` prépare un ticket GitHub pré-rempli (proposez-le à l'utilisateur)."
)
_lexis_failures = 0  # pannes passagères de Lexis depuis la dernière réponse
_lexis_failures_lock = threading.Lock()


def lexis_answered() -> None:
    """Un outil a réussi : la prochaine panne sera de nouveau la première."""
    global _lexis_failures
    with _lexis_failures_lock:
        _lexis_failures = 0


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
