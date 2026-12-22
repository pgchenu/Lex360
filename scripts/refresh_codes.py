"""Régénère la table des codes depuis Lexis 360 (libellés, identifiants d'arbre).

    LEX_TOKEN=eyJ... uv run python scripts/refresh_codes.py

Écrit `~/.lex360/codes.json`, prioritaire sur l'instantané livré `lex360/data/codes.json`
(~80 requêtes : 1 agrégat + 1 recherche par code). Pour mettre à jour l'instantané du
dépôt : voir docs/technique.md, « Rafraîchir la table des codes ».
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lex360 import settings  # noqa: E402
from lex360.client import Lex360Client  # noqa: E402
from lex360.exceptions import Lex360Error  # noqa: E402
from lex360.legis.search import F_CODES, hits, raw_search, search_body  # noqa: E402
from lex360.private_files import write_private  # noqa: E402

# Sans code, ou code sans contenu chez Lexis.
_IGNORED = ("", "NC_", "NC_CFORET")


def fetch_codes(client) -> list[dict]:
    """[{nc, label, count, toc}] : agrégat CODE, puis un résultat par code pour l'id d'arbre."""
    data = client.transport.post("/api/recherche//aggregate",
                                 search_body("", [F_CODES], size=0, aggregations=["CODE"]))
    buckets = next((agg.get("buckets", []) for agg in data if str(agg.get("key", "")).lower() == "code"), [])
    return [{"nc": b["code"], "label": b["key"], "count": b.get("count"), "toc": _tree_id(client, b["key"])}
            for b in buckets if b.get("key") and (b.get("code") or "") not in _IGNORED]


def _tree_id(client, label: str) -> str | None:
    try:
        found = hits(raw_search(client, "", [F_CODES, {"name": "code", "values": [label]}], size=1))
    except Lex360Error:
        return None
    return next(((h["source"].get("legislation") or {}).get("tocId") for h in found), None)


def main() -> int:
    with Lex360Client() as client:
        codes = fetch_codes(client)
    if not codes:
        print("Aucun code reçu de Lexis : table inchangée.", file=sys.stderr)
        return 1
    path = settings.USER_DIR / "codes.json"
    write_private(path, json.dumps(codes, ensure_ascii=False, indent=1))
    missing = [c["label"] for c in codes if not c["toc"]]
    print(f"{len(codes)} codes écrits dans {path}"
          + (f" ; sans identifiant d'arbre : {', '.join(missing)}" if missing else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
