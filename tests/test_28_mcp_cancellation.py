"""Annulation qui croise la réponse, sur le transport stdio du vrai serveur.

Le client simulé ne lit plus : la réponse reste en attente d'écriture, puis arrive l'annulation.
Aucune durée mesurée : l'attente porte sur l'état des flux.
"""

import contextlib

import anyio
import pytest
from mcp import types
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp import server as sdk
from mcp.shared.message import SessionMessage

from lex360.mcp_server import mcp as server
from lex360.server import stdio

SAFETY = 10  # secondes : un serveur arrêté fait échouer le test au lieu de le bloquer


class Pipe:
    """Client au niveau des messages, à la place de stdin et stdout."""

    def __init__(self):
        self._to_server, self.stdin = anyio.create_memory_object_stream(0)
        self.stdout, self._from_server = anyio.create_memory_object_stream(0)

    @contextlib.asynccontextmanager
    async def stdio_server(self):
        yield self.stdin, self.stdout

    async def send(self, message: types.JSONRPCRequest | types.JSONRPCNotification) -> None:
        await self._to_server.send(SessionMessage(types.JSONRPCMessage(message)))

    async def request(self, id: int, method: str, **params) -> None:
        await self.send(types.JSONRPCRequest(jsonrpc="2.0", id=id, method=method, params=params))

    async def notify(self, method: str, **params) -> None:
        await self.send(types.JSONRPCNotification(jsonrpc="2.0", method=method, params=params))

    async def read(self) -> types.JSONRPCResponse | types.JSONRPCError:
        return (await self._from_server.receive()).message.root

    async def answer_waiting(self) -> None:
        """Rend la main quand une réponse attend que le client lise."""
        while not self.stdout.statistics().tasks_waiting_send:
            await anyio.sleep(0.001)

    async def close(self) -> None:
        await self._to_server.aclose()


async def cancel_while_the_answer_waits(run_stdio, pipe: Pipe) -> list:
    """Réponses reçues par le client : celle de l'appel 1, annulé trop tard, puis celle du ping 2."""
    with anyio.fail_after(SAFETY):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(run_stdio, server)
            await pipe.request(0, "initialize", protocolVersion=types.LATEST_PROTOCOL_VERSION, capabilities={},
                               clientInfo={"name": "test", "version": "0"})
            await pipe.read()
            await pipe.notify("notifications/initialized")
            await pipe.request(1, "tools/call", name="lister_codes", arguments={"filtre": "travail"})
            await pipe.answer_waiting()
            await pipe.notify("notifications/cancelled", requestId=1)
            await anyio.wait_all_tasks_blocked()
            answers = [await pipe.read()]
            await pipe.request(2, "ping")
            answers.append(await pipe.read())
            await pipe.close()  # le serveur s'arrête de lui-même quand le client ferme stdin
    return answers


def test_late_cancellation_is_ignored(monkeypatch):
    pipe = Pipe()
    monkeypatch.setattr(stdio, "stdio_server", pipe.stdio_server)
    result, pong = anyio.run(cancel_while_the_answer_waits, type(server).run_stdio_async, pipe)
    assert result.id == 1 and "Code du travail" in result.result["content"][0]["text"]
    assert pong.id == 2 and pong.result == {}


@pytest.mark.xfail(strict=True, reason="mcp < 1.30.1 : le serveur s'arrête (python-sdk #4059)")
def test_sdk_alone_survives_a_late_cancellation(monkeypatch):
    """Réussira avec mcp 1.30.1 : supprimer alors lex360/server/stdio.py, `run_stdio_async` et ce test-ci."""
    pipe = Pipe()
    monkeypatch.setattr(sdk, "stdio_server", pipe.stdio_server)
    anyio.run(cancel_while_the_answer_waits, FastMCP.run_stdio_async, pipe)
