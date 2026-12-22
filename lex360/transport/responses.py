"""Réponse HTTP de Lexis → données JSON, ou exception française selon le statut."""

from __future__ import annotations

import json
from typing import Any

from lex360.exceptions import (
    APIError,
    FingerprintBlockedError,
    GraphTimeoutError,
    Lex360Error,
    NotFoundError,
    RateLimitError,
    ServerError,
    TokenRejectedError,
    safe_path,
    useful_headers,
)


def _is_html(body: str) -> bool:
    b = body.lstrip()[:200].lower()
    return b.startswith("<") or "<html" in b


def _looks_json(body: str) -> bool:
    try:
        json.loads(body)
        return True
    except ValueError:
        return False


def is_fingerprint_block(status: int, body: str) -> bool:
    """Refus du filtre d'empreinte TLS d'Envoy : 403 en HTML, alors que l'API répond en JSON."""
    return status in (401, 403) and bool(body.strip()) and (
        _is_html(body) or (status == 403 and not _looks_json(body)))


def is_gateway_500(status: int, body: str) -> bool:
    return status == 500 and "gateway timeout" in (body or "").lower()


def is_graph_timeout(status: int, body: str, url: str) -> bool:
    """500 du calcul des liens (api-graph), trop long pour la passerelle de Lexis."""
    return is_gateway_500(status, body) and (
        "api-graph" in (body or "").lower() or "/navigation/links/" in url)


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
        # with_context complète l'exception elle-même : on la relance telle quelle.
        e.with_context(
            method=result.get("method"),
            path=safe_path(url),
            status=result.get("status"),
            headers=useful_headers(result.get("headers") or {}),
            body=result.get("body"),
        )
        raise


def _check_status(result: dict, url: str) -> None:
    status = result["status"]
    body = result.get("body") or ""
    if is_fingerprint_block(status, body):
        raise FingerprintBlockedError()
    if is_graph_timeout(status, body, url):
        raise GraphTimeoutError(body=body)
    if status in (401, 403):
        raise TokenRejectedError(
            f"Lexis 360 a refusé le jeton (HTTP {status}) alors qu'il n'est pas expiré. "
            "Causes possibles : votre session Lexis 360 a été fermée, vous vous êtes "
            "connecté ailleurs (ce qui déconnecte l'ancienne session), ou votre abonnement "
            "ne donne pas accès à ce contenu. Reconnectez-vous à Lexis 360, recopiez un "
            "nouveau jeton avec le favori « Lex360 token », puis collez-le dans Claude Desktop "
            "(Paramètres → Application de bureau → Extensions → Lex360 → « Configurer »).",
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
            f"Erreur API {status} pour {safe_path(url)}",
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
