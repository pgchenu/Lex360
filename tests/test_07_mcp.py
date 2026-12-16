"""Tests du serveur MCP Lexis 360 : déclaration des outils, guide, formatage (hors réseau), puis stdio réel."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from lex360 import mcp_server
from lex360.mcp_server import mcp
from tests.conftest import FIXTURES, sse_stream, stub_client

ROOT = Path(__file__).parent.parent
TOOLS = mcp._tool_manager._tools

EXPECTED_TOOLS = {
    "guide", "rechercher", "rechercher_decision", "lire_doctrine", "lire_decision",
    "metadata_document", "liens_document", "frise_chronologique", "table_des_matieres",
    "lire_article_code", "lire_texte", "lire_texte_legal", "plan_texte",
    "jurisprudence_citant", "doctrine_liee", "lister_codes", "diagnostic", "signaler_probleme",
}


# ──────────────────────────────────────────────
# Déclaration des outils
# ──────────────────────────────────────────────


class TestToolDeclarations:

    def test_registered_tools_match_spec_and_manifest(self):
        """Liste attendue (arborescence_code a disparu) = outils enregistrés = manifest.json de Claude Desktop."""
        assert set(TOOLS) == EXPECTED_TOOLS
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        assert {t["name"] for t in manifest["tools"]} == set(TOOLS)
        assert all(t["description"] for t in manifest["tools"])

    def test_manifest_switches_map_to_opt_outs(self, monkeypatch):
        """Interrupteurs booléens de user_config → variables LEX360_NO_*, actifs par défaut.

        Claude Desktop remplace un booléen par la chaîne « true » / « false » : « false »
        (valeur par défaut) doit laisser la fonction active.
        """
        from lex360 import disk_cache, request_log, update_check
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        env, config = manifest["server"]["mcp_config"]["env"], manifest["user_config"]
        switches = {"no_cache": disk_cache, "no_request_log": request_log,
                    "no_update_check": update_check}
        for key, module in switches.items():
            assert config[key]["type"] == "boolean" and config[key]["default"] is False
            assert env[module.ENV_DISABLE] == f"${{user_config.{key}}}"
            monkeypatch.setenv(module.ENV_DISABLE, "false")
            assert not module.disabled(), key
            monkeypatch.setenv(module.ENV_DISABLE, "true")
            assert module.disabled(), key

    def test_descriptions_and_examples(self):
        for name, tool in TOOLS.items():
            assert len(tool.description) > 40, name
        for name in ("lire_texte_legal", "plan_texte", "jurisprudence_citant", "doctrine_liee", "lister_codes"):
            assert "Exemples" in TOOLS[name].description, name

    def test_legislation_tools_take_structured_optional_fields(self):
        for name in ("lire_texte_legal", "jurisprudence_citant", "doctrine_liee"):
            schema = TOOLS[name].parameters
            assert not schema.get("required"), name  # aucun champ obligatoire
            for field in ("code", "nature", "numero", "article", "nor", "id"):
                assert field in schema["properties"], (name, field)
        nature = TOOLS["lire_texte_legal"].parameters["properties"]["nature"]
        enum = next(x["enum"] for x in nature["anyOf"] if "enum" in x)
        assert {"loi", "ordonnance", "décret", "arrêté", "circulaire", "convention collective"} <= set(enum)

    def test_deprecated_alias_says_so(self):
        desc = TOOLS["lire_article_code"].description
        assert "DÉPRÉCIÉ" in desc and "lire_texte_legal" in desc

    def test_catalog_is_consistent_with_registered_tools(self):
        catalog = mcp_server._TOOL_CATALOG
        assert {"doctrine", "jurisprudence", "navigation", "recherche", "législation_et_réglementation"} <= set(catalog)
        for name, group in catalog.items():
            assert group["description"] and group["mots_clés"] and group["outils"], name
        listed = {o.split()[0] for g in catalog.values() for o in g["outils"]}  # "nom (précision)"
        assert listed <= EXPECTED_TOOLS, listed - EXPECTED_TOOLS


# ──────────────────────────────────────────────
# Guide et prompt
# ──────────────────────────────────────────────


class TestGuide:

    @pytest.mark.parametrize("contexte, outil", [
        ("doctrine sur la responsabilité", "lire_doctrine"),
        ("historique procédural d'un pourvoi en cassation", "frise_chronologique"),
        ("quels textes sont visés par cette décision", "liens_document"),
        ("trouver des décisions sur le licenciement", "rechercher"),
        ("article du code civil sur la responsabilité", "lire_texte_legal"),
    ])
    def test_guide_recommends_the_right_tool(self, contexte, outil):
        result = mcp_server._guide_impl(contexte)
        assert result.startswith("#")  # Markdown
        assert outil in result
        assert "arborescence_code" not in result

    def test_prompt_is_registered_and_covers_essentials(self):
        assert list(mcp._prompt_manager._prompts) == ["guide_lexis360"]
        for needle in ("lire_doctrine", "EN_", "JurisClasseur", "LEX_TOKEN", "halluciner"):
            assert needle in mcp_server._GUIDE_PROMPT_FR

    def test_method_starts_with_jurisclasseur(self):
        """Question de fond : JurisClasseur, puis textes en vigueur, jurisprudence, revues (prompt, guide, instructions)."""
        prompt = mcp_server._GUIDE_PROMPT_FR
        assert "JurisClasseur d'abord" in prompt
        method = prompt[prompt.index("## Méthode de recherche"):prompt.index("## Outils disponibles")]
        steps = [method.index(s) for s in ("**JurisClasseur.**", "**Droit positif.**", "**Jurisprudence.**", "**Reste de la doctrine.**")]
        assert steps == sorted(steps)
        # article précis : doctrine_liee avant jurisprudence_citant
        ciblee = method[method.index("article précis"):]
        assert ciblee.index("doctrine_liee") < ciblee.index("jurisprudence_citant")
        guide = mcp_server._guide_impl()
        assert "JurisClasseur d'abord" in guide and guide.index("### Doctrine") < guide.index("### Législation")
        assert "JurisClasseur" in mcp.instructions and "question de fond" in mcp.instructions
        assert list(mcp_server._TOOL_CATALOG)[0] == "doctrine"
        assert any(o.startswith("doctrine_liee") for o in mcp_server._TOOL_CATALOG["doctrine"]["outils"])


# ──────────────────────────────────────────────
# Outils : formatage des réponses (client rejoué, hors réseau)
# ──────────────────────────────────────────────


class TestToolsOffline:

    def test_rechercher_formats_a_numbered_list(self):
        c = stub_client(post=json.loads((FIXTURES / "search_codes_1240.json").read_text(encoding="utf-8")))
        out = mcp_server._rechercher_impl(c, "responsabilité", type_doc="SOURCES_CODE", limite=3)
        assert "1." in out and "Code civil - Article 1240" in out
        assert c.transport.calls[0][2]["filters"][0]["values"] == ["CODES"]

    def test_metadata_document(self):
        meta = json.loads((FIXTURES / "metadata_cpc700.json").read_text(encoding="utf-8"))
        out = mcp_server._metadata_document_impl(stub_client(get=meta["LG_SLD-LEGIARTI000045268436_0WJN"]), "X")
        assert "titre" in out.lower() or "type" in out.lower()

    def test_lire_decision_and_texte_return_plain_content(self):
        html = (FIXTURES / "article_1240.html").read_text(encoding="utf-8")
        c = stub_client(get_text=sse_stream(html))
        for impl in (mcp_server._lire_decision_impl, mcp_server._lire_texte_impl):
            assert "Tout fait quelconque" in impl(c, "JP_X")

    def test_table_des_matieres(self):
        toc = {"title": "Fascicule", "children": [{"title": "I. Principes"}]}
        out = mcp_server._table_des_matieres_impl(stub_client(get=toc), "EN_X")
        assert "- Fascicule" in out and "  - I. Principes" in out
        assert "Aucune" in mcp_server._table_des_matieres_impl(stub_client(get={}), "EN_X")

    def test_lister_codes(self):
        assert "Code du travail" in mcp_server._lister_codes_impl("travail")


# ──────────────────────────────────────────────
# Serveur stdio réel (sous-processus, protocole MCP)
# ──────────────────────────────────────────────


async def _stdio_session(env, steps):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable,
        args=["-c", "from lex360.mcp_server import main; main()"],
        env=env,
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await steps(session)


def _text(result) -> str:
    return "".join(getattr(part, "text", "") for part in result.content)


def test_stdio_server_lists_every_tool():
    """tools/list via le vrai protocole ; n'exige aucun jeton."""
    env = {k: v for k, v in os.environ.items() if k != "LEX_TOKEN"}

    async def steps(session):
        return {t.name for t in (await session.list_tools()).tools}

    assert asyncio.run(asyncio.wait_for(_stdio_session(env, steps), 60)) == EXPECTED_TOOLS


@pytest.mark.integration
def test_stdio_server_end_to_end(token):
    """Un parcours réel par le protocole MCP : recherche, lecture de décision, plan de doctrine."""
    from tests.conftest import DOC_ID_FASCICULE, DOC_ID_JP_CASS

    env = {**os.environ, "LEX_TOKEN": token}

    async def steps(session):
        calls = [
            ("rechercher", {"requete": "licenciement abusif", "type_doc": "JURISPRUDENCE", "limite": 3}),
            ("lire_decision", {"doc_id": DOC_ID_JP_CASS}),
            ("lire_doctrine", {"doc_id": DOC_ID_FASCICULE}),
        ]
        out = []
        for name, args in calls:
            res = await session.call_tool(name, args)
            assert not res.isError, (name, _text(res)[:300])
            out.append(_text(res))
        return out

    search, decision, toc = asyncio.run(asyncio.wait_for(_stdio_session(env, steps), 120))
    assert "1." in search
    assert len(decision) > 100
    assert len(toc) > 100
