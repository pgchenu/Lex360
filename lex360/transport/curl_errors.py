"""Nature des erreurs levées par curl_cffi : délai dépassé (et pourquoi), certificat, autre."""

from __future__ import annotations

import re

from curl_cffi.requests.exceptions import CertificateVerifyError

# Erreurs curl qui justifient une nouvelle tentative : 28 délai, 7 connexion refusée,
# 16 HTTP/2, 18 transfert incomplet, 35 TLS, 52 réponse vide, 55 envoi, 56 réception,
# 92 flux HTTP/2 réinitialisé (ce que fait Lexis ~60 s après une requête ignorée).
RETRYABLE_CURL_CODES = frozenset({7, 16, 18, 28, 35, 52, 55, 56, 92})
CURL_CERT_VERIFY_FAILED = 60  # « unable to get local issuer certificate », etc.

# Issue d'une tentative expirée (curl 28), pour le journal et le message final.
TIMEOUT_LABELS = {
    "connect": "connexion non établie",
    "no_byte": "aucun octet reçu",
    "stall": "bloqué en cours de réception",
    "budget": "budget total épuisé",
}

_BYTES_RE = re.compile(r"with (\d+)(?: out of -?\d+)? bytes received")
_CONNECT_RE = re.compile(r"(?i)connection timed out|resolving timed out|failed to connect")
_DOC_LINK_RE = re.compile(r"\s*See https?://\S+( first for more details\.?)?")


def curl_code(e: BaseException) -> int | None:
    code = getattr(e, "code", None)
    return code if isinstance(code, int) else None


def curl_message(e: BaseException) -> str:
    """Message de curl, sans le renvoi final vers sa documentation."""
    return _DOC_LINK_RE.sub("", str(e))


def is_timeout(e: BaseException) -> bool:
    return curl_code(e) == 28 or "Timeout" in type(e).__name__


def is_cert_error(e: BaseException) -> bool:
    return isinstance(e, CertificateVerifyError) or curl_code(e) == CURL_CERT_VERIFY_FAILED


def is_retryable(e: BaseException) -> bool:
    return is_timeout(e) or curl_code(e) in RETRYABLE_CURL_CODES


def timeout_kind(e: BaseException, clipped: bool) -> tuple[str, int | None]:
    """(nature, octets reçus) d'une expiration, d'après le message de curl.

    connect : connexion (DNS, TCP, TLS) non établie dans le délai ; no_byte : aucun
    octet de corps ; stall : des octets reçus, puis plus rien ; budget : délai de la
    tentative nettement réduit (voir attempts.BUDGET_CLIP_FRACTION) au reste du budget de
    l'appel.
    """
    msg = str(e)
    m = _BYTES_RE.search(msg)
    nbytes = int(m.group(1)) if m else None
    if _CONNECT_RE.search(msg):
        return "connect", None
    if clipped:
        return "budget", nbytes
    return ("stall" if nbytes else "no_byte"), nbytes


def timeout_label(kind: str, nbytes: int | None) -> str:
    label = TIMEOUT_LABELS[kind]
    if kind in ("stall", "budget") and nbytes:
        label += f" ({nbytes} octets reçus)"
    elif kind == "budget" and nbytes == 0:
        label += " (aucun octet reçu)"
    return label
