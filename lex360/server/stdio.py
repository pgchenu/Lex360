"""Transport stdio du serveur, protégé d'une annulation qui croise une réponse.

`mcp` 1.30.0 et antérieurs : une annulation reçue pendant que la réponse attend d'être écrite
(`RequestResponder.respond`) interrompt l'écriture, remonte dans le groupe de tâches du serveur
et l'arrête. Ici l'écriture n'attend jamais : la réponse est mise en file sans rendre la main, la
requête est aussitôt close, et une annulation plus tardive ne trouve plus rien à annuler.

Corrigé dans `mcp` 1.30.1 : ce module et `StrictFastMCP.run_stdio_async` sont alors à supprimer
(tests/test_28_mcp_cancellation.py échouera pour le rappeler ; voir docs/technique.md).
"""

from __future__ import annotations

import math
from typing import Any, cast

import anyio
from anyio.abc import ObjectReceiveStream, ObjectSendStream
from anyio.streams.memory import MemoryObjectSendStream
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage


class _Outbox(ObjectSendStream[SessionMessage]):
    """File d'envoi dont `send` ne rend jamais la main (celui d'anyio passe toujours par la boucle)."""

    def __init__(self, queue: MemoryObjectSendStream[SessionMessage]):
        self._queue = queue

    async def send(self, item: SessionMessage) -> None:
        self._queue.send_nowait(item)

    async def aclose(self) -> None:
        self._queue.close()


async def _forward(queue: ObjectReceiveStream[SessionMessage], stdout: ObjectSendStream[SessionMessage]) -> None:
    """Écrit les messages dans l'ordre, jusqu'au dernier après la fermeture de la file."""
    async with stdout, queue:
        async for message in queue:
            await stdout.send(message)


async def serve_stdio(server: Server[Any, Any]) -> None:
    """Équivalent de `FastMCP.run_stdio_async`. La file n'a pas de plafond : elle ne contient que des
    réponses à des appels du client, qui les lit."""
    outgoing, queued = anyio.create_memory_object_stream[SessionMessage](math.inf)
    async with stdio_server() as (requests, stdout), anyio.create_task_group() as tasks, _Outbox(outgoing) as outbox:
        tasks.start_soon(_forward, queued, stdout)
        # `run` annonce un flux en mémoire, mais n'emploie que `send` et la fermeture.
        await server.run(requests, cast(Any, outbox), server.create_initialization_options())
