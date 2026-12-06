"""Tests d'intégration (jeton requis) de la couche législation : tâches du benchmark.

Un délai dépassé côté Lexis (serveur lent) peut faire échouer un test : relancer une fois
avant d'y voir une régression.
"""

import re

import pytest

from lex360 import legis

pytestmark = pytest.mark.integration


def test_code_table_matches_lexis(client):
    """Chaque libellé du snapshot livré existe encore dans l'agrégat Lexis (détecte la dérive)."""
    body = legis._search_body("", [legis.F_CODES], size=0, aggregations=["CODE"])
    data = client.transport.post("/api/recherche//aggregate", body)
    labels = {b["key"] for a in data if str(a.get("key", "")).lower() == "code" for b in a["buckets"]}
    missing = {c["label"] for c in legis.load_codes()} - labels
    assert not missing, f"Libellés absents de Lexis : {missing} (relancer legis.refresh_codes)"


def test_civ_1240_current_with_annotations(client):
    out = legis.read_legal(client, code="Code civil", article="1240")
    assert "Tout fait quelconque de l'homme" in out
    assert "LEGIARTI000032041571" in out and "Annotations LexisNexis" in out
    assert len(out) < 4000


def test_travail_L1234_9_at_2015(client):
    out = legis.read_legal(client, code="Code du travail", article="L. 1234-9", date="2015-06-01")
    assert "Version en vigueur du 27 juin 2008 au 24 septembre 2017" in out
    assert "une année d'ancienneté" in out  # texte 2008, avant les 8 mois


def test_cpc_700_current_and_dated_degradation(client):
    cur = legis.read_legal(client, code="CPC", article="700", annotations="plan")
    assert "Le juge condamne la partie tenue aux dépens" in cur and "Annotations LexisNexis" in cur
    assert len(cur) < 8500
    # version ancienne atteignable par ids consécutifs
    old = legis.read_legal(client, code="CPC", article="700", date="2005-01-01")
    assert "du 1 janvier 1992 au 31 décembre 2013" in old
    # trou 2014-2022 : jamais de faux texte, message explicite + renvoi Légifrance
    gap = legis.read_legal(client, code="CPC", article="700", date="2019-01-01")
    assert "non récupérable" in gap and "Légifrance" in gap


def test_cpc_700_annotation_keyword_section(client):
    out = legis.read_legal(client, code="CPC", article="700", annotations="équité")
    assert "filtre « équité »" in out


def test_consommation_plan_drilldown_to_article(client):
    root = legis.plan(client, code="Code de la consommation")
    assert "Partie législative nouvelle" in root and "Partie réglementaire nouvelle" in root
    leg_id = re.search(r"Partie législative nouvelle.*?`(LG_SLD-LEGISCTA\d+_0WJN)`", root).group(1)
    books = legis.plan(client, code="Code de la consommation", noeud=leg_id)
    livre2 = re.search(r"Livre II[^\n]*`(LG_SLD-LEGISCTA\d+_0WJN)`", books).group(1)
    chap = legis.plan(client, code="Code de la consommation", noeud=livre2, profondeur=3)
    art = re.search(r"Article L\. 212-1\b[^\n]*`(LG_SLD-LEGIARTI\d+_0WJN)`", chap)
    assert art, chap[:800]
    text = legis.read_legal(client, id=art.group(1), annotations="non")
    assert "clauses" in text.lower() and "déséquilibre significatif" in text


def test_sapin_ii_article_17(client):
    out = legis.read_legal(client, nature="loi", numero="2016-1691", article="17")
    assert "prévenir et à détecter la commission" in out and "ECFM1605542L" in out


def test_sapin_ii_by_nor(client):
    out = legis.read_legal(client, nor="ECFM1605542L", article="17")
    assert "prévenir et à détecter" in out


def test_ordonnance_2016_131_article_9_not_ratification_law(client):
    out = legis.read_legal(client, nature="ordonnance", numero="2016-131", article="9")
    assert "entreront en vigueur le 1er octobre 2016" in out


def test_decret_2019_1333_plan(client):
    out = legis.read_legal(client, nature="décret", numero="2019-1333")
    assert "57 article(s)" in out and "Section 1" in out


def test_legifrance_id_accepted(client):
    out = legis.read_legal(client, id="LEGIARTI000032041571", annotations="non")
    assert "Tout fait quelconque" in out


def test_cassation_citing_1240_since_2024(client):
    out = legis.citing_decisions(client, code="Code civil", article="1240", juridiction="Cour de cassation", depuis="2024-01-01")
    assert re.search(r"\d{3,} décision\(s\)", out) or "≥ 10 000" in out
    assert "JP_KODCASS" in out


def test_cpc_700_citing_requires_filters_and_keyword_works(client):
    unfiltered = legis.citing_decisions(client, code="CPC", article="700")
    assert "≥ 10 000" in unfiltered and "NON exhaustive" in unfiltered
    narrowed = legis.citing_decisions(client, code="CPC", article="700", juridiction="Cour d'appel",
                                      q="référé provision", depuis="2025-01-01")
    assert "≥ 10 000" not in narrowed and "décision(s)" in narrowed


def test_doctrine_jurisclasseur_on_L442_1(client):
    out = legis.related_doctrine(client, code="Code de commerce", article="L. 442-1")
    assert "JurisClasseur" in out and "✓ cite l'article" in out and "EN_" in out


def test_convention_collective_syntec_by_idcc(client):
    out = legis.read_legal(client, nature="convention collective", numero="1486")
    assert "Bureaux d'études techniques" in out and "CC_SCC-" in out


def test_rechercher_typedoc_values(client):
    from lex360.mcp_server import _rechercher_impl
    for td in ("CODES", "LEGISLATION_FRANCAISE", "JORF", "CONVENTION_COLLECTIVE", "SOURCES_CODE"):
        assert "résultats" in _rechercher_impl(client, "responsabilité", type_doc=td, limite=2), td
