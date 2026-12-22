"""Arbre complet d'un code : cache mémoire et fichiers `~/.lex360/cache/tree_*.json`."""

from __future__ import annotations

import contextlib
import json
import threading
import time
from collections import OrderedDict
from pathlib import Path

from lex360 import disk_cache, settings
from lex360.private_files import restrict, write_private

_TREE_TTL = 7 * 86400
_TREE_MEM_MAX = 8  # arbres gardés en mémoire (~2 à 4 Mo chacun une fois chargés)
_TREE_FILES_MAX = 20  # fichiers tree_*.json gardés sur disque (~0,4 Mo chacun)
_tree_mem: OrderedDict[str, tuple[float, dict]] = OrderedDict()  # LRU : code → (heure du chargement, arbre)
_tree_lock = threading.Lock()


def tree_dir() -> Path:
    return settings.USER_DIR / "cache"


def _now() -> float:  # isolée pour les tests
    return time.time()


def _tree_remember(toc: str, tree: dict, loaded: float) -> None:
    with _tree_lock:
        _tree_mem[toc] = (loaded, tree)
        _tree_mem.move_to_end(toc)
        while len(_tree_mem) > _TREE_MEM_MAX:
            _tree_mem.popitem(last=False)


def _tree_files() -> list[Path]:
    try:
        return list(tree_dir().glob("tree_*.json"))
    except OSError:
        return []


def clear_tree_cache() -> int:
    """Supprime les arbres de codes (mémoire et fichiers) ; nombre de fichiers supprimés."""
    with _tree_lock:
        _tree_mem.clear()
    n = 0
    for p in _tree_files():
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n


def _tree_prune() -> None:
    """Ne garde que les _TREE_FILES_MAX fichiers les plus récents."""
    dated = []
    for p in _tree_files():
        with contextlib.suppress(OSError):
            dated.append((p.stat().st_mtime, p))
    dated.sort(reverse=True)
    for _, p in dated[_TREE_FILES_MAX:]:
        with contextlib.suppress(OSError):
            p.unlink()


def code_tree(client, toc: str) -> dict:
    """Arbre complet d'un code (1 appel, ~0,4 Mo ; cache mémoire LRU + disque 7 j). Jamais envoyé tel quel au LLM.

    Avec LEX360_NO_CACHE, aucun fichier n'est lu ni écrit (seule la mémoire du processus).
    """
    with _tree_lock:
        loaded, cached = _tree_mem.get(toc, (0.0, {}))
        if cached and _now() - loaded < _TREE_TTL:
            _tree_mem.move_to_end(toc)
            return cached
    f = tree_dir() / f"tree_{toc}.json"
    saved = None if disk_cache.disabled() else _read_tree_file(f)
    if saved is not None:
        loaded, tree = saved
        _tree_remember(toc, tree, loaded)
        return tree
    stale_before = disk_cache.stale_count()
    tree = client.transport.get(f"/api/navigation/codes/{toc}")
    if not isinstance(tree, dict):
        return {}
    # Copie périmée servie pendant une panne de Lexis : pas gardée, elle passerait pour neuve 7 jours.
    if tree.get("root") and disk_cache.stale_count() == stale_before:
        _tree_remember(toc, tree, _now())
        if not disk_cache.disabled():
            # Dossier 0700, fichier 0600, remplacement atomique : un appel parallèle ne
            # lit jamais un JSON à moitié écrit.
            with contextlib.suppress(OSError):
                write_private(f, json.dumps(tree, ensure_ascii=False))
            _tree_prune()
    return tree


def _read_tree_file(f: Path) -> tuple[float, dict] | None:
    """(date, arbre) d'un fichier de moins de 7 jours ; None s'il est absent, vieux ou illisible."""
    try:
        saved = f.stat().st_mtime
        if _now() - saved >= _TREE_TTL:
            return None
        # Arbre et dossier écrits en 0644/0755 par une version antérieure.
        restrict(f.parent, 0o700)
        restrict(f)
        tree = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return (saved, tree) if isinstance(tree, dict) and tree.get("root") else None
