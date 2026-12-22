"""Outils qui partent de l'identifiant d'un document, appelés par MCP."""

import copy
import json
import re

import pytest

from tests.fake_lexis import GRAPH_500, Resp
from tests.samples import (
    FASCICULE_HTML,
    FASCICULE_META,
    ID_700,
    ID_1240,
    ID_DECISION,
    ID_FASCICULE,
    LEVELS_HTML,
    LEVELS_ID,
    corpus_ids,
    corpus_stream,
    html,
    ms,
)

ID_REVUE = "PS_KPRE-715798_0KU0"


def toc(out: str) -> dict:
    return json.loads(out)


# ──────────────────────────────────────────────
# lire_doctrine
# ──────────────────────────────────────────────


class TestLireDoctrine:

    def test_table_of_contents_first(self, mcp):
        data = toc(mcp.call("lire_doctrine", doc_id=ID_FASCICULE))
        assert data["doc_id"] == ID_FASCICULE and data["title"] == "Introduction"
        assert [(s["uid"], s["title"]) for s in data["sections"]] == [
            ("s1", "Introduction"), ("s2", "I. Régime"), ("s3", "II. Sanctions")]
        assert data["sections"][1]["children"][0]["uid"] == "s2.1"
        assert all(s["chars"] > 0 for s in data["sections"])
        # propres aux fascicules
        assert data["premiere_publication"] == "15 février 2023"
        assert data["derniere_mise_a_jour"] == "1er mars 2026"
        assert data["paragraphes"] == "§ 1 à § 12" and data["paragraphes_mis_a_jour"] == [2]
        assert list(data)[-1] == "sections"

    def test_title_is_the_fascicle_title(self, mcp, lexis):
        """Méta `hierlev` (collection soudée au n° de fascicule) plutôt que « Points-clés »."""
        lexis.documents["EN_TITRE"] = FASCICULE_HTML.replace(
            "<body>", '<body><div id="Fascicule"><meta name="hierlev" content="JurisClasseur '
            'ExempleFasc. 18-40 : Droit d&#x2019;exemple&#xA;   "/><h2>Points-clés</h2>', 1)
        data = toc(mcp.call("lire_doctrine", doc_id="EN_TITRE"))
        assert data["title"] == "Fasc. 18-40 : Droit d’exemple"
        assert data["sections"][0]["title"] == "Points-clés"

    def test_short_document_is_returned_whole(self, mcp, lexis):
        lexis.documents["FP_COURT"] = html("<h1>Fiche</h1><p>Quelques mots.</p>")
        assert mcp.call("lire_doctrine", doc_id="FP_COURT") == "# Fiche\n\nQuelques mots."

    def test_sections(self, mcp):
        out = mcp.call("lire_doctrine", doc_id=ID_FASCICULE, sections=["s2"])
        assert out.startswith("<!-- s2 — I. Régime -->")
        assert "deuxième paragraphe" in out and "Note de mise à jour" in out  # descendants inclus
        assert "premier paragraphe" not in out and "douzième" not in out

    def test_plan_follows_the_levels_of_the_fascicle(self, mcp, lexis):
        """Tous les titres d'un fascicule sont des <h2> : le plan était plat, et une section s'arrêtait à la
        première note de mise à jour ou au premier encadré."""
        lexis.documents[LEVELS_ID] = LEVELS_HTML

        def tree(nodes):
            return {n["uid"]: (n["title"], tree(n.get("children", []))) for n in nodes}
        assert tree(toc(mcp.call("lire_doctrine", doc_id=LEVELS_ID))["sections"]) == {
            "s1": ("Points-clés", {}),
            "s2": ("I. Caractère réel et sérieux", {
                "s2.1": ("A. Obligations préalables à la rupture", {
                    "s2.1.1": ("1° Adaptation", {}),
                    "s2.1.2": ("2° Reclassement", {"s2.1.2.1": ("§ 22 Reclassement. Offres", {})})}),
                "s2.2": ("B. Office du juge", {})}),
            "s3": ("II. Cause économique", {})}
        out = mcp.call("lire_doctrine", doc_id=LEVELS_ID, sections=["s2.1.2"])
        assert out.startswith("<!-- s2.1.2 — I. Caractère réel et sérieux > A. Obligations préalables à la rupture > 2° Reclassement -->")
        assert "Note récente." in out and "Périmètre du groupe." in out and "Preuve" not in out
        assert "**Attention**\n\nFin du § 22." in mcp.call("lire_doctrine", doc_id=LEVELS_ID, paragraphes="22")

    def test_heading_with_subsections_only_is_normal(self, mcp, lexis):
        """« I. » n'a que des sous-parties : aucune anomalie."""
        lexis.documents[LEVELS_ID] = LEVELS_HTML
        out = mcp.call("lire_doctrine", doc_id=LEVELS_ID, sections=["s2"])
        assert "Anomalie" not in out and "Adaptation du poste." in out and "Preuve." in out

    def test_title_alone_in_a_flat_document(self, mcp, lexis):
        """Une fiche pratique met tous ses titres au même niveau : on dit où est le texte, sans anomalie."""
        lexis.documents["FP_PLATE"] = html("<h2>1. Éléments clés</h2><h2>1.1. Définition</h2><p>Texte.</p>")
        out = mcp.call("lire_doctrine", doc_id="FP_PLATE", sections=["s1"])
        assert out.startswith("_Titre seul : s1.") and "à partir de s2" in out and "Anomalie" not in out

    def test_several_sections_and_unknown_one(self, mcp):
        out = mcp.call("lire_doctrine", doc_id=ID_FASCICULE, sections=["s3", "s1", "s99"])
        assert "douzième paragraphe" in out and "premier paragraphe" in out and "deuxième" not in out
        assert out.endswith("<!-- s99 not found -->")

    def test_whole_document(self, mcp):
        out = mcp.call("lire_doctrine", doc_id=ID_FASCICULE, sections=["*"])
        assert out.index("premier paragraphe") < out.index("deuxième") < out.index("douzième")

    def test_paragraph_with_its_update_note(self, mcp):
        out = mcp.call("lire_doctrine", doc_id=ID_FASCICULE, paragraphes="2")
        assert out.startswith("<!-- § 2 — I. Régime -->\n§ 2")
        assert "Suite du deuxième paragraphe." in out and "Note de mise à jour : arrêt récent." in out
        assert "premier paragraphe" not in out and "troisième" not in out

    def test_paragraph_ranges_and_missing_paragraph(self, mcp):
        out = mcp.call("lire_doctrine", doc_id=ID_FASCICULE, paragraphes="§ 1 à 3, 12, 99")
        assert [n for n in range(1, 13) if f"<!-- § {n} — " in out] == [1, 2, 3, 12]
        assert "<!-- § 99 not found -->" in out

    def test_unreadable_paragraphs_are_explained(self, mcp, lexis):
        out = mcp.call("lire_doctrine", doc_id=ID_FASCICULE, paragraphes="abc")
        assert out.startswith("❌") and "abc" in out and "Détails techniques" not in out
        assert not lexis.requests

    def test_pages(self, mcp):
        def read(**kw):
            return mcp.call("lire_doctrine", doc_id=ID_FASCICULE, sections=["*"], max_car=1000, **kw)
        first, second = read(), read(page=2)
        assert "_[page 1/" in first and first.endswith("— suite : même appel avec `page=2`]_")
        assert "_[page 2/" in second and second[:200] != first[:200]
        total = int(first.rsplit("_[page 1/", 1)[1].split(" ")[0])
        assert "suite" not in read(page=total).rsplit("_[page", 1)[1]
        assert read(page=total + 5) == (
            f"_Page {total + 5} inexistante : {total} pages au total (`page=1` à `page={total}`)._")
        section = mcp.call("lire_doctrine", doc_id=ID_FASCICULE, sections=["s1"])  # tient en une page
        assert "_[page" not in section
        assert mcp.call("lire_doctrine", doc_id=ID_FASCICULE, sections=["s1"], page=3) == (
            "_Page 3 inexistante : 1 page au total (`page=1`)._")

    @pytest.mark.parametrize("doc_id", [ID_REVUE, *(pytest.param(i, marks=pytest.mark.corpus) for i in corpus_ids("PS_"))])
    def test_every_section_of_a_review_article_has_content(self, mcp, lexis, doc_id):
        """Un titre imbriqué dans un autre décalait les sections : elles étaient vides."""
        if doc_id != ID_REVUE:
            lexis.streams[doc_id] = corpus_stream(doc_id)
        leaves = []

        def collect(sections):
            for s in sections:
                leaves.append(s)
                collect(s.get("children", []))

        collect(toc(mcp.call("lire_doctrine", doc_id=doc_id))["sections"])
        assert [s["uid"] for s in leaves if s["chars"] == 0] == []
        text = mcp.call("lire_doctrine", doc_id=doc_id, sections=[leaves[-1]["uid"]])
        assert len(re.sub(r"<!--.*?-->", "", text).strip()) > len(leaves[-1]["title"])

    @pytest.mark.corpus
    @pytest.mark.parametrize("doc_id", corpus_ids("EN_", "FP_") or [
        pytest.param("", marks=pytest.mark.skip(reason="corpus absent"))])
    def test_real_documents(self, mcp, lexis, doc_id):
        """Corpus local : le plan d'un vrai document mène à des sections lisibles."""
        lexis.streams[doc_id] = corpus_stream(doc_id)
        out = mcp.call("lire_doctrine", doc_id=doc_id)
        if not out.startswith("{"):
            return  # document court : rendu entier
        section = toc(out)["sections"][-1]
        text = mcp.call("lire_doctrine", doc_id=doc_id, sections=[section["uid"]])
        assert text.startswith(f"<!-- {section['uid']} — ") and len(text) > len(section["title"]) + 20


# ──────────────────────────────────────────────
# lire_decision, lire_texte
# ──────────────────────────────────────────────


def test_lire_decision_is_plain_text(mcp, lexis):
    out = mcp.call("lire_decision", doc_id=ID_DECISION)
    assert "Attendu que la responsabilité suppose une faute" in out and "REJETTE le pourvoi" in out
    assert not {"<", "#", "*"} & set(out)
    assert "JP_LIEN_ANNEXE" not in out  # événements de liens du flux SSE
    assert lexis.paths() == [f"/api/document/records/{ID_DECISION}"]


@pytest.mark.parametrize("tool, doc_id", [("lire_decision", ID_DECISION), ("lire_texte", "CE_LONG")])
def test_long_documents_are_paged(mcp, lexis, tool, doc_id):
    """Une décision ordinaire (~23 000 caractères) tient en une page, dispositif compris."""
    lexis.documents[doc_id] = html("<p>Motif.</p>" * 2500 + "<p>PAR CES MOTIFS, REJETTE.</p>")
    whole = mcp.call(tool, doc_id=doc_id)
    assert "PAR CES MOTIFS" in whole and "_[page" not in whole and len(whole) > 8000
    lexis.documents[doc_id] = html("<p>Motif.</p>" * 6000 + "<p>PAR CES MOTIFS, REJETTE.</p>")
    first = mcp.call(tool, doc_id=doc_id)
    assert "PAR CES MOTIFS" not in first and "_[page 1/2 — suite : même appel avec `page=2`]_" in first
    assert "PAR CES MOTIFS" in mcp.call(tool, doc_id=doc_id, page=2)
    assert len(mcp.call(tool, doc_id=doc_id, max_car=2000)) < 2200


@pytest.mark.parametrize("doc_id, expected", [
    ("LG_ANNEXE", "## Annexe\n\nTarif **réglementé**."),  # document structuré : Markdown
    ("FO_ANNEXE", "## Annexe\n\nTarif **réglementé**."),
    ("JO_ANNEXE", "Annexe\n\nTarif réglementé."),
])
def test_lire_texte_format_depends_on_the_document(mcp, lexis, doc_id, expected):
    lexis.documents[doc_id] = html("<h2>Annexe</h2><p>Tarif <b>réglementé</b>.</p>")
    out = mcp.call("lire_texte", doc_id=doc_id)
    assert [line for line in out.split("\n") if line] == [line for line in expected.split("\n") if line]


# ──────────────────────────────────────────────
# metadata_document
# ──────────────────────────────────────────────


class TestMetadataDocument:

    def test_decision(self, mcp):
        out = mcp.call("metadata_document", doc_id=ID_DECISION)
        assert out.startswith("# Cour de cassation, Assemblée plénière, 28 Juin 2024 – n° 22-84.760\n")
        for line in ("- **Type** : JURISPRUDENCE_COURCASSATION", f"- **ID** : {ID_DECISION}",
                     "- **Date** : 28/06/2024", "- **Juridiction** : Cour de cassation",
                     "- **N° pourvoi** : 22-84.760", "- **Type de litige** : Responsabilité civile",
                     "- **Date de décision** : 28/06/2024", "- **Solution** : Cassation partielle"):
            assert line in out.split("\n"), line
        assert "Collection" not in out and "SO_SLCASPAR" not in out

    def test_decision_without_labels_keeps_the_codes(self, mcp, lexis):
        meta = copy.deepcopy(lexis.metadata[ID_DECISION])
        del meta["jurisprudence"]["solutionJuridiqueLabel"], meta["jurisprudence"]["dateDeDecision"]
        lexis.metadata["JP_SANS_LIBELLE"] = meta
        out = mcp.call("metadata_document", doc_id="JP_SANS_LIBELLE")
        assert "- **Solution** : SO_SLCASPAR" in out and "Date de décision" not in out

    def test_review_article(self, mcp):
        out = mcp.call("metadata_document", doc_id=ID_REVUE)
        assert out.startswith("# Panorama de jurisprudence\n")
        for line in ("- **Type** : DOCTRINE_REVUE", "- **Numéro** : 7", "- **Date revue** : 12/02/2026",
                     "- **Revue** : La Semaine Juridique - Entreprise et affaires (JCP E)"):
            assert line in out.split("\n"), line

    def test_code_article(self, mcp):
        out = mcp.call("metadata_document", doc_id=ID_700)
        assert "- **Type** : SOURCES_CODE" in out
        assert "Dernière mise à jour" not in out and "Collection" not in out

    def test_fascicule(self, mcp):
        out = mcp.call("metadata_document", doc_id=ID_FASCICULE)
        for line in ("- **Collection** : JurisClasseur Alsace-Moselle (ENOI_ELNFAL0)",
                     "- **Fascicule n°** : 212", "- **Auteur(s)** : Elsa WOELFLI, Jean-Materne STAUB",
                     # publié le 1er juillet 2024 (minuit UTC, quel que soit le fuseau), intégré en septembre
                     "- **Date de publication** : 01/07/2024", "- **Thématique** : Public"):
            assert line in out
        assert "CT_CTFR" not in out
        assert "lire_texte_legal" in out  # rappel : vérifier le droit positif postérieur

    def test_fascicule_date_and_number_variants(self, mcp, lexis):
        def read(change):
            meta = copy.deepcopy(FASCICULE_META)
            change(meta)
            lexis.metadata["EN_VARIANTE"] = meta
            return mcp.call("metadata_document", doc_id="EN_VARIANTE")

        def updated(meta):  # intégré en 2020, daté de 2024
            meta["document"]["creationDate"] = ms("2020-04-26")

        def undated(meta):
            del meta["document"]["creationDate"], meta["doctrine"]
            meta["encyclo"]["matricule"] = ""

        assert "- **Dernière mise à jour** : 01/07/2024" in read(updated)
        out = read(undated)
        assert "- **Date (publication ou dernière mise à jour)** : 01/07/2024" in out
        assert "- **Thématique** : CT_CTFR" in out  # pas de libellé : code brut
        assert "- **Fascicule n°** : 212" in out  # repris de document.signatures


# ──────────────────────────────────────────────
# liens_document, frise_chronologique, table_des_matieres
# ──────────────────────────────────────────────


class TestLiensDocument:

    @pytest.fixture(autouse=True)
    def links(self, lexis):
        lexis.links[ID_DECISION] = [{"title": "Commentaires", "links": [
            {"docId": "EN_A", "title": "Fasc. 10", "type": "DOCTRINE_FASCICULE", "date": ms("2024-06-28")},
            *({"docId": f"EN_{n}", "title": f"Fasc. {n}", "type": "DOCTRINE_FASCICULE"} for n in range(11, 33)),
        ]}]

    def test_sections_and_cap(self, mcp):
        out = mcp.call("liens_document", doc_id=ID_DECISION)
        assert out.startswith("## Commentaires\n\n- **Fasc. 10** (28/06/2024)\n  `EN_A`\n- **Fasc. 11**\n  `EN_11`")
        assert "_… et 3 autres liens_" in out and "EN_30" not in out

    @pytest.mark.parametrize("args, jp", [({}, "false"), ({"jurisprudence": True}, "true")])
    def test_case_law_mode(self, mcp, lexis, args, jp):
        mcp.call("liens_document", doc_id=ID_DECISION, **args)
        assert [r.params for r in lexis.requests] == [{"jp": jp}]  # une décision : pas de pré-contrôle

    def test_no_link(self, mcp):
        assert mcp.call("liens_document", doc_id="JP_SEULE") == "Aucun lien trouvé pour ce document."

    def test_article_cited_over_a_million_times(self, mcp, lexis):
        """/links échoue toujours : refus immédiat, mémorisé, sans l'appeler."""
        out = mcp.call("liens_document", doc_id=ID_700)
        assert out.startswith("❌") and "plus d’un million de fois" in out
        assert "inutile de réessayer" in out and "jurisprudence_citant" in out and "Statut HTTP" not in out
        assert not lexis.paths("/links/") and len(lexis.paths("/aggregate")) == 1
        assert mcp.call("liens_document", doc_id=ID_700) == out
        assert len(lexis.requests) == 1

    def test_less_cited_article(self, mcp, lexis):
        lexis.citations[ID_1240] = 900
        lexis.links[ID_1240] = lexis.links[ID_DECISION]
        assert "EN_A" in mcp.call("liens_document", doc_id=ID_1240)

    def test_failed_count_does_not_block(self, mcp, lexis):
        lexis.citations[ID_1240] = 900
        lexis.fail("/aggregate", Resp(500, "{}"))
        assert mcp.call("liens_document", doc_id=ID_1240) == "Aucun lien trouvé pour ce document."

    def test_graph_still_computing(self, mcp, lexis):
        lexis.fail("/links/", Resp(500, GRAPH_500))
        out = mcp.call("liens_document", doc_id=ID_DECISION)
        assert out.startswith("❌ Lexis 360 n’a pas fini de calculer les liens de ce document")
        assert "réessayez dans quelques secondes" in out and "inutile de réessayer" not in out


def test_frise_chronologique(mcp, lexis):
    lexis.timelines[ID_DECISION] = [
        {"docId": "JU_1", "title": "Arrêt d'appel", "classeJuridiction": "Cour d'appel", "date": [2022, 5, 3],
         "numeros": ["19/01466"], "solutionLabel": "Confirmation"},
        {"docId": ID_DECISION, "title": "Arrêt", "classeJuridiction": "Cour de cassation", "date": [2024, 6, 28],
         "numeros": ["22-84.760"], "solutionLabel": "Cassation"},
        {"docId": None, "title": "Jugement", "classeJuridiction": "Tribunal", "date": [2020, 1, 7]}]
    out = mcp.call("frise_chronologique", doc_id=ID_DECISION)
    assert "- **3/5/2022** — Cour d'appel — Confirmation (n° 19/01466)\n  Arrêt d'appel\n  `JU_1`" in out
    assert out.index("JU_1") < out.index("Cassation (n° 22-84.760)")
    assert out.endswith("Jugement\n  _(décision absente de Lexis)_") and "None" not in out
    assert mcp.call("frise_chronologique", doc_id="JP_SEULE") == "Aucune frise chronologique disponible."


def test_table_des_matieres(mcp, lexis):
    """Forme réelle (2026-12-22) : le plan est sous `root`. Lire `children` ne rendait que le titre."""
    lexis.tocs[ID_FASCICULE] = {"title": " Fasc. 31-1 : LICENCIEMENT", "doc_id_stable": ID_FASCICULE, "root": [
        {"title": " Introduction", "anchor": "etl_title_5", "children": []},
        {"title": "I. - Caractère réel et sérieux", "anchor": "etl_title_14", "children": [
            {"title": "A. - Obligations préalables", "anchor": "etl_title_15", "children": []}]}]}
    assert mcp.call("table_des_matieres", doc_id=ID_FASCICULE) == (
        "# Table des matières — Fasc. 31-1 : LICENCIEMENT\n\n- Introduction\n- I. - Caractère réel et sérieux\n"
        "  - A. - Obligations préalables")


def test_table_des_matieres_of_a_decision(mcp, lexis):
    """Un document sans plan est une réponse normale, pas une anomalie."""
    lexis.tocs[ID_DECISION] = {"title": " Cour de cassation, 28 Juin 2024", "doc_id_stable": ID_DECISION, "root": []}
    out = mcp.call("table_des_matieres", doc_id=ID_DECISION)
    assert out == "« Cour de cassation, 28 Juin 2024 » n'a pas de table des matières : lisez-le en entier."


# ──────────────────────────────────────────────
# lire_article_code (déprécié)
# ──────────────────────────────────────────────


def test_lire_article_code_is_an_alias(mcp):
    out = mcp.call("lire_article_code", doc_id=ID_1240)
    assert out == mcp.call("lire_texte_legal", id=ID_1240)
    assert "Tout fait quelconque" in out and "Annotations LexisNexis" in out
    assert "Annotations" not in mcp.call("lire_article_code", doc_id=ID_1240, annotations=False)


@pytest.mark.parametrize("tool", ["lire_doctrine", "lire_decision", "lire_texte", "metadata_document"])
def test_unknown_document(mcp, tool):
    out = mcp.call(tool, doc_id="JP_INCONNU")
    assert out.startswith("❌ Document introuvable") and "JP_INCONNU" in out  # même si /records répond 500
    assert "OpenLégi" not in out  # l'identifiant est faux, Lexis n'est pas en panne
