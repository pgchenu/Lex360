#!/usr/bin/env python3
"""Contrôle le contenu d'un bundle .mcpb par liste blanche.

Le bundle doit contenir exactement les fichiers suivis par git qui répondent à la liste
blanche, à l'identique : rien d'autre (tests, jetons, données locales, fichier ajouté ou
modifié pendant la construction), rien de moins (module du paquet oublié).

Usage : python scripts/check_bundle.py dist/lex360-X.Y.Z.mcpb [--source DOSSIER_GIT]
"""

import argparse
import json
import re
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

ALLOWED = re.compile(
    r"manifest\.json|pyproject\.toml|uv\.lock|logo\.png|LICENSE|README\.md|INSTALL\.md"
    r"|lex360/(?:\w+/)*\w+\.py"
    r"|lex360/data/[\w-]+\.json|lex360/data/guide\.md"
)
REQUIRED = (
    "manifest.json", "pyproject.toml", "uv.lock", "logo.png", "LICENSE", "README.md",
    "lex360/__init__.py", "lex360/data/codes.json",
)
# Fichier requis seulement si le module qui le lit existe : release.yml applique ce script,
# dans sa dernière version, aussi aux anciens tags republiés.
REQUIRED_BY = {"lex360/server/guide.py": "lex360/data/guide.md"}


def problems(bundle: Path, source: Path) -> list[str]:
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=source, check=True, stdout=subprocess.PIPE,
    ).stdout.decode().split("\0")
    expected = {name for name in tracked if ALLOWED.fullmatch(name)}
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    required = {*REQUIRED, manifest["server"]["entry_point"]}
    required |= {data for module, data in REQUIRED_BY.items() if module in expected}
    found = [f"fichier requis absent des sources : {n}" for n in sorted(required - expected)]

    with zipfile.ZipFile(bundle) as archive:
        entries = [info for info in archive.infolist() if not info.is_dir()]
        names = [info.filename for info in entries]
        found += [f"entrée en double : {n}" for n in sorted({n for n in names if names.count(n) > 1})]
        found += [f"hors liste blanche ou non suivi par git : {n}" for n in sorted(set(names) - expected)]
        found += [f"absent du bundle : {n}" for n in sorted(expected - set(names))]
        for info in entries:
            if stat.S_ISLNK(info.external_attr >> 16):
                found.append(f"lien symbolique : {info.filename}")
            elif info.filename in expected and archive.read(info) != (source / info.filename).read_bytes():
                found.append(f"contenu différent des sources : {info.filename}")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    found = problems(args.bundle, args.source)
    if found:
        print("\n".join(found), file=sys.stderr)
        sys.exit("Contenu du bundle refusé.")
    print(f"{args.bundle.name} : contenu conforme à la liste blanche.")


if __name__ == "__main__":
    main()
