"""Décorateur des outils MCP : exécution hors de la boucle d'événements, erreurs, avis."""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable

import anyio
import anyio.lowlevel
import anyio.to_thread
from mcp.types import ToolAnnotations

from lex360 import disk_cache, update_check
from lex360.notices import prepend, split_notices
from lex360.server.app import mcp
from lex360.server.errors import current_tool, handle_error, lexis_answered
from lex360.transport import deadline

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


def in_flight() -> tuple[int, int]:
    """Appels réseau en cours / plafond (lecture d'un compteur, depuis n'importe quel thread)."""
    state = _limiter_state
    return (int(state[1].borrowed_tokens) if state else 0, MAX_CONCURRENT_CALLS)


def tool(*, title: str, description: str, network: bool = True, notice: bool = True,
         always_notice: bool = False, hints: ToolAnnotations | None = None):
    """`@mcp.tool(...)` exécuté dans un thread, avec l'avis de mise à jour en fin de texte.

    Le corps des outils est synchrone (curl_cffi bloquant, jusqu'à 45 s : `deadline`). FastMCP appelle
    une fonction synchrone directement dans la boucle d'événements : un appel lent figeait
    tout le serveur (appels parallèles sérialisés, annulations et pings en attente). On
    enregistre donc une coroutine qui délègue le corps à un thread de travail
    (`anyio.to_thread.run_sync`), au plus MAX_CONCURRENT_CALLS à la fois pour les outils
    réseau.

    - `network=False` (guide, lister_codes et outils d'assistance) : pas de file d'attente
      derrière Lexis, et les exceptions ne sont pas traduites (panne de Lexis exclue).
    - `notice=False` : pas d'avis de mise à jour (diagnostic et signaler_probleme donnent déjà
      la version) ; `always_notice=True` : avis à chaque appel (guide).
    - `title` : nom lisible affiché par les clients MCP.
    - `hints` : annotations MCP. Par défaut, lecture seule (le cache et le journal tenus par
      Lex360 ne comptent pas), et monde ouvert si l'outil interroge Lexis (`network`).
      `idempotentHint` et `destructiveHint` n'ont de sens que pour un outil qui modifie.

    Annulation par le client : le thread va jusqu'au bout (une requête curl ne s'interrompt
    pas) et garde sa place dans le limiteur ; son résultat est ensuite écarté.

    L'avis s'ajoute ici, sur la chaîne renvoyée par l'outil (réussite comme erreur), et non
    dans `FastMCP.call_tool` : le contenu texte et le `structuredContent` ({"result": …})
    restent identiques, sans dépendre d'une API interne de FastMCP. `functools.wraps`
    conserve nom, docstring et signature (schéma des paramètres inchangé).

    Le nom du module reste la fonction synchrone (appel direct, tests).
    """
    hints = hints or ToolAnnotations(readOnlyHint=True, openWorldHint=network)
    # Titre donné aux deux endroits prévus par le protocole : certains clients n'en lisent qu'un.
    hints = hints.model_copy(update={"title": title})

    def deco[**P](fn: Callable[P, str]) -> Callable[P, str]:
        def body(*args: P.args, **kwargs: P.kwargs) -> str:
            if not network:
                return fn(*args, **kwargs)
            try:
                return fn(*args, **kwargs)
            except Exception as e:
                return handle_error(e)

        @functools.wraps(fn)
        def call(*args: P.args, **kwargs: P.kwargs) -> str:
            update_check.start()  # no-op si déjà lancé ou désactivé ; ne bloque jamais
            # Posé ici, côté thread de travail : vaut aussi pour l'appel direct (tests).
            token = current_tool.set(fn.__name__)
            try:
                with disk_cache.track_stale() as stale:
                    result = body(*args, **kwargs)
            finally:
                current_tool.reset(token)
            limit = deadline.current()
            late = limit.notice() if limit else ""
            if network and not stale and not late and not result.startswith("❌"):
                lexis_answered()
            result = _with_degraded_notices(result, [late, disk_cache.stale_note(stale)])
            return update_check.with_notice(result, always=always_notice) if notice else result

        @functools.wraps(fn)
        async def run_in_thread(**kwargs):
            try:
                if not network:
                    return await anyio.to_thread.run_sync(functools.partial(call, **kwargs))
                with deadline.limit_call():  # avant l'attente d'une place : le client, lui, la compte
                    return await anyio.to_thread.run_sync(functools.partial(call, **kwargs), limiter=_limiter())
            finally:
                # Annulé pendant le thread : run_sync (protégé jusqu'à la fin du thread) rend
                # quand même le résultat, ou l'exception d'un outil local. Sans ce point
                # d'annulation, le SDK MCP (< 1.30.1) tenterait une seconde réponse (« Request
                # already responded to ») et le serveur s'arrêterait.
                await anyio.lowlevel.checkpoint_if_cancelled()

        mcp.tool(title=title, description=description, annotations=hints)(run_in_thread)
        return call
    return deco


def _with_degraded_notices(result: str, degraded: list[str]) -> str:
    """Avis EN TÊTE quand Lexis n'a répondu qu'en partie : délai total atteint, copie périmée.

    En tête, contrairement à l'avis de mise à jour (en fin) : ils qualifient le contenu
    juridique lui-même et ne doivent pas se perdre après une longue page ou une troncature.
    Aucun sur un message d'erreur (une autre requête de l'outil a échoué sans copie :
    l'erreur et son indice OpenLégi suffisent).
    """
    if result.startswith("❌"):
        return result
    notices, text = split_notices(result)
    return prepend([*degraded, *notices], text)
