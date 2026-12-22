"""Tests d'intégration (jeton requis) de la couche législation : un cas réel par chemin de résolution.

Le détail (versions anciennes, trou de 2014-2022 de l'article 700, filtres, pagination, annotations,
résolution par NOR ou id Légifrance) est rejoué hors réseau dans test_11_legis.py ; ici on ne garde
que ce qui détecte une dérive de Lexis. Les assertions portent sur du texte de loi stable ou sur la
structure des réponses, jamais sur des volumes qui évoluent.

Un délai dépassé côté Lexis (serveur lent) peut faire échouer un test : relancer une fois
avant d'y voir une régression.
"""

import re

import pytest

from lex360 import legis
from lex360.legis.codes import load_codes
from lex360.legis.search import F_CODES, search_body

pytestmark = pytest.mark.integration


def test_code_table_matches_lexis(client):
    """Chaque libellé du snapshot livré existe encore dans l'agrégat Lexis (détecte la dérive)."""
    body = search_body("", [F_CODES], size=0, aggregations=["CODE"])
    data = client.transport.post("/api/recherche//aggregate", body)
    labels = {b["key"] for a in data if str(a.get("key", "")).lower() == "code" for b in a["buckets"]}
    missing = {c["label"] for c in load_codes()} - labels
    assert not missing, f"Libellés absents de Lexis : {missing} (relancer scripts/refresh_codes.py)"


def test_civ_1240_current_with_annotations(client):
    out = legis.read_legal(client, code="Code civil", article="1240")
    assert "Tout fait quelconque de l'homme" in out
    assert "LEGIARTI000032041571" in out and "Annotations LexisNexis" in out


def test_travail_L1234_9_at_2015(client):
    """Version datée : texte de 2008 (une année d'ancienneté), avant le passage à 8 mois."""
    out = legis.read_legal(client, code="Code du travail", article="L. 1234-9", date="2015-06-01")
    assert "27 juin 2008" in out
    assert "une année d'ancienneté" in out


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


def test_ordonnance_2016_131_article_9_not_ratification_law(client):
    out = legis.read_legal(client, nature="ordonnance", numero="2016-131", article="9")
    assert "entreront en vigueur le 1er octobre 2016" in out


def test_convention_collective_syntec_by_idcc(client):
    out = legis.read_legal(client, nature="convention collective", numero="1486")
    assert "Bureaux d'études techniques" in out and "CC_SCC-" in out


def test_cassation_citing_1240_since_2024(client):
    out = legis.citing_decisions(client, code="Code civil", article="1240", juridiction="Cour de cassation", depuis="2024-01-01")
    assert re.search(r"\d{3,} décision\(s\)", out) or "≥ 10 000" in out  # le volume dérive : on teste la forme
    assert "JP_KODCASS" in out


def test_doctrine_jurisclasseur_on_L442_1(client):
    out = legis.related_doctrine(client, code="Code de commerce", article="L. 442-1")
    assert "JurisClasseur" in out and "✓ cite l'article" in out and "EN_" in out


def test_typedoc_filter_values_still_accepted(client):
    """Les valeurs typeDoc envoyées par l'outil `rechercher` ne provoquent pas d'erreur 500."""
    from lex360.mcp_server import _api_type_doc
    values = sorted({_api_type_doc(v) for v in ("CODES", "LEGISLATION_FRANCAISE", "JORF", "CONVENTION_COLLECTIVE", "SOURCES_CODE")})
    result = client.search("responsabilité", filters=[{"name": "typeDoc", "values": values}], size=2)
    assert result.data.total > 0
