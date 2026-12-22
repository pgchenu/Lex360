"""Outils `rechercher` et `rechercher_decision`, appelés par MCP."""

import re

import pytest

from tests import samples
from tests.samples import DOCTRINE_HITS, REVUE_HIT, decision


def ids(out: str) -> list[str]:
    """Documents listés, dans l'ordre."""
    return re.findall(r"ID : `([^`]+)`", out)


# ──────────────────────────────────────────────
# rechercher
# ──────────────────────────────────────────────


@pytest.fixture
def doctrine(lexis):
    lexis.index("DOCTRINE", DOCTRINE_HITS, q="sanction", total=1234)
    lexis.index("REVUES", [REVUE_HIT], q="sanction")
    lexis.index("FICHES_PRATIQUES", [samples.PRATIQUE_HIT], q="sanction")


@pytest.mark.parametrize("tool, args", [
    ("rechercher", {"requete": "sanction"}),
    ("rechercher", {"requete": "sanction", "type_doc": "fascicule", "tri": "date"}),
    ("rechercher", {"requete": "sanction", "collection": "Travail"}),
    ("rechercher_decision", {"numero": "22-84.760"}),
    ("jurisprudence_citant", {"code": "Code civil", "article": "1240"}),
    ("doctrine_liee", {"code": "Code civil", "article": "1240"}),
])
def test_searches_ask_for_nothing_unused(mcp, lexis, doctrine, tool, args):
    """Lexis calculerait pour rien les agrégations (jamais renvoyées par /search) et le surlignage."""
    mcp.call(tool, **args)
    bodies = [r.body for r in lexis.requests if r.path.endswith("/search")]
    assert bodies and all(b["aggregations"] == [] and b["highlight"] is False for b in bodies)


def test_numbered_list_with_type_date_and_id(mcp):
    out = mcp.call("rechercher", requete="responsabilité Code civil", type_doc="CODES", limite=3)
    assert out.startswith("**2700 résultats** (affichage des 3 premiers)\n")
    assert ("1. **Code civil - Article 1240**\n   Type : `SOURCES_CODE` — 01/10/2016\n"
            f"   ID : `{samples.ID_1240}`") in out
    assert len(ids(out)) == 3


def test_doctrine_shows_collection_number_authors_and_dates(mcp, doctrine):
    out = mcp.call("rechercher", requete="sanction disciplinaire", type_doc="DOCTRINE")
    assert "Collections : JurisClasseur Travail Traité (2) ; JurisClasseur Civil Code (1)" in out
    assert "Collection : JurisClasseur Travail Traité — fasc. 18-40 — Jeanne DUPONT" in out
    assert "Paul MARTIN, Anne PETIT, Luc ROUX et al." in out  # 3 auteurs au plus
    # date du fascicule libellée d'après sa première publication
    assert "`DOCTRINE_FASCICULE` — mis à jour le 18/02/2026" in out
    assert "`DOCTRINE_FASCICULE` — publié le 18/02/2026" in out
    assert "Collection : JurisClasseur Travail Traité — n° 100" in out  # synthèse, numéro en signature


def test_review_article_shows_its_review(mcp, doctrine):
    out = mcp.call("rechercher", requete="sanction", type_doc="REVUES")
    assert ids(out) == ["PS_REV_4"]
    assert "`DOCTRINE_REVUE` — 12/11/2025" in out
    assert "Revue : La Semaine Juridique - Social (JCP S), n° 46" in out


@pytest.mark.parametrize("type_doc, sent, found", [
    ("", None, {"EN_TT_1", "PS_REV_4", "FP_FP-5"}),  # sans filtre : tous les types
    ("DOCTRINE", "DOCTRINE", {"EN_TT_1"}),
    ("REVUES", "REVUES", {"PS_REV_4"}),
    ("FICHES_PRATIQUES", "FICHES_PRATIQUES", {"FP_FP-5"}),
    ("JURISPRUDENCE", "JURISPRUDENCE", set()),
])
def test_type_doc_filters(mcp, lexis, doctrine, type_doc, sent, found):
    out = mcp.call("rechercher", requete="sanction", type_doc=type_doc)
    assert lexis.last_search.filters == ({"typeDoc": [sent]} if sent else {})
    assert {"EN_TT_1", "PS_REV_4", "FP_FP-5"} & set(ids(out)) == found


def test_fascicules_only(mcp, lexis, doctrine):
    """Sous-type inconnu du filtre Lexis : demandé en DOCTRINE, trié à la réception (d'où × 3)."""
    out = mcp.call("rechercher", requete="sanction", type_doc="DOCTRINE_FASCICULE", limite=5)
    assert ids(out) == ["EN_TT_1", "EN_CC_3"]  # sans la synthèse EF_TT_2
    assert lexis.last_search.filters == {"typeDoc": ["DOCTRINE"]}
    assert lexis.last_search.body["size"] == 15


@pytest.mark.parametrize("type_doc, sent, requete, first", [
    ("codes", "CODES", "Code civil 1240", samples.ID_1240),
    ("SOURCES_CODE", "CODES", "Code civil 1240", samples.ID_1240),
    ("législation", "LEGISLATION_FRANCAISE", "ordonnance 2016-131", "LG_FULLTNC-SLD-JORFTEXT000036825602_0Y6X"),
    ("SOURCES_LEGISLATION", "LEGISLATION_FRANCAISE", "ordonnance 2016-131", "LG_FULLTNC-SLD-JORFTEXT000036825602_0Y6X"),
    ("convention collective", "CONVENTION_COLLECTIVE", "IDCC 1486", "CC_SCC-330600_0_0QCZ"),
    ("FASCICULE", "DOCTRINE", "sanction", "EN_TT_1"),
    ("fascicules", "DOCTRINE", "sanction", "EN_TT_1"),
    ("synthèse", "DOCTRINE", "sanction", "EF_TT_2"),
    ("ENCYCLOPEDIE", "DOCTRINE", "sanction", "EN_TT_1"),
    ("DOCTRINE_REVUE", "REVUES", "sanction", "PS_REV_4"),
    ("FICHE_PRATIQUE", "FICHES_PRATIQUES", "sanction", "FP_FP-5"),
    ("fiche pratique", "FICHES_PRATIQUES", "sanction", "FP_FP-5"),
])
def test_type_doc_spelling_variants(mcp, lexis, doctrine, type_doc, sent, requete, first):
    """Casse, accents, espaces et codes affichés dans les résultats sont acceptés."""
    out = mcp.call("rechercher", requete=requete, type_doc=type_doc)
    assert lexis.last_search.filters == {"typeDoc": [sent]}
    assert ids(out)[0] == first


def test_jorf(mcp, lexis):
    lexis.index("JORF", [samples.hit("JO_1", "PUBLICATION_OFFICIELLE", "Avis relatif au tarif", "2026-01-05")], q="tarif")
    assert ids(mcp.call("rechercher", requete="tarif", type_doc="JORF")) == ["JO_1"]


def test_unknown_type_doc_reports_the_lexis_error(mcp):
    """Lexis répond 500 à une valeur inconnue : l'agent reçoit la cause technique."""
    out = mcp.call("rechercher", requete="x", type_doc="BANDE_DESSINEE")
    assert out.startswith("❌") and "Statut HTTP : 500" in out and "No enum constant" in out


def test_sort_by_relevance_or_date(mcp, lexis):
    lexis.index("JURISPRUDENCE", [decision("JP_ANCIEN", "Arrêt ancien", "2001-01-01"),
                                  decision("JP_RECENT", "Arrêt récent", "2025-01-01")], q="faute")
    by_relevance = mcp.call("rechercher", requete="faute", type_doc="JURISPRUDENCE")
    by_date = mcp.call("rechercher", requete="faute", type_doc="JURISPRUDENCE", tri="date")
    assert ids(by_relevance) == ["JP_ANCIEN", "JP_RECENT"]
    assert ids(by_date) == ["JP_RECENT", "JP_ANCIEN"]


def test_no_result(mcp):
    assert mcp.call("rechercher", requete="zzz") == "Aucun résultat trouvé."


@pytest.mark.parametrize("collection, expected", [
    ("travail traite", ["EN_TT_1", "EF_TT_2"]),  # libellé partiel, sans accent
    ("JCl. Civil Code", ["EN_CC_3"]),  # préfixe « JCl. »
    ("ENOI_ELNFTT0", ["EN_TT_1", "EF_TT_2"]),  # code exact
])
def test_collection_filter(mcp, lexis, doctrine, collection, expected):
    out = mcp.call("rechercher", requete="sanction", collection=collection, limite=5)
    assert lexis.last_search.filters == {"typeDoc": ["DOCTRINE"]}  # implicite
    assert lexis.last_search.body["size"] == 50
    assert out.startswith(f"**{len(expected)} résultat(s) de la collection « {collection} »** parmi les 3 premiers")
    assert "filtre local" in out and ids(out) == expected


def test_collection_filter_respects_the_limit(mcp, doctrine):
    assert ids(mcp.call("rechercher", requete="sanction", collection="travail", limite=1)) == ["EN_TT_1"]


def test_collection_without_match_lists_those_present(mcp, doctrine):
    out = mcp.call("rechercher", requete="sanction", collection="Alsace")
    assert "**0 résultat(s)" in out
    assert "Collections présentes : JurisClasseur Travail Traité (2) ; JurisClasseur Civil Code (1)" in out


# ──────────────────────────────────────────────
# rechercher_decision
# ──────────────────────────────────────────────


@pytest.fixture
def pourvoi(lexis):
    """La décision n° 22-84.760, et une autre qui ne fait que la citer."""
    lexis.index("JURISPRUDENCE", [
        decision("JP_CITANTE", "Cour d'appel de Paris, 3 mars 2025 – n° 24/00123", "2025-03-03", court="Cour d'appel"),
        decision("JP_TITRE", "Cour de cassation, 28 juin 2024 – n° 22-84.760", "2024-06-28"),
        decision("JP_SIGNATURE", "Analyse JurisData", "2024-06-28", numero="22-84.760"),
    ], q='"22-84.760"')


def test_decision_by_number(mcp, lexis, pourvoi):
    """Par défaut, seulement la décision elle-même : numéro dans le titre ou la signature."""
    out = mcp.call("rechercher_decision", numero=" 22-84.760 ")
    assert ids(out) == ["JP_TITRE", "JP_SIGNATURE"]
    assert "28/06/2024" in out and "JURISPRUDENCE_COURCASSATION" in out
    assert lexis.last_search.filters == {"typeDoc": ["JURISPRUDENCE"]}


def test_decision_count_is_that_of_the_matching_decisions(mcp, pourvoi):
    assert mcp.call("rechercher_decision", numero="22-84.760").startswith("**2 résultats**")  # et non 3


def test_decision_number_without_its_dot(mcp, pourvoi):
    assert ids(mcp.call("rechercher_decision", numero="22-84760")) == ["JP_TITRE", "JP_SIGNATURE"]


def test_partial_decision_number_does_not_match(mcp, lexis):
    lexis.index("JURISPRUDENCE", [decision("JP_TITRE", "Cour de cassation – n° 22-84.760", "2024-06-28")])
    assert mcp.call("rechercher_decision", numero="22-84.76") == "Aucun résultat trouvé."


def test_null_fields_do_not_reject_the_results(mcp, lexis):
    broken = decision("JP_NUL", "Arrêt", "2024-06-28")
    broken["source"]["document"]["signatures"] = None
    untitled = {"id": "JP_SANS_TITRE", "source": {"document": {"title": None, "type": None}}, "score": None}
    lexis.index("JURISPRUDENCE", [broken, untitled])
    assert ids(mcp.call("rechercher", requete="arrêt", type_doc="JURISPRUDENCE")) == ["JP_NUL", "JP_SANS_TITRE"]


def test_decision_by_number_not_strict_adds_citing_decisions(mcp, pourvoi):
    assert ids(mcp.call("rechercher_decision", numero="22-84.760", strict=False)) == [
        "JP_CITANTE", "JP_TITRE", "JP_SIGNATURE"]


def test_unknown_decision_number(mcp, pourvoi):
    assert mcp.call("rechercher_decision", numero="99-99.999") == "Aucun résultat trouvé."
