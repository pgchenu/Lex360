"""Transport HTTP via curl_cffi — imite le fingerprint TLS de Chrome sans navigateur."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from typing import Any

from curl_cffi.requests import Session

from lex360 import disk_cache
from lex360.exceptions import Lex360Error, TransportError
from lex360.transport.attempts import RequestRun
from lex360.transport.base import build_url
from lex360.transport.caching import cached
from lex360.transport.certificates import ca_bundle
from lex360.transport.policies import Policy, timeout_scale
from lex360.transport.responses import check_status, handle_json_response

logger = logging.getLogger(__name__)

# Empreinte TLS/HTTP2 imitée. Épinglée explicitement : l'alias "chrome" de curl_cffi
# change à chaque version (0.17 → chrome152) et le filtre d'empreinte de Lexis (Envoy)
# renvoie un 403 HTML à tout client non reconnu. À ne changer qu'après un test avec jeton.
IMPERSONATE = "chrome152"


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
        # `verify` accepte aussi un chemin de bundle (passé tel quel à CURLOPT_CAINFO),
        # mais curl_cffi ne l'annonce que comme `bool`.
        self._session_factory: Callable[[], Session] = lambda: Session(
            impersonate=self._impersonate, verify=self._ca_bundle)  # type: ignore[arg-type]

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
        """Exécute la requête, avec reprises. Retourne le résultat HTTP d'une réponse
        définitive (erreur comprise) ; lève l'exception française sinon."""
        self._ensure_started()
        run = RequestRun(method, url, path)
        while run.begin():
            session = self._session
            try:
                result = self._once(session, method, url, run.policy, run.timeout, kwargs)
            except Lex360Error:
                raise
            except Exception as e:  # curl_cffi (OSError/CurlError), TLS, timeout, DNS...
                wait = run.failed(e)
                if wait is not None:
                    self._fresh_session(session)
            else:
                if run.answered(result):
                    run.write_log()
                    return result
                wait = run.retry_wait()
            if wait is None:
                break
            run.pause(wait)
        run.write_log()
        run.raise_failure(self._ca_bundle)

    def _headers(self, content_type: str | None = "application/json") -> dict[str, str]:
        """Construit les headers avec le token Bearer."""
        headers = {"Authorization": f"Bearer {self._token}"}
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    def _account(self) -> str:
        """Condensat de l'identité du compte (clé du cache), recalculé si le jeton change."""
        token = self._token
        known = self._account_cache
        if known is None or known[0] is not token:
            known = (token, disk_cache.account_id(token))
            self._account_cache = known
        return known[1]

    # ── requêtes, à travers le cache disque ──

    def _fetch_json(self, method: str, url: str, path: str, **kwargs) -> tuple[str, Any]:
        result = self._call(method, url, path, **kwargs)
        return result["body"], handle_json_response(result, url)

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        """Requête GET JSON vers l'API."""
        url = build_url(path, params)
        logger.debug("GET %s", url)
        return cached(
            self._account, "GET", path, params, None,
            lambda: self._fetch_json("get", url, path, headers=self._headers()),
            as_json=True)

    def post(self, path: str, body: dict[str, Any] | list | None = None) -> dict[str, Any] | list:
        """Requête POST JSON vers l'API (lectures : recherche, frise...)."""
        url = build_url(path)
        logger.debug("POST %s", url)
        return cached(
            self._account, "POST", path, None, body,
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

        return cached(self._account, "GET", path, None, None, fetch, as_json=False)
