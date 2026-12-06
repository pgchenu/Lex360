"""Cohérence des versions : pyproject.toml, manifest.json, lex360.__version__."""

import json
import tomllib
from pathlib import Path

import lex360

ROOT = Path(__file__).parent.parent


def test_versions_coherentes():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == pyproject["project"]["version"]
    assert lex360.__version__ == pyproject["project"]["version"]
