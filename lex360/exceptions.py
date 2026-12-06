"""Exceptions du client Lexis 360.

Chaque exception porte un message en français destiné à être affiché tel quel
à l'utilisateur (str(e)). Les messages ne contiennent jamais le jeton.
"""

import re

# Fragments ressemblant à un JWT ou à un long secret : masqués dans les messages.
_SECRET_RE = re.compile(r"eyJ[A-Za-z0-9_\-\.]{6,}|[A-Za-z0-9_\-]{40,}")


def redact(text: object, limit: int = 200) -> str:
    """Masque tout ce qui ressemble à un jeton et tronque le texte."""
    s = _SECRET_RE.sub("[masqué]", str(text))
    return s if len(s) <= limit else s[: limit - 1] + "…"


class Lex360Error(Exception):
    """Erreur de base pour le client Lexis 360."""


class AuthError(Lex360Error):
    """Erreur d'authentification (jeton absent, invalide, expiré, refusé)."""


class MissingTokenError(AuthError):
    """Aucun jeton trouvé (variable LEX_TOKEN vide/absente/non remplie, pas de fichier)."""


class MalformedTokenError(AuthError):
    """Le texte fourni n'est pas un JWT (trois blocs base64url séparés par des points)."""


class ExpiredTokenError(AuthError):
    """Le claim `exp` du jeton est dans le passé."""

    def __init__(self, message: str, expired_at: float | None = None):
        super().__init__(message)
        self.expired_at = expired_at


class TokenRejectedError(AuthError):
    """Le serveur a répondu 401/403 alors que le jeton n'est pas expiré."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class TransportError(Lex360Error):
    """Erreur de transport HTTP (TLS rejeté, réseau)."""


class NetworkError(TransportError):
    """Lexis 360 injoignable (réseau, DNS, TLS, délai dépassé)."""


class NotFoundError(Lex360Error):
    """Document non trouvé (404)."""

    def __init__(self, message: str, doc_id: str | None = None):
        super().__init__(message)
        self.doc_id = doc_id


class APIError(Lex360Error):
    """Réponse API inattendue."""

    def __init__(self, message: str, status_code: int | None = None, body: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class RateLimitError(APIError):
    """Trop de requêtes (429)."""


class ServerError(APIError):
    """Erreur côté serveur Lexis 360 (5xx)."""
