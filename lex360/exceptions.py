"""Exceptions du client Lexis 360.

Chaque exception porte un message en français destiné à être affiché tel quel
à l'utilisateur (str(e)). Les messages ne contiennent jamais le jeton.
"""

import os
import re
import traceback
from pathlib import Path
from typing import Self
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

    def with_context(self, **kw) -> Self:
        self.context.update({k: v for k, v in kw.items() if v not in (None, "", {})})
        return self


class UserInputError(Lex360Error, ValueError):
    """Paramètre d'outil mal formé (identifiant, date, liste de §) : le message dit quoi corriger."""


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
    # Renvoyé au modèle : le dossier personnel (nom de compte) devient « ~ ».
    home = str(Path.home())
    filename = f.filename.replace(home, "~") if home not in ("", "/") else f.filename
    return f"{filename}:{f.lineno} dans {f.name}"


def technical_details(e: BaseException) -> str:
    """Détails techniques bruts, déjà passés par redact(). Vide s'il n'y en a pas."""
    if isinstance(e, Lex360Error):
        lines = _request_details(e)
    else:
        lines = [f"Exception : {type(e).__name__} : {e}"]
        frame = _last_frame(e)
        if frame:
            lines.append(f"Origine : {frame}")
    return redact("\n".join(lines), 4000) if lines else ""


def _request_details(e: "Lex360Error") -> list[str]:
    """Requête, statut, en-têtes, erreur curl, tentatives et corps connus de l'exception."""
    lines: list[str] = []
    c = e.context
    status = c.get("status") or getattr(e, "status_code", None)
    body = str(c.get("body") or getattr(e, "body", None) or "")
    if c.get("method") or c.get("path"):
        lines.append(f"Requête : {c.get('method', '')} {c.get('path', '')}".rstrip())
    if status:
        lines.append(f"Statut HTTP : {status}")
    if c.get("headers"):
        lines.append("En-têtes : " + ", ".join(f"{k}: {v}" for k, v in c["headers"].items()))
    if c.get("curl_code") is not None or c.get("network_error"):
        lines.append(f"Erreur réseau : curl {c.get('curl_code', '?')} — {c.get('network_error', '')}")
    if c.get("attempts"):
        lines.append("Tentatives :")
        lines.extend(f"  {a}" for a in c["attempts"])
    if body:
        lines.append(f"Réponse : {body[:BODY_LIMIT]}{'…' if len(body) > BODY_LIMIT else ''}")
    return lines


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


class IncompleteResponseError(APIError):
    """Réponse 200 mais incomplète (ex. HTML sans <body> via legis.fetch_html)."""


# Au-delà de ce nombre de décisions citant un article, `/navigation/links` échoue à
# chaque appel (le calcul n'aboutit jamais côté Lexis). En dessous, l'échec est un
# premier calcul « à froid » trop long, qui se poursuit et finit mis en cache.
# Mesures : docs/technique.md, section « Articles très cités : le graphe de citations de Lexis ».
GRAPH_UNCOMPUTABLE_THRESHOLD = 1_000_000

GRAPH_TRANSIENT_MESSAGE = (
    "Lexis 360 n’a pas fini de calculer les liens de ce document (article très cité : "
    "premier calcul trop long côté serveur). Le calcul se poursuit chez Lexis : réessayez "
    "dans quelques secondes à une minute."
)
GRAPH_PERMANENT_MESSAGE = (
    "Lexis 360 ne peut pas calculer les liens de ce document : limite connue de Lexis pour "
    "les articles cités plus d’un million de fois (par exemple l’art. 700 du CPC). "
    "Ce n’est pas une panne passagère, inutile de réessayer. Pour les décisions citant "
    "l’article, utilisez `jurisprudence_citant` (avec des filtres : juridiction, dates, "
    "mots-clés)."
)


class GraphTimeoutError(ServerError):
    """Le service de liens (api-graph) de Lexis expire.

    `permanent=False` : échec « à froid » d'un article très cité, le calcul continue
    côté Lexis et un nouvel essai plus tard peut réussir. `permanent=True` : article cité
    plus de ~1 million de fois, Lexis n'y arrive jamais, inutile de réessayer.
    """

    def __init__(self, message: str | None = None, status_code: int | None = 500,
                 body: str | None = None, permanent: bool = False):
        self.permanent = permanent
        super().__init__(
            message or (GRAPH_PERMANENT_MESSAGE if permanent else GRAPH_TRANSIENT_MESSAGE),
            status_code=status_code, body=body,
        )


class CertificateError(NetworkError):
    """Certificat TLS de Lexis non vérifiable (curl 60) : pas de nouvelle tentative."""

    def __init__(self, ca_bundle: str | None = None):
        bundle = f" (certificats utilisés : {ca_bundle})" if ca_bundle else ""
        super().__init__(
            "Impossible de vérifier le certificat de sécurité (TLS) de Lexis 360"
            f"{bundle}. Ce n'est pas votre jeton. Causes possibles : une liste de "
            "certificats racines trop ancienne sur cet ordinateur, ou un proxy d'entreprise "
            "ou un antivirus qui inspecte les connexions HTTPS. Si votre service "
            "informatique vous fournit son certificat, indiquez le chemin du fichier .pem "
            "dans la variable d'environnement SSL_CERT_FILE, puis relancez Claude Desktop."
        )


class LexisHangError(NetworkError):
    """La dernière tentative a expiré (curl 28), après épuisement des tentatives.

    `kinds` : nature de chaque expiration, au sens de transport.curl_errors.TIMEOUT_LABELS
    (connect, no_byte, stall, budget). Le détail par tentative est dans le contexte.
    """

    def __init__(self, attempts: int, elapsed: float, kinds=()):
        self.attempts = attempts
        self.elapsed = elapsed
        self.kinds = list(kinds)
        n = f"{attempts} tentative" + ("s" if attempts > 1 else "")
        secs = f"{elapsed:.1f}".replace(".", ",")
        kset = set(self.kinds)
        if kset and kset <= {"connect"}:
            cause = ("Impossible d'établir la connexion avec Lexis 360 dans le délai (réseau, "
                     f"VPN ou proxy) ; {n} en {secs} s. Vérifiez votre connexion Internet "
                     "puis réessayez.")
        elif "stall" in kset:
            cause = ("Lexis 360 a commencé à envoyer la réponse puis s'est interrompu (problème "
                     f"connu de leur côté) ; {n} en {secs} s. Réessayez dans quelques secondes.")
        else:
            cause = ("Lexis 360 n'a pas répondu (le serveur de Lexis a ignoré la requête, problème "
                     f"connu de leur côté, qui touche aussi leur site web) ; {n} en {secs} s. "
                     "Réessayez dans quelques secondes.")
        super().__init__(cause)


class CallTimeoutError(NetworkError):
    """Durée totale d'un appel d'outil épuisée (transport.deadline) : une panne de Lexis comme les
    autres (copie en cache, réponse partielle, repli), mais aucune requête ne la suivra."""

    def __init__(self, seconds: float):
        super().__init__(
            f"Délai total de l'appel dépassé ({seconds:.0f} s, nouvelles tentatives et attente des autres appels "
            "comprises) : Lexis 360 répond trop lentement ou ignore des requêtes. Réessayez dans quelques instants, "
            "avec moins d'appels en même temps."
        )


class FingerprintBlockedError(TransportError):
    """Lexis a bloqué le client (403 HTML : empreinte TLS/navigateur non reconnue)."""

    def __init__(self, message: str | None = None):
        super().__init__(
            message
            or "Lexis 360 a bloqué le client (empreinte navigateur non reconnue) ; ce n'est "
            "pas votre jeton. Mettez à jour Lex360."
        )
