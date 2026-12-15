"""Transport HTTP via curl_cffi — imite le fingerprint TLS de Chrome sans navigateur."""

from __future__ import annotations

import json
import logging
import os
import random
import re
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any

import certifi
from curl_cffi.requests import Session
from curl_cffi.requests.exceptions import CertificateVerifyError

from lex360.exceptions import (
    Lex360Error,
    APIError,
    CertificateError,
    FingerprintBlockedError,
    GraphTimeoutError,
    LexisHangError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    ServerError,
    TokenRejectedError,
    TransportError,
    redact,
    debug_enabled,
    safe_path,
    useful_headers,
)
from lex360.transport import BASE_URL, build_url

logger = logging.getLogger(__name__)

# Empreinte TLS/HTTP2 imitée. Épinglée explicitement : l'alias "chrome" de curl_cffi
# change à chaque version (0.17 → chrome152) et le filtre d'empreinte de Lexis (Envoy)
# renvoie un 403 HTML à tout client non reconnu. À ne changer qu'après un test avec jeton.
IMPERSONATE = "chrome152"

# Erreurs curl qui justifient une nouvelle tentative : 28 délai, 7 connexion refusée,
# 35 TLS, 52 réponse vide, 55 envoi, 56 réception.
RETRYABLE_CURL_CODES = frozenset({7, 28, 35, 52, 55, 56})
RETRYABLE_STATUS = frozenset({502, 503, 504})
MAX_RETRY_AFTER = 2.0  # secondes : au-delà, on n'attend pas un 429
MIN_USEFUL_ATTEMPT = 0.4  # secondes de budget restant en dessous desquelles on abandonne
CURL_CERT_VERIFY_FAILED = 60  # « unable to get local issuer certificate », etc.

# Variables d'environnement désignant un fichier de certificats racines, par priorité.
CA_BUNDLE_ENV_VARS = ("SSL_CERT_FILE", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE")


def ca_bundle() -> str:
    """Fichier de certificats racines utilisé pour vérifier TLS.

    Une variable de CA_BUNDLE_ENV_VARS pointant vers un fichier existant l'emporte ;
    sinon le bundle de certifi. Ne jamais laisser curl_cffi (≥ 0.17) choisir seul : à
    défaut de variable, il prend `ssl.get_default_verify_paths().cafile`, qui sur macOS
    est /private/etc/ssl/cert.pem, trop ancien pour la chaîne de Lexis (GlobalSign
    Root R46) : curl 60 sur toutes les requêtes.
    """
    for var in CA_BUNDLE_ENV_VARS:
        path = os.environ.get(var, "").strip()
        if path and os.path.isfile(path):
            return path
    return certifi.where()


def _is_cert_error(e: BaseException) -> bool:
    return isinstance(e, CertificateVerifyError) or _curl_code(e) == CURL_CERT_VERIFY_FAILED


@dataclass(frozen=True)
class Policy:
    """Délais d'une classe d'endpoints (secondes, avant LEX360_TIMEOUT_SCALE).

    attempt : délai d'une tentative. Pour les classes `stream`, c'est le délai sans
    aucun octet (connexion + premier octet, via le détecteur de blocage de curl) ;
    ensuite la réponse peut durer jusqu'à `budget`.
    """
    name: str
    attempt: float
    budget: float
    stream: bool = False
    connect: float = 1.0
    max_attempts: int = 3


# Calibrées sur des mesures du 2026-12-06 (p99 ≈ 25 ms métadonnées, 0,26 s recherche,
# 0,19 s ToC, 0,5 s records SSE, 0,76 s liens d'un article très cité). Voir docs/technique.md.
POLICY_LIGHT = Policy("light", 1.5, 8.0)
POLICY_SEARCH = Policy("search", 2.5, 10.0)
POLICY_TOC = Policy("toc", 3.0, 10.0)
# Liens : le 500 api-graph tombe à ~2 s ; on attend 3 s (le calcul continue côté Lexis et
# se met en cache), puis la seconde tentative a jusqu'à 8 s (succès « à chaud » : 3,7-4,4 s).
# Budget : 2 + 3,5 + 8 = 13,5 s -> 14 s au pire (voir docs/technique.md).
POLICY_LINKS = Policy("links", 8.0, 14.0)
GRAPH_RETRY_WAIT = (3.0, 3.5)  # secondes (avant LEX360_TIMEOUT_SCALE) entre les deux tentatives
POLICY_DOCUMENT = Policy("document", 2.0, 25.0, stream=True)
POLICY_EXPORT = Policy("export", 3.0, 60.0, stream=True, connect=2.0, max_attempts=2)


def policy_for(method: str, path: str) -> Policy:
    p = path.split("?", 1)[0]
    if p.startswith("/api/recherche"):
        return POLICY_SEARCH
    if p.startswith("/api/navigation/links/"):
        return POLICY_LINKS
    if p.startswith(("/api/navigation/generate-toc", "/api/navigation/encyclos")):
        return POLICY_TOC
    if p.startswith("/api/document/records/"):
        return POLICY_EXPORT if method == "POST" else POLICY_DOCUMENT
    return POLICY_LIGHT


def _env_float(name: str, default: float, lo: float, hi: float) -> float:
    try:
        return min(hi, max(lo, float(os.environ.get(name, "") or default)))
    except ValueError:
        return default


def timeout_scale() -> float:
    """LEX360_TIMEOUT_SCALE : multiplicateur de tous les délais (défaut 1, 0,01 à 20)."""
    return _env_float("LEX360_TIMEOUT_SCALE", 1.0, 0.01, 20.0)


def max_attempts() -> int:
    """LEX360_MAX_ATTEMPTS : nombre maximal de tentatives par appel (défaut 3, 1 à 6)."""
    return int(_env_float("LEX360_MAX_ATTEMPTS", 3, 1, 6))


def _sleep(seconds: float) -> None:  # isolé pour les tests
    if seconds > 0:
        time.sleep(seconds)


def _debug(msg: str) -> None:
    """Trace redactée : stderr sous LEX360_DEBUG=1, sinon logger debug."""
    msg = redact(msg, 400)
    if debug_enabled():
        print(f"[lex360] {msg}", file=sys.stderr, flush=True)
    else:
        logger.debug(msg)


def _curl_code(e: BaseException) -> int | None:
    code = getattr(e, "code", None)
    return code if isinstance(code, int) else None


def _is_timeout(e: BaseException) -> bool:
    return _curl_code(e) == 28 or "Timeout" in type(e).__name__


def _is_html(body: str) -> bool:
    b = (body or "").lstrip()[:200].lower()
    return b.startswith("<") or "<html" in b


def _looks_json(body: str) -> bool:
    try:
        json.loads(body)
        return True
    except ValueError:
        return False


def _is_graph_timeout(status: int, body: str, url: str) -> bool:
    b = (body or "").lower()
    return status == 500 and "gateway timeout" in b and (
        "api-graph" in b or "/navigation/links/" in url)


def _is_graph_path(path: str) -> bool:
    return path.split("?", 1)[0].startswith("/api/navigation/links/")


def _is_gateway_500(status: int, body: str) -> bool:
    return status == 500 and "gateway timeout" in (body or "").lower()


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
    body = result.get("body") or ""
    if status in (401, 403) and body.strip() and (_is_html(body) or (status == 403 and not _looks_json(body))):
        # Le filtre d'empreinte TLS d'Envoy répond 403 en HTML ; l'API, elle, répond en JSON.
        raise FingerprintBlockedError()
    if _is_graph_timeout(status, body, url):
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



class _Timeout(Exception):
    """Plafond total dépassé pendant la lecture d'une réponse en flux."""
    code = 28


class CurlCffiTransport:
    """
    Transport HTTP utilisant curl_cffi pour imiter le fingerprint TLS de Chrome.

    Contourne le TLS fingerprinting Envoy de Lexis 360 en imitant le fingerprint
    JA3/JA4 de Chrome. Chaque appel a un délai court par tentative, des nouvelles
    tentatives sur connexion neuve (le backend Lexis ignore parfois une requête :
    0 octet, puis rien) et un budget total (voir `Policy`). Choix documenté dans
    docs/technique.md (« Fiabilité réseau »).
    """

    def __init__(self, impersonate: str = IMPERSONATE):
        self._impersonate = impersonate
        self._session: Session | None = None
        self._token: str | None = None
        self._lock = threading.Lock()
        self._ca_bundle = ca_bundle()
        self._session_factory = lambda: Session(impersonate=self._impersonate,
                                                verify=self._ca_bundle)

    def start(self, token: str) -> None:
        """Crée la session curl_cffi avec le token."""
        self._token = token
        self._session = self._session_factory()
        logger.info("Transport curl_cffi démarré (impersonate=%s, certificats=%s).",
                    self._impersonate, self._ca_bundle)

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

    def _fresh_session(self, failed) -> None:
        """Remplace la session après un échec réseau (nouvelle connexion TCP/TLS).

        L'ancienne n'est pas fermée : un autre thread peut encore l'utiliser ; le
        ramasse-miettes libère ses ressources.
        """
        with self._lock:
            if self._session is failed:
                self._session = self._session_factory()

    # ── exécution d'un appel avec délais, nouvelles tentatives, budget ──

    def _once(self, session, method: str, url: str, pol: Policy, timeout: float,
              deadline: float, kwargs: dict) -> dict:
        """Une tentative : retourne {"status", "body", "content", "headers"}."""
        if pol.stream:
            resp = getattr(session, method)(
                url, stream=True,
                timeout=(min(pol.connect * timeout_scale(), timeout), timeout), **kwargs)
            try:
                if hasattr(resp, "iter_content"):
                    chunks = []
                    for chunk in resp.iter_content():
                        chunks.append(chunk)
                        if time.monotonic() > deadline:
                            raise _Timeout("plafond total dépassé pendant le téléchargement")
                    content = b"".join(chunks)
                else:
                    content = resp.content
            finally:
                if hasattr(resp, "close"):
                    try:
                        resp.close()
                    except Exception:
                        pass
            body = content.decode("utf-8", errors="replace")
        else:
            resp = getattr(session, method)(url, timeout=timeout, **kwargs)
            body = resp.text
            content = getattr(resp, "content", None)
        return {"status": resp.status_code, "body": body, "content": content,
                "method": method.upper(), "headers": getattr(resp, "headers", None)}

    def _call(self, method: str, url: str, path: str, **kwargs) -> dict:
        """Exécute la requête (lecture seule, donc rejouable). Retourne le résultat HTTP
        d'une réponse non rejouable ; lève l'exception française sinon."""
        self._ensure_started()
        pol = policy_for(method.upper(), path)
        scale = timeout_scale()
        budget = pol.budget * scale
        limit = min(max_attempts(), pol.max_attempts)
        if _is_graph_path(path):
            limit = min(limit, 2)  # 500 déterministe : une seule nouvelle tentative
        t_start = time.monotonic()
        log: list[str] = []
        last_exc: BaseException | None = None
        last_result: dict | None = None
        n = 0
        while n < limit:
            remaining = budget - (time.monotonic() - t_start)
            if n and remaining < MIN_USEFUL_ATTEMPT * scale:
                break
            n += 1
            timeout = max(0.05, min(pol.attempt * scale, remaining))
            session = self._session
            t0 = time.monotonic()
            last_exc = last_result = None
            wait = 0.0
            try:
                result = self._once(session, method, url, pol, timeout,
                                    t_start + budget, kwargs)
            except Lex360Error:
                raise
            except Exception as e:  # curl_cffi (OSError/CurlError), TLS, timeout, DNS...
                last_exc = e
                code = _curl_code(e)
                log.append(f"#{n} {time.monotonic() - t0:.2f} s : "
                           f"curl {code if code is not None else '?'} {type(e).__name__}")
                _debug(f"{method.upper()} {safe_path(url)} tentative {n}/{limit} : "
                       f"{type(e).__name__} (curl {code}) après {time.monotonic() - t0:.2f} s")
                if not (_is_timeout(e) or code in RETRYABLE_CURL_CODES):
                    break
                self._fresh_session(session)
                wait = random.uniform(0.02, 0.15)
            else:
                status, body = result["status"], result["body"]
                dt = time.monotonic() - t0
                log.append(f"#{n} {dt:.2f} s : HTTP {status}")
                if (status in RETRYABLE_STATUS or _is_gateway_500(status, body)) or status == 429:
                    last_result = result
                    if status == 429:
                        ra = useful_headers(result.get("headers") or {}).get("retry-after", "")
                        try:
                            wait = float(ra)
                        except ValueError:
                            break
                        if wait > MAX_RETRY_AFTER or n > 1:
                            break
                    elif _is_graph_timeout(status, body, url):
                        wait = random.uniform(*GRAPH_RETRY_WAIT) * scale
                    else:
                        wait = random.uniform(0.2, 0.5) * n
                    _debug(f"{method.upper()} {safe_path(url)} tentative {n}/{limit} : "
                           f"HTTP {status} après {dt:.2f} s")
                else:
                    return result
            remaining = budget - (time.monotonic() - t_start)
            if n < limit and remaining > MIN_USEFUL_ATTEMPT * scale:
                _debug(f"nouvelle tentative dans {min(wait, remaining / 2):.2f} s")
                _sleep(min(wait, remaining / 2))
        self._raise_final(method, url, log, last_exc, last_result, time.monotonic() - t_start)

    def _raise_final(self, method, url, log, exc, result, elapsed):
        ctx = dict(method=method.upper(), path=safe_path(url), attempts=log)
        if exc is not None:
            code = _curl_code(exc)
            detail = re.sub(r"\s*See https?://\S+( first for more details\.?)?", "", str(exc))
            ctx.update(curl_code=code, network_error=f"{type(exc).__name__}: {detail}")
            if _is_timeout(exc):
                logger.warning("Lexis a ignoré %s %s (%d tentatives).", method.upper(), safe_path(url), len(log))
                raise LexisHangError(len(log), elapsed).with_context(**ctx) from exc
            if _is_cert_error(exc):
                logger.warning("Certificat TLS non vérifié sur %s %s (certificats=%s).",
                               method.upper(), safe_path(url), self._ca_bundle)
                raise CertificateError(self._ca_bundle).with_context(**ctx) from exc
            reason = f"{type(exc).__name__} : {redact(detail, 150)}"
            logger.warning("Erreur réseau sur %s %s : %s", method.upper(), url, reason)
            raise NetworkError(
                "Impossible de joindre Lexis 360 (réseau, VPN/proxy, certificat TLS "
                f"ou délai dépassé) : {reason}. Vérifiez votre connexion Internet "
                "puis réessayez."
            ).with_context(**ctx) from exc
        try:
            check_status(result, url)
        except Lex360Error as e:
            e.with_context(attempts=log if len(log) > 1 else None)
            raise
        raise APIError(f"Erreur API {result['status']} pour {safe_path(url)}",
                       status_code=result["status"])  # pragma: no cover

    def _headers(self, content_type: str | None = "application/json") -> dict[str, str]:
        """Construit les headers avec le token Bearer."""
        headers = {"Authorization": f"Bearer {self._token}"}
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        """Requête GET JSON vers l'API."""
        url = build_url(path, params)
        logger.debug("GET %s", url)
        result = self._call("get", url, path, headers=self._headers())
        return handle_json_response(result, url)

    def post(self, path: str, body: dict[str, Any] | list | None = None) -> dict[str, Any] | list:
        """Requête POST JSON vers l'API (lectures : recherche, frise...)."""
        url = build_url(path)
        logger.debug("POST %s", url)
        result = self._call(
            "post", url, path, headers=self._headers(),
            data=json.dumps(body) if body is not None else None)
        return handle_json_response(result, url)

    def get_text(self, path: str) -> str:
        """Requête GET retournant du texte brut (pour SSE/event-stream)."""
        url = build_url(path)
        logger.debug("GET (text) %s", url)
        result = self._call("get", url, path, headers=self._headers(content_type=None))
        check_status(result, url)
        return result["body"]

    def post_binary(self, path: str, body: dict[str, Any] | None = None) -> bytes:
        """Requête POST retournant du binaire (pour PDF/DOCX)."""
        url = build_url(path)
        logger.debug("POST (binary) %s", url)
        result = self._call(
            "post", url, path, headers=self._headers(),
            data=json.dumps(body) if body is not None else None)
        check_status(result, url)
        return result["content"]

    def _build_url(self, path: str, params: dict[str, str] | None = None) -> str:
        """Alias pour compatibilité avec les tests."""
        return build_url(path, params)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
