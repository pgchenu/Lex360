#!/usr/bin/env python3
"""Épingle les dépendances d'exécution de pyproject.toml sur les versions de uv.lock.

`uvx`, `uv tool install` et `pip` ignorent uv.lock : seules les métadonnées du paquet
(`[project] dependencies`) leur imposent des versions. Toute la fermeture des dépendances
d'exécution y est donc épinglée en `==`, directes et transitives. Les plages acceptées pour
les dépendances directes sont dans `[tool.lex360] direct-dependencies`.

Usage :
  python scripts/pin_deps.py          # vérifie que les épingles et uv.lock concordent (CI)
  python scripts/pin_deps.py write    # après une modification de [tool.lex360] : relocke
                                      # sans rien monter de version, puis réécrit les épingles
  python scripts/pin_deps.py write --upgrade --exclude-newer AAAA-MM-JJ
                                      # montée de versions (date d'il y a 7 jours)
  python scripts/pin_deps.py write --upgrade-package NOM
"""

import argparse
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = ROOT / "pyproject.toml"
LOCK = ROOT / "uv.lock"
PROJECT = "lex360"
# Seul `[project]` a une clé `dependencies` en début de ligne.
BLOCK = re.compile(r"^dependencies = \[\n(?:.*\n)*?\]\n", re.M)
PIN = re.compile(r"^\s*([A-Za-z0-9._-]+)\s*==\s*([^\s;,*]+)\s*(?:;\s*(.+?))?\s*$")
NAME = re.compile(r"^\s*([A-Za-z0-9._-]+)")


def norm(name: str) -> str:
    """Nom de paquet normalisé (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def raw_name(requirement: str) -> str:
    """Nom tel qu'écrit dans la dépendance."""
    match = NAME.match(requirement)
    if not match:
        sys.exit(f"Dépendance illisible : {requirement!r}")
    return match.group(1)


def name_of(requirement: str) -> str:
    return norm(raw_name(requirement))


def canonical(requirement: str) -> str | None:
    """`nom==version ; marqueur` sous forme comparable, None si ce n'est pas une épingle."""
    match = PIN.match(requirement)
    if not match:
        return None
    name, version, marker = match.groups()
    return f"{norm(name)}=={version}" + (f" ; {marker}" if marker else "")


def uv(*args: str, capture: bool = False) -> str:
    result = subprocess.run(
        ["uv", *args], cwd=ROOT, check=True, text=True,
        stdout=subprocess.PIPE if capture else None,
    )
    return result.stdout if capture else ""


def export() -> list[str]:
    """Fermeture des dépendances d'exécution telle que uv.lock la verrouille."""
    out = uv(
        "export", "--frozen", "--no-dev", "--no-emit-project",
        "--no-hashes", "--no-annotate", "--no-header", capture=True,
    )
    return [line.strip() for line in out.splitlines() if line.strip() and not line.startswith("#")]


def load_pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))


def reachable(roots: set[str]) -> set[str]:
    """Noms atteignables depuis les dépendances directes dans le graphe de uv.lock."""
    graph: dict[str, set[str]] = {}
    for package in tomllib.loads(LOCK.read_text(encoding="utf-8"))["package"]:
        if norm(package["name"]) == PROJECT:
            continue
        deps = list(package.get("dependencies", []))
        for extra in package.get("optional-dependencies", {}).values():
            deps.extend(extra)
        graph.setdefault(norm(package["name"]), set()).update(norm(d["name"]) for d in deps)
    seen: set[str] = set()
    todo = list(roots)
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo.extend(graph.get(name, ()))
    return seen


def problems() -> list[str]:
    data = load_pyproject()
    declared = data["project"]["dependencies"]
    direct = data["tool"]["lex360"]["direct-dependencies"]
    found = []

    pins: dict[str, str] = {}
    for requirement in declared:
        pin = canonical(requirement)
        if pin is None:
            found.append(f"[project] dependencies : pas épinglée en == : {requirement!r}")
        else:
            pins[pin] = requirement
    locked = {canonical(requirement) or requirement for requirement in export()}
    found += [f"dans uv.lock mais pas dans pyproject.toml : {p}" for p in sorted(locked - set(pins))]
    found += [f"dans pyproject.toml mais pas dans uv.lock : {p}" for p in sorted(set(pins) - locked)]

    pinned_names = {name_of(requirement) for requirement in declared}
    direct_names = {name_of(requirement) for requirement in direct}
    found += [f"dépendance directe non épinglée : {n}" for n in sorted(direct_names - pinned_names)]
    found += [
        f"épingle orpheline (aucune dépendance directe n'en a besoin) : {n}"
        for n in sorted(pinned_names - reachable(direct_names))
    ]
    # Une plage « == » (curl_cffi) ne doit pas pouvoir être contournée dans la liste épinglée.
    for requirement in direct:
        pin = canonical(requirement)
        if pin is not None and pin not in pins:
            found.append(f"[tool.lex360] impose {requirement!r}, absent de [project] dependencies")

    for requirement in data["build-system"]["requires"]:
        if canonical(requirement) is None:
            found.append(f"[build-system] requires : pas épinglée en == : {requirement!r}")
    return found


def set_dependencies(groups: list[tuple[str, list[str]]]) -> None:
    lines = ["dependencies = ["]
    for comment, requirements in groups:
        lines.append(f"    # {comment}")
        lines += [f'    "{requirement}",' for requirement in requirements]
    lines.append("]")
    text = PYPROJECT.read_text(encoding="utf-8")
    new, count = BLOCK.subn(lambda _: "\n".join(lines) + "\n", text)
    if count != 1:
        sys.exit("Bloc « dependencies = [ » introuvable (ou ambigu) dans pyproject.toml")
    PYPROJECT.write_text(new, encoding="utf-8", newline="\n")


def write(lock_args: list[str]) -> None:
    direct = load_pyproject()["tool"]["lex360"]["direct-dependencies"]
    spelling = {name_of(r): raw_name(r) for r in direct}
    backup = {path: path.read_bytes() for path in (PYPROJECT, LOCK)}
    done = False
    try:
        # 1. Plages, pour que uv puisse résoudre ; uv garde les versions verrouillées.
        set_dependencies([("Plages, le temps de la résolution", direct)])
        uv("lock", *lock_args)
        resolved = export()
        # 2. Épingles, puis dernier `uv lock` : métadonnées du verrou à jour (et sans
        #    l'option exclude-newer, qui ferait échouer `uv run --locked`).
        pinned: list[str] = []
        transitive: list[str] = []
        for requirement in resolved:
            name = name_of(requirement)
            if name in spelling:
                pinned.append(NAME.sub(spelling[name], requirement, count=1))
            else:
                transitive.append(requirement)
        set_dependencies([("Directes", pinned), ("Transitives", transitive)])
        uv("lock")
        if export() != resolved:
            sys.exit("Les versions ont changé au second `uv lock` : rien n'a été modifié.")
        done = True
    finally:
        if not done:
            for path, content in backup.items():
                path.write_bytes(content)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", nargs="?", choices=["check", "write"], default="check")
    parser.add_argument("--upgrade", action="store_true", help="monte toutes les versions")
    parser.add_argument("--upgrade-package", action="append", default=[], metavar="NOM")
    parser.add_argument("--exclude-newer", metavar="DATE", help="ignore les versions publiées après")
    args = parser.parse_args()

    lock_args = ["--upgrade"] if args.upgrade else []
    for name in args.upgrade_package:
        lock_args += ["--upgrade-package", name]
    if args.exclude_newer:
        lock_args += ["--exclude-newer", args.exclude_newer]
    if args.command == "check" and lock_args:
        parser.error("les options de montée de version vont avec `write`")

    if args.command == "write":
        write(lock_args)
    found = problems()
    if found:
        print("\n".join(found), file=sys.stderr)
        sys.exit("Épingles incohérentes : lancez `python scripts/pin_deps.py write`.")
    print("Épingles de pyproject.toml conformes à uv.lock.")


if __name__ == "__main__":
    main()
