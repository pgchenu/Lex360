"""Tests du serveur MCP Lexis 360 : déclaration des outils, guide, formatage (hors réseau), puis stdio réel."""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

from lex360 import legis
from lex360.mcp_server import mcp
from lex360.server.format_document import format_metadata, format_toc
from lex360.server.format_fascicule import fascicule_date_kind
from lex360.server.guide import TOOL_CATALOG, build_guide
from lex360.server.guide import prompt as guide_prompt
from lex360.server.search import COLLECTION_POOL, search_documents
from tests.conftest import FIXTURES, sse_stream, stub_client

ROOT = Path(__file__).parent.parent
TOOLS = mcp._tool_manager._tools

EXPECTED_TOOLS = {
    "guide", "rechercher", "rechercher_decision", "lire_doctrine", "lire_decision",
    "metadata_document", "liens_document", "frise_chronologique", "table_des_matieres",
    "lire_article_code", "lire_texte", "lire_texte_legal", "plan_texte",
    "jurisprudence_citant", "doctrine_liee", "lister_codes", "diagnostic", "signaler_probleme",
}

# Métadonnées d'un fascicule (structure de docs/api-lexis360.md, « metadata d'encyclopédie »).
FASCICULE_META = {
    "_id": "EN_KEJC-238100_0KR8",
    "doctrine": {"thematique": "Public"},
    "document": {
        "date": 1719792000000, "creationDate": 1725494400000, "thematique": "CT_CTFR",
        "docIdStable": "EN_KEJC-238100_0KR8", "id": "EN_KEJC-238100_0KR8",
        "title": "Fasc. 212 : Droit de l'eau en Alsace-Moselle", "type": "DOCTRINE_FASCICULE",
        "signatures": ["ENOI_ELNFAL0|212"],
    },
    "encyclo": {
        "type": "FASCICULE", "codePublication": "ENOI_ELNFAL0",
        "codePublicationLabel": "JurisClasseur Alsace-Moselle", "matricule": "212",
        "auteur": ["Elsa WOELFLI", "Jean-Materne STAUB"], "typeContribution": "COMMENTAIRE",
    },
    "from": "rdf",
}


def _hit(id_, type_, title, encyclo=None, revue=None, signatures=(), first_published=None):
    src = {"document": {"id": id_, "type": type_, "title": title, "date": 1771372800000,  # 18/02/2026
                        "signatures": list(signatures)}}
    if encyclo:
        src["encyclo"] = encyclo
    if revue:
        src["revue"] = revue
    if first_published:  # forme observée : liste de dates ISO
        src["taxo"] = {"contrib_date": [first_published]}
    return {"id": id_, "score": 1.0, "source": src}


def doctrine_search_response() -> dict:
    """Réponse de /search typeDoc=DOCTRINE (forme observée : clés encyclo / revue des hits, sans agrégats)."""
    tt = {"codePublication": "ENOI_ELNFTT0", "codePublicationLabel": "JurisClasseur Travail Traité"}
    return {"data": {"total": 1234, "hits": [
        _hit("EN_TT_1", "DOCTRINE_FASCICULE", "Fasc. 18-40 : Droit disciplinaire",
             {**tt, "matricule": "18-40", "type": "FASCICULE", "auteur": ["Jeanne DUPONT"]},
             first_published="2023-02-15T00:00:00Z"),
        _hit("EF_TT_2", "DOCTRINE_SYNTHESE", "Synthèse - Exécution du contrat de travail",
             {**tt, "type": "SYNTHESE"}, signatures=["ENOI_ELNFTT0|100"]),
        _hit("EN_CC_3", "DOCTRINE_FASCICULE", "Fasc. 10 : Responsabilité",
             {"codePublication": "ENOI_ELNFCC0", "codePublicationLabel": "JurisClasseur Civil Code",
              "matricule": "10", "type": "FASCICULE",
              "auteur": ["Paul MARTIN", "Anne PETIT", "Luc ROUX", "Marc BLANC"]},
             first_published="2026-02-18T00:00:00Z"),
        _hit("PS_REV_4", "DOCTRINE_REVUE", "Être ou ne pas être une sanction disciplinaire",
             revue={"matiere": "La Semaine Juridique - Social (JCP S)", "numeroLabel": "46"}),
    ]}}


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

    def test_annotations_sent_to_clients(self):
        """Tout est en lecture seule, sauf `diagnostic` (vide le cache, efface le journal)."""
        tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
        for name, tool in tools.items():
            assert tool.title and tool.annotations.title == tool.title, name
            assert tool.annotations.readOnlyHint is (name != "diagnostic"), name
        assert len({t.title for t in tools.values()}) == len(tools)
        diagnostic = tools["diagnostic"].annotations
        assert diagnostic.destructiveHint and diagnostic.idempotentHint
        local = {name for name, t in tools.items() if not t.annotations.openWorldHint}
        assert local == {"guide", "lister_codes", "signaler_probleme"}

    def test_legislation_tools_take_structured_optional_fields(self):
        for name in ("lire_texte_legal", "jurisprudence_citant", "doctrine_liee"):
            schema = TOOLS[name].parameters
            assert not schema.get("required"), name  # aucun champ obligatoire
            for field in ("code", "nature", "numero", "article", "nor", "id"):
                assert field in schema["properties"], (name, field)
        nature = TOOLS["lire_texte_legal"].parameters["properties"]["nature"]
        enum = next(x["enum"] for x in nature["anyOf"] if "enum" in x)
        assert {"loi", "ordonnance", "décret", "arrêté", "circulaire", "convention collective"} <= set(enum)

    def test_doctrine_tools_parameters(self):
        assert "collection" in TOOLS["rechercher"].parameters["properties"]
        props = TOOLS["lire_doctrine"].parameters["properties"]
        assert {"sections", "paragraphes", "page", "max_car"} <= set(props)
        assert TOOLS["lire_doctrine"].parameters["required"] == ["doc_id"]

    def test_deprecated_alias_says_so(self):
        desc = TOOLS["lire_article_code"].description
        assert "DÉPRÉCIÉ" in desc and "lire_texte_legal" in desc

    def test_catalog_is_consistent_with_registered_tools(self):
        assert {"doctrine", "jurisprudence", "navigation", "recherche",
                "législation_et_réglementation"} <= set(TOOL_CATALOG)
        for name, group in TOOL_CATALOG.items():
            assert group["description"] and group["mots_clés"] and group["outils"], name
        listed = {o.split()[0] for g in TOOL_CATALOG.values() for o in g["outils"]}  # "nom (précision)"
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
        result = build_guide(contexte)
        assert result.startswith("#")  # Markdown
        assert outil in result
        assert "arborescence_code" not in result

    def test_prompt_is_registered_and_covers_essentials(self):
        assert list(mcp._prompt_manager._prompts) == ["guide_lexis360"]
        for needle in ("lire_doctrine", "EN_", "JurisClasseur", "LEX_TOKEN", "halluciner"):
            assert needle in guide_prompt()

    def test_method_starts_with_jurisclasseur(self):
        """Question de fond : JurisClasseur, puis textes en vigueur, jurisprudence, revues (prompt, guide, instructions)."""
        prompt = guide_prompt()
        assert "JurisClasseur d'abord" in prompt
        method = prompt[prompt.index("## Méthode de recherche"):prompt.index("## Outils disponibles")]
        steps = [method.index(s) for s in ("**JurisClasseur.**", "**Droit positif.**", "**Jurisprudence.**", "**Reste de la doctrine.**")]
        assert steps == sorted(steps)
        # article précis : doctrine_liee avant jurisprudence_citant
        ciblee = method[method.index("article précis"):]
        assert ciblee.index("doctrine_liee") < ciblee.index("jurisprudence_citant")
        guide = build_guide()
        assert "JurisClasseur d'abord" in guide and guide.index("### Doctrine") < guide.index("### Législation")
        assert "JurisClasseur" in mcp.instructions and "question de fond" in mcp.instructions
        assert next(iter(TOOL_CATALOG)) == "doctrine"
        assert any(o.startswith("doctrine_liee") for o in TOOL_CATALOG["doctrine"]["outils"])


# ──────────────────────────────────────────────
# Outils : formatage des réponses (client rejoué, hors réseau)
# ──────────────────────────────────────────────


def _metadata(response: dict) -> str:
    """Métadonnées d'un document, de la réponse JSON de Lexis au texte rendu."""
    return format_metadata(stub_client(get=response).get_metadata("X"))


class TestToolsOffline:

    def test_rechercher_formats_a_numbered_list(self):
        c = stub_client(post=json.loads((FIXTURES / "search_codes_1240.json").read_text(encoding="utf-8")))
        out = search_documents(c, "responsabilité", type_doc="SOURCES_CODE", limite=3)
        assert "1." in out and "Code civil - Article 1240" in out
        assert c.transport.calls[0][2]["filters"][0]["values"] == ["CODES"]

    def test_metadata_document(self):
        meta = json.loads((FIXTURES / "metadata_cpc700.json").read_text(encoding="utf-8"))
        out = _metadata(meta["LG_SLD-LEGIARTI000045268436_0WJN"])
        assert "titre" in out.lower() or "type" in out.lower()
        assert "Dernière mise à jour" not in out and "Collection" not in out

    def test_metadata_fascicule_shows_collection_number_and_update_date(self):
        """Structure documentée dans docs/api-lexis360.md (« metadata d'encyclopédie »)."""
        out = _metadata(FASCICULE_META)
        assert "- **Collection** : JurisClasseur Alsace-Moselle (ENOI_ELNFAL0)" in out
        assert "- **Fascicule n°** : 212" in out
        assert "- **Auteur(s)** : Elsa WOELFLI, Jean-Materne STAUB" in out
        # première publication (1er juillet 2024, intégrée chez Lexis le 5 septembre)
        assert "- **Date de publication** : 01/07/2024" in out  # minuit UTC, quel que soit le fuseau
        assert "- **Thématique** : Public" in out and "CT_CTFR" not in out
        assert "lire_texte_legal" in out  # rappel : vérifier le droit positif postérieur
        # mis à jour après son intégration : dernière mise à jour ; sans creationDate : neutre
        upd = json.loads(json.dumps(FASCICULE_META))
        upd["document"]["creationDate"] = 1587859200000  # 2020
        assert "- **Dernière mise à jour** : " in _metadata(upd)
        del upd["document"]["creationDate"], upd["doctrine"]
        out2 = _metadata(upd)
        assert "- **Date (publication ou dernière mise à jour)** : " in out2
        assert "- **Thématique** : CT_CTFR" in out2  # pas de libellé : code brut
        # matricule absent : repris de document.signatures
        meta = json.loads(json.dumps(FASCICULE_META))
        meta["encyclo"]["matricule"] = ""
        assert "- **Fascicule n°** : 212" in _metadata(meta)

    @pytest.mark.parametrize("date, creation, first, kind", [
        # cas réels vérifiés en direct le 2026-12-16 (en-tête du fascicule)
        ("2025-06-10", "2025-06-05", None, "publication"),   # intégré 5 jours AVANT sa date
        ("2025-06-10", "2025-06-05", "2025-06-10T00:00:00Z", "publication"),
        ("2026-07-08", "2026-07-31", None, "publication"),
        ("2024-11-13", "2020-04-26", None, "update"),
        ("2024-06-17", "2021-03-13", "2021-03-01T00:00:00Z", "update"),
        ("2024-06-17", None, "2019-06-15T00:00:00Z", "update"),
        ("2024-06-17", None, None, None),
        (None, "2020-04-26", None, None),
    ])
    def test_fascicule_date_kind(self, date, creation, first, kind):
        def ms(d):
            return int(datetime.fromisoformat(d).replace(tzinfo=UTC).timestamp() * 1000) if d else None
        assert fascicule_date_kind(ms(date), ms(creation), first) == kind

    def test_rechercher_doctrine_shows_collection_number_authors(self):
        c = stub_client(post=doctrine_search_response())
        out = search_documents(c, "sanction disciplinaire", type_doc="DOCTRINE", limite=10)
        assert c.transport.calls[0][2]["size"] == 10
        assert "Collections : JurisClasseur Travail Traité (2) ; JurisClasseur Civil Code (1)" in out
        assert "Collection : JurisClasseur Travail Traité — fasc. 18-40 — Jeanne DUPONT" in out
        assert "Paul MARTIN, Anne PETIT, Luc ROUX et al." in out  # 3 auteurs au plus
        # date du fascicule libellée d'après taxo.contrib_date (première publication)
        assert "`DOCTRINE_FASCICULE` — mis à jour le 18/02/2026" in out
        assert "`DOCTRINE_FASCICULE` — publié le 18/02/2026" in out
        assert "`DOCTRINE_REVUE` — 18/02/2026" in out
        assert "Collection : JurisClasseur Travail Traité — n° 100" in out  # synthèse, matricule en signature
        assert "Revue : La Semaine Juridique - Social (JCP S), n° 46" in out
        assert "1. **Fasc. 18-40 : Droit disciplinaire**" in out

    @pytest.mark.parametrize("collection, ids", [
        ("travail traite", ["EN_TT_1", "EF_TT_2"]),             # libellé partiel, sans accent
        ("JCl. Civil Code", ["EN_CC_3"]),                         # préfixe « JCl. »
        ("ENOI_ELNFTT0", ["EN_TT_1", "EF_TT_2"]),                 # code exact
    ])
    def test_rechercher_collection_filter(self, collection, ids):
        c = stub_client(post=doctrine_search_response())
        out = search_documents(c, "q", collection=collection, limite=5)
        body = c.transport.calls[0][2]
        assert body["size"] == COLLECTION_POOL
        assert body["filters"] == [{"name": "typeDoc", "values": ["DOCTRINE"]}]  # implicite
        assert f"**{len(ids)} résultat(s) de la collection « {collection} »**" in out and "filtre local" in out
        assert [i for i in ("EN_TT_1", "EF_TT_2", "EN_CC_3", "PS_REV_4") if f"`{i}`" in out] == ids

    def test_rechercher_collection_without_match_lists_collections(self):
        out = search_documents(stub_client(post=doctrine_search_response()), "q", collection="Alsace")
        assert "**0 résultat(s)" in out
        assert "Collections présentes : JurisClasseur Travail Traité (2) ; JurisClasseur Civil Code (1)" in out

    def test_lire_decision_and_texte_return_plain_content(self):
        html = (FIXTURES / "article_1240.html").read_text(encoding="utf-8")
        c = stub_client(get_text=sse_stream(html))
        for fmt in ("text", "auto"):  # lire_decision, lire_texte
            assert "Tout fait quelconque" in c.get_document("JP_X", format=fmt)

    def test_table_des_matieres(self):
        toc = {"title": "Fascicule", "children": [{"title": "I. Principes"}]}
        out = format_toc(stub_client(get=toc).get_toc("EN_X"))
        assert "- Fascicule" in out and "  - I. Principes" in out
        assert "Aucune" in format_toc(stub_client(get={}).get_toc("EN_X"))

    def test_lister_codes(self):
        assert "Code du travail" in legis.format_codes("travail")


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
