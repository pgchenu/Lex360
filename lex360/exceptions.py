"""Exceptions du client Lexis 360.

Chaque exception porte un message en français destiné à être affiché tel quel
à l'utilisateur (str(e)). Les messages ne contiennent jamais le jeton.
"""

import os
import re
import traceback
from urllib.parse import urlsplit

# Fragments ressemblant à un JWT ou à un long secret : masqués dans les messages.
_SECRET_RE = re.compile(
    r"(?i)\bbearer\s+\S+|\b(?:set-cookie|cookie|authorization)\s*[:=]\s*[^\n]*"
    r"|eyJ[A-Za-z0-9_\-\.]{6,}|[A-Za-z0-9_\-]{40,}"
)

# En-têtes de réponse utiles au diagnostic (tout le reste est ignoré).
_USEFUL_HEADERS = ("request-id", "x-request-id", "retry-after", "x-envoy-", "x-ratelimit", "date")
BODY_LIMIT = 800


def redact(text: object, limit: int = 200) -> str:
    """Masque tout ce qui ressemble à un jeton et tronque le texte."""
    s = _SECRET_RE.sub("[masqué]", str(text))
    return s if len(s) <= limit else s[: limit - 1] + "…"


class Lex360Error(Exception):
    """Erreur de base pour le client Lexis 360.

    `context` porte les détails techniques bruts (méthode, chemin, statut, en-têtes,
    corps tronqué, code curl...) affichés après le message français.
    """

    def __init__(self, *args):
        super().__init__(*args)
        self.context: dict = {}

    def with_context(self, **kw) -> "Lex360Error":
        self.context.update({k: v for k, v in kw.items() if v not in (None, "", {})})
        return self


def debug_enabled() -> bool:
    """Vrai si LEX360_DEBUG est défini (1/true/yes/on)."""
    return os.environ.get("LEX360_DEBUG", "").strip().lower() in ("1", "true", "yes", "on")


def safe_path(url: str) -> str:
    """Chemin de l'URL sans query string ni fragment."""
    return urlsplit(url).path or url.split("?", 1)[0]


def useful_headers(headers) -> dict[str, str]:
    """Garde uniquement les en-têtes de diagnostic (jamais cookies/autorisation)."""
    out: dict[str, str] = {}
    try:
        items = list(headers.items())
    except Exception:
        return out
    for k, v in items:
        lk = str(k).lower()
        if lk in ("set-cookie", "cookie", "authorization"):
            continue
        if any(lk == h or lk.startswith(h) for h in _USEFUL_HEADERS):
            out[lk] = str(v)
    return out


def _last_frame(e: BaseException) -> str:
    tb = e.__traceback__
    if tb is None:
        return ""
    frames = traceback.extract_tb(tb)
    f = frames[-1]
    return f"{f.filename}:{f.lineno} dans {f.name}"


def technical_details(e: BaseException) -> str:
    """Détails techniques bruts, déjà passés par redact(). Vide s'il n'y en a pas."""
    lines: list[str] = []
    if isinstance(e, Lex360Error):
        c = e.context
        status = c.get("status") or getattr(e, "status_code", None)
        body = c.get("body") or getattr(e, "body", None)
        if c.get("method") or c.get("path"):
            lines.append(f"Requête : {c.get('method', '')} {c.get('path', '')}".rstrip())
        if status:
            lines.append(f"Statut HTTP : {status}")
        if c.get("headers"):
            lines.append("En-têtes : " + ", ".join(f"{k}: {v}" for k, v in c["headers"].items()))
        if c.get("curl_code") is not None or c.get("network_error"):
            lines.append(f"Erreur réseau : curl {c.get('curl_code', '?')} — {c.get('network_error', '')}")
        if body:
            b = str(body)
            if len(b) > BODY_LIMIT:
                b = b[:BODY_LIMIT] + "…"
            lines.append(f"Réponse : {b}")
    else:
        lines.append(f"Exception : {type(e).__name__} : {e}")
        frame = _last_frame(e)
        if frame:
            lines.append(f"Origine : {frame}")
    return redact("\n".join(lines), 4000) if lines else ""


def full_traceback(e: BaseException) -> str:
    """Traceback complet, redacté (pour LEX360_DEBUG et --debug)."""
    return redact("".join(traceback.format_exception(type(e), e, e.__traceback__)), 20000)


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
