"""Client MCP des tests : appelle les outils de Lex360 par le protocole, comme Claude.

Le vrai serveur tourne dans le processus de test (flux en mémoire du SDK) ; une connexion coûte
~4 ms, chaque test a donc la sienne. Fixture `mcp` (tests/conftest.py) :

    out = mcp.call("lire_decision", doc_id="JP_X")      texte reçu par l'agent
    msg = mcp.refused("rechercher")                     message d'un appel refusé (isError)
    future = mcp.start("lire_decision", doc_id="JP_X")  appel en arrière-plan
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from typing import Any

from anyio.from_thread import BlockingPortal, start_blocking_portal
from mcp import ClientSession, types
from mcp.shared.memory import create_connected_server_and_client_session

TIMEOUT = 60  # secondes : garde-fou d'un appel bloqué, jamais une mesure


def text_of(result: types.CallToolResult) -> str:
    """Texte d'une réponse ; le contenu structuré, que certains clients préfèrent, doit être le même."""
    (part,) = result.content
    assert isinstance(part, types.TextContent)
    if not result.isError:
        assert result.structuredContent == {"result": part.text}
    return part.text


class McpClient:
    """Session MCP synchrone. `session` est la session du SDK, `run` y exécute une coroutine."""

    def __init__(self, portal: BlockingPortal, session: ClientSession):
        self._portal, self.session = portal, session
        self._known: dict[str, set[str]] = {}  # outil → paramètres déclarés
        self._started: list[Future[str]] = []

    def run(self, func: Callable[..., Any], *args) -> Any:
        return self._portal.start_task_soon(func, *args).result(TIMEOUT)

    async def _call(self, tool: str, arguments: dict[str, Any]) -> types.CallToolResult:
        # Le serveur ignore un argument inconnu : une faute de frappe rendrait un test sans objet.
        if not self._known:
            self._known = {t.name: set(t.inputSchema["properties"]) for t in (await self.session.list_tools()).tools}
        unknown = set(arguments) - self._known.get(tool, set(arguments))
        assert not unknown, f"{tool} n'a pas de paramètre {unknown}"
        return await self.session.call_tool(tool, arguments)

    def call(self, tool: str, /, **arguments) -> str:
        """Réponse d'un outil. Une panne de Lexis en est une : elle commence par « ❌ »."""
        result = self.run(self._call, tool, arguments)
        assert not result.isError, text_of(result)
        return text_of(result)

    def refused(self, tool: str, /, **arguments) -> str:
        """Message d'un appel que le serveur refuse avant d'exécuter l'outil (isError)."""
        result = self.run(self._call, tool, arguments)
        assert result.isError, text_of(result)
        return text_of(result)

    def start(self, tool: str, /, **arguments) -> Future[str]:
        """Appel en arrière-plan ; `.result(TIMEOUT)` rend le texte."""
        async def run() -> str:
            result = await self._call(tool, arguments)
            assert not result.isError, text_of(result)
            return text_of(result)
        future = self._portal.start_task_soon(run)
        self._started.append(future)
        return future

    def abandon(self) -> None:
        """Annule les appels encore en cours (test en échec) : sans réponse possible une fois la
        session fermée, ils bloqueraient la fin du test."""
        for future in self._started:
            future.cancel()

    def tools(self) -> dict[str, types.Tool]:
        """tools/list, dans l'ordre du serveur."""
        return {t.name: t for t in self.run(self.session.list_tools).tools}

    def instructions(self) -> str:
        """Instructions du serveur, reçues à l'initialisation de la session."""
        return self.run(self.session.initialize).instructions

    def prompt(self, name: str) -> str:
        (message,) = self.run(self.session.get_prompt, name).messages
        return message.content.text


@contextlib.contextmanager
def connect() -> Iterator[McpClient]:
    """Client connecté au serveur réel (lex360.mcp_server), fermé en sortie."""
    from lex360.mcp_server import mcp as server

    with (start_blocking_portal() as portal,
          portal.wrap_async_context_manager(create_connected_server_and_client_session(server)) as session):
        client = McpClient(portal, session)
        try:
            yield client
        finally:
            client.abandon()
