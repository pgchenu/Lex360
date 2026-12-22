"""Test de connexion à Lexis 360 : une requête légère, chronométrée, directement avec curl.

`probe` fait UNE requête authentifiée (`/api/user/whoami`, réponse ~400 octets, jetée sans
être lue) : sans cache disque, sans journal des requêtes, sans nouvelle tentative, plafonnée
à quelques secondes. Sans jeton utilisable, la même requête part sans en-tête d'autorisation
(un 401 prouve alors que Lexis est joignable).
"""

from __future__ import annotations

import contextlib
import io
from typing import Any

from curl_cffi import CurlInfo, CurlOpt

from lex360.exceptions import redact
from lex360.transport.base import build_url
from lex360.transport.certificates import ca_bundle
from lex360.transport.curl import IMPERSONATE
from lex360.transport.curl_errors import (
    curl_code,
    curl_message,
    is_cert_error,
    is_timeout,
    timeout_kind,
)
from lex360.transport.responses import is_fingerprint_block

PROBE_PATH = "/api/user/whoami"
PROBE_CONNECT = 3.0  # secondes
PROBE_TOTAL = 6.0  # secondes

_HTTP_VERSIONS = {1: "1.0", 2: "1.1", 3: "2", 30: "3"}
_TIMINGS = {"dns": "NAMELOOKUP_TIME", "connect": "CONNECT_TIME", "tls": "APPCONNECT_TIME",
            "ttfb": "STARTTRANSFER_TIME", "total": "TOTAL_TIME"}


def _curl_factory():  # remplacé dans les tests
    from curl_cffi import Curl
    return Curl()


def classify_status(status: int, body: str, authenticated: bool) -> str:
    """Issue d'une réponse HTTP du test : ok, unauth_ok, token_rejected, fingerprint,
    server, http."""
    if is_fingerprint_block(status, body):
        return "fingerprint"
    if 200 <= status < 300:
        return "ok" if authenticated else "http"
    if status in (401, 403):
        return "token_rejected" if authenticated else "unauth_ok"
    if status >= 500:
        return "server"
    return "http"


def classify_error(e: BaseException) -> tuple[str, str | None]:
    """(issue, nature d'expiration) d'une erreur curl du test."""
    if is_cert_error(e):
        return "certificate", None
    if is_timeout(e):
        return "timeout", timeout_kind(e, clipped=False)[0]
    by_code = {5: "dns", 6: "dns", 7: "connect", 35: "tls"}
    return by_code.get(curl_code(e) or 0, "network"), None


def probe(token: str | None, *, connect: float = PROBE_CONNECT,
          total: float = PROBE_TOTAL) -> dict:
    """Une requête légère vers Lexis 360, chronométrée. Ne lève jamais.

    Aucune donnée de la réponse n'est conservée hormis le statut et la taille.
    """
    authenticated = bool(token)
    out: dict[str, Any] = {
        "authenticated": authenticated, "outcome": "network", "status": None,
        "curl_code": None, "timeout_kind": None, "timings": {}, "http_version": None,
        "bytes": 0, "error": None}
    buf = io.BytesIO()
    c = None
    try:
        c = _curl_factory()
        _prepare(c, token, buf, connect, total)
        try:
            c.perform()
        except Exception as e:
            out["outcome"], out["timeout_kind"] = classify_error(e)
            out["curl_code"] = curl_code(e)
            out["error"] = redact(f"{type(e).__name__}: {curl_message(e)}", 200)
        else:
            out["status"] = int(c.getinfo(CurlInfo.RESPONSE_CODE))
            body = buf.getvalue()
            out["bytes"] = len(body)
            out["outcome"] = classify_status(
                out["status"], body[:4096].decode("utf-8", "replace"), authenticated)
        out["timings"] = {key: _timing(c, info) for key, info in _TIMINGS.items()}
        with contextlib.suppress(Exception):
            out["http_version"] = _HTTP_VERSIONS.get(int(c.getinfo(CurlInfo.HTTP_VERSION)))
    except Exception as e:  # garde-fou : le diagnostic ne doit jamais échouer
        out["error"] = redact(f"{type(e).__name__}: {e}", 200)
    finally:
        buf.close()
        if c is not None:
            with contextlib.suppress(Exception):
                c.close()
    return out


def _prepare(c, token: str | None, buf: io.BytesIO, connect: float, total: float) -> None:
    c.setopt(CurlOpt.URL, build_url(PROBE_PATH).encode())
    c.impersonate(IMPERSONATE)
    c.setopt(CurlOpt.CAINFO, ca_bundle().encode())
    if token:
        c.setopt(CurlOpt.HTTPHEADER, [f"Authorization: Bearer {token}".encode()])
    c.setopt(CurlOpt.WRITEDATA, buf)
    c.setopt(CurlOpt.CONNECTTIMEOUT_MS, int(connect * 1000))
    c.setopt(CurlOpt.TIMEOUT_MS, int(total * 1000))


def _timing(c, info: str) -> float | None:
    """Durée cumulée mesurée par curl (secondes), None si l'étape n'a pas eu lieu."""
    try:
        value = float(c.getinfo(getattr(CurlInfo, info)))
    except Exception:
        return None
    return value if value > 0 else None
