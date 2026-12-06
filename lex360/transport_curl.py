"""Transport HTTP via curl_cffi — imite le fingerprint TLS de Chrome sans navigateur."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from curl_cffi.requests import Session

from lex360.exceptions import (
    Lex360Error,
    APIError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ServerError,
    TokenRejectedError,
    TransportError,
    redact,
    safe_path,
    useful_headers,
)
from lex360.transport import BASE_URL, build_url

logger = logging.getLogger(__name__)


def _doc_id_from_url(url: str) -> str:
    """Dernier segment du chemin (identifiant du document), sans query string."""
    return url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]


def check_status(result: dict, url: str) -> None:
    """Vérifie le code HTTP et lève l'exception française appropriée.

    `result` peut contenir "method", "headers" et "body" : ils alimentent les
    détails techniques de l'exception.
    """
    try:
        _check_status(result, url)
    except Lex360Error as e:
        raise e.with_context(
            method=result.get("method"),
            path=safe_path(url),
            status=result.get("status"),
            headers=useful_headers(result.get("headers") or {}),
            body=result.get("body"),
        )


def _check_status(result: dict, url: str) -> None:
    status = result["status"]
    if status in (401, 403):
        raise TokenRejectedError(
            f"Lexis 360 a refusé le jeton (HTTP {status}) alors qu'il n'est pas expiré. "
            "Causes possibles : votre session Lexis 360 a été fermée, vous vous êtes "
            "connecté ailleurs (ce qui déconnecte l'ancienne session), ou votre abonnement "
            "ne donne pas accès à ce contenu. Reconnectez-vous à Lexis 360, recopiez un "
            "nouveau jeton avec le favori, puis collez-le dans Claude Desktop "
            "(Réglages → Extensions → Lex360).",
            status_code=status,
        )
    if status == 404:
        doc_id = _doc_id_from_url(url)
        raise NotFoundError(
            f"Document introuvable (HTTP 404) : l'identifiant « {doc_id} » n'existe pas "
            "ou n'est pas accessible. Vérifiez le doc_id (il s'obtient via une recherche).",
            doc_id=doc_id,
        )
    if status == 429:
        raise RateLimitError(
            "Lexis 360 limite temporairement le nombre de requêtes (HTTP 429). "
            "Patientez une minute puis réessayez.",
            status_code=status,
            body=result.get("body"),
        )
    if status >= 500:
        raise ServerError(
            f"Lexis 360 rencontre un problème temporaire (HTTP {status}). "
            "Réessayez dans quelques minutes.",
            status_code=status,
            body=result.get("body"),
        )
    if status >= 400:
        raise APIError(
            f"Erreur API {status} pour {url}",
            status_code=status,
            body=result.get("body"),
        )


def handle_json_response(result: dict, url: str) -> dict[str, Any] | list:
    """Vérifie le statut et parse le JSON."""
    check_status(result, url)
    try:
        return json.loads(result["body"])
    except json.JSONDecodeError as e:
        raise APIError(
            f"Lexis 360 a renvoyé une réponse inattendue (non-JSON) pour {safe_path(url)}.",
            status_code=result["status"],
            body=result["body"][:500],
        ).with_context(
            method=result.get("method"), path=safe_path(url), status=result["status"],
            headers=useful_headers(result.get("headers") or {}),
        ) from e



class CurlCffiTransport:
    """
    Transport HTTP utilisant curl_cffi pour imiter le fingerprint TLS de Chrome.

    Contourne le TLS fingerprinting Envoy de Lexis 360
    en imitant le fingerprint JA3/JA4 de Chrome.
    """

    def __init__(self, impersonate: str = "chrome"):
        self._impersonate = impersonate
        self._session: Session | None = None
        self._token: str | None = None

    def start(self, token: str) -> None:
        """Crée la session curl_cffi avec le token."""
        self._token = token
        self._session = Session(impersonate=self._impersonate)
        logger.info("Transport curl_cffi démarré (impersonate=%s).", self._impersonate)

    def close(self) -> None:
        """Ferme la session."""
        if self._session:
            self._session.close()
            self._session = None

    def update_token(self, token: str) -> None:
        """Met à jour le token."""
        self._token = token

    def _ensure_started(self) -> None:
        if self._session is None:
            raise TransportError("Le transport n'est pas démarré. Appelez start() d'abord.")

    def _request(self, method: str, url: str, **kwargs):
        """Exécute la requête en traduisant les erreurs réseau curl_cffi."""
        try:
            return getattr(self._session, method)(url, **kwargs)
        except Lex360Error:
            raise
        except Exception as e:  # curl_cffi (OSError/CurlError), TLS, timeout, DNS...
            detail = re.sub(r"\s*See https?://\S+( first for more details\.?)?", "", str(e))
            reason = f"{type(e).__name__} : {redact(detail, 150)}"
            logger.warning("Erreur réseau sur %s %s : %s", method.upper(), url, reason)
            raise NetworkError(
                "Impossible de joindre Lexis 360 (réseau, VPN/proxy, certificat TLS "
                f"ou délai dépassé) : {reason}. Vérifiez votre connexion Internet "
                "puis réessayez."
            ).with_context(
                method=method.upper(), path=safe_path(url),
                curl_code=getattr(e, "code", None),
                network_error=f"{type(e).__name__}: {detail}",
            ) from e

    @staticmethod
    def _result(method: str, url: str, resp) -> dict:
        return {
            "status": resp.status_code, "body": resp.text, "method": method,
            "headers": getattr(resp, "headers", None),
        }

    def _headers(self, content_type: str | None = "application/json") -> dict[str, str]:
        """Construit les headers avec le token Bearer."""
        headers = {"Authorization": f"Bearer {self._token}"}
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        """Requête GET JSON vers l'API."""
        self._ensure_started()
        url = build_url(path, params)
        logger.debug("GET %s", url)

        resp = self._request("get", url, headers=self._headers())
        result = self._result("GET", url, resp)
        return handle_json_response(result, url)

    def post(self, path: str, body: dict[str, Any] | list | None = None) -> dict[str, Any] | list:
        """Requête POST JSON vers l'API."""
        self._ensure_started()
        url = build_url(path)
        logger.debug("POST %s", url)

        resp = self._request(
            "post", url,
            headers=self._headers(),
            data=json.dumps(body) if body is not None else None,
        )
        result = self._result("POST", url, resp)
        return handle_json_response(result, url)

    def get_text(self, path: str) -> str:
        """Requête GET retournant du texte brut (pour SSE/event-stream)."""
        self._ensure_started()
        url = build_url(path)
        logger.debug("GET (text) %s", url)

        resp = self._request("get", url, headers=self._headers(content_type=None))
        result = self._result("GET", url, resp)
        check_status(result, url)
        return resp.text

    def post_binary(self, path: str, body: dict[str, Any] | None = None) -> bytes:
        """Requête POST retournant du binaire (pour PDF/DOCX)."""
        self._ensure_started()
        url = build_url(path)
        logger.debug("POST (binary) %s", url)

        resp = self._request(
            "post", url,
            headers=self._headers(),
            data=json.dumps(body) if body is not None else None,
        )
        result = self._result("POST", url, resp)
        check_status(result, url)
        return resp.content

    def _build_url(self, path: str, params: dict[str, str] | None = None) -> str:
        """Alias pour compatibilité avec les tests."""
        return build_url(path, params)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
