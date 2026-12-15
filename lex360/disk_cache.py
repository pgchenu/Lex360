"""Cache disque des réponses brutes de Lexis 360 (SQLite, TTL par type de contenu).

Couche : le transport (`CurlCffiTransport.get/post/get_text`). Toutes les lectures de
l'API passent par là, si bien qu'un seul point couvre décisions, doctrine, textes, liens et
recherches, quel que soit l'outil MCP ou la commande qui les demande ; ce qui est stocké est
exactement ce que Lexis a renvoyé (aucun risque de figer un rendu ou un bug de parsing).

Clé : SHA-256 de (compte, méthode, chemin, paramètres, corps normalisé). Le compte est un
condensat de l'identité du jeton (claims `sub` + `accountUniqueId`), jamais le jeton : deux
jetons successifs du même utilisateur partagent le cache ; deux comptes (abonnements
différents, donc contenus accessibles différents) ne le partagent pas. Dans les corps de
recherche, la borne `to` (« maintenant » en millisecondes) est neutralisée quand elle est
proche de l'heure courante, sinon aucune recherche ne serait jamais retrouvée.

Durées (fraîcheur, puis conservation pour le repli « copie périmée ») : voir `KINDS`.

Ne sont JAMAIS stockés : erreurs, statuts ≥ 400, réponses non JSON, contenu de document
sans `<body` (réponse incomplète), exports PDF/DOCX. Aucune trace (journal, log) ne
contient de clé, de chemin ni d'identifiant de document.

Stockage : un fichier SQLite (`~/.lex360/cache.sqlite3`, mode WAL, droits 0600, répertoire
0700), corps compressés (zlib), plafond `LEX360_CACHE_MAX_MB` (100 Mo par défaut) avec
éviction LRU (dernier accès). Une connexion partagée sous verrou (les outils tournent dans
des threads) ; deux processus (Claude Desktop + Claude Code) se partagent le fichier grâce
au WAL et à `busy_timeout`. Toute défaillance (base corrompue, disque plein, verrou) fait
retomber silencieusement sur « pas de cache » (log debug) ; une base corrompue est recréée.

`LEX360_NO_CACHE=1` désactive le cache.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import zlib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from lex360.update_check import env_flag

logger = logging.getLogger(__name__)

# Même répertoire que le jeton et le journal des requêtes (voir lex360/auth.py).
CACHE_PATH = Path.home() / ".lex360" / "cache.sqlite3"
ENV_DISABLE = "LEX360_NO_CACHE"
ENV_MAX_MB = "LEX360_CACHE_MAX_MB"
DEFAULT_MAX_MB = 100.0

DAY = 86400.0


@dataclass(frozen=True)
class Kind:
    """Type de contenu : durée de fraîcheur, durée de conservation, repli autorisé."""
    name: str
    ttl: float  # secondes pendant lesquelles la copie est servie sans appeler Lexis
    keep: float  # secondes de conservation (copie périmée gardée pour le repli)
    stale_ok: bool  # copie périmée servie quand Lexis est en panne


KINDS = {
    # Une décision publiée ne change pas (au plus une coquille corrigée, un lien ajouté).
    "decision": Kind("decision", 30 * DAY, 90 * DAY, True),
    # Fascicules, revues, fiches : mises à jour périodiques (quelques fois par an).
    "doctrine": Kind("doctrine", 7 * DAY, 90 * DAY, True),
    # Codes et textes consolidés : peuvent changer à toute publication au JO.
    "legis": Kind("legis", 1 * DAY, 90 * DAY, True),
    # Liens, décisions citantes, comptes : grandissent avec chaque nouvelle décision indexée
    # (quotidien), et le graphe est coûteux (jusqu'à ~14 s) : 1 jour.
    "graph": Kind("graph", 1 * DAY, 90 * DAY, True),
    # Conservation 90 jours pour tous (sauf recherches) : en cas de panne, une copie datée
    # vaut mieux que rien (la note donne sa date) ; le plafond de taille borne le tout.
    # Recherches : listes censées refléter l'état courant ; pas de copie périmée.
    "search": Kind("search", 600.0, 600.0, False),
}

_DECISION_RE = re.compile(r"^J[A-Z]_")
_DOCTRINE_PREFIXES = ("EN_", "PS_", "FP_", "FO_", "KC_")

# Catégorie imposée par l'appelant (ex. recherches internes de résolution d'un texte).
_kind_override: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "lex360_cache_kind", default=None)
# Copies périmées servies pendant l'appel d'outil en cours (dates d'enregistrement).
_stale_served: contextvars.ContextVar[list | None] = contextvars.ContextVar(
    "lex360_cache_stale", default=None)


def disabled() -> bool:
    """Vrai si LEX360_NO_CACHE est défini (toute valeur sauf 0/false/no/off)."""
    return env_flag(ENV_DISABLE)


def max_bytes() -> int:
    """Plafond du cache en octets (LEX360_CACHE_MAX_MB, 1 à 10 000 Mo, défaut 100)."""
    try:
        mb = float(os.environ.get(ENV_MAX_MB, "") or DEFAULT_MAX_MB)
    except ValueError:
        mb = DEFAULT_MAX_MB
    return int(min(10000.0, max(1.0, mb)) * 1024 * 1024)


# ── classification et clé ──

def doc_kind(doc_id: str) -> str:
    """Type de contenu d'après le préfixe de l'identifiant (inconnu : « legis », le plus court)."""
    if _DECISION_RE.match(doc_id):
        return "decision"
    if doc_id.startswith(_DOCTRINE_PREFIXES):
        return "doctrine"
    return "legis"


@contextlib.contextmanager
def kind_override(kind: str):
    """Impose la catégorie des requêtes faites dans le bloc (thread courant)."""
    token = _kind_override.set(kind)
    try:
        yield
    finally:
        _kind_override.reset(token)


def kind_for(method: str, path: str) -> str | None:
    """Catégorie d'une requête, ou None si elle ne se met pas en cache."""
    p = path.split("?", 1)[0]
    m = method.upper()
    if p.startswith("/api/recherche/"):
        if p.endswith("/aggregate"):
            return _kind_override.get() or "graph"
        return _kind_override.get() or "search"
    if p.startswith("/api/navigation/links/") or p == "/api/navigation/time-line":
        return "graph"
    if p.startswith("/api/navigation/codes/"):
        return "legis"
    if m == "GET":
        for prefix in ("/api/document/records/", "/api/document/metadata/",
                       "/api/navigation/generate-toc/", "/api/navigation/jurisprudence/toc/",
                       "/api/navigation/encyclos/fascicule/"):
            if p.startswith(prefix):
                rest = p[len(prefix):]
                if "/" in rest or not rest:
                    return None  # sous-ressource (export…) : pas de cache
                return doc_kind(rest)
    return None


def account_id(token: str | None) -> str:
    """Condensat de l'identité du compte (jamais le jeton lui-même) ; « anon » si illisible."""
    if not token:
        return "anon"
    try:
        from lex360.auth import decode_jwt_payload
        p = decode_jwt_payload(token)
        ident = f"{p.get('sub') or ''}|{p.get('accountUniqueId') or ''}"
    except Exception:
        return "anon"
    if ident == "|":
        return "anon"
    return hashlib.sha256(f"lex360-cache|{ident}".encode()).hexdigest()[:16]


_NOW_WINDOW_MS = 2 * DAY * 1000


def _now() -> float:
    """Horloge murale du cache (isolée pour les tests)."""
    return time.time()


def _normalize_body(path: str, body):
    if isinstance(body, dict) and path.startswith("/api/recherche/") and "to" in body:
        try:
            to = int(body["to"])
        except (TypeError, ValueError):
            return body
        # Horloge réelle (pas `_now`) : les appelants calculent `to` avec time.time().
        if abs(to - time.time() * 1000) < _NOW_WINDOW_MS:
            body = dict(body, to="now")
    return body


def make_key(account: str, method: str, path: str, params=None, body=None) -> str:
    """Clé SHA-256 : compte, méthode, chemin, paramètres triés, corps normalisé."""
    raw = json.dumps(
        [account, method.upper(), path, sorted((params or {}).items()),
         _normalize_body(path, body)],
        sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def records_complete(text: str) -> bool:
    """Flux SSE d'un document : vrai s'il contient bien le HTML (`<body`)."""
    return "<body" in (text or "")


# ── stockage ──

@dataclass
class Entry:
    text: str
    kind: str
    stored: float
    fresh: bool
    stale_ok: bool


_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
_conn_path: Path | None = None
_broken_until = 0.0  # après une défaillance inexpliquée : pas de cache pendant un moment
_BROKEN_PAUSE = 60.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    stored REAL NOT NULL,
    expires REAL NOT NULL,
    keep_until REAL NOT NULL,
    accessed REAL NOT NULL,
    size INTEGER NOT NULL,
    body BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_accessed ON entries(accessed);
CREATE INDEX IF NOT EXISTS entries_keep ON entries(keep_until);
CREATE TABLE IF NOT EXISTS stats (name TEXT PRIMARY KEY, value INTEGER NOT NULL);
"""

_ENTRY_OVERHEAD = 120  # octets comptés en plus du corps compressé (clé, colonnes, index)


def _secure_dir(d: Path) -> None:
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        if d.stat().st_mode & 0o077:
            os.chmod(d, 0o700)
    except OSError:
        pass


def _open(path: Path) -> sqlite3.Connection:
    _secure_dir(path.parent)
    # Crée le fichier en 0600 avant SQLite (les fichiers -wal et -shm héritent de ses droits).
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    os.close(fd)
    try:
        if path.stat().st_mode & 0o077:
            os.chmod(path, 0o600)
    except OSError:
        pass
    conn = sqlite3.connect(str(path), timeout=2.0, check_same_thread=False,
                           isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=2000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(_SCHEMA)
    except Exception:
        conn.close()
        raise
    return conn


def _remove_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        except OSError:
            pass


def _close_locked() -> None:
    global _conn, _conn_path
    if _conn is not None:
        try:
            _conn.close()
        except Exception:
            pass
    _conn = _conn_path = None


def _connection() -> sqlite3.Connection:
    """Connexion partagée (appelée sous `_lock`) ; recrée la base si elle est corrompue."""
    global _conn, _conn_path
    path = Path(CACHE_PATH)
    if _conn is not None and _conn_path == path:
        return _conn
    _close_locked()
    try:
        conn = _open(path)
    except sqlite3.DatabaseError as e:
        if not _is_corrupt(e):
            raise
        logger.debug("cache disque illisible (%s) : recréé", type(e).__name__)
        _remove_files(path)
        conn = _open(path)
    _conn, _conn_path = conn, path
    return conn


def _is_corrupt(e: BaseException) -> bool:
    msg = str(e).lower()
    return isinstance(e, sqlite3.DatabaseError) and (
        "malformed" in msg or "not a database" in msg or "corrupt" in msg
        or "file is encrypted" in msg)


def _run(fn, default=None):
    """Exécute fn(conn) sous verrou ; toute erreur → `default` (et base recréée si corrompue)."""
    global _broken_until
    if disabled() or time.monotonic() < _broken_until:
        return default
    with _lock:
        for attempt in (1, 2):
            try:
                return fn(_connection())
            except Exception as e:
                if attempt == 1 and _is_corrupt(e):
                    logger.debug("cache disque corrompu (%s) : recréé", type(e).__name__)
                    path = _conn_path or Path(CACHE_PATH)
                    _close_locked()
                    _remove_files(path)
                    continue
                if isinstance(e, sqlite3.OperationalError) and "locked" in str(e).lower():
                    logger.debug("cache disque occupé : ignoré pour cette requête")
                else:
                    logger.debug("cache disque indisponible (%s)", type(e).__name__)
                    _close_locked()
                    _broken_until = time.monotonic() + _BROKEN_PAUSE
                return default
    return default  # pragma: no cover


def _bump(conn: sqlite3.Connection, name: str) -> None:
    conn.execute("INSERT INTO stats(name, value) VALUES (?, 1) "
                 "ON CONFLICT(name) DO UPDATE SET value = value + 1", (name,))


def lookup(key: str) -> Entry | None:
    """Entrée fraîche ou périmée (encore conservée) ; None si absente ou en cas de souci."""
    def fn(conn):
        now = _now()
        row = conn.execute("SELECT kind, stored, expires, keep_until, body FROM entries "
                           "WHERE key = ?", (key,)).fetchone()
        if row is None or row[3] < now:
            _bump(conn, "miss")
            return None
        kind, stored, expires, _, blob = row
        text = zlib.decompress(blob).decode("utf-8")
        fresh = now < expires
        conn.execute("BEGIN")
        try:
            if fresh:
                conn.execute("UPDATE entries SET accessed = ? WHERE key = ?", (now, key))
                _bump(conn, "hit")
            else:
                _bump(conn, "expired")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        k = KINDS.get(kind)
        return Entry(text=text, kind=kind, stored=stored, fresh=fresh,
                     stale_ok=bool(k and k.stale_ok))
    return _run(fn)


def store(key: str, kind: str, text: str) -> bool:
    """Enregistre une réponse valide ; applique conservation et plafond. Ne lève jamais."""
    k = KINDS.get(kind)
    if k is None or not isinstance(text, str):
        return False

    def fn(conn):
        now = _now()
        blob = zlib.compress(text.encode("utf-8"), 6)
        size = len(blob) + _ENTRY_OVERHEAD
        limit = max_bytes()
        if size > limit // 4:
            return False  # une seule réponse ne doit pas vider le cache
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "INSERT OR REPLACE INTO entries(key, kind, stored, expires, keep_until, "
                "accessed, size, body) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (key, kind, now, now + k.ttl, now + max(k.keep, k.ttl), now, size, blob))
            _bump(conn, "store")
            conn.execute("DELETE FROM entries WHERE keep_until < ?", (now,))
            total = conn.execute("SELECT COALESCE(SUM(size), 0) FROM entries").fetchone()[0]
            if total > limit:
                _evict(conn, total, int(limit * 0.9), key)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return True
    return bool(_run(fn, False))


def _evict(conn: sqlite3.Connection, total: int, target: int, keep_key: str) -> None:
    """Supprime les entrées les moins récemment lues jusqu'à `target` octets."""
    victims = []
    for key, size in conn.execute("SELECT key, size FROM entries WHERE key != ? "
                                  "ORDER BY accessed ASC", (keep_key,)):
        if total <= target:
            break
        victims.append((key,))
        total -= size
    conn.executemany("DELETE FROM entries WHERE key = ?", victims)
    if victims:
        conn.execute("INSERT INTO stats(name, value) VALUES ('evicted', ?) "
                     "ON CONFLICT(name) DO UPDATE SET value = value + ?",
                     (len(victims), len(victims)))


def note_stale(entry: Entry) -> None:
    """Signale qu'une copie périmée a été servie (pour la note de l'outil en cours)."""
    _run(lambda conn: _bump(conn, "stale"))
    served = _stale_served.get()
    if served is not None:
        served.append(entry.stored)
    logger.warning("Lexis 360 indisponible : copie en cache servie (enregistrée le %s).",
                   datetime.fromtimestamp(entry.stored).strftime("%d/%m/%Y %H:%M"))


@contextlib.contextmanager
def track_stale():
    """Bloc d'un appel d'outil : produit la liste des dates des copies périmées servies."""
    served: list[float] = []
    token = _stale_served.set(served)
    try:
        yield served
    finally:
        _stale_served.reset(token)


def stale_note(served: list[float]) -> str:
    """Note française pour une réponse servie (en partie) depuis une copie périmée."""
    if not served:
        return ""
    day = datetime.fromtimestamp(min(served)).strftime("%d/%m/%Y")
    return (f"⚠️ Lexis 360 ne répond pas : version en cache du {day} "
            "(peut ne pas refléter les dernières modifications).")


# ── administration (CLI) ──

def stats() -> dict:
    """Statistiques sans réseau : entrées par type, taille, compteurs. Ne lève jamais."""
    path = Path(CACHE_PATH)
    out = {"path": str(path), "exists": path.exists(), "entries": 0, "bytes": 0,
           "file_bytes": 0, "by_kind": {}, "counters": {}, "disabled": disabled(),
           "max_bytes": max_bytes()}
    if not path.exists():
        return out
    for suffix in ("", "-wal"):
        try:
            out["file_bytes"] += Path(f"{path}{suffix}").stat().st_size
        except OSError:
            pass

    def fn(conn):
        now = _now()
        for kind, n, size, fresh in conn.execute(
                "SELECT kind, COUNT(*), COALESCE(SUM(size), 0), "
                "SUM(CASE WHEN expires > ? THEN 1 ELSE 0 END) FROM entries GROUP BY kind",
                (now,)):
            out["by_kind"][kind] = {"entries": n, "bytes": size, "fresh": fresh or 0}
            out["entries"] += n
            out["bytes"] += size
        out["counters"] = dict(conn.execute("SELECT name, value FROM stats"))
        return out

    # Lecture possible même avec LEX360_NO_CACHE : on contourne `disabled()`.
    try:
        with _lock:
            fn(_connection())
    except Exception as e:
        logger.debug("statistiques du cache illisibles (%s)", type(e).__name__)
    return out


def clear() -> int:
    """Vide le cache ; retourne le nombre d'entrées supprimées. Ne lève jamais.

    Vidage par DELETE + VACUUM plutôt que suppression du fichier : un autre processus
    (Claude Desktop) qui l'a ouvert continuerait sinon d'écrire dans un fichier supprimé.
    Fichier illisible : supprimé.
    """
    path = Path(CACHE_PATH)
    if not path.exists():
        return 0
    with _lock:
        try:
            conn = _connection()
            n = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
            conn.execute("DELETE FROM entries")
            conn.execute("DELETE FROM stats")
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            return n
        except Exception as e:
            logger.debug("cache vidé par suppression du fichier (%s)", type(e).__name__)
            _close_locked()
            _remove_files(path)
            return 0


def reset_state() -> None:
    """Ferme la connexion et oublie les pannes (tests, changement de chemin)."""
    global _broken_until
    with _lock:
        _close_locked()
        _broken_until = 0.0
