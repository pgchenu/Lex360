"""Fixtures et aides partagées.

- `mcp` + `lexis` : le vrai serveur appelé par le protocole MCP, devant un faux Lexis (test_2x) ;
- `live_mcp`, `client` : tests d'intégration, vrai Lexis (LEX_TOKEN requis) ;
- fixtures automatiques : aucun réseau hors intégration, rien d'écrit dans le vrai ~/.lex360.
"""

import base64
import functools
import json
import os
import time

import pytest

from lex360 import auth, disk_cache, request_log, settings, update_check
from lex360 import client as client_mod
from lex360.auth import (
    EXPIRY_BUFFER_SECONDS,
    TokenManager,
    _strip_token,
    format_local,
    get_token_expiry,
    is_placeholder,
    is_well_formed,
)
from lex360.client import Lex360Client
from lex360.diagnostic import actions, connection_test, facts
from lex360.exceptions import MalformedTokenError
from lex360.legis import fetch, links_graph, tree
from lex360.server import errors, session
from lex360.transport import attempts, curl, deadline
from lex360.transport.certificates import CA_BUNDLE_ENV_VARS
from tests import samples
from tests.fake_lexis import FakeLexis
from tests.mcp_client import connect
from tests.network_guard import NetworkGuard

# ──────────────────────────────────────────────
# Aides hors réseau
# ──────────────────────────────────────────────


def _b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")


def make_jwt(exp: float | None) -> str:
    """JWT factice bien formé (signature bidon), avec ou sans claim `exp`."""
    payload = {"sub": "x"} if exp is None else {"sub": "x", "exp": exp}
    return f"{_b64({'alg': 'none'})}.{_b64(payload)}.c2ln"


class StubTransport:
    """Transport rejoué, pour les tests unitaires sous le niveau des outils (sinon : `mcp`)."""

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
# Outils par le protocole MCP
# ──────────────────────────────────────────────

_guard = NetworkGuard()
_ENV_KNOBS = ("LEX360_CALL_TIMEOUT", "LEX360_TIMEOUT_SCALE", "LEX360_MAX_ATTEMPTS", "LEX360_DEBUG", *CA_BUNDLE_ENV_VARS, *facts.PROXY_VARS)


@pytest.fixture
def fresh_server(monkeypatch, tmp_path):
    """Serveur dans l'état de son démarrage : tout ce que le processus mémorise est oublié."""
    monkeypatch.setattr(session, "_client", None)
    monkeypatch.setattr(errors, "_lexis_failures", 0)
    monkeypatch.setattr(actions, "_last_probe", None)
    monkeypatch.setattr(settings, "USER_DIR", tmp_path / "lex360-home")
    for memo in (tree._tree_mem, fetch._html_cache, links_graph._links_permanent):
        memo.clear()


@pytest.fixture
def lexis(monkeypatch, fresh_server):
    """Faux Lexis (tests/fake_lexis.py), rempli par tests/samples.py ; jeton valide."""
    fake = FakeLexis(make_jwt(time.time() + 10 * 3600))
    samples.load_default_content(fake)
    for name in _ENV_KNOBS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LEX_TOKEN", fake.token)
    monkeypatch.setattr(curl, "Session", lambda **kw: fake.session())
    monkeypatch.setattr(attempts, "time", fake.clock)
    monkeypatch.setattr(deadline, "time", fake.clock)
    monkeypatch.setattr(connection_test, "_curl_factory", fake.probe_curl)
    yield fake
    assert not fake.unexpected, f"requêtes que FakeLexis ne connaît pas : {fake.unexpected}"


@pytest.fixture
def mcp(lexis):
    """Client MCP connecté au vrai serveur, devant le faux Lexis (tests/mcp_client.py)."""
    with connect() as client:
        yield client


@pytest.fixture
def live_mcp(token, fresh_server, monkeypatch):
    """Client MCP connecté au vrai serveur, devant le vrai Lexis (tests d'intégration)."""
    monkeypatch.setenv("LEX_TOKEN", token)
    with connect() as client:
        yield client


@pytest.fixture(scope="session", autouse=True)
def _network_guard():
    """Aucune connexion hors de la machine, sauf pendant un test d'intégration."""
    mp = pytest.MonkeyPatch()
    _guard.install(mp)
    yield
    mp.undo()


@pytest.fixture(autouse=True)
def _no_network_attempt(request, _network_guard):
    """Échec du test qui a tenté une connexion, même si le code testé a avalé l'erreur."""
    _guard.allowed = "integration" in request.keywords
    yield
    _guard.allowed = False
    attempted = _guard.take_attempts()
    assert not attempted, f"le test a tenté de joindre le réseau : {attempted}"


# ──────────────────────────────────────────────
# Intégration (jeton requis)
# ──────────────────────────────────────────────


def get_token() -> str | None:
    """Jeton des tests d'intégration : uniquement la variable d'environnement LEX_TOKEN.

    Aucun repli sur un fichier (ni `token.env`, ni `~/.lex360/token.json`) : le jeton se passe
    à la commande, par ex. `LEX_TOKEN="$(cat /chemin/vers/fichier)" uv run pytest -m integration`.
    """
    raw = os.environ.get("LEX_TOKEN")
    if not raw or is_placeholder(raw):
        return None
    return _strip_token(raw) or None


@functools.cache
def integration_skip_reason() -> str | None:
    """Raison d'ignorer les tests d'intégration (jeton absent, mal formé ou expiré), ou None.

    Contrôle local du JWT (claim `exp`, sans vérifier la signature), fait une fois par session.
    """
    token = get_token()
    suffix = " — tests d'intégration ignorés"
    if token is None:
        return "LEX_TOKEN non défini" + suffix
    if not is_well_formed(token):
        return "LEX_TOKEN mal formé (JWT attendu : trois blocs séparés par des points)" + suffix
    try:
        exp = get_token_expiry(token)
    except MalformedTokenError:
        return "LEX_TOKEN illisible (payload JWT non décodable)" + suffix
    if exp is not None:
        now = time.time()
        if now >= exp:
            return f"LEX_TOKEN expiré le {format_local(exp)}" + suffix
        if now > exp - EXPIRY_BUFFER_SECONDS:
            return (
                f"LEX_TOKEN expire le {format_local(exp)} "
                f"(dans moins de {EXPIRY_BUFFER_SECONDS // 60} minutes)" + suffix
            )
    return None


def pytest_addoption(parser):
    parser.addoption("--update-contract", action="store_true",
                     help="réécrit l'instantané des outils MCP (tests/test_20_mcp_contract.py)")


def pytest_report_header(config):
    """Annonce en tête de session si les tests d'intégration tournent, et sinon pourquoi
    (sans `-rs`, un jeton expiré ne se voyait que par « 22 skipped »)."""
    reason = integration_skip_reason()
    if reason is None:
        return "lex360 : tests d'intégration ACTIFS (LEX_TOKEN valide, requêtes réelles vers Lexis 360)"
    return f"lex360 : {reason}"


_integration_skipped = 0


def pytest_collection_modifyitems(config, items):
    """Ignore d'un bloc tous les tests marqués `integration` si le jeton est inutilisable."""
    global _integration_skipped
    reason = integration_skip_reason()
    if reason is None:
        return
    skip = pytest.mark.skip(reason=reason)
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)
            _integration_skipped += 1


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Rappelle en fin de session (même avec `-q`) pourquoi les tests d'intégration sont ignorés."""
    if _integration_skipped:
        terminalreporter.write_line(
            f"{_integration_skipped} test(s) d'intégration ignoré(s) : {integration_skip_reason()}. "
            "Pour les lancer : voir docs/technique.md, « Lancer les tests live sans risque ».")


@pytest.fixture(scope="session", autouse=True)
def _no_token_file(tmp_path_factory):
    """Coupe tout repli sur le vrai ~/.lex360/token.json pendant la session de tests.

    `TokenManager()` et `Lex360Client()` sans chemin explicite (CLI, serveur MCP en processus)
    pointent vers un fichier inexistant : seul LEX_TOKEN (ou un chemin temporaire passé par
    le test) peut fournir un jeton.
    """
    absent = tmp_path_factory.mktemp("no-token") / "token.json"
    mp = pytest.MonkeyPatch()
    mp.setattr(auth, "DEFAULT_TOKEN_PATH", absent)
    mp.setattr(client_mod, "DEFAULT_TOKEN_PATH", absent)
    mp.setattr(TokenManager.__init__, "__defaults__", (absent,))
    mp.setattr(Lex360Client.__init__, "__defaults__", (absent,))
    yield absent
    mp.undo()


@pytest.fixture(scope="session", autouse=True)
def _no_update_check(tmp_path_factory):
    """Aucun appel à GitHub ni écriture du vrai ~/.lex360/update_check.json pendant les tests.

    Les tests de `update_check` retirent la variable et remplacent `fetch_latest` eux-mêmes.
    """
    mp = pytest.MonkeyPatch()
    mp.setenv(update_check.ENV_DISABLE, "1")
    mp.setattr(update_check, "CACHE_PATH", tmp_path_factory.mktemp("update") / "update_check.json")
    yield
    mp.undo()


@pytest.fixture(scope="session", autouse=True)
def _no_request_log(tmp_path_factory):
    """Aucun journal de requêtes dans le vrai ~/.lex360 pendant la session de tests.

    Le journal est désactivé (LEX360_NO_REQUEST_LOG=1) et son chemin redirigé vers un
    répertoire temporaire ; les tests de `request_log` retirent la variable et remplacent
    eux-mêmes `LOG_PATH`.
    """
    mp = pytest.MonkeyPatch()
    mp.setenv(request_log.ENV_DISABLE, "1")
    mp.setattr(request_log, "LOG_PATH", tmp_path_factory.mktemp("request-log") / "requests.jsonl")
    yield
    mp.undo()


@pytest.fixture(scope="session", autouse=True)
def _no_disk_cache(tmp_path_factory):
    """Aucun cache disque dans le vrai ~/.lex360 pendant la session de tests.

    Cache désactivé (LEX360_NO_CACHE=1) : les tests d'intégration interrogent vraiment Lexis,
    jamais une copie locale. Chemin redirigé vers un répertoire temporaire ; les tests du
    cache retirent la variable et choisissent eux-mêmes `CACHE_PATH`.
    """
    mp = pytest.MonkeyPatch()
    mp.setenv(disk_cache.ENV_DISABLE, "1")
    mp.setattr(disk_cache, "CACHE_PATH", tmp_path_factory.mktemp("disk-cache") / "cache.sqlite3")
    disk_cache.reset_state()
    yield
    mp.undo()
    disk_cache.reset_state()


@pytest.fixture(scope="session", autouse=True)
def _no_user_dir(tmp_path_factory):
    """Ni lecture ni écriture (arbres de codes, codes.json) dans le vrai ~/.lex360 ;
    `effacer_donnees_locales` n'y efface donc rien."""
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "USER_DIR", tmp_path_factory.mktemp("lex360-home"))
    yield
    mp.undo()


@pytest.fixture(scope="session")
def token():
    """Jeton JWT valide lu dans LEX_TOKEN. Skip le test si absent, mal formé ou expiré."""
    reason = integration_skip_reason()
    if reason:
        pytest.skip(reason)
    return get_token()


@pytest.fixture(scope="session")
def client(token, _no_token_file):
    """Client Lex360 démarré avec le jeton de LEX_TOKEN, pour ce qu'aucun outil MCP n'expose."""
    c = Lex360Client(token_path=_no_token_file)
    c.auth.set_token(token)
    c.transport.start(token)
    c._started = True
    yield c
    c.close()
