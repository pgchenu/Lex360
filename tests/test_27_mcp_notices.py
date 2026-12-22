"""Avis « ⚠ Anomalie : … » : aucune réponse inhabituelle ou incomplète n'a l'air normale, et aucune
réponse normale ne porte d'avis (l'agent doit les rapporter à l'utilisateur).

Les avis sur une référence incertaine ou une version introuvable : test_23 ; sur la copie servie
pendant une panne : test_24.
"""

import copy

import pytest

from lex360.notices import PREFIX
from tests.fake_lexis import Resp
from tests.samples import (
    DOCTRINE_HITS,
    FASCICULE_HTML,
    ID_700,
    ID_700_V2,
    ID_1240,
    ID_DECISION,
    ID_FASCICULE,
    ID_ORD,
    ID_SAPIN,
    corpus_ids,
    corpus_stream,
    decision,
    fascicule,
    html,
)

ID_REVUE = "PS_KPRE-715798_0KU0"


@pytest.fixture
def notices(mcp):
    """Appelle un outil ; rend les avis, après avoir vérifié qu'ils sont tous en tête de la réponse."""
    def call(tool, **args) -> str:
        out = mcp.call(tool, **args)
        if PREFIX not in out:
            return ""
        head = out.partition("\n\n")[0]
        assert all(line.startswith(PREFIX) for line in head.split("\n"))
        assert out.count(PREFIX) == head.count(PREFIX), out
        return head
    return call


# ──────────────────────────────────────────────
# Réponses inhabituelles ou incomplètes
# ──────────────────────────────────────────────


class TestArticle:

    def article(self, body: str, after: str = "") -> str:
        return html(f'<div class="articleBlock"><p>Texte de l\'article.</p>{body}</div>{after}')

    @pytest.mark.parametrize("page", [
        '<div class="moreLinksBlock"><p>NOTA : applicable en 2030.</p></div>', "<p class='grayPara'>NOTA : applicable en 2030.</p>"])
    def test_nota_announced_but_not_shown(self, notices, lexis, page):
        lexis.documents[ID_1240] = self.article(page)
        assert "comporte une NOTA" in notices("lire_texte_legal", id=ID_1240)

    def test_nota_outside_the_article_block(self, notices, lexis):
        lexis.documents[ID_1240] = self.article("", after="<div><p>NOTA : applicable en 2030.</p></div>")
        assert "comporte une NOTA" in notices("lire_texte_legal", id=ID_1240)

    def test_nota_shown_or_only_cited_by_the_annotations(self, notices, lexis):
        lexis.documents[ID_1240] = self.article("<p>NOTA : applicable en 2030.</p>")
        assert not notices("lire_texte_legal", id=ID_1240)
        lexis.documents[ID_700] = self.article(
            "", after='<div class="annotationBody"><h2 class="titleLvl1">I</h2><p>Voir la NOTA de l\'article.</p></div>')
        assert not notices("lire_texte_legal", id=ID_700)

    def test_article_without_text(self, notices, lexis):
        lexis.documents[ID_1240] = html("<div><p>Page inhabituelle.</p></div>")
        assert "sans texte" in notices("lire_texte_legal", id=ID_1240)

    def test_unreadable_annotations(self, notices, lexis):
        lexis.documents[ID_1240] = self.article("", after='<div class="annotationBody"><table><tr><td>Bloc inconnu</td></tr></table></div>')
        assert "annotations LexisNexis de cet article n'ont pas pu être lues" in notices("lire_texte_legal", id=ID_1240)

    def test_missing_annotation_part(self, notices):
        found = notices("lire_texte_legal", code="CPC", article="700", annotations="s1,s98,s99")
        assert "2 parties d'annotation introuvables : s98, s99" in found

    def test_incomplete_history(self, notices, lexis):
        lexis.citations[ID_700] = 12
        lexis.fail("/links/", Resp(503, "x"))
        assert "historique incomplet : une requête à Lexis a échoué" in notices(
            "lire_texte_legal", code="CPC", article="700", historique=True)

    def test_interrupted_history(self, mcp, lexis):
        """Panne pendant le sondage des versions voisines : dite, pas confondue avec la fin de la série."""
        lexis.citations[ID_700] = 12
        lexis.links[ID_700] = []
        lexis.fail(f"/metadata/{ID_700_V2}", Resp(503, "x"))
        out = mcp.call("lire_texte_legal", code="CPC", article="700", date="2005-01-01")
        assert out.startswith(f"{PREFIX} version au 2005-01-01 non récupérable (une requête à Lexis a échoué")

    def test_notice_on_every_page(self, notices):
        for page in (1, 2):
            assert "non récupérable" in notices("lire_texte_legal", code="CPC", article="700", date="2019-01-01",
                                                annotations="tout", max_car=3000, page=page)

    @pytest.mark.parametrize("args", [{"article": "3"}, {"date": "2020-01-01"}])
    def test_fields_without_effect_on_a_collective_agreement(self, notices, args):
        assert f"`{next(iter(args))}` sans effet" in notices(
            "lire_texte_legal", nature="convention collective", numero="1486", **args)


class TestDocuments:

    @pytest.mark.parametrize("tool, args", [
        ("lire_decision", {}), ("lire_texte", {}), ("lire_doctrine", {}), ("lire_doctrine", {"sections": ["*"]})])
    def test_document_without_text(self, notices, lexis, tool, args):
        lexis.documents["EN_VIDE"] = html("<div></div>")
        assert "sans aucun texte" in notices(tool, doc_id="EN_VIDE", **args)

    @pytest.mark.parametrize("doc_id, designation", [
        ("CC_SCC-301800_0_0QCZ", {"nature": "convention collective", "numero": "1486"}), (ID_ORD, {"id": ID_ORD})])
    def test_legal_text_without_text(self, notices, lexis, doc_id, designation):
        lexis.documents[doc_id] = html("<div></div>")
        assert "sans aucun texte" in notices("lire_texte_legal", **designation)

    def test_long_document_without_headings(self, notices, lexis):
        lexis.documents["EN_PLAT"] = html("<p>" + "Texte sans titre. " * 400 + "</p>")
        assert "pas de table des matières" in notices("lire_doctrine", doc_id="EN_PLAT")

    def test_missing_sections(self, notices):
        assert "s98, s99" in notices("lire_doctrine", doc_id=ID_FASCICULE, sections=["s1", "s98", "s99"])

    def test_empty_section(self, notices, lexis):
        lexis.documents["EN_TITRE_SEUL"] = FASCICULE_HTML.replace("<h2>Introduction</h2>", "<h2>Titre seul</h2><h2>Introduction</h2>", 1)
        assert "s1" in notices("lire_doctrine", doc_id="EN_TITRE_SEUL", sections=["s1"])

    def test_missing_paragraphs(self, notices):
        assert "§ 98, 99" in notices("lire_doctrine", doc_id=ID_FASCICULE, paragraphes="2, 98-99")

    def test_too_many_paragraphs(self, notices, lexis):
        lexis.documents["EN_LONG"] = html("<h2>I</h2>" + "".join(
            f'<div><span class="pnum">§ {n} </span><span>Texte.</span></div>' for n in range(1, 61)))
        for page in (1, 2):  # l'avis vaut pour toutes les pages
            found = notices("lire_doctrine", doc_id="EN_LONG", paragraphes="1-60", max_car=1000, page=page)
            assert "à partir du § 41" in found and '`paragraphes="41-60"`' in found and "introuvable" not in found
        assert not notices("lire_doctrine", doc_id="EN_LONG", paragraphes="1-40")
        assert not notices("lire_doctrine", doc_id="EN_LONG", paragraphes="41-60")

    @pytest.mark.parametrize("tool", ["lire_decision", "lire_texte"])
    def test_page_beyond_the_last_one(self, mcp, tool):
        assert mcp.call(tool, doc_id=ID_DECISION, page=9) == "_Page 9 inexistante : 1 page au total (`page=1`)._"

    def test_no_table_of_contents(self, notices):
        assert "aucune table des matières" in notices("table_des_matieres", doc_id="EN_SANS")

    def test_empty_metadata(self, notices, lexis):
        lexis.metadata["EN_VIDE"] = {"_id": "EN_VIDE", "document": {}}
        assert "métadonnées vides" in notices("metadata_document", doc_id="EN_VIDE")

    def test_text_without_articles_nor_headings(self, notices, lexis):
        lexis.documents[ID_ORD] = html("<p>Texte.</p>")
        assert "plan vide" in notices("plan_texte", id=ID_ORD)


class TestLists:

    def test_total_without_any_hit(self, notices, lexis):
        """Lexis annonce des résultats sans les renvoyer : ce n'est pas « aucun résultat »."""
        lexis.index("JURISPRUDENCE", [], citing=ID_1240, total=12)
        lexis.index("DOCTRINE", [], q='"1240" "code civil"', total=12)
        lexis.index("REVUES", [], q="faute", total=12)
        for tool, args in (("jurisprudence_citant", {"id": ID_1240}), ("doctrine_liee", {"id": ID_1240}),
                           ("rechercher", {"requete": "faute", "type_doc": "REVUES"})):
            assert "annonce 12 résultat" in notices(tool, **args), tool

    def test_subtype_absent_from_the_first_results(self, notices, lexis):
        """Type trié à la réception : rien parmi les premiers résultats ne prouve pas qu'il n'y en a pas."""
        lexis.index("DOCTRINE", [h for h in DOCTRINE_HITS if h["id"].startswith("EN_")], q="sanction", total=500)
        assert "aucun résultat du type demandé" in notices("rechercher", requete="sanction", type_doc="synthèse")


# ──────────────────────────────────────────────
# Réponses normales
# ──────────────────────────────────────────────


@pytest.mark.parametrize("tool, args", [
    ("rechercher", {"requete": "sanction"}),
    ("rechercher", {"requete": "sanction", "type_doc": "fascicules"}),
    ("rechercher", {"requete": "sanction", "collection": "Alsace"}),
    ("rechercher", {"requete": "zzz"}),
    ("rechercher_decision", {"numero": "99-99.999"}),
    ("lire_decision", {"doc_id": ID_DECISION}),
    ("lire_doctrine", {"doc_id": ID_FASCICULE}),
    ("lire_doctrine", {"doc_id": ID_FASCICULE, "sections": ["s1", "s2"]}),
    ("lire_doctrine", {"doc_id": ID_FASCICULE, "paragraphes": "1-3"}),
    ("lire_doctrine", {"doc_id": ID_REVUE}),
    ("metadata_document", {"doc_id": ID_DECISION}),
    ("metadata_document", {"doc_id": ID_FASCICULE}),
    ("metadata_document", {"doc_id": ID_700}),
    ("liens_document", {"doc_id": "JP_SEULE"}),
    ("frise_chronologique", {"doc_id": "JP_SEULE"}),
    ("lire_article_code", {"doc_id": ID_1240}),
    ("lire_texte_legal", {"code": "Code civil", "article": "1240"}),
    ("lire_texte_legal", {"code": "Code civil", "article": "99999"}),
    ("lire_texte_legal", {"code": "CPC", "article": "700", "annotations": "tout"}),
    ("lire_texte_legal", {"code": "CPC", "article": "700", "annotations": "s1,s2"}),
    ("lire_texte_legal", {"code": "CPC", "article": "700", "date": "2024-01-01"}),
    ("lire_texte_legal", {"code": "CPC", "article": "700", "date": "2005-01-01"}),
    ("lire_texte_legal", {"id": ID_700_V2}),
    ("lire_texte_legal", {"nature": "loi", "numero": "2016-1691", "article": "17"}),
    ("lire_texte_legal", {"nature": "loi", "numero": "n° 2016-1691"}),
    ("lire_texte_legal", {"nor": "ECFM1605542L"}),
    ("lire_texte_legal", {"reference": "ordonnance n° 2016-131 du 10 février 2016, art. 9"}),
    ("lire_texte_legal", {"nature": "convention collective", "numero": "1486"}),
    ("lire_texte_legal", {"code": "Code civil"}),
    ("plan_texte", {"code": "Code de la consommation"}),
    ("plan_texte", {"id": ID_SAPIN}),
    ("jurisprudence_citant", {"code": "Code civil", "article": "1240"}),
    ("jurisprudence_citant", {"code": "Code civil", "article": "1240", "page": 9}),
    ("jurisprudence_citant", {"nature": "loi", "numero": "2016-1691"}),
    ("doctrine_liee", {"code": "Code civil", "article": "1240"}),
    ("doctrine_liee", {"code": "Code civil", "article": "1240", "page": 9}),
    ("doctrine_liee", {"code": "CPC", "article": "700"}),
    ("lister_codes", {"filtre": "zzz"}),
    ("guide", {}),
])
def test_normal_answers_carry_no_notice(mcp, lexis, tool, args):
    lexis.index("DOCTRINE", DOCTRINE_HITS, q="sanction")
    lexis.index("DOCTRINE", [fascicule("EN_A", "Fasc. 10", cites=["1240"])], q='"1240" "code civil"')
    lexis.index("JURISPRUDENCE", [decision("JP_A", "Cour de cassation, 1 mars 2024", "2024-03-01")], citing=ID_1240)
    out = mcp.call(tool, **args)
    assert not out.startswith("❌")
    assert not [line for line in out.split("\n") if line.startswith(PREFIX)]  # `guide` cite le format, sans avis


@pytest.mark.corpus
@pytest.mark.parametrize("doc_id", corpus_ids("LG_SLD-LEGIARTI", "EN_", "FP_", "PS_", "JP_") or [
    pytest.param("", marks=pytest.mark.skip(reason="corpus absent"))])
def test_real_documents_carry_no_notice(mcp, lexis, doc_id):
    lexis.streams[doc_id] = corpus_stream(doc_id)
    lexis.metadata[doc_id] = copy.deepcopy(lexis.metadata[ID_700])
    kind = doc_id.partition("_")[0]
    tool, param = {"LG": ("lire_texte_legal", "id"), "JP": ("lire_decision", "doc_id")}.get(kind, ("lire_doctrine", "doc_id"))
    assert PREFIX not in mcp.call(tool, **{param: doc_id})
