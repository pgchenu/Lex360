"""Ce que le serveur déclare à un client MCP : outils, schémas, annotations, instructions, prompt.

Changement voulu d'un nom d'outil ou d'un paramètre : mettre à jour l'instantané, puis relire
son diff avant de le commiter.

    uv run pytest tests/test_20_mcp_contract.py --update-contract
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from lex360.notices import PREFIX
from tests.samples import FIXTURES

ROOT = Path(__file__).parent.parent
SNAPSHOT = FIXTURES / "mcp_contract.json"

# Limites documentées de Claude Code : au-delà, instructions et descriptions sont tronquées et
# un outil au nom trop long est refusé.
MAX_INSTRUCTIONS = 4096
MAX_DESCRIPTION = 4096
MAX_FULL_NAME = 128
SERVER_NAME = "lex360"  # clé du serveur dans la configuration du client


@pytest.fixture
def tools(mcp):
    return mcp.tools()


@pytest.fixture
def manifest():
    """manifest.json de l'extension Claude Desktop."""
    return json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))


# ──────────────────────────────────────────────
# Limites des clients
# ──────────────────────────────────────────────


def test_instructions_fit_the_client_limit(mcp):
    size = len(mcp.instructions())
    assert 0 < size <= MAX_INSTRUCTIONS, f"instructions du serveur : {size} caractères (max. {MAX_INSTRUCTIONS})"


def test_descriptions_fit_the_client_limit(tools):
    too_long = {name: len(t.description) for name, t in tools.items() if len(t.description) > MAX_DESCRIPTION}
    assert not too_long, f"descriptions de plus de {MAX_DESCRIPTION} caractères : {too_long}"


def test_full_tool_names_fit_the_client_limit(tools):
    names = [f"mcp__{SERVER_NAME}__{name}" for name in tools]
    too_long = {name: len(name) for name in names if len(name) > MAX_FULL_NAME}
    assert not too_long, f"noms complets de plus de {MAX_FULL_NAME} caractères : {too_long}"


# ──────────────────────────────────────────────
# Outils déclarés
# ──────────────────────────────────────────────


def test_names_and_input_schemas_match_the_snapshot(tools, request):
    """Un nom ou un paramètre qui change casse les habitudes et les réglages des clients."""
    current = {name: tool.inputSchema for name, tool in tools.items()}
    if request.config.getoption("--update-contract"):
        SNAPSHOT.write_text(json.dumps(current, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    hint = "changement voulu : relancer avec --update-contract"
    assert list(current) == list(expected), hint
    for name in expected:
        assert current[name] == expected[name], f"{name} — {hint}"


def test_manifest_lists_the_same_tools(tools, manifest):
    declared = {t["name"]: t["description"] for t in manifest["tools"]}
    assert set(declared) == set(tools)
    assert all(declared.values())


def test_annotations(tools):
    """Tout est en lecture seule, sauf `effacer_donnees_locales` (cache, journal)."""
    cleanup = "effacer_donnees_locales"
    for name, tool in tools.items():
        assert tool.title and tool.annotations.title == tool.title, name
        assert tool.annotations.readOnlyHint is (name != cleanup), name
        assert not tool.annotations.destructiveHint or name == cleanup
    assert len({t.title for t in tools.values()}) == len(tools)
    assert tools[cleanup].annotations.destructiveHint and tools[cleanup].annotations.idempotentHint
    local = {name for name, t in tools.items() if not t.annotations.openWorldHint}
    assert local == {"guide", "lister_codes", cleanup, "signaler_probleme"}


def test_descriptions_guide_the_agent(tools):
    for name, tool in tools.items():
        assert len(tool.description) > 40, name
    for name in ("lire_texte_legal", "plan_texte", "jurisprudence_citant", "doctrine_liee", "lister_codes"):
        assert "Exemples" in tools[name].description, name
    deprecated = tools["lire_article_code"].description
    assert "DÉPRÉCIÉ" in deprecated and "lire_texte_legal" in deprecated
    assert "explicitement" in tools["effacer_donnees_locales"].description
    report = tools["signaler_probleme"].description
    assert "JAMAIS" in report and "confidentiel" in report and "rien n'est envoyé" in report


# ──────────────────────────────────────────────
# Instructions et prompt
# ──────────────────────────────────────────────


def test_instructions_state_the_rules(mcp):
    instructions = mcp.instructions()
    for rule in ("JurisClasseur", "question de fond", "source principale", "OpenLégi", "`diagnostic`",
                 "signaler_probleme", f"« {PREFIX} … »", "dites-le clairement à l'utilisateur"):
        assert rule in instructions, rule
    assert instructions.index(PREFIX) < 400  # au début : le client peut tronquer la fin


def test_guide_prompt(mcp):
    assert [p.name for p in mcp.run(mcp.session.list_prompts).prompts] == ["guide_lexis360"]
    text = mcp.prompt("guide_lexis360")
    for needle in ("lire_doctrine", "EN_", "JurisClasseur d'abord", "LEX_TOKEN", "halluciner", "`diagnostic`"):
        assert needle in text, needle
    # Question de fond : JurisClasseur, textes en vigueur, jurisprudence, puis revues.
    method = text[text.index("## Méthode de recherche"):text.index("## Outils disponibles")]
    steps = [method.index(s) for s in ("**JurisClasseur.**", "**Droit positif.**", "**Jurisprudence.**",
                                       "**Reste de la doctrine.**")]
    assert steps == sorted(steps)
    targeted = method[method.index("article précis"):]
    assert targeted.index("doctrine_liee") < targeted.index("jurisprudence_citant")


# ──────────────────────────────────────────────
# Extension Claude Desktop et serveur stdio
# ──────────────────────────────────────────────


def test_manifest_does_not_install_the_dev_group(manifest):
    """`uv run` installe sinon le groupe `dev` (pytest…) chez l'utilisateur de l'extension."""
    args = manifest["server"]["mcp_config"]["args"]
    assert args[:2] == ["run", "--no-dev"] and args[-1] == "lex360-mcp"


def test_manifest_switches_map_to_opt_outs(manifest, monkeypatch):
    """Interrupteurs booléens de user_config → variables LEX360_NO_*, actifs par défaut.

    Claude Desktop remplace un booléen par la chaîne « true » / « false » : « false »
    (valeur par défaut) doit laisser la fonction active.
    """
    from lex360 import disk_cache, request_log, update_check

    env, config = manifest["server"]["mcp_config"]["env"], manifest["user_config"]
    switches = {"no_cache": disk_cache, "no_request_log": request_log, "no_update_check": update_check}
    for key, module in switches.items():
        assert config[key]["type"] == "boolean" and config[key]["default"] is False
        assert env[module.ENV_DISABLE] == f"${{user_config.{key}}}"
        monkeypatch.setenv(module.ENV_DISABLE, "false")
        assert not module.disabled(), key
        monkeypatch.setenv(module.ENV_DISABLE, "true")
        assert module.disabled(), key


def test_stdio_server_without_token(tools, tmp_path):
    """Le vrai processus (commande `lex360-mcp`) démarre sans jeton, déclare les mêmes outils et
    explique le jeton manquant. Dossier personnel temporaire : ni jeton ni cache réels."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = {k: v for k, v in os.environ.items() if k != "LEX_TOKEN"}
    env |= {"HOME": str(tmp_path), "USERPROFILE": str(tmp_path), "LEX360_NO_UPDATE_CHECK": "1"}
    params = StdioServerParameters(command=sys.executable, env=env,
                                   args=["-c", "from lex360.mcp_server import main; main()"])

    async def run():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listed = [t.name for t in (await session.list_tools()).tools]
            answer = await session.call_tool("lire_decision", {"doc_id": "JP_X"})
            return listed, answer.content[0].text

    names, out = asyncio.run(asyncio.wait_for(run(), 60))
    assert names == list(tools)
    assert out.startswith("❌") and "LEX_TOKEN" in out
