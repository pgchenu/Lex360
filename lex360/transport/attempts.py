"""Déroulé d'une requête : tentatives successives, attentes, budget, journal, erreur finale.

Le backend Lexis ignore parfois une requête (en-têtes, puis plus rien) : attendre ne sert à
rien, une nouvelle connexion répond aussitôt. Choix documentés dans docs/technique.md
(« Fiabilité réseau »).
"""

from __future__ import annotations

import logging
import random
import sys
import time
from typing import NoReturn

from lex360 import request_log
from lex360.exceptions import (
    CertificateError,
    Lex360Error,
    LexisHangError,
    NetworkError,
    debug_enabled,
    redact,
    safe_path,
    useful_headers,
)
from lex360.transport import deadline
from lex360.transport.curl_errors import (
    curl_code,
    curl_message,
    is_cert_error,
    is_retryable,
    is_timeout,
    timeout_kind,
    timeout_label,
)
from lex360.transport.policies import max_attempts, policy_for, timeout_scale
from lex360.transport.responses import check_status, is_gateway_500, is_graph_timeout

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = frozenset({502, 503, 504})
MAX_RETRY_AFTER = 2.0  # secondes : au-delà, on n'attend pas un 429
MIN_USEFUL_ATTEMPT = 0.4  # secondes de budget restant en dessous desquelles on abandonne
# Calcul des liens (api-graph) : attente entre les deux tentatives (secondes, avant
# LEX360_TIMEOUT_SCALE), le temps que Lexis finisse et mette le résultat en cache.
GRAPH_RETRY_WAIT = (3.0, 3.5)
# Une tentative n'est « écourtée par le budget » que si son plafond a perdu plus de cette
# fraction : quelques ms rognées (machine lente, reprises qui débordent un peu) ne changent
# pas la nature de l'expiration, qui reste « aucun octet reçu » ou « bloqué ».
BUDGET_CLIP_FRACTION = 0.1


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


class RequestRun:
    """Une requête logique (lecture seule, donc rejouable) et ses tentatives.

    Usage : tant que `begin()` autorise une tentative, l'exécuter avec le plafond `timeout`
    puis rapporter une exception (`failed`) ou une réponse (`answered`, `retry_wait`) ; ces
    méthodes donnent l'attente avant la suivante (`pause`), ou None s'il faut renoncer.
    """

    def __init__(self, method: str, url: str, path: str):
        self.method, self.url = method.upper(), url
        self.where = f"{self.method} {safe_path(url)}"  # jamais de paramètres dans les traces
        self.policy = policy_for(path)
        self.scale = timeout_scale()
        self.limit = min(max_attempts(), self.policy.max_attempts)
        self.count = 0  # tentatives commencées
        self.timeout = 0.0  # plafond de la tentative en cours
        # Issue de la dernière tentative.
        self.error: BaseException | None = None
        self.result: dict | None = None
        # Historique.
        self.trace: list[str] = []  # une ligne lisible par tentative
        self.kinds: list[str] = []  # nature de chaque expiration (TIMEOUT_LABELS)
        self.attempts: list[list] = []  # [durée, code curl ou None, nature ou None]
        self._started = self._attempt_started = time.monotonic()

    # ── temps ──

    def elapsed(self) -> float:
        return time.monotonic() - self._started

    def _remaining(self) -> float:
        """Reste du budget de la requête, ou de la durée totale de l'appel s'il est plus court."""
        return min(self.policy.budget * self.scale - self.elapsed(), deadline.remaining())

    def _call_exhausted(self) -> bool:
        """Vrai s'il ne reste plus de quoi tenter une requête dans la durée totale de l'appel."""
        return deadline.remaining() < MIN_USEFUL_ATTEMPT * self.scale

    def _attempt_duration(self) -> float:
        return time.monotonic() - self._attempt_started

    # ── tentatives ──

    def begin(self) -> bool:
        """Commence une tentative, si le nombre et le budget le permettent. Lève CallTimeoutError si
        la durée totale de l'appel est épuisée avant la première."""
        if not self.count and self._call_exhausted():
            raise deadline.exceeded().with_context(
                method=self.method, path=safe_path(self.url), attempts=["aucune : délai total de l'appel déjà écoulé"])
        remaining = self._remaining()
        if self.count >= self.limit or (self.count and remaining < MIN_USEFUL_ATTEMPT * self.scale):
            return False
        self.count += 1
        self.timeout = max(0.05, min(self.policy.attempt * self.scale, remaining))
        self.error = self.result = None
        self._attempt_started = time.monotonic()
        return True

    def failed(self, e: BaseException) -> float | None:
        """Tentative terminée par une exception de curl (TLS, délai, DNS...)."""
        self.error = e
        duration, code, kind = self._attempt_duration(), curl_code(e), None
        if is_timeout(e):
            clipped = self.timeout < self.policy.attempt * self.scale * (1 - BUDGET_CLIP_FRACTION)
            kind, nbytes = timeout_kind(e, clipped=clipped)
            self.kinds.append(kind)
            outcome = f"{timeout_label(kind, nbytes)} (curl 28)"
        else:
            outcome = f"curl {code if code is not None else '?'} {type(e).__name__}"
        self._record(duration, code, kind, outcome)
        _debug(f"{self.where} tentative {self.count}/{self.limit} : "
               f"{outcome} après {duration:.2f} s (plafond {self.timeout:.2f} s)")
        # Attendre n'aide pas : nouvelle connexion TCP/TLS, à peine décalée.
        return random.uniform(0.02, 0.15) if is_retryable(e) else None

    def answered(self, result: dict) -> bool:
        """Réponse HTTP reçue ; vrai si elle est définitive (à rendre telle quelle)."""
        self.result = result
        status = result["status"]
        self._record(self._attempt_duration(), None, None, f"HTTP {status}")
        return not (status in RETRYABLE_STATUS or status == 429
                    or is_gateway_500(status, result["body"]))

    def retry_wait(self) -> float | None:
        """Attente après une réponse non définitive : 429, passerelle ou calcul des liens."""
        assert self.result is not None
        status = self.result["status"]
        if status == 429:
            wait = self._retry_after(self.result)
            if wait is None:
                return None
        elif is_graph_timeout(status, self.result["body"], self.url):
            wait = random.uniform(*GRAPH_RETRY_WAIT) * self.scale
        else:
            wait = random.uniform(0.2, 0.5) * self.count
        _debug(f"{self.where} tentative {self.count}/{self.limit} : "
               f"HTTP {status} après {self.attempts[-1][0]:.2f} s")
        return wait

    def _retry_after(self, result: dict) -> float | None:
        """Attente demandée par un 429, si elle est courte et que c'est le premier."""
        header = useful_headers(result.get("headers") or {}).get("retry-after", "")
        try:
            wait = float(header)
        except ValueError:
            return None
        return None if wait > MAX_RETRY_AFTER or self.count > 1 else wait

    def pause(self, wait: float) -> None:
        """Attend avant la tentative suivante, sans entamer plus de la moitié du budget restant."""
        remaining = self._remaining()
        if self.count < self.limit and remaining > MIN_USEFUL_ATTEMPT * self.scale:
            wait = min(wait, remaining / 2)
            _debug(f"nouvelle tentative dans {wait:.2f} s")
            _sleep(wait)

    def _record(self, duration: float, code: int | None, kind: str | None, outcome: str) -> None:
        self.attempts.append([round(duration, 2), code, kind])
        self.trace.append(f"#{self.count} {duration:.2f} s : {outcome}")

    # ── fin de la requête ──

    def write_log(self) -> None:
        """Une entrée de journal par requête logique (après reprises).

        Aucune donnée personnelle : jamais d'URL, de chemin, d'identifiant, de corps.
        Ne lève jamais d'exception.
        """
        try:
            outcome, status = self._outcome()
            request_log.append(request_log.build_record(
                policy=self.policy.name, method=self.method, outcome=outcome, status=status,
                duration=self.elapsed(), attempt_list=self.attempts, nbytes=_size(self.result)))
        except Exception as e:
            logger.debug("journal des requêtes non écrit (%s)", type(e).__name__)

    def _outcome(self) -> tuple[str, int | None]:
        """(issue, statut HTTP) de la DERNIÈRE tentative : des expirations antérieures ne
        doivent pas masquer, p. ex., un refus de connexion final."""
        if self.error is not None:
            _, code, kind = self.attempts[-1]
            return kind or (f"curl_{code}" if code is not None else "error"), None
        if self.result is None:
            return "error", None
        status = self.result["status"]
        return ("ok" if status < 400 else "http_4xx" if status < 500 else "http_5xx"), status

    def raise_failure(self, ca_bundle: str) -> NoReturn:
        """Lève l'exception française correspondant à la dernière tentative."""
        if self.error is not None:
            raise self._network_error(self.error, ca_bundle) from self.error
        assert self.result is not None
        try:
            check_status(self.result, self.url)
        except Lex360Error as e:
            e.with_context(attempts=self.trace if len(self.trace) > 1 else None)
            raise
        raise AssertionError("réponse valable traitée comme un échec")  # pragma: no cover

    def _network_error(self, e: BaseException, ca_bundle: str) -> Lex360Error:
        detail, trace = curl_message(e), " ; ".join(self.trace)
        error: Lex360Error
        if is_timeout(e):
            logger.warning("Lexis n'a pas répondu à %s (%d tentatives en %.1f s) : %s",
                           self.where, len(self.trace), self.elapsed(), trace)
            error = (deadline.exceeded() if self._call_exhausted()
                     else LexisHangError(len(self.trace), self.elapsed(), self.kinds))
        elif is_cert_error(e):
            logger.warning("Certificat TLS non vérifié sur %s (certificats=%s).", self.where, ca_bundle)
            error = CertificateError(ca_bundle)
        else:
            reason = f"{type(e).__name__} : {redact(detail, 150)}"
            logger.warning("Erreur réseau sur %s : %s (tentatives : %s)", self.where, reason, trace)
            error = NetworkError(
                "Impossible de joindre Lexis 360 (réseau, VPN/proxy, certificat TLS "
                f"ou délai dépassé) : {reason}. Vérifiez votre connexion Internet "
                "puis réessayez.")
        return error.with_context(
            method=self.method, path=safe_path(self.url), attempts=self.trace,
            curl_code=curl_code(e), network_error=f"{type(e).__name__}: {detail}")


def _size(result: dict | None) -> int:
    """Octets reçus d'une réponse (0 sans réponse)."""
    content = (result or {}).get("content")
    if isinstance(content, (bytes, bytearray)):
        return len(content)
    body = (result or {}).get("body") or ""
    return len(body.encode("utf-8", errors="replace")) if isinstance(body, str) else 0
