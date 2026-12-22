"""Bugs connus, décrits par le comportement ATTENDU des outils (par MCP).

`xfail(strict=True)` : un bug corrigé fait échouer la suite, ce qui oblige à retirer la marque
et à ranger le test avec les autres (test_21 à test_25).
"""

import json
import re

import pytest

from tests.fake_lexis import HANG
from tests.samples import (
    DOCTRINE_HITS,
    ID_700,
    ID_1240,
    ID_DECISION,
    PRATIQUE_HIT,
    corpus_ids,
    corpus_stream,
    fascicule,
    text_hit,
)


def bug(reason: str):
    return pytest.mark.xfail(strict=True, reason=f"bug: {reason}", raises=AssertionError)


ID_REVUE = "PS_KPRE-715798_0KU0"


# ── rechercher ──

@bug("un alias de type_doc est envoyé sous sa valeur parente, puis tous les résultats sont écartés")
@pytest.mark.parametrize("type_doc, expected", [
    ("FASCICULE", "EN_TT_1"), ("ENCYCLOPEDIE", "EN_TT_1"), ("FICHE_PRATIQUE", "FP_FP-5")])
def test_type_doc_alias_finds_documents(mcp, lexis, type_doc, expected):
    lexis.index("DOCTRINE", DOCTRINE_HITS)
    lexis.index("FICHES_PRATIQUES", [PRATIQUE_HIT])
    assert f"`{expected}`" in mcp.call("rechercher", requete="sanction", type_doc=type_doc)


# ── lire_doctrine : articles de revue ──

@bug("un titre imbriqué dans un autre décale les sections d'un article de revue : elles sont vides")
@pytest.mark.parametrize("doc_id", [ID_REVUE, *(pytest.param(i, marks=pytest.mark.corpus) for i in corpus_ids("PS_"))])
def test_review_article_sections_have_content(mcp, lexis, doc_id):
    if doc_id != ID_REVUE:
        lexis.streams[doc_id] = corpus_stream(doc_id)
    leaves = []

    def collect(sections):
        for s in sections:
            leaves.append(s)
            collect(s.get("children", []))

    collect(json.loads(mcp.call("lire_doctrine", doc_id=doc_id))["sections"])
    empty = [s["uid"] for s in leaves if s["chars"] == 0]
    assert not empty, f"sections vides dans le plan : {empty}"
    text = mcp.call("lire_doctrine", doc_id=doc_id, sections=[leaves[-1]["uid"]])
    assert len(re.sub(r"<!--.*?-->", "", text).strip()) > len(leaves[-1]["title"])


# ── lire_texte_legal ──

@bug("la NOTA d'un article de code (conditions d'entrée en vigueur) n'est pas rendue")
def test_nota_of_a_code_article_is_shown(mcp):
    out = mcp.call("lire_texte_legal", code="CPC", article="700", max_car=60000)
    assert "Décret n°2022-245 du 25 février 2022" in out  # l'article lui-même est bien lu
    assert "article 6 du décret n° 2022-245" in out and "applicables aux instances en cours" in out


@bug("une référence qui ne correspond qu'en partie est rendue comme certaine")
@pytest.mark.parametrize("args", [
    {"reference": "arrêté du 12 mars 2020"},  # la recherche ne trouve qu'un arrêté d'une autre date
    {"nature": "arrêté"},  # nature seule
    {"nor": "ABCD0000000A"},  # NOR inexistant, résultat au NOR différent
    {"code": "Code civil", "article": "1240", "nature": "arrêté"},  # champs contradictoires
], ids=["autre date", "nature seule", "autre NOR", "code et nature"])
def test_uncertain_reference_lists_candidates(mcp, lexis, args):
    other = "LG_FULLTNC-SLD-JORFTEXT000043000001_0Y6X"
    lexis.index("LEGISLATION_FRANCAISE", [
        text_hit(other, "Arrêté du 5 mai 2021 relatif aux tarifs", "2021-05-05", nor="TREL2100001A")])
    lexis.documents[other] = lexis.documents["LG_FULLTNC-SLD-JORFTEXT000032004939_0Y6X"]
    out = mcp.call("lire_texte_legal", **args)
    assert not out.startswith("## Arrêté du 5 mai 2021"), out[:200]


@bug("une panne passagère de /links fait classer l'article « très cité » jusqu'au redémarrage")
def test_network_failure_on_links_is_neither_misread_nor_remembered(mcp, lexis):
    def read():
        return mcp.call("lire_texte_legal", code="CPC", article="700", date="2019-01-01")
    lexis.citations[ID_700] = 12
    lexis.fail("/links/", HANG)
    during = read()
    assert "non récupérable" in during
    lexis.recover()
    before = len(lexis.paths("/links/"))
    read()
    assert "très cité" not in during and len(lexis.paths("/links/")) > before


# ── doctrine_liee ──

@bug("chaque page lit deux fois plus de résultats qu'elle n'en montre : la moitié n'apparaît jamais")
def test_related_doctrine_pages_cover_every_result(mcp, lexis):
    docs = [f"EN_{n:02}" for n in range(12)]
    lexis.index("DOCTRINE", [fascicule(d, f"Fasc. {d}") for d in docs], q='"1240" "code civil"')
    shown = [doc for page in (1, 2, 3) for doc in re.findall(r"`(EN_\d\d)`", mcp.call(
        "doctrine_liee", id=ID_1240, taille=4, page=page))]
    assert sorted(shown) == docs


@bug("« Ordonnance n° … » (casse des titres Lexis) n'est pas reconnu : 80 caractères du titre sont cherchés tels quels")
def test_doctrine_on_an_ordonnance_searches_its_number(mcp, lexis):
    mcp.call("doctrine_liee", nature="ordonnance", numero="2016-131")
    assert lexis.last_search.body["q"] == '"Ordonnance n° 2016-131"'


# ── metadata_document ──

@bug("metadata_document affiche des codes et des dates en millisecondes")
@pytest.mark.parametrize("doc_id, lines", [
    (ID_DECISION, ["- **Date de décision** : 28/06/2024", "- **Solution** : Cassation partielle"]),
    (ID_REVUE, ["- **Revue** : La Semaine Juridique - Entreprise et affaires (JCP E)", "- **Date revue** : 12/02/2026"]),
], ids=["décision", "revue"])
def test_metadata_are_readable(mcp, doc_id, lines):
    out = mcp.call("metadata_document", doc_id=doc_id).split("\n")
    assert [line for line in lines if line not in out] == []


# ── doc_id ──

@bug("doc_id n'est pas validé : « ../ » atteint un autre point d'accès de l'API avec le jeton")
@pytest.mark.parametrize("tool, param, doc_id", [
    *((tool, "doc_id", "../../user/whoami") for tool in (
        "lire_decision", "lire_doctrine", "lire_texte", "metadata_document", "liens_document", "table_des_matieres")),
    ("lire_texte_legal", "id", "LG_SLD-LEGIARTI/../../../user/whoami"),
    ("lire_article_code", "doc_id", "LG_SLD-LEGIARTI/../../../user/whoami"),
])
def test_malformed_doc_id_is_refused(mcp, lexis, tool, param, doc_id):
    out = mcp.call(tool, **{param: doc_id})
    assert not lexis.requests, f"requêtes envoyées : {lexis.paths()}"
    assert out.startswith("❌") or "non reconnu" in out
