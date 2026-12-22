"""Faux Lexis 360, à la frontière HTTP : il remplace la session curl_cffi, et rien d'autre.

Tout Lex360 reste réel au-dessus (outils MCP, client, jeton, délais et reprises, contrôle des
statuts, cache, analyse). `FakeLexis` se comporte comme le service observé (docs/api-lexis360.md)
pour ce que les outils en attendent : filtres, dates, tri et pagination des recherches, 500 sur
une valeur `typeDoc` inconnue ou sur les liens d'un article très cité, 401 sur un mauvais jeton.

    lexis.documents["JP_X"] = "<html>…"                 contenu d'un document
    lexis.index("DOCTRINE", [hit, …], q="…")            résultats de recherche
    lexis.fail("/links/", HANG)                         panne, jusqu'à lexis.recover()
    with lexis.hold("/records/") as gate: …             requêtes retenues (appels simultanés)
    lexis.requests                                      ce que Lexis a reçu
"""

from __future__ import annotations

import contextlib
import json
import posixpath
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from curl_cffi import CurlInfo, CurlOpt
from curl_cffi.requests.exceptions import Timeout

# Valeurs de filtre typeDoc acceptées par l'API → types des résultats qu'elles ramènent.
API_TYPES = {
    "DOCTRINE": ("DOCTRINE_FASCICULE", "DOCTRINE_SYNTHESE"), "REVUES": ("DOCTRINE_REVUE",),
    "FICHES_PRATIQUES": ("PRATIQUE",), "FORMULE": ("FORMULE",), "ACTUALITIES": ("ACTUALITIES",),
    "JURISPRUDENCE": ("JURISPRUDENCE_COURCASSATION", "JURISPRUDENCE_COUAPPEL"),
    "JURISPRUDENCE_COURCASSATION": ("JURISPRUDENCE_COURCASSATION",),
    "JURISPRUDENCE_COUAPPEL": ("JURISPRUDENCE_COUAPPEL",),
    "CODES": ("SOURCES_CODE",), "LEGISLATION_FRANCAISE": ("SOURCES_LEGISLATION",),
    "CONVENTION_COLLECTIVE": ("SOURCES_CONVCOLL",), "JORF": ("PUBLICATION_OFFICIELLE",),
    "PUBLICATION_OFFICIELLE": ("PUBLICATION_OFFICIELLE",),
}
# Au-delà, Lexis ne finit pas de calculer les liens d'un article (500 api-graph).
GRAPH_LIMIT = 10_000
GRAPH_500 = '{"message":"api-graph Gateway Timeout"}'


# ──────────────────────────────────────────────
# HTTP simulé : réponses, expirations, temps virtuel
# ──────────────────────────────────────────────


class Resp:
    """Réponse HTTP telle que la rend curl_cffi."""

    def __init__(self, status=200, text="{}", headers=None):
        self.status_code, self.text, self.headers = status, text, headers or {}
        self.content = text.encode()


HANG = "hang"  # en-têtes puis plus rien : le plafond total de curl expire, 0 octet
CONNECT = "connect"  # connexion jamais établie : le délai de connexion expire


@dataclass
class Stall:
    """Quelques octets reçus, puis plus rien : le plafond total expire."""
    nbytes: int


@dataclass
class Late:
    """Réponse normale, mais `seconds` se sont écoulées pour l'appel d'outil (sans plafond de curl)."""
    seconds: float


class Clock:
    """Horloge virtuelle remplaçant le module `time` de transport.attempts et transport.deadline :
    sleep avance monotonic au lieu d'attendre. `lag` : dépassement ajouté à chaque délai curl expiré,
    pour simuler une machine lente."""

    def __init__(self):
        self.now, self.lag = 0.0, 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, seconds)


def total(timeout):
    """Plafond total appliqué par curl_cffi hors stream : connexion + reste."""
    return sum(timeout) if isinstance(timeout, tuple) else timeout


def play(step, timeout, clock: Clock):
    """Joue une étape de scénario : rend la réponse, ou lève ce que lèverait curl_cffi."""
    if step is CONNECT:
        seconds = timeout[0] if isinstance(timeout, tuple) else timeout
        clock.sleep(seconds + clock.lag)
        raise Timeout(f"Failed to perform, curl: (28) Connection timed out after {seconds * 1000:.0f} milliseconds.", 28)
    if step is HANG or isinstance(step, Stall):
        seconds, nbytes = total(timeout), step.nbytes if isinstance(step, Stall) else 0
        clock.sleep(seconds + clock.lag)
        raise Timeout(f"Failed to perform, curl: (28) Operation timed out after {seconds * 1000:.0f} milliseconds "
                      f"with {nbytes} out of 100000 bytes received.", 28)
    if isinstance(step, BaseException):
        raise step
    return step


class Gate:
    """Retient des requêtes jusqu'à `release()` : prouve un ordre sans mesurer de durée."""

    SAFETY = 10  # secondes : un test cassé échoue au lieu de bloquer la session

    def __init__(self):
        self._open, self._cond = threading.Event(), threading.Condition()
        self.entered = 0  # requêtes arrivées depuis le début
        self.inside = self.peak = 0  # requêtes en cours, et leur maximum
        self.threads: set[int] = set()

    def pass_through(self) -> None:
        with self._cond:
            self.entered += 1
            self.inside += 1
            self.peak = max(self.peak, self.inside)
            self.threads.add(threading.get_ident())
            self._cond.notify_all()
        self._open.wait(self.SAFETY)
        with self._cond:
            self.inside -= 1
            self._cond.notify_all()

    def wait_entered(self, n: int, timeout: float = SAFETY) -> bool:
        """Vrai dès que `n` requêtes sont arrivées ; faux si elles n'arrivent pas."""
        with self._cond:
            return self._cond.wait_for(lambda: self.entered >= n, timeout)

    def wait_empty(self) -> bool:
        with self._cond:
            return self._cond.wait_for(lambda: self.inside == 0, self.SAFETY)

    def release(self) -> None:
        self._open.set()


# ──────────────────────────────────────────────
# Le service
# ──────────────────────────────────────────────


def sse_stream(html: str) -> str:
    """Flux de /api/document/records : DOCVIEW, liens (JSON), COMPLETE (forme observée)."""
    links = json.dumps({"links": [{"docId": "JP_LIEN_ANNEXE", "title": "x" * 200}]})
    events = [("DOCVIEW", html), ("EXTERNAL_LINKS", links), ("DIRECT_LINKS", links), ("COMPLETE", "COMPLETE")]
    return "".join(f"id: x\nevent: {name}\n" + "".join(f"data: {line}\n" for line in data.split("\n")) + "\n"
                   for name, data in events)


@dataclass(frozen=True)
class Request:
    """Requête reçue par Lexis (sans son jeton, vérifié à l'arrivée)."""
    method: str
    path: str
    params: dict[str, str] = field(default_factory=dict)
    body: Any = None

    @property
    def filters(self) -> dict[str, list[str]]:
        """Filtres d'une recherche : {nom: valeurs}."""
        return {f["name"]: f["values"] for f in self.body["filters"]}


@dataclass
class _Batch:
    """Résultats rendus aux recherches d'un type dont la requête contient `q`."""
    type_doc: str
    hits: list[dict]
    q: str
    citing: str
    total: int | None


class FakeLexis:
    """État du service (documents, index, pannes) et journal des requêtes reçues."""

    def __init__(self, token: str = ""):
        self.token = token
        self.clock = Clock()
        self.documents: dict[str, str] = {}  # id → HTML
        self.streams: dict[str, str] = {}  # id → flux SSE brut (corpus, réponse incomplète)
        self.metadata: dict[str, dict] = {}
        self.links: dict[str, list] = {}
        self.timelines: dict[str, list] = {}
        self.tocs: dict[str, dict] = {}
        self.trees: dict[str, dict] = {}
        self.citations: dict[str, int] = {}  # décisions citant un article
        self.requests: list[Request] = []
        self.unexpected: list[str] = []  # endpoint inconnu du faux : le test échoue
        self._batches: list[_Batch] = []
        self._faults: list[tuple[str, list]] = []

    # ── préparation ──

    def index(self, type_doc: str, hits: list[dict], *, q: str = "", citing: str = "",
              total: int | None = None) -> None:
        """Résultats des recherches filtrées sur `type_doc` dont la requête contient `q` ;
        `citing` : seulement pour les recherches de documents citant cet id. Chaque document
        indexé a aussi des métadonnées."""
        assert type_doc in API_TYPES, type_doc
        self._batches.append(_Batch(type_doc, hits, q, citing, total))
        for hit in hits:
            self.metadata.setdefault(hit["id"], {"_id": hit["id"], **hit["source"]})

    def fail(self, path: str, *steps) -> None:
        """Étapes jouées par les requêtes dont le chemin contient `path` : `Resp`, exception,
        HANG, CONNECT, Stall, Late ou None (réponse normale). La dernière se répète."""
        self._faults.insert(0, (path, list(steps)))

    def recover(self) -> None:
        self._faults.clear()

    @contextlib.contextmanager
    def hold(self, path: str) -> Iterator[Gate]:
        """Retient les requêtes dont le chemin contient `path` ; relâchées en sortie du bloc."""
        gate = Gate()
        self._faults.insert(0, (path, [gate]))
        try:
            yield gate
        finally:
            gate.release()

    # ── lecture par les tests ──

    def paths(self, part: str = "") -> list[str]:
        return [r.path for r in self.requests if part in r.path]

    @property
    def last_search(self) -> Request:
        return [r for r in self.requests if r.path.endswith("/search")][-1]

    # ── réponses ──

    def handle(self, method: str, url: str, *, headers=None, data=None, timeout=None) -> Resp:
        parts = urlsplit(url)
        # curl résout les « .. » avant l'envoi ; le double slash de /recherche//search est voulu.
        path = posixpath.normpath(parts.path) if ".." in parts.path else parts.path
        request = Request(method, path, dict(parse_qsl(parts.query)), json.loads(data) if data else None)
        self.requests.append(request)
        step = self._next_fault(path)
        if isinstance(step, Gate):
            step.pass_through()
            step = None
        if isinstance(step, Late):
            self.clock.sleep(step.seconds)
            step = None
        if step is not None:
            return play(step, timeout, self.clock)
        if (headers or {}).get("Authorization") != f"Bearer {self.token}":
            return Resp(401, '{"error":"unauthorized"}')
        return self._answer(request)

    def _next_fault(self, path: str):
        for part, steps in self._faults:
            if part in path:
                return steps.pop(0) if len(steps) > 1 else steps[0]
        return None

    def _answer(self, request: Request) -> Resp:
        head, _, doc_id = request.path.rpartition("/")
        match request.method, head:
            case "POST", "/api/recherche/":
                return self._search(request) if doc_id == "search" else self._count(request)
            case "POST", "/api/navigation":
                return _json({"directs": {i: self.timelines[i] for i in request.body if i in self.timelines}})
            case "GET", "/api/document/records":
                if doc_id in self.streams:
                    return Resp(200, self.streams[doc_id])
                # Un id inexistant donne ici 500, comme une panne ; seul /metadata répond 404.
                return Resp(200, sse_stream(self.documents[doc_id])) if doc_id in self.documents else Resp(500, "{}")
            case "GET", "/api/document/metadata":
                return _found(self.metadata, doc_id)
            case "GET", "/api/navigation/codes":
                return _found(self.trees, doc_id)
            case "GET", "/api/navigation/generate-toc":
                return _json(self.tocs.get(doc_id, {}))
            case "GET", "/api/navigation/links":
                if self.citations.get(doc_id, 0) >= GRAPH_LIMIT:
                    return Resp(500, GRAPH_500)
                return _json(self.links.get(doc_id, []))
            case "GET", "/api/user" if doc_id == "whoami":
                return _json({"email": "avocat@cabinet.fr", "lastName": "Dupont"})
        self.unexpected.append(f"{request.method} {request.path}")
        return Resp(404, "")

    def _count(self, request: Request) -> Resp:
        n = self.citations.get(request.filters["legiFiltre"][0], 0)
        return _json([{"key": "typeDoc", "buckets": [
            {"code": "JURISPRUDENCE", "docType": "JURISPRUDENCE", "count": n, "key": "Jurisprudence"}]}, {}])

    def _search(self, request: Request) -> Resp:
        body, filters = request.body, request.filters
        types = filters.pop("typeDoc", list(API_TYPES))
        if not set(types) <= set(API_TYPES):  # comportement réel : pas un 400
            return Resp(500, '{"error":"No enum constant DocumentType"}')
        citing = filters.pop("legiFiltre", [""])
        hits, declared = [], 0
        for batch in self._batches:
            if batch.type_doc in types and batch.q in body["q"] and batch.citing in citing:
                kept = [h for h in batch.hits if _matches(h, filters, int(body["from"]), int(body["to"]))]
                hits += kept
                declared += len(kept) if batch.total is None else batch.total
        sort = body["sorts"][0]
        if sort["field"] == "DOCUMENT_DATE":
            hits.sort(key=lambda h: h["source"]["document"].get("date") or 0, reverse=sort["order"] == "DESC")
        page = hits[body["offset"]:body["offset"] + body["size"]]
        return _json({"data": {"total": declared, "totalText": str(declared), "hits": page}})

    # ── branchements ──

    def session(self) -> _Session:
        """À la place de curl_cffi.requests.Session."""
        return _Session(self)

    def probe_curl(self) -> _ProbeCurl:
        """À la place de curl_cffi.Curl dans le test de connexion de `diagnostic`."""
        return _ProbeCurl(self)


def _json(value) -> Resp:
    return Resp(200, json.dumps(value, ensure_ascii=False), {"content-type": "application/json"})


def _found(store: dict[str, dict], key: str) -> Resp:
    return _json(store[key]) if key in store else Resp(404, "")


def _matches(hit: dict, filters: dict[str, list[str]], start: int, end: int) -> bool:
    source = hit["source"]
    date = source["document"].get("date")
    if date is not None and not start <= date <= end:
        return False
    values = {"code": (source.get("legislation") or {}).get("nomCodeLabel"),
              "classeJuridiction": (source.get("jurisprudence") or {}).get("classeJuridiction")}
    return all(values[name] in wanted for name, wanted in filters.items())


class _Session:
    def __init__(self, lexis: FakeLexis):
        self._lexis = lexis

    def get(self, url, **kw):
        return self._lexis.handle("GET", url, **kw)

    def post(self, url, **kw):
        return self._lexis.handle("POST", url, **kw)

    def close(self):
        pass


class _ProbeCurl:
    """Sous-ensemble de curl_cffi.Curl utilisé par lex360.diagnostic.connection_test."""

    def __init__(self, lexis: FakeLexis):
        self._lexis, self._opts, self._status = lexis, {}, 0

    def setopt(self, option, value):
        self._opts[option] = value

    def impersonate(self, target, default_headers=True):
        pass

    def perform(self):
        headers = dict(h.decode().split(": ", 1) for h in self._opts.get(CurlOpt.HTTPHEADER, []))
        response = self._lexis.handle("GET", self._opts[CurlOpt.URL].decode(), headers=headers,
                                      timeout=self._opts[CurlOpt.TIMEOUT_MS] / 1000)
        self._status = response.status_code
        self._opts[CurlOpt.WRITEDATA].write(response.content)

    def getinfo(self, info):
        return {CurlInfo.RESPONSE_CODE: self._status, CurlInfo.HTTP_VERSION: 3}.get(info, 0.05)

    def close(self):
        pass
