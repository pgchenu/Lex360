"""Interdit le vrai réseau aux tests hors intégration, et fait échouer celui qui l'a tenté.

Lever une erreur ne suffit pas : Lex360 avale volontairement les pannes réseau (avis de mise à
jour, diagnostic). Chaque tentative est donc aussi notée, et contrôlée à la fin du test.
Couvre `socket` (urllib, http.client) et curl_cffi, qui n'utilise pas `socket`.
"""

from __future__ import annotations

import socket
import threading

import curl_cffi

_LOCAL = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "", None}


class NetworkGuard:
    def __init__(self):
        self.allowed = False  # vrai pendant un test d'intégration
        self._attempts: list[str] = []

    def take_attempts(self) -> list[str]:
        """Tentatives notées depuis le dernier appel."""
        attempts, self._attempts = self._attempts, []
        return attempts

    def _check(self, what: str) -> None:
        if self.allowed:
            return
        self._attempts.append(f"{what} (thread {threading.current_thread().name})")
        raise OSError(f"réseau interdit pendant les tests : {what}")

    def install(self, monkeypatch) -> None:
        getaddrinfo, perform = socket.getaddrinfo, curl_cffi.Curl.perform
        connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

        def is_remote(address) -> bool:  # socket Unix (chaîne) et boucle locale : asyncio en a besoin
            return isinstance(address, tuple) and address[0] not in _LOCAL

        def guarded_getaddrinfo(host, *args, **kwargs):
            if host not in _LOCAL:
                self._check(f"DNS {host}")
            return getaddrinfo(host, *args, **kwargs)

        def guarded_connect(sock, address):
            if is_remote(address):
                self._check(f"connexion {address[0]}")
            return connect(sock, address)

        def guarded_connect_ex(sock, address):
            if is_remote(address):
                self._check(f"connexion {address[0]}")
            return connect_ex(sock, address)

        def guarded_perform(curl, *args, **kwargs):
            self._check("requête curl_cffi")
            return perform(curl, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
        monkeypatch.setattr(socket.socket, "connect", guarded_connect)
        monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
        monkeypatch.setattr(curl_cffi.Curl, "perform", guarded_perform)
