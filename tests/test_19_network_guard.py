"""Le garde-fou réseau des tests (tests/network_guard.py) bloque et note vraiment les tentatives."""

import socket
import urllib.request

import pytest
from curl_cffi.requests import Session

from tests.conftest import _guard


@pytest.mark.parametrize("attempt", [
    lambda: urllib.request.urlopen("https://api.github.com/", timeout=2),  # avis de mise à jour
    lambda: Session().get("https://www.lexis360intelligence.fr/", timeout=2),  # transport Lexis
    lambda: socket.create_connection(("192.0.2.1", 443), timeout=2),  # adresse IP, sans DNS
], ids=["urllib", "curl_cffi", "socket"])
def test_remote_connections_are_refused_and_recorded(attempt):
    with pytest.raises(Exception, match="réseau interdit"):
        attempt()
    assert _guard.take_attempts()  # sans ce relevé, le garde-fou ferait échouer ce test


def test_local_connections_still_work():
    with socket.create_server(("127.0.0.1", 0)) as server:
        socket.create_connection(server.getsockname(), timeout=5).close()
