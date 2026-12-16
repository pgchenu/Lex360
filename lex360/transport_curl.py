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
from typing import Any, NoReturn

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
from lex360 import disk_cache, request_log
from lex360.exceptions import IncompleteResponseError
from lex360.transport import build_url

logger = logging.getLogger(__name__)

# Pannes côté Lexis pour lesquelles une copie périmée du cache est servie : les mêmes que
# celles qui valent l'indice OpenLégi (blocage, réseau, certificat, 5xx, réponse incomplète).
LEXIS_FAILURES = (NetworkError, ServerError, IncompleteResponseError)

# Empreinte TLS/HTTP2 imitée. Épinglée explicitement : l'alias "chrome" de curl_cffi
# change à chaque version (0.17 → chrome152) et le filtre d'empreinte de Lexis (Envoy)
# renvoie un 403 HTML à tout client non reconnu. À ne changer qu'après un test avec jeton.
IMPERSONATE = "chrome152"

# Erreurs curl qui justifient une nouvelle tentative : 28 délai, 7 connexion refusée,
# 16 HTTP/2, 18 transfert incomplet, 35 TLS, 52 réponse vide, 55 envoi, 56 réception,
# 92 flux HTTP/2 réinitialisé (ce que fait Lexis ~60 s après une requête ignorée).
RETRYABLE_CURL_CODES = frozenset({7, 16, 18, 28, 35, 52, 55, 56, 92})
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

    attempt : plafond total d'une tentative (connexion + réponse complète), appliqué
    par curl (CURLOPT_TIMEOUT_MS, exact à la milliseconde près). connect : plafond de
    la seule connexion (DNS + TCP + TLS). budget : plafond de l'appel, nouvelles
    tentatives comprises.

    Pas de détecteur « sans octet » (LOW_SPEED_TIME de curl, mode stream de
    curl_cffi) : curl calcule la vitesse sur une fenêtre glissante d'environ 6 s qui
    inclut les en-têtes, si bien qu'un blocage juste après les en-têtes n'était
    détecté qu'au bout de ~10 s pour 3 s configurées.
    """
    name: str
    attempt: float
    budget: float
    connect: float = 3.0
    max_attempts: int = 3


# Calibrées sur des mesures du 2026-12-06 (p99 ≈ 25 ms métadonnées, 0,26 s recherche,
# 0,19 s ToC, 0,76 s liens d'un article très cité) et du 2026-12-15 (records : premier
# octet 0,08-0,52 s, réponse complète ≤ 1,11 s pour 220 Ko). Voir docs/technique.md.
POLICY_LIGHT = Policy("light", 1.5, 8.0)
POLICY_SEARCH = Policy("search", 2.5, 10.0)
POLICY_TOC = Policy("toc", 3.0, 10.0)
# Liens : le 500 api-graph tombe à ~2 s ; on attend 3 s (le calcul continue côté Lexis et
# se met en cache), puis la seconde tentative a jusqu'à 8 s (succès « à chaud » : 3,7-4,4 s).
# Budget : 2 + 3,5 + 8 = 13,5 s -> 14 s au pire (voir docs/technique.md).
POLICY_LINKS = Policy("links", 8.0, 14.0)
GRAPH_RETRY_WAIT = (3.0, 3.5)  # secondes (avant LEX360_TIMEOUT_SCALE) entre les deux tentatives
# Contenu (SSE records) : quelques % des requêtes se figent après les en-têtes ou les
# premiers Ko (Lexis coupe le flux à ~60 s) ; attendre ne sert à rien, une requête neuve
# répond en ~0,2 s. 6 s par tentative = 5,4 fois le téléchargement sain le plus lent
# (220 Ko en 1,11 s) ; 4 tentatives et 3 reprises ≈ 24,5 s, sous le budget de 25 s.
# Pas d'allongement du plafond quand des octets sont arrivés : le blocage réel livre
# justement ~3 Ko avant de se figer. Pour une liaison très lente : LEX360_TIMEOUT_SCALE.
POLICY_DOCUMENT = Policy("document", 6.0, 25.0, max_attempts=4)
# Export PDF/DOCX : 0,1-0,6 s mesurés, même blocage observé ; marge plus large (fichiers).
POLICY_EXPORT = Policy("export", 8.0, 25.0)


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
    """LEX360_MAX_ATTEMPTS : plafond des tentatives par appel (1 à 6 ; sans la variable,
    celui de la classe : 4 pour le contenu, 2 pour les liens, 3 sinon)."""
    return int(_env_float("LEX360_MAX_ATTEMPTS", 6, 1, 6))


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


_BYTES_RE = re.compile(r"with (\d+)(?: out of -?\d+)? bytes received")
_CONNECT_RE = re.compile(r"(?i)connection timed out|resolving timed out|failed to connect")

# Issue d'une tentative expirée (curl 28), pour le journal et le message final.
TIMEOUT_LABELS = {
    "connect": "connexion non établie",
    "no_byte": "aucun octet reçu",
    "stall": "bloqué en cours de réception",
    "budget": "budget total épuisé",
}


def _timeout_kind(e: BaseException, clipped: bool) -> tuple[str, int | None]:
    """(nature, octets reçus) d'une expiration, d'après le message de curl.

    connect : connexion (DNS, TCP, TLS) non établie dans le délai ; no_byte : aucun
    octet de corps ; stall : des octets reçus, puis plus rien ; budget : délai de la
    tentative réduit au reste du budget de l'appel.
    """
    msg = str(e)
    m = _BYTES_RE.search(msg)
    nbytes = int(m.group(1)) if m else None
    if _CONNECT_RE.search(msg):
        return "connect", None
    if clipped:
        return "budget", nbytes
    return ("stall" if nbytes else "no_byte"), nbytes


def _timeout_label(kind: str, nbytes: int | None) -> str:
    label = TIMEOUT_LABELS[kind]
    if kind in ("stall", "budget") and nbytes:
        label += f" ({nbytes} octets reçus)"
    elif kind == "budget" and nbytes == 0:
        label += " (aucun octet reçu)"
    return label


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


class CurlCffiTransport:
    """
    Transport HTTP utilisant curl_cffi pour imiter le fingerprint TLS de Chrome.

    Contourne le TLS fingerprinting Envoy de Lexis 360 en imitant le fingerprint
    JA3/JA4 de Chrome. Chaque appel a un plafond court par tentative, des nouvelles
    tentatives immédiates sur connexion neuve (le backend Lexis ignore parfois une
    requête : en-têtes, puis plus rien) et un budget total (voir `Policy`). Choix documenté dans
    docs/technique.md (« Fiabilité réseau »).
    """

    def __init__(self, impersonate: str = IMPERSONATE):
        self._impersonate = impersonate
        self._session: Session | None = None
        self._token: str | None = None
        self._account_cache: tuple[str | None, str] | None = None  # (jeton, compte du cache)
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
              kwargs: dict) -> dict:
        """Une tentative : retourne {"status", "body", "content", "headers"}.

        Sans `stream` : curl_cffi traduit le tuple (connexion, reste) en
        CURLOPT_CONNECTTIMEOUT_MS = connexion et CURLOPT_TIMEOUT_MS = somme, soit un
        plafond total `timeout` appliqué par curl lui-même.
        """
        connect = min(pol.connect * timeout_scale(), timeout)
        resp = getattr(session, method)(url, timeout=(connect, timeout - connect), **kwargs)
        content = getattr(resp, "content", None)
        # L'API répond en UTF-8 ; le flux SSE ne déclare pas toujours de charset.
        body = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else resp.text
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
        kinds: list[str] = []  # nature de chaque expiration (TIMEOUT_LABELS)
        attempts: list[list] = []  # [durée, code curl ou None, nature ou None] par tentative
        last_exc: BaseException | None = None
        last_result: dict | None = None
        attempt = pol.attempt * scale
        n = 0
        while n < limit:
            remaining = budget - (time.monotonic() - t_start)
            if n and remaining < MIN_USEFUL_ATTEMPT * scale:
                break
            n += 1
            timeout = max(0.05, min(attempt, remaining))
            session = self._session
            t0 = time.monotonic()
            last_exc = last_result = None
            wait = 0.0
            try:
                result = self._once(session, method, url, pol, timeout, kwargs)
            except Lex360Error:
                raise
            except Exception as e:  # curl_cffi (OSError/CurlError), TLS, timeout, DNS...
                last_exc = e
                code = _curl_code(e)
                dt = time.monotonic() - t0
                kind = None
                if _is_timeout(e):
                    kind, nbytes = _timeout_kind(e, clipped=timeout < attempt - 1e-6)
                    kinds.append(kind)
                    outcome = f"{_timeout_label(kind, nbytes)} (curl 28)"
                else:
                    outcome = f"curl {code if code is not None else '?'} {type(e).__name__}"
                attempts.append([round(dt, 2), code, kind])
                log.append(f"#{n} {dt:.2f} s : {outcome}")
                _debug(f"{method.upper()} {safe_path(url)} tentative {n}/{limit} : "
                       f"{outcome} après {dt:.2f} s (plafond {timeout:.2f} s)")
                if not (_is_timeout(e) or code in RETRYABLE_CURL_CODES):
                    break
                # Attendre n'aide pas : nouvelle connexion TCP/TLS, à peine décalée.
                self._fresh_session(session)
                wait = random.uniform(0.02, 0.15)
            else:
                status, body = result["status"], result["body"]
                dt = time.monotonic() - t0
                attempts.append([round(dt, 2), None, None])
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
                    self._log_request(method, pol, result, None, attempts,
                                      time.monotonic() - t_start)
                    return result
            remaining = budget - (time.monotonic() - t_start)
            if n < limit and remaining > MIN_USEFUL_ATTEMPT * scale:
                _debug(f"nouvelle tentative dans {min(wait, remaining / 2):.2f} s")
                _sleep(min(wait, remaining / 2))
        self._log_request(method, pol, last_result, last_exc, attempts,
                          time.monotonic() - t_start)
        self._raise_final(method, url, log, last_exc, last_result, time.monotonic() - t_start,
                          kinds)

    def _log_request(self, method: str, pol: Policy, result: dict | None,
                     exc: BaseException | None, attempts: list,
                     elapsed: float) -> None:
        """Une entrée de journal par requête logique (après reprises).

        Aucune donnée personnelle : jamais d'URL, de chemin, d'identifiant, de corps.
        Ne lève jamais d'exception.
        """
        try:
            if exc is not None:
                # Issue de la DERNIÈRE tentative (des expirations antérieures ne doivent pas
                # masquer, p. ex., un refus de connexion final) : nature d'expiration,
                # sinon code curl.
                _, code, kind = attempts[-1] if attempts else (None, None, None)
                outcome = kind or (f"curl_{code}" if code is not None else "error")
                status = None
            elif result is not None:
                status = result["status"]
                outcome = "ok" if status < 400 else ("http_4xx" if status < 500 else "http_5xx")
            else:
                outcome, status = "error", None
            content = (result or {}).get("content")
            if isinstance(content, (bytes, bytearray)):
                nbytes = len(content)
            else:
                body = (result or {}).get("body") or ""
                nbytes = len(body.encode("utf-8", errors="replace")) if isinstance(body, str) else 0
            record = request_log.build_record(
                policy=pol.name, method=method, outcome=outcome, status=status,
                duration=elapsed, attempt_list=attempts, nbytes=nbytes)
            request_log.append(record)
        except Exception as e:
            logger.debug("journal des requêtes non écrit (%s)", type(e).__name__)

    def _raise_final(self, method, url, log, exc, result, elapsed, kinds=()) -> NoReturn:
        ctx = dict(method=method.upper(), path=safe_path(url), attempts=log)
        if exc is not None:
            code = _curl_code(exc)
            detail = re.sub(r"\s*See https?://\S+( first for more details\.?)?", "", str(exc))
            ctx.update(curl_code=code, network_error=f"{type(exc).__name__}: {detail}")
            if _is_timeout(exc):
                logger.warning("Lexis n'a pas répondu à %s %s (%d tentatives en %.1f s) : %s",
                               method.upper(), safe_path(url), len(log), elapsed, " ; ".join(log))
                raise LexisHangError(len(log), elapsed, kinds).with_context(**ctx) from exc
            if _is_cert_error(exc):
                logger.warning("Certificat TLS non vérifié sur %s %s (certificats=%s).",
                               method.upper(), safe_path(url), self._ca_bundle)
                raise CertificateError(self._ca_bundle).with_context(**ctx) from exc
            reason = f"{type(exc).__name__} : {redact(detail, 150)}"
            logger.warning("Erreur réseau sur %s %s : %s (tentatives : %s)", method.upper(), url,
                           reason, " ; ".join(log))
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

    # ── cache disque (voir lex360/disk_cache.py) ──

    def _account(self) -> str:
        """Condensat de l'identité du compte, recalculé si le jeton change."""
        token = self._token
        cached = self._account_cache
        if cached is None or cached[0] is not token:
            cached = (token, disk_cache.account_id(token))
            self._account_cache = cached
        return cached[1]

    def _cached(self, method: str, path: str, params, body, fetch, *, as_json: bool):
        """Réponse en cache si fraîche ; sinon requête, mise en cache si valide, et copie
        périmée si Lexis est en panne (LEXIS_FAILURES ou contenu de document incomplet).

        `fetch()` renvoie (texte brut, valeur) d'une réponse valide (statut vérifié, JSON
        décodé) ou lève.
        """
        kind = None if disk_cache.disabled() else disk_cache.kind_for(method, path)
        if kind is None:
            return fetch()[1]
        key = disk_cache.make_key(self._account(), method, path, params, body)
        entry = disk_cache.lookup(key)
        if entry is not None and entry.fresh:
            try:
                value = json.loads(entry.text) if as_json else entry.text
                logger.debug("cache disque : copie fraîche (%s)", entry.kind)
                return value
            except ValueError:
                entry = None  # copie illisible : on la remplace
        stale = entry if entry is not None and entry.stale_ok else None
        try:
            text, value = fetch()
        except LEXIS_FAILURES:
            if stale is None:
                raise
            disk_cache.note_stale(stale)
            return json.loads(stale.text) if as_json else stale.text
        if not as_json and path.startswith("/api/document/records/") \
                and not disk_cache.records_complete(text):
            # Réponse sans contenu (IncompleteResponseError plus haut) : jamais stockée.
            if stale is not None:
                disk_cache.note_stale(stale)
                return stale.text
            return text
        disk_cache.store(key, kind, text)
        return value

    def _fetch_json(self, method: str, url: str, path: str, **kwargs) -> tuple[str, Any]:
        result = self._call(method, url, path, **kwargs)
        return result["body"], handle_json_response(result, url)

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        """Requête GET JSON vers l'API."""
        url = build_url(path, params)
        logger.debug("GET %s", url)
        return self._cached(
            "GET", path, params, None,
            lambda: self._fetch_json("get", url, path, headers=self._headers()),
            as_json=True)

    def post(self, path: str, body: dict[str, Any] | list | None = None) -> dict[str, Any] | list:
        """Requête POST JSON vers l'API (lectures : recherche, frise...)."""
        url = build_url(path)
        logger.debug("POST %s", url)
        return self._cached(
            "POST", path, None, body,
            lambda: self._fetch_json(
                "post", url, path, headers=self._headers(),
                data=json.dumps(body) if body is not None else None),
            as_json=True)

    def get_text(self, path: str) -> str:
        """Requête GET retournant du texte brut (pour SSE/event-stream)."""
        url = build_url(path)
        logger.debug("GET (text) %s", url)

        def fetch() -> tuple[str, str]:
            result = self._call("get", url, path, headers=self._headers(content_type=None))
            check_status(result, url)
            return result["body"], result["body"]
        return self._cached("GET", path, None, None, fetch, as_json=False)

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
