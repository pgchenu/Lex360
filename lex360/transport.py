"""Protocol Transport et construction des URL de l'API Lexis 360."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlencode

BASE_URL = "https://www.lexis360intelligence.fr"


@runtime_checkable
class Transport(Protocol):
    """Interface commune pour les transports HTTP Lexis 360."""

    def start(self, token: str) -> None: ...
    def close(self) -> None: ...
    def update_token(self, token: str) -> None: ...
    def get(self, path: str, params: dict[str, str] | None = None) -> Any: ...
    def post(self, path: str, body: dict[str, Any] | list | None = None) -> Any: ...
    def get_text(self, path: str) -> str: ...


def build_url(path: str, params: dict[str, str] | None = None) -> str:
    """Construit l'URL complète. Préserve les double-slashes."""
    url = f"{BASE_URL}{path}" if path.startswith("/") else f"{BASE_URL}/{path}"
    if params:
        url += "?" + urlencode(params)
    return url
