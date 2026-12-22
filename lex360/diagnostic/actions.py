"""Points d'entrée du diagnostic : collecte, rapport complet, vidage du cache et du journal."""

from __future__ import annotations

import time

from lex360 import disk_cache, request_log
from lex360.diagnostic.connection_test import probe
from lex360.diagnostic.facts import (
    cert_info,
    environment,
    log_info,
    settings_info,
    token_info,
    update_info,
)
from lex360.diagnostic.findings import interpret
from lex360.diagnostic.labels import home
from lex360.diagnostic.report import render
from lex360.wording import counted

_last_probe: tuple[float, dict] | None = None  # dernier test de connexion (heure, résultat)


def collect(*, network: bool = True, in_flight: tuple[int, int] | None = None,
            started: float | None = None, now: float | None = None,
            reuse_probe: float = 0.0) -> dict:
    """Toutes les données du diagnostic (structurées, sans secret). Ne lève pas.

    `reuse_probe` : sans test réseau, reprend le dernier test de ce processus s'il date de
    moins de `reuse_probe` secondes (rapport d'incident rapide après un diagnostic).
    """
    global _last_probe

    now = time.time() if now is None else now
    tok, token = token_info(now)
    usable = token if tok["state"] in ("valid", "expiring") else None
    pr = None
    if network:
        pr = probe(usable)
        _last_probe = (now, pr)
    elif reuse_probe and _last_probe and 0 <= now - _last_probe[0] < reuse_probe:
        pr = dict(_last_probe[1], done_at=_last_probe[0])
    data = {
        "now": now,
        "env": environment(),
        "update": update_info(),
        "cert": cert_info(),
        "token": tok,
        "probe": pr,
        "log": log_info(now),
        "cache": disk_cache.stats(),
        "settings": settings_info(),
        "in_flight": in_flight,
        "started": started,
    }
    data["findings"] = interpret(data)
    return data


def run(*, network: bool = True, in_flight=None, started=None, reuse_probe: float = 0.0) -> str:
    """Collecte et rendu (point d'entrée commun de l'outil MCP, de la CLI et du rapport
    d'incident)."""
    return render(collect(network=network, in_flight=in_flight, started=started,
                          reuse_probe=reuse_probe))


def maintenance(*, vider_cache: bool = False, effacer_journal: bool = False) -> str:
    """Actions destructives explicites : vider le cache, effacer le journal."""
    lines = []
    if effacer_journal:
        n = request_log.clear()
        lines.append(f"Journal effacé : {counted(n, 'entrée supprimée')} ({home(request_log.LOG_PATH)}).")
    if vider_cache:
        from lex360.legis.fetch import clear_html_cache
        from lex360.legis.tree import clear_tree_cache, tree_dir

        removed = disk_cache.clear()
        lines.append("❌ Cache non vidé : un autre programme l'utilise. Réessayez dans un instant."
                     if removed is None else
                     f"Cache vidé : {counted(removed, 'entrée supprimée')} ({home(disk_cache.CACHE_PATH)}).")
        clear_html_cache()
        t = clear_tree_cache()
        if t:
            lines.append(f"Arbres de codes supprimés : {counted(t, 'fichier')} ({home(tree_dir())}).")
    return "\n".join(lines)
