"""scripts/bump_version.py, et l'exemple « figer une version » de docs/agents-cli.md."""

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
GUIDE = "docs/agents-cli.md"
DOCS = (GUIDE, "INSTALL.md")
FILES = ("scripts/bump_version.py", "pyproject.toml", "manifest.json", "README.md", *DOCS)
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
URL = "github.com/pgchenu/Lex360"


def suffixes(name):
    """Ce qui suit l'adresse du dépôt dans chaque commande d'installation d'un guide."""
    return re.findall(rf"git\+https://{re.escape(URL)}([^\s\"'`]*)", (ROOT / name).read_text(encoding="utf-8"))


def test_installation_par_defaut_sans_version_et_exemple_sur_la_version_courante():
    assert set(suffixes("README.md")) == {""}
    guide = suffixes(GUIDE)
    assert set(guide) == {"", f"@v{VERSION}"}
    assert guide[0] == ""  # la première commande, celle qu'on copie, suit les mises à jour


@pytest.fixture
def depot(tmp_path):
    """Copie temporaire des fichiers que le script lit et écrit, plus le README."""
    for name in FILES:
        (tmp_path / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(ROOT / name, tmp_path / name)
    return tmp_path


def bump(depot, version):
    return subprocess.run(
        [sys.executable, str(depot / "scripts" / "bump_version.py"), version],
        capture_output=True, encoding="utf-8", env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def contents(depot):
    return {name: (depot / name).read_bytes() for name in FILES}


def test_les_versions_avancent_sauf_les_mentions_historiques(depot):
    historique = f"\nDepuis la 0.4.0, après la {VERSION} : Lex360 v{VERSION}, github.com/autre/projet@v{VERSION}\n"
    with (depot / GUIDE).open("ab") as guide:
        guide.write(historique.encode("utf-8"))
    before = contents(depot)

    result = bump(depot, "9.8.7")

    assert result.returncode == 0, result.stderr
    after = contents(depot)
    assert tomllib.loads(after["pyproject.toml"].decode("utf-8"))["project"]["version"] == "9.8.7"
    assert json.loads(after["manifest.json"].decode("utf-8"))["version"] == "9.8.7"
    old, new = f"{URL}@v{VERSION}".encode(), f"{URL}@v9.8.7".encode()
    for name in DOCS:  # rien d'autre ne change, fins de ligne comprises
        assert after[name] == before[name].replace(old, new), name
    assert f"{GUIDE} : {before[GUIDE].count(old)}\n" in result.stdout
    assert after[GUIDE].endswith(historique.encode("utf-8"))
    assert after["README.md"] == before["README.md"]


def test_guide_sans_adresse_versionnee(depot):
    guide = depot / GUIDE
    guide.write_bytes(guide.read_bytes().replace(f"{URL}@v{VERSION}".encode(), URL.encode()))
    before = contents(depot)

    result = bump(depot, "9.8.7")

    assert result.returncode != 0
    assert GUIDE in result.stderr
    assert contents(depot) == before
