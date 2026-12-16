#!/usr/bin/env python3
"""Met à jour la version dans pyproject.toml et manifest.json.

Usage : python scripts/bump_version.py 0.4.0
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def _sub(path: Path, pattern: str, repl: str) -> None:
    text = path.read_text(encoding="utf-8")
    new, n = re.subn(pattern, repl, text, count=1, flags=re.M)
    if n != 1:
        sys.exit(f"Version introuvable dans {path}")
    path.write_text(new, encoding="utf-8")


def main() -> None:
    if len(sys.argv) != 2 or not SEMVER.match(sys.argv[1]):
        sys.exit("Usage : bump_version.py X.Y.Z")
    v = sys.argv[1]
    _sub(ROOT / "pyproject.toml", r'^(version\s*=\s*)"[^"]*"', rf'\g<1>"{v}"')
    _sub(ROOT / "manifest.json", r'^(\s*"version"\s*:\s*)"[^"]*"', rf'\g<1>"{v}"')
    print(f"Version portée à {v} dans pyproject.toml et manifest.json.\n")
    print("Étapes suivantes :")
    print("  uv lock")
    print("  uvx uv@0.9.7 lock --check   # uv embarqué par Claude Desktop")
    print(f"  git commit -am 'version {v}'")
    print(f"  git tag v{v}")
    print("  git push --follow-tags      # le tag déclenche .github/workflows/release.yml")


if __name__ == "__main__":
    main()
