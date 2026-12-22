"""Tests d'intégration (LEX_TOKEN requis) : les outils, par MCP, devant le vrai Lexis 360.

Seulement ce qui détecte une dérive de Lexis ; le détail est rejoué hors réseau (test_21 à
test_26). Les assertions portent sur du texte de loi stable ou sur la forme des réponses, jamais
sur des volumes qui évoluent.

Un délai dépassé côté Lexis (serveur lent) peut faire échouer un test : relancer une fois avant
d'y voir une régression.
"""

import asyncio
import json
import os
import re
import sys

import pytest

from lex360.legis.codes import load_codes
from lex360.legis.search import F_CODES, search_body
from tests.samples import ID_DECISION, ID_FASCICULE

pytestmark = pytest.mark.integration

NOT_FILLED = "liste incomplète, à redemander"  # une page que Lexis remplit d'ordinaire ne porte pas cet avis


def ids(out: str) -> list[str]:
    return re.findall(r"ID : `([^`]+)`", out)


# ── jeton, serveur ──

def test_token_is_accepted(live_mcp):
    out = live_mcp.call("diagnostic")
    assert "État : ✅" in out or "État : ⚠️ valide" in out
    assert "✅ jeton accepté (HTTP 200" in out


def test_stdio_server(token):
    """Le vrai processus `lex360-mcp`, comme le lance un client."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, env={**os.environ, "LEX_TOKEN": token},
                                   args=["-c", "from lex360.mcp_server import main; main()"])

    async def run():
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            return (await session.call_tool("lire_decision", {"doc_id": ID_DECISION})).content[0].text

    out = asyncio.run(asyncio.wait_for(run(), 120))
    assert not out.startswith("❌") and len(out) > 100


# ── recherche ──

def test_search_with_type_filter(live_mcp):
    out = live_mcp.call("rechercher", requete="responsabilité civile", type_doc="JURISPRUDENCE", limite=3)
    assert 0 < len(ids(out)) <= 3
    assert out.count("Type : `JURISPRUDENCE") == len(ids(out))


def test_search_sort_by_date(live_mcp):
    out = live_mcp.call("rechercher", requete="contrat", tri="date", limite=5)
    dates = ["".join(reversed(d.split("/"))) for d in re.findall(r"(\d\d/\d\d/\d{4})\n", out)]
    assert dates and dates == sorted(dates, reverse=True)


@pytest.mark.parametrize("type_doc", [
    "DOCTRINE", "JURISPRUDENCE", "REVUES", "FICHES_PRATIQUES", "CODES", "LEGISLATION_FRANCAISE", "JORF",
    "CONVENTION_COLLECTIVE"])
def test_documented_type_doc_values_are_accepted(live_mcp, type_doc):
    """Valeurs annoncées par la description de `rechercher` : Lexis répond 500 à une valeur inconnue."""
    out = live_mcp.call("rechercher", requete="responsabilité", type_doc=type_doc, limite=10)
    assert ids(out) and NOT_FILLED not in out, out[:300]


def test_decision_by_number(live_mcp):
    out = live_mcp.call("rechercher_decision", numero="22-84.760")
    assert "JURISPRUDENCE" in out and ids(out)


def test_decision_by_jurisdata_number(live_mcp):
    """L'exemple donné par la description de l'outil."""
    assert "JP_KODCASS-0540779_1_0KRH" in ids(live_mcp.call("rechercher_decision", numero="2025-017611"))


def test_decision_older_than_1970(live_mcp):
    """Van Gend en Loos (1963) : la recherche partait du 1er janvier 1970."""
    assert "EU_KED-11168891_0ODD" in ids(live_mcp.call("rechercher_decision", numero="26-62"))


# ── documents ──

def test_decision_metadata(live_mcp):
    out = live_mcp.call("metadata_document", doc_id=ID_DECISION)
    assert "- **Type** : JURISPRUDENCE_COURCASSATION" in out and "- **Juridiction** : Cour de cassation" in out
    assert "- **N° pourvoi** : " in out


def test_fascicule_metadata(live_mcp):
    out = live_mcp.call("metadata_document", doc_id=ID_FASCICULE)
    assert "- **Type** : DOCTRINE_FASCICULE" in out
    assert "- **Collection** : " in out and "- **Auteur(s)** : " in out


def test_fascicule_plan_then_section(live_mcp):
    toc = json.loads(live_mcp.call("lire_doctrine", doc_id=ID_FASCICULE))
    assert toc["title"].startswith("Fasc. ") and toc["sections"]
    section = toc["sections"][-1]
    text = live_mcp.call("lire_doctrine", doc_id=ID_FASCICULE, sections=[section["uid"]])
    assert text.startswith(f"<!-- {section['uid']} — ") and len(text) > 100
    assert "<div" not in text.lower() and "<html" not in text.lower()


@pytest.mark.parametrize("tool, args", [
    # Le graphe de Lexis peut répondre vide : on ne fige pas le contenu, seulement l'absence d'erreur.
    ("liens_document", {"doc_id": ID_DECISION, "jurisprudence": True}),
    ("frise_chronologique", {"doc_id": ID_DECISION}),
])
def test_navigation(live_mcp, tool, args):
    assert not live_mcp.call(tool, **args).startswith("❌")


def test_table_of_contents_has_entries(live_mcp):
    """Lexis met le plan sous `root` : lu ailleurs, il ne restait que le titre."""
    out = live_mcp.call("table_des_matieres", doc_id=ID_FASCICULE)
    assert "Anomalie" not in out and len([line for line in out.split("\n") if line.strip().startswith("- ")]) > 5, out[:500]


# ── législation : un cas réel par chemin de résolution ──

def test_code_table_matches_lexis(client):
    """Chaque libellé du snapshot livré existe encore dans l'agrégat Lexis (détecte la dérive)."""
    body = search_body("", [F_CODES], size=0, aggregations=["CODE"])
    data = client.transport.post("/api/recherche//aggregate", body)
    labels = {b["key"] for a in data if str(a.get("key", "")).lower() == "code" for b in a["buckets"]}
    missing = {c["label"] for c in load_codes()} - labels
    assert not missing, f"Libellés absents de Lexis : {missing} (relancer scripts/refresh_codes.py)"


def test_civ_1240_current_with_annotations(live_mcp):
    out = live_mcp.call("lire_texte_legal", code="Code civil", article="1240")
    assert "Tout fait quelconque de l'homme" in out
    assert "LEGIARTI000032041571" in out and "Annotations LexisNexis" in out


def test_travail_L1234_9_at_2015(live_mcp):
    """Version datée : texte de 2008 (une année d'ancienneté), avant le passage à 8 mois."""
    out = live_mcp.call("lire_texte_legal", code="Code du travail", article="L. 1234-9", date="2015-06-01")
    assert "27 juin 2008" in out and "une année d'ancienneté" in out


def test_consommation_plan_drilldown_to_article(live_mcp):
    code = "Code de la consommation"
    root = live_mcp.call("plan_texte", code=code)
    assert "Partie législative nouvelle" in root and "Partie réglementaire nouvelle" in root
    leg_id = re.search(r"Partie législative nouvelle.*?`(LG_SLD-LEGISCTA\d+_0WJN)`", root).group(1)
    books = live_mcp.call("plan_texte", code=code, noeud=leg_id)
    livre2 = re.search(r"Livre II[^\n]*`(LG_SLD-LEGISCTA\d+_0WJN)`", books).group(1)
    chap = live_mcp.call("plan_texte", code=code, noeud=livre2, profondeur=3)
    art = re.search(r"Article L\. 212-1\b[^\n]*`(LG_SLD-LEGIARTI\d+_0WJN)`", chap)
    assert art, chap[:800]
    text = live_mcp.call("lire_texte_legal", id=art.group(1), annotations="non")
    assert "clauses" in text.lower() and "déséquilibre significatif" in text


def test_sapin_ii_article_17(live_mcp):
    out = live_mcp.call("lire_texte_legal", nature="loi", numero="2016-1691", article="17")
    assert "prévenir et à détecter la commission" in out and "ECFM1605542L" in out


@pytest.mark.parametrize("nature, numero, legi", [
    ("loi", "89-462", "JORFTEXT000000509310"), ("loi", "65-557", "JORFTEXT000000880200")])
def test_older_law_by_number(live_mcp, nature, numero, legi):
    """Une loi ancienne est noyée parmi les textes récents qui la citent, sauf à chercher dans son année."""
    out = live_mcp.call("lire_texte_legal", nature=nature, numero=numero)
    assert legi in out.split("\n")[1], out[:500]


def test_ordonnance_2016_131_article_9_not_ratification_law(live_mcp):
    out = live_mcp.call("lire_texte_legal", nature="ordonnance", numero="2016-131", article="9")
    assert "entreront en vigueur le 1er octobre 2016" in out


def test_convention_collective_syntec_by_idcc(live_mcp):
    out = live_mcp.call("lire_texte_legal", nature="convention collective", numero="1486")
    assert "Bureaux d'études techniques" in out and "CC_SCC-" in out


def test_cassation_citing_1240_since_2024(live_mcp):
    out = live_mcp.call("jurisprudence_citant", code="Code civil", article="1240",
                        juridiction="Cour de cassation", depuis="2024-01-01")
    assert re.search(r"\d{3,} décisions", out) or "≥ 10 000" in out  # le volume dérive : on teste la forme
    assert "JP_KODCASS" in out and NOT_FILLED not in out


def test_doctrine_jurisclasseur_on_L442_1(live_mcp):
    out = live_mcp.call("doctrine_liee", code="Code de commerce", article="L. 442-1")
    assert "JurisClasseur" in out and "✓ cite l'article" in out and "EN_" in out and NOT_FILLED not in out
