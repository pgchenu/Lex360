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
_tree_mem: OrderedDict[str, dict] = OrderedDict()
_tree_lock = threading.Lock()


def tree_dir() -> Path:
    return settings.USER_DIR / "cache"


def _tree_remember(toc: str, tree: dict) -> None:
    with _tree_lock:
        _tree_mem[toc] = tree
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
        cached = _tree_mem.get(toc)
        if cached is not None:
            _tree_mem.move_to_end(toc)
            return cached
    use_disk = not disk_cache.disabled()
    f = tree_dir() / f"tree_{toc}.json"
    if use_disk:
        try:
            if f.exists() and time.time() - f.stat().st_mtime < _TREE_TTL:
                # Arbre et dossier écrits en 0644/0755 par une version antérieure.
                restrict(f.parent, 0o700)
                restrict(f)
                tree = json.loads(f.read_text(encoding="utf-8"))
                _tree_remember(toc, tree)
                return tree
        except (OSError, ValueError):
            pass
    # Copie périmée servie pendant une panne : pas gardée, sinon elle passerait ensuite pour fraîche.
    stale_before = disk_cache.stale_count()
    tree = client.transport.get(f"/api/navigation/codes/{toc}")
    if isinstance(tree, dict) and tree.get("root") and disk_cache.stale_count() == stale_before:
        _tree_remember(toc, tree)
        if use_disk:
            # Dossier 0700, fichier 0600, remplacement atomique : un appel parallèle ne
            # lit jamais un JSON à moitié écrit.
            with contextlib.suppress(OSError):
                write_private(f, json.dumps(tree, ensure_ascii=False))
            _tree_prune()
    return tree if isinstance(tree, dict) else {}
