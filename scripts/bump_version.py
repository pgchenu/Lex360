#!/usr/bin/env python3
"""Met à jour la version partout où une publication la fait avancer.

- pyproject.toml et manifest.json ;
- l'exemple « figer une version » des guides : chaque `github.com/pgchenu/Lex360@vX.Y.Z`
  de docs/agents-cli.md (au moins un est exigé) et d'INSTALL.md.

Les commandes d'installation sans version et les autres mentions de version (« après la
0.5.1 »…) ne sont pas touchées. Rien n'est écrit si une version attendue est introuvable.

Usage : python scripts/bump_version.py 0.4.0
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
PROJECT_FILES = {
    "pyproject.toml": re.compile(r'^(version\s*=\s*")[^"]*', re.M),
    "manifest.json": re.compile(r'^(\s*"version"\s*:\s*")[^"]*', re.M),
}
GUIDE = "docs/agents-cli.md"  # porte l'exemple « figer une version »
DOCS = (GUIDE, "INSTALL.md")
INSTALL_URL = re.compile(r"(github\.com/pgchenu/Lex360@v)\d+\.\d+\.\d+(?![\w-]|\.\d)")


def _read(name: str) -> str:
    # En octets : les fins de ligne sont conservées, y compris sous Windows.
    return (ROOT / name).read_bytes().decode("utf-8")


def _changes(v: str) -> list[tuple[str, str, int]]:
    """(fichier, nouveau contenu, nombre de remplacements), sans rien écrire."""
    changes = []
    for name, pattern in PROJECT_FILES.items():
        text, n = pattern.subn(rf"\g<1>{v}", _read(name), count=1)
        if n != 1:
            sys.exit(f"Version introuvable dans {name}. Aucun fichier modifié.")
        changes.append((name, text, n))
    for name in DOCS:
        if name != GUIDE and not (ROOT / name).is_file():
            continue
        text, n = INSTALL_URL.subn(rf"\g<1>{v}", _read(name))
        if n == 0 and name == GUIDE:
            sys.exit(
                f"{GUIDE} : aucune adresse « github.com/pgchenu/Lex360@vX.Y.Z » "
                "(exemple « figer une version »). Aucun fichier modifié."
            )
        if n:
            changes.append((name, text, n))
    return changes


def main() -> None:
    if len(sys.argv) != 2 or not SEMVER.match(sys.argv[1]):
        sys.exit("Usage : bump_version.py X.Y.Z")
    v = sys.argv[1]
    changes = _changes(v)
    for name, text, _ in changes:
        (ROOT / name).write_bytes(text.encode("utf-8"))
    print(f"Version portée à {v}. Remplacements par fichier :")
    for name, _, n in changes:
        print(f"  {name} : {n}")
    print("\nÉtapes suivantes (main est protégée : la version passe par une pull request) :")
    print("  uv lock")
    print("  uvx uv@0.9.7 lock --check   # uv embarqué par Claude Desktop")
    print(f"  git switch -c release/v{v}   # si vous êtes sur main")
    print(f"  git commit -am 'version {v}'")
    print("  git push -u origin HEAD")
    print("  gh pr create --base main --fill")
    print("Puis, dès la fusion (l'exemple « figer une version » désigne déjà ce tag) :")
    print("  git switch main && git pull --ff-only")
    print(f"  git tag v{v}")
    print(f"  git push origin v{v}      # le tag déclenche .github/workflows/release.yml")


if __name__ == "__main__":
    main()
