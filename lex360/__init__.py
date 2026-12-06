"""Client Python pour l'API Lexis 360 Intelligence."""

from importlib.metadata import PackageNotFoundError, version as _version

try:
    __version__ = _version("lex360")
except PackageNotFoundError:  # paquet non installé (exécution depuis les sources)
    __version__ = "0+unknown"


from lex360.client import Lex360Client
from lex360.exceptions import Lex360Error, AuthError, TransportError, NotFoundError, APIError

__all__ = [
    "Lex360Client",
    "Lex360Error",
    "AuthError",
    "TransportError",
    "NotFoundError",
    "APIError",
]
