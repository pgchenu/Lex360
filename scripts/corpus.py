"""Corpus local de non-régression de la conversion HTML → Markdown/texte.

Le corpus est constitué de réponses brutes de Lexis 360 (flux SSE `records`), gardées
**hors du dépôt** : le contenu de Lexis est protégé et réservé à l'abonné ; seul le code
des tests est versionné (`tests/test_17_corpus.py`, ignorés quand le corpus est absent).

Emplacement : `LEX360_CORPUS_DIR`, sinon `~/.lex360/corpus/` (dossier 0700, fichiers 0600).
Un fichier par document : `<doc_id>.sse`.

    uv run python scripts/corpus.py build --from-cache   # depuis ~/.lex360/cache.sqlite3, sans réseau
    uv run python scripts/corpus.py build --search       # ~20 documents variés (~35 requêtes)
    uv run python scripts/corpus.py build EN_KEJC-238100_0KR8 JP_KODCASS-0519779_0KRH
    uv run python scripts/corpus.py list
    uv run pytest -m corpus                               # tests sur le corpus

`--search` et les identifiants demandent un jeton (LEX_TOKEN ou ~/.lex360/token.json) et
passent par le cache disque comme les outils MCP ; un document déjà présent n'est pas
redemandé.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from lex360.private_files import secure_dir, write_private  # noqa: E402

# Sert aussi de nom de fichier : lettres, chiffres, « - » et « _ » seulement.
DOC_ID_RE = re.compile(r"^[A-Z]{2}_[A-Za-z0-9_-]+$")
_SSE_ID_RE = re.compile(r"^id: (\S+)")

# Requêtes de constitution : variété de collections JurisClasseur, de juridictions, de
# revues, de fiches pratiques et d'articles de code annotés. (requête, typeDoc, nombre gardé)
SEARCH_PLAN: list[tuple[str, str, int]] = [
    ("responsabilité du fait des produits défectueux", "DOCTRINE", 1),
    ("bail commercial renouvellement indemnité d'éviction", "DOCTRINE", 1),
    ("licenciement pour motif économique", "DOCTRINE", 1),
    ("divorce prestation compensatoire", "DOCTRINE", 1),
    ("société par actions simplifiée", "DOCTRINE", 1),
    ("marchés publics", "DOCTRINE", 1),
    ("impôt sur le revenu plus-values", "DOCTRINE", 1),
    ("garde à vue", "DOCTRINE", 1),
    ("permis de construire", "DOCTRINE", 1),
    ("réserve héréditaire", "DOCTRINE", 1),
    ("devoir de vigilance", "REVUES", 2),
    ("clause abusive", "REVUES", 1),
    ("licenciement sans cause réelle et sérieuse barème", "JURISPRUDENCE", 2),
    ("responsabilité administrative hôpital", "JURISPRUDENCE", 1),
    ("rupture conventionnelle", "FICHES_PRATIQUES", 2),
    ("1240 code civil", "CODES", 1),
    ("L. 1235-3 code du travail", "CODES", 1),
]


def corpus_dir() -> Path:
    env = os.environ.get("LEX360_CORPUS_DIR", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".lex360" / "corpus"


def present(d: Path) -> set[str]:
    return {p.stem for p in d.glob("*.sse")} if d.is_dir() else set()


def save(d: Path, doc_id: str, raw: str) -> None:
    if not DOC_ID_RE.match(doc_id):
        raise ValueError(f"identifiant inattendu : {doc_id!r}")
    write_private(d / f"{doc_id}.sse", raw)


def from_cache(d: Path) -> int:
    """Copie les flux `records` complets du cache disque local (aucune requête réseau)."""
    path = Path.home() / ".lex360" / "cache.sqlite3"
    if not path.exists():
        print(f"pas de cache disque ({path})")
        return 0
    have = present(d)
    n = 0
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for (body,) in conn.execute("SELECT body FROM entries WHERE kind IN ('decision', 'doctrine', 'legis')"):
            text = zlib.decompress(body).decode("utf-8", "replace")
            m = _SSE_ID_RE.match(text)
            if not m or "<body" not in text or "DOCVIEW" not in text[:200]:
                continue  # métadonnées JSON, recherches, réponses incomplètes
            doc_id = m.group(1)
            if doc_id in have or not DOC_ID_RE.match(doc_id):
                continue
            save(d, doc_id, text)
            have.add(doc_id)
            n += 1
    finally:
        conn.close()
    return n


def _client():
    from lex360.client import Lex360Client

    c = Lex360Client()
    c.start()
    return c


def fetch(d: Path, doc_ids: list[str]) -> int:
    have = present(d)
    todo = [i for i in doc_ids if i not in have]
    if not todo:
        return 0
    c = _client()
    n = 0
    try:
        for doc_id in todo:
            raw = c.transport.get_text(f"/api/document/records/{doc_id}")
            if "<body" not in raw:
                print(f"  {doc_id} : réponse sans contenu, ignoré")
                continue
            save(d, doc_id, raw)
            n += 1
            print(f"  {doc_id}")
    finally:
        c.close()
    return n


def search_ids(have: set[str]) -> list[str]:
    """Identifiants choisis par SEARCH_PLAN (une collection d'encyclopédie au plus une fois)."""
    c = _client()
    chosen: list[str] = []
    collections: set[str] = set()
    try:
        for query, type_doc, keep in SEARCH_PLAN:
            resp = c.search(query, filters=[{"name": "typeDoc", "values": [type_doc]}], size=8)
            kept = 0
            for hit in resp.data.hits:
                if kept >= keep:
                    break
                if hit.id in have or hit.id in chosen or not DOC_ID_RE.match(hit.id):
                    continue
                coll = (hit.source.encyclo or {}).get("codePublicationLabel") or ""
                if type_doc == "DOCTRINE" and coll and coll in collections:
                    continue
                collections.add(coll)
                chosen.append(hit.id)
                kept += 1
    finally:
        c.close()
    return chosen


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="constituer ou compléter le corpus")
    b.add_argument("ids", nargs="*", help="identifiants Lexis (doc_id) à ajouter")
    b.add_argument("--from-cache", action="store_true", help="copier les documents du cache disque local")
    b.add_argument("--search", action="store_true", help="choisir ~20 documents variés par recherche")
    sub.add_parser("list", help="lister le corpus")
    args = ap.parse_args(argv)

    d = corpus_dir()
    if args.cmd == "list":
        for name in sorted(present(d)):
            size = (d / f"{name}.sse").stat().st_size
            print(f"{name}\t{size // 1024} Ko")
        print(f"{len(present(d))} document(s) dans {d}")
        return 0

    secure_dir(d)
    total = 0
    if args.from_cache:
        n = from_cache(d)
        print(f"{n} document(s) copiés du cache disque")
        total += n
    ids = list(args.ids)
    if args.search:
        found = search_ids(present(d))
        print(f"{len(found)} document(s) choisis par recherche")
        ids += found
    if ids:
        n = fetch(d, ids)
        print(f"{n} document(s) téléchargés")
        total += n
    print(f"corpus : {len(present(d))} document(s) dans {d}")
    return 0 if total or present(d) else 1


if __name__ == "__main__":
    raise SystemExit(main())
