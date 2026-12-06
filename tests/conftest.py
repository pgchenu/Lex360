"""Fixtures et aides partagées : tests d'intégration (jeton requis) et tests hors réseau."""

import base64
import json
import os
from pathlib import Path

import pytest

from lex360.auth import TokenManager
from lex360.client import Lex360Client
from lex360.transport_curl import CurlCffiTransport

# DocIds de test connus
DOC_ID_FASCICULE = "EN_KEJC-238100_0KR8"  # Fasc. 212 Alsace-Moselle
DOC_ID_JP_CASS = "JP_KODCASS-0519779_0KRH"  # Cass. Ass. plén. 28/06/2024

# Chemin vers token.env à la racine du projet
TOKEN_ENV_PATH = Path(__file__).parent.parent / "token.env"

# Réponses de l'API rejouées hors réseau (données juridiques publiques)
FIXTURES = Path(__file__).parent / "fixtures"


# ──────────────────────────────────────────────
# Aides hors réseau
# ──────────────────────────────────────────────


def _b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def make_jwt(exp: float | None) -> str:
    """JWT factice bien formé (signature bidon), avec ou sans claim `exp`."""
    payload = {"sub": "x"} if exp is None else {"sub": "x", "exp": exp}
    return f"{_b64({'alg': 'none'})}.{_b64(payload)}.c2ln"


def sse_stream(html: str) -> str:
    """Reproduit le flux SSE de /api/document/records : une ligne `data:` par ligne de HTML."""
    return "id: x\nevent: DOCVIEW\n" + "\n".join("data: " + line for line in html.split("\n")) + "\n"


class StubTransport:
    """Transport rejoué : renvoie des réponses prédéfinies et enregistre les appels."""

    def __init__(self, post=None, get=None, get_text=None):
        self._post, self._get, self._get_text = post, get, get_text
        self.calls = []

    def post(self, path, body=None, **kw):
        self.calls.append(("POST", path, body))
        return self._post

    def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        return self._get

    def get_text(self, path):
        self.calls.append(("TEXT", path, None))
        return self._get_text


def stub_client(**kw) -> Lex360Client:
    """Client dont le transport est un StubTransport (aucun réseau, aucun jeton)."""
    c = Lex360Client()
    c.transport = StubTransport(**kw)
    c._started = True
    return c


# ──────────────────────────────────────────────
# Intégration (jeton requis)
# ──────────────────────────────────────────────


def get_token() -> str | None:
    """Récupère le token depuis l'environnement, token.env, ou ~/.lex360/token.json."""
    # 1. Charger token.env dans l'environnement si présent
    if TOKEN_ENV_PATH.exists() and not os.environ.get("LEX_TOKEN"):
        token = TOKEN_ENV_PATH.read_text(encoding="utf-8").strip()
        if token:
            os.environ["LEX_TOKEN"] = token

    tm = TokenManager()
    return tm.load()


@pytest.fixture(scope="session")
def token():
    """Token JWT valide. Skip le test si absent."""
    t = get_token()
    if not t:
        pytest.skip("LEX_TOKEN non défini — test d'intégration ignoré")
    return t


@pytest.fixture(scope="session")
def transport(token):
    """Transport curl_cffi démarré avec un token valide."""
    t = CurlCffiTransport()
    t.start(token)
    yield t
    t.close()


@pytest.fixture(scope="session")
def client(token, transport):
    """Client Lex360 réutilisant le transport existant."""
    c = Lex360Client()
    c.auth.set_token(token)
    c.transport = transport
    c._started = True
    yield c
