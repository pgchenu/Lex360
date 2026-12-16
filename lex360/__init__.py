"""Client Python pour l'API Lexis 360 Intelligence."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

try:
    __version__ = _version("lex360")
except PackageNotFoundError:  # paquet non installé (exécution depuis les sources)
    __version__ = "0+unknown"


from lex360.client import Lex360Client
from lex360.exceptions import (
    APIError,
    AuthError,
    Lex360Error,
    NotFoundError,
    TransportError,
)

__all__ = [
    "APIError",
    "AuthError",
    "Lex360Client",
    "Lex360Error",
    "NotFoundError",
    "TransportError",
]
