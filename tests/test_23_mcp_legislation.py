"""Outils de législation, appelés par MCP : lecture, plan, décisions et doctrine liées, codes."""

import re

import pytest

from tests.fake_lexis import HANG, Resp
from tests.samples import (
    CITING_TEXTS,
    ID_700,
    ID_700_V2,
    ID_1240,
    ID_DECISION,
    ID_ORD,
    ID_SAPIN,
    OLD_TEXTS,
    TOC_CONSO,
    article_hit,
    corpus_ids,
    corpus_stream,
    decision,
    fascicule,
    full_text,
    hit,
    html,
    ms,
    text_article,
    text_hit,
    text_paragraphs,
    text_section,
)

ID_442_1 = "LG_SLD-LEGIARTI000054716237_0WJN"
CONSO = "Code de la consommation"

# Désignations d'un texte communes à lire_texte_legal, jurisprudence_citant et doctrine_liee.
DESIGNATIONS = [
    ({"code": "Code civil", "article": "1240"}, ID_1240),
    ({"code": "CPC", "article": "700"}, ID_700),
    ({"id": "LEGIARTI000045268436"}, ID_700),  # id Légifrance
    ({"id": ID_1240}, ID_1240),
    ({"nature": "ordonnance", "numero": "2016-131"}, ID_ORD),  # et non sa loi de ratification
    ({"nature": "loi", "numero": "2016-1691"}, ID_SAPIN),
    ({"nor": "ECFM1605542L"}, ID_SAPIN),
    ({"reference": "art. 1240 C. civ."}, ID_1240),
]


def ids(out: str) -> list[str]:
    """Ids entre accents graves en fin de titre d'une liste (« - titre — `id` »)."""
    return re.findall(r"^- .*? — `([^`]+)`", out, re.M)


# ──────────────────────────────────────────────
# lire_texte_legal
# ──────────────────────────────────────────────


@pytest.mark.parametrize("target, doc_id", DESIGNATIONS)
def test_every_way_to_designate_a_text(mcp, target, doc_id):
    assert f"`{doc_id}`" in "\n".join(mcp.call("lire_texte_legal", **target).split("\n")[:2])


class TestLireArticle:

    def test_article_in_force(self, mcp, lexis):
        out = mcp.call("lire_texte_legal", code="Code civil", article="1240")
        assert out.startswith(f"## Code civil, art. 1240 — `{ID_1240}` (Légifrance LEGIARTI000032041571)\n"
                              "_Version en vigueur depuis le 1 octobre 2016_")
        assert "Tout fait quelconque de l'homme" in out and "Annotations LexisNexis" in out
        assert "JP_LIEN_ANNEXE" not in out
        assert len(lexis.requests) == 2  # recherche, contenu : jamais /links pour l'article courant
        assert lexis.requests[0].filters == {"typeDoc": ["CODES"], "code": ["Code civil"]}

    def test_annotations_modes(self, mcp):
        def read(annotations):
            return mcp.call("lire_texte_legal", code="CPC", article="700", annotations=annotations, max_car=60000)
        plan, full, none = read("plan"), read("tout"), read("non")
        assert plan == mcp.call("lire_texte_legal", code="CPC", article="700", max_car=60000)  # défaut
        assert "- s1 Bibliographie" in plan and "Gaz. Pal. 22 mars 2022" not in plan
        assert "Gaz. Pal. 22 mars 2022" in full and len(full) > 2 * len(plan)
        assert "Annotations" not in none and "Le juge condamne la partie tenue aux dépens" in none
        section, keyword = read("s1"), read("référés")
        assert "Gaz. Pal. 22 mars 2022" in section and len(section) < len(full)
        assert "filtre « référés »" in keyword and "Gaz. Pal. 22 mars 2022" not in keyword
        assert "Aucune section" in read("zzzzqqq")

    def test_pages(self, mcp):
        def read(page):
            return mcp.call("lire_texte_legal", code="CPC", article="700", annotations="tout", max_car=3000, page=page)
        first, second = read(1), read(2)
        assert "_[page 1/" in first and "`page=2`" in first and len(first) < 3300
        assert "_[page 2/" in second and second[:100] != first[:100]
        assert "inexistante" in read(99)

    def test_past_version(self, mcp, lexis):
        out = mcp.call("lire_texte_legal", code="CPC", article="700", date="2005-01-01")
        assert f"— `{ID_700_V2}`" in out.split("\n")[0]
        assert "_Version en vigueur du 1 janvier 1992 au 31 décembre 2013_" in out
        assert "Le juge condamne la partie tenue aux dépens ou qui perd" not in out  # texte actuel
        assert re.search(rf"1992-01-01 → 2013-12-31 `{ID_700_V2}` ← lue", out)

    @pytest.mark.parametrize("date, version", [
        ("1991-12-31", "LG_SLD-LEGIARTI000006411119_0WJN"), ("1992-01-01", ID_700_V2), ("2013-12-30", ID_700_V2),
        ("2022-02-27", ID_700), ("2024-05-01", ID_700),
    ])
    def test_version_boundaries(self, mcp, lexis, date, version):
        """Une version vaut du jour de son entrée en vigueur à la veille de la suivante."""
        lexis.documents.setdefault(version, lexis.documents[ID_700_V2])
        out = mcp.call("lire_texte_legal", code="CPC", article="700", date=date)
        assert f"— `{version}`" in out.split("\n")[0] and "non récupérable" not in out

    def test_unavailable_version_is_never_served_silently(self, mcp, lexis):
        """2013-2022 : version que Lexis n'indexe pas, pour un article cité plus d'un million de fois."""
        def read():
            return mcp.call("lire_texte_legal", code="CPC", article="700", date="2019-01-01")
        out = read()
        assert out.startswith("⚠ Anomalie : version au 2019-01-01 non récupérable") and "à ne PAS utiliser" in out
        assert "plus d’un million de fois" in out and "limite connue de Lexis" in out
        assert "Légifrance" in out and "2013-12-31 → 2022-02-27" in out  # trou explicité
        assert not lexis.paths("/links/") and len(lexis.paths("/aggregate")) == 1
        read()
        assert len(lexis.paths("/aggregate")) == 1  # mémorisé

    def test_very_cited_article(self, mcp, lexis):
        """Sous le million, le calcul des liens peut aboutir plus tard : l'appel suivant réessaie."""
        lexis.citations[ID_700] = 999_999
        out = mcp.call("lire_texte_legal", code="CPC", article="700", date="2019-01-01")
        assert "non récupérable (article très cité" in out and "plus d’un million" not in out
        assert len(lexis.paths("/links/")) == 2  # une reprise après l'échec du calcul
        mcp.call("lire_texte_legal", code="CPC", article="700", date="2019-01-01")
        assert len(lexis.paths("/links/")) == 4

    @pytest.mark.parametrize("path, failure", [("/links/", HANG), ("/links/", Resp(503, "x")), ("/", HANG)],
                             ids=["liens sans réponse", "liens en erreur", "tout en panne"])
    def test_network_failure_is_neither_misread_nor_remembered(self, mcp, lexis, path, failure):
        """Une panne passagère ne fait pas passer l'article pour « très cité », ni jusqu'au redémarrage."""
        def read():
            return mcp.call("lire_texte_legal", code="CPC", article="700", date="2019-01-01")
        found = "LG_SLD-LEGIARTI000028422083_0WJN"
        lexis.citations[ID_700] = 12
        lexis.links[ID_700] = [{"title": "Versions", "qualif": "COMBINING", "links": [
            {"docId": found, "date": ms("2013-12-31"), "metas": {"legislation": {
                "dateFinValidite": ms("2022-02-27"), "statutJuridique": "MODIFIE"}}}]}]
        lexis.documents[found] = lexis.documents[ID_700_V2]
        lexis.fail(path, failure)
        during = read()
        assert "très cité" not in during
        assert during.startswith("❌") if path == "/" else "non récupérable (une requête à Lexis a échoué" in during
        lexis.recover()
        assert f"— `{found}`" in read().split("\n")[0]

    def test_unknown_end_date_does_not_cover_later_versions(self, mcp, lexis):
        """Une version sans date de fin s'arrête au début de la suivante, et la réserve est dite."""
        lexis.metadata[ID_700_V2]["legislation"]["dateFinValidite"] = None
        out = mcp.call("lire_texte_legal", code="CPC", article="700", date="2005-01-01")
        assert out.startswith("⚠ Anomalie : version au 2005-01-01 incertaine") and f"— `{ID_700_V2}`" in out
        assert f"## Code de procédure civile, art. 700 — `{ID_700}`" in mcp.call(
            "lire_texte_legal", code="CPC", article="700", date="2023-01-01")

    def test_only_the_last_version_is_listed_as_in_force(self, mcp, lexis):
        """Une version intermédiaire sans date de fin n'est pas dite « en vigueur »."""
        lexis.metadata[ID_700_V2]["legislation"]["dateFinValidite"] = None
        out = mcp.call("lire_texte_legal", code="CPC", article="700", date="2005-01-01")
        assert f"- 1992-01-01 → fin inconnue `{ID_700_V2}` ← lue" in out
        assert f"- 2022-02-27 → en vigueur `{ID_700}`" in out
        assert out.count("→ en vigueur") == 1

    def test_version_found_in_the_link_graph(self, mcp, lexis):
        """Article peu cité : la version qui manque aux ids consécutifs vient de /links."""
        found = "LG_SLD-LEGIARTI000028422083_0WJN"
        lexis.citations[ID_700] = 12
        lexis.links[ID_700] = [{"title": "Versions", "qualif": "COMBINING", "links": [
            {"docId": found, "date": ms("2013-12-31"), "metas": {"legislation": {
                "dateFinValidite": ms("2022-02-27"), "statutJuridique": "MODIFIE"}}}]}]
        lexis.documents[found] = lexis.documents[ID_700_V2]
        out = mcp.call("lire_texte_legal", code="CPC", article="700", date="2019-01-01")
        assert f"— `{found}`" in out.split("\n")[0] and "non récupérable" not in out

    def test_history(self, mcp):
        out = mcp.call("lire_texte_legal", code="CPC", article="700", historique=True)
        assert "### Versions connues (3)" in out and f"`{ID_700}` ← lue" in out
        assert "Versions connues" not in mcp.call("lire_texte_legal", code="CPC", article="700")

    def test_repealed_version_is_flagged(self, mcp):
        out = mcp.call("lire_texte_legal", id=ID_700_V2, date="2020-01-01")
        assert out.startswith("⚠ Anomalie : cette version est abrogée ou remplacée depuis le 2013-12-31")

    @pytest.mark.parametrize("published", [True, False], ids=["version suivante connue", "version suivante inconnue"])
    def test_version_to_come(self, mcp, lexis, published):
        """CPP 10 au 2027-06-01 (forme réelle) : la version actuelle a une fin à venir, la suivante est
        déjà publiée et vient de /links."""
        following, end = "LG_SLD-LEGIARTI000054479172_0WJN", ms("2100-01-01")
        lexis.metadata[ID_700]["legislation"]["dateFinValidite"] = end
        lexis.citations[ID_700] = 12
        if published:
            lexis.links[ID_700] = [{"title": "Versions", "qualif": "COMBINING", "links": [
                {"docId": following, "date": end, "metas": {"legislation": {
                    "dateFinValidite": ms("2999-01-01"), "statutJuridique": "VIGUEUR_DIFF"}}}]}]
            lexis.documents[following] = html('<div class="articleBlock"><p>Texte à venir.</p></div>')
        out = mcp.call("lire_texte_legal", id=ID_700, date="2100-06-01")
        if published:
            assert f"— `{following}`" in out.split("\n")[0] and "Texte à venir." in out and "Anomalie" not in out
            assert f"- 2100-01-01 → sans fin prévue `{following}` (à venir) ← lue" in out
        else:
            assert out.startswith("⚠ Anomalie : cette version cesse de s'appliquer le 2100-01-01")
            assert "abrogée" not in out.split("\n")[0]
        today = mcp.call("lire_texte_legal", id=ID_700, date="2024-05-01")
        assert f"— `{ID_700}`" in today.split("\n")[0] and "Anomalie" not in today

    def test_nota_is_shown(self, mcp):
        """La NOTA donne souvent les conditions d'entrée en vigueur."""
        out = mcp.call("lire_texte_legal", code="CPC", article="700")
        nota = out[out.index("**NOTA** : "):].split("\n")[0]
        assert "article 6 du décret n° 2022-245" in nota and "applicables aux instances en cours" in nota
        assert "NOTA" not in mcp.call("lire_texte_legal", code="Code civil", article="1240")

    def test_table_in_an_article_is_shown(self, mcp, lexis):
        """Barèmes (art. L. 1235-3 C. trav.) : les lignes du tableau font partie de l'article."""
        lexis.documents[ID_1240] = html(
            '<div class="articleBlock"><p>Le montant est fixé ci-dessous.</p><table><tr><td>Ancienneté</td><td>Minimum</td></tr>'
            "<tr><td>5</td><td>3 mois</td></tr></table><p>Fin de l'article.</p></div>")
        out = mcp.call("lire_texte_legal", code="Code civil", article="1240")
        assert "| Ancienneté | Minimum |" in out and "| 5 | 3 mois |" in out
        assert out.index("ci-dessous") < out.index("3 mois") < out.index("Fin de l'article")

    def test_paragraphs_separated_by_line_breaks(self, mcp, lexis):
        """C. consom. L. 121-1 (forme réelle) : quatre alinéas dans un seul <p>, séparés par des <br>.
        Les avocats citent « al. 2 »."""
        lexis.documents[ID_1240] = html(
            '<div class="enteteCodeCommentes"><p>Version en vigueur depuis le 1 juillet 2016</p>'
            '<p>Modifié par <span>LOI n°2010-1</span> - art. 1<br/>Abrogé par <span>LOI n°2016-2</span> - art. 3</p></div>'
            '<div class="articleBlock"><p class="titleLvl2">Article L. 121-1</p><p class=" editable"><br/>Les pratiques '
            "déloyales sont interdites. <br/>Une pratique est déloyale lorsqu'elle est contraire :<br/>1° À la diligence ;"
            "<br/>2° À la loyauté.</p></div>")
        out = mcp.call("lire_texte_legal", code="Code civil", article="1240")
        assert ("\n\nLes pratiques déloyales sont interdites.\n\nUne pratique est déloyale lorsqu'elle est contraire :"
                "\n\n1° À la diligence ;\n\n2° À la loyauté.\n") in out
        assert "\n_Modifié par LOI n°2010-1 - art. 1_\n_Abrogé par LOI n°2016-2 - art. 3_\n" in out

    def test_article_first(self, mcp, lexis):
        """« 1er » se dit, mais Lexis numérote « 1 »."""
        first = "LG_SLD-LEGIARTI000006419280_0WJN"
        lexis.index("CODES", [article_hit(first, "Code civil", "NC_CCIVIL", "1", "1804-03-08")], q="Code civil 1")
        lexis.documents[first] = lexis.documents[ID_1240]
        for article in ("1", "1er", "article 1er"):
            assert f"`{first}`" in mcp.call("lire_texte_legal", code="Code civil", article=article).split("\n")[0]

    def test_an_id_alone_gives_the_name_of_the_code(self, mcp):
        out = mcp.call("lire_texte_legal", id="LEGIARTI000045268436")
        assert out.startswith(f"## Code de procédure civile, art. 700 — `{ID_700}`") and "NC_" not in out

    def test_unknown_article_suggests_neighbours(self, mcp):
        out = mcp.call("lire_texte_legal", code="Code civil", article="99999")
        assert out.startswith("Article « 99999 » introuvable dans Code civil.")
        assert ids(out)[0] == ID_1240 and len(ids(out)) == 5

    @pytest.mark.corpus
    @pytest.mark.parametrize("doc_id", corpus_ids("LG_SLD-LEGIARTI") or [
        pytest.param("", marks=pytest.mark.skip(reason="corpus absent"))])
    def test_real_articles(self, mcp, lexis, doc_id):
        lexis.streams[doc_id] = corpus_stream(doc_id)
        lexis.index("CODES", [article_hit(doc_id, "Code du travail", "NC_CTRAVA", "L. 1", "2020-01-01")], q="corpus")
        out = mcp.call("lire_texte_legal", id=doc_id, annotations="non")
        assert "_(texte vide)_" not in out and len(out) > 300


class TestRepeatedArticleNumbers:
    """Une annexe a souvent sa propre numérotation : aucun des articles de même numéro n'est perdu."""

    ANNEX = "### (2/2) Article 1 — Annexe › Chapitre 1 : Généralités"

    @pytest.fixture(autouse=True)
    def order(self, lexis):
        self.publish(lexis)

    def publish(self, lexis, approval="Le cahier annexé est approuvé."):
        lexis.documents[ID_ORD] = html(
            text_article("1", approval) + text_article("2", "Entrée en vigueur au 1er avril.")
            + text_section("Annexe", text_article("", "Préambule du cahier."),
                           text_section("Chapitre 1 : Généralités", text_article("1", "Champ d'application."),
                                        text_article("2", "Définitions."), text_article("3", "Notifications.")))
            + text_section("Dispositions finales", text_article("4", "Exécution.")))

    def read(self, mcp, article, **args):
        return mcp.call("lire_texte_legal", id=ID_ORD, article=article, **args)

    @pytest.mark.parametrize("article", ["1", "1er", "premier"])
    def test_all_are_given_with_their_place(self, mcp, article):
        out = self.read(mcp, article)
        assert "**2 passages de ce texte correspondent à" in out
        assert "(1) hors intertitre ; (2) Annexe › Chapitre 1 : Généralités." in out
        main, annex = out.split(self.ANNEX)
        assert "### (1/2) Article 1 — hors intertitre" in main and "Le cahier annexé est approuvé." in main
        assert main.rstrip().endswith("_suivant : 2_")
        assert "Champ d'application." in annex and "_précédent : Annexe — suivant : 2_" in annex
        assert "Anomalie" not in out and "Entrée en vigueur" not in out and "Définitions" not in out

    def test_second_page_is_announced_on_the_first(self, mcp, lexis):
        self.publish(lexis, approval="Phrase de l'arrêté.<br/>" * 100)
        first = self.read(mcp, "1", max_car=1500)
        assert "(2) Annexe › Chapitre 1" in first and self.ANNEX not in first and "[page 1/" in first
        pages = "".join(self.read(mcp, "1", max_car=1500, page=n) for n in range(2, 4))
        assert self.ANNEX in pages and "Champ d'application." in pages

    def test_number_borne_once_is_given_alone(self, mcp):
        out = self.read(mcp, "4")
        assert "Exécution." in out and "passages" not in out and "###" not in out

    @pytest.mark.parametrize("article", ["Annexe", "annexe", "sans numéro"])
    def test_block_without_number(self, mcp, article):
        out = self.read(mcp, article)
        assert "\n\nPréambule du cahier.\n" in out and "_précédent : 2 — suivant : 1_" in out

    @pytest.mark.parametrize("tool", ["plan_texte", "lire_texte_legal"])
    def test_outline_shows_them_all(self, mcp, tool):
        out = mcp.call(tool, id=ID_ORD)
        assert "6 articles et 1 bloc sans numéro" in out
        assert ("- Hors intertitre (art. 1–2)\n- Annexe (sans numéro)\n  - Chapitre 1 : Généralités (art. 1–3)\n"
                "- Dispositions finales (art. 4)\n_Numéros portés par plusieurs articles : 1, 2.") in out
        assert '`article="Annexe"`' in out and "Anomalie" not in out

    @pytest.mark.parametrize("tool", ["plan_texte", "lire_texte_legal"])
    def test_text_without_headings(self, mcp, lexis, tool):
        lexis.documents[ID_ORD] = html("".join(text_article(n, f"Texte {i}.") for i, n in enumerate(["1", "2", "", "1"])))
        out = mcp.call(tool, id=ID_ORD)
        assert "rticles : 1, 2, sans numéro, 1" in out.replace("Aucun intertitre : articles", "Articles :")
        assert "plusieurs articles : 1." in out and '`article="sans numéro"`' in out
        both = self.read(mcp, "1")
        assert "Texte 0." in both and "Texte 3." in both

    def test_numbering_restarting_under_one_heading(self, mcp, lexis):
        """« art. 1–2 » seul cacherait l'article 3."""
        lexis.documents[ID_ORD] = html(text_section("Statuts", *(text_article(n, "Texte.") for n in "12312")))
        assert "- Statuts (art. 1–3, puis art. 1–2)" in mcp.call("plan_texte", id=ID_ORD)

    def test_unknown_article_lists_every_number(self, mcp):
        assert "(6 articles et 1 bloc sans numéro : 1, 2, Annexe, 1, 2, 3, 4)" in self.read(mcp, "99")

    def test_letter_left_out_matches_both(self, mcp, lexis):
        lexis.documents[ID_ORD] = html(text_article("L. 12", "Partie législative.") + text_article("R. 12", "Partie réglementaire."))
        out = self.read(mcp, "12")
        assert "Article L. 12 —" in out and "Article R. 12 —" in out
        assert "réglementaire" not in self.read(mcp, "L. 12")


class TestTextAroundTheArticles:
    """Visas, formule de promulgation, signatures, travaux préparatoires : lisibles à part, jamais perdus."""

    VISAS = text_paragraphs("Le Premier ministre,<br/>Vu le code civil ;<br/>Le Conseil d'Etat entendu,<br/>Décrète :")
    FORMULA = text_paragraphs("L'Assemblée nationale et le Sénat ont adopté.",
                              "Le Président de la République promulgue la loi dont la teneur suit :")
    SIGNATURES = text_paragraphs("Fait le 6 janvier 1978.", "Le Premier ministre :", "Jeanne Martin")
    HISTORY = text_paragraphs("Travaux préparatoires. Assemblée nationale :", "Projet de loi (n° 2516) ;")
    ARTICLES = (text_section("Titre Ier : Principes", text_article("1", "Premier article."), text_article("2", "Second article.")),
                text_section("Titre II : Sanctions (abrogé)"))

    def publish(self, lexis, *content):
        lexis.documents[ID_ORD] = full_text("Loi n° 78-17 du 6 janvier 1978", *content)

    def read(self, mcp, article="", tool="lire_texte_legal", **args):
        return mcp.call(tool, id=ID_ORD, **({"article": article} if article else {}), **args)

    @pytest.mark.parametrize("tool", ["plan_texte", "lire_texte_legal"])
    def test_outline_of_a_law(self, mcp, lexis, tool):
        """Forme de la loi 78-17 : les signatures suivent un intertitre sans article."""
        self.publish(lexis, self.FORMULA, *self.ARTICLES, self.SIGNATURES, self.HISTORY)
        out = self.read(mcp, tool=tool)
        assert "2 articles et 2 blocs sans numéro" in out
        assert ("- Formule de promulgation\n- Titre Ier : Principes (art. 1–2)\n- Titre II : Sanctions (abrogé)\n"
                "- Signatures et travaux préparatoires\n") in out
        assert '`article="Formule de promulgation"`, `article="Signatures et travaux préparatoires"`' in out
        assert "Jeanne Martin" not in out and "ont adopté" not in out and "Anomalie" not in out

    @pytest.mark.parametrize("article", ["Signatures et travaux préparatoires", "signatures", "signature", "Travaux préparatoires"])
    def test_end_of_a_law(self, mcp, lexis, article):
        self.publish(lexis, self.FORMULA, *self.ARTICLES, self.SIGNATURES, self.HISTORY)
        out = self.read(mcp, article)
        assert "Fait le 6 janvier 1978." in out and "Jeanne Martin" in out and "Projet de loi (n° 2516)" in out
        assert "_précédent : 2_" in out and "Second article" not in out

    @pytest.mark.parametrize("article", ["Visas", "visa", "préambule"])
    def test_recitals_of_a_decree(self, mcp, lexis, article):
        self.publish(lexis, self.VISAS, *self.ARTICLES)
        out = self.read(mcp, article)
        assert "\n\nLe Premier ministre,\nVu le code civil;\nLe Conseil d'Etat entendu,\nDécrète:\n" in out
        assert "_suivant : 1_" in out and "Journal Officiel" not in out and "Premier article" not in out

    @pytest.mark.parametrize("lines, name", [
        (["Vu le code civil ;", "Considérant que le délai est trop court,"], "Visas et considérants"),
        (["Publics concernés : avocats.", "Notice : le décret réforme la procédure.", "Vu le code civil ;"], "Notice et visas"),
        (["Avertissement au lecteur."], "Préambule"),
    ])
    def test_opening_is_named_after_its_content(self, mcp, lexis, lines, name):
        self.publish(lexis, text_paragraphs(*lines), *self.ARTICLES)
        assert f"- {name}\n- Titre Ier" in self.read(mcp)
        text = "\n".join(lines).replace(" ;", ";").replace(" :", ":")
        assert f"\n\n{text}\n" in self.read(mcp, name)

    def test_articles_are_read_without_them(self, mcp, lexis):
        """Signatures juste après le dernier article : à part, l'article ne garde que son texte."""
        self.publish(lexis, self.VISAS, text_article("1", "Premier article."), text_article("2", "Second article."), self.SIGNATURES)
        first, last = self.read(mcp, "1"), self.read(mcp, "2")
        assert "Premier article." in first and "Vu le code" not in first and "_précédent : Visas — suivant : 2_" in first
        assert "Second article." in last and "Jeanne Martin" not in last and "_précédent : 1 — suivant : Signatures_" in last
        assert "Articles : Visas, 1, 2, Signatures\n" in self.read(mcp)

    def test_signatures_between_the_text_and_its_annex(self, mcp, lexis):
        self.publish(lexis, text_article("1", "Le cahier est approuvé."), self.SIGNATURES,
                     text_section("Annexe", text_article("1", "Champ d'application.")))
        assert "- Hors intertitre (art. 1)\n- Signatures\n- Annexe (art. 1)" in self.read(mcp)
        assert "Jeanne Martin" in self.read(mcp, "Signatures") and "Jeanne Martin" not in self.read(mcp, "1")

    def test_text_under_a_heading_without_article(self, mcp, lexis):
        self.publish(lexis, *self.ARTICLES, text_section("Tableau annexé", text_paragraphs("Barème : 10 euros.")), self.SIGNATURES)
        assert "- Tableau annexé (sans numéro)\n- Signatures" in self.read(mcp)
        out = self.read(mcp, "Tableau annexé")
        assert "Barème: 10 euros." in out and "Jeanne Martin" not in out

    def test_unrecognised_end_stays_with_the_last_article(self, mcp, lexis):
        self.publish(lexis, text_article("1", "Premier article."), text_paragraphs("Mention finale inconnue."))
        assert "Mention finale inconnue." in self.read(mcp, "1")

    def test_absent_part_is_not_replaced_by_another(self, mcp, lexis):
        self.publish(lexis, self.VISAS, *self.ARTICLES, self.SIGNATURES)
        out = self.read(mcp, "Travaux préparatoires")
        assert "introuvable" in out and ": Visas, 1, 2, Signatures)" in out

    def test_whole_text_in_order(self, mcp, lexis):
        self.publish(lexis, self.FORMULA, *self.ARTICLES, self.SIGNATURES, self.HISTORY)
        out = mcp.call("lire_texte", doc_id=ID_ORD)
        places = [out.index(x) for x in ("ont adopté", "Premier article", "Second article", "Jeanne Martin", "n° 2516")]
        assert places == sorted(places)

    def test_text_with_neither(self, mcp, lexis):
        """La mention de la DILA n'est pas un bloc du texte."""
        self.publish(lexis, *self.ARTICLES)
        out = self.read(mcp)
        assert "\n2 articles. Plan" in out and "sans numéro" not in out
        assert out.endswith("- Titre Ier : Principes (art. 1–2)\n- Titre II : Sanctions (abrogé)")
        assert self.read(mcp, "1").endswith("Premier article.\n\n_suivant : 2_")
        assert "introuvable" in self.read(mcp, "Visas") and "introuvable" in self.read(mcp, "Signatures")


class TestLireTexteNonCodifie:

    def test_article_with_its_neighbours(self, mcp):
        out = mcp.call("lire_texte_legal", nature="ordonnance", numero="2016-131", article="9")
        assert out.startswith("## Ordonnance n° 2016-131 du 10 février 2016")
        assert "NOR JUSC1522466R" in out and "Article 9.- (Modifié par" in out
        assert "entreront en vigueur le 1er octobre 2016" in out
        assert "_précédent : 8 — suivant : 10_" in out

    def test_article_of_a_text_found_by_nor(self, mcp):
        out = mcp.call("lire_texte_legal", nor="ECFM1605542L", article="17")
        assert "prendre les mesures destinées à prévenir et à détecter la commission" in out

    def test_without_article_gives_the_outline(self, mcp):
        out = mcp.call("lire_texte_legal", nature="loi", numero="2016-1691")
        assert "3 articles et 1 bloc sans numéro. Plan" in out and "- Visas et formule de promulgation\n" in out
        assert "- Chapitre III" in out and "(art. 17–18)" in out

    def test_unknown_article_lists_those_present(self, mcp):
        out = mcp.call("lire_texte_legal", id=ID_ORD, article="99")
        assert "Article « 99 » introuvable dans ce texte (3 articles et 2 blocs sans numéro : Visas, 8, 9, 10, Signatures et nota)" in out

    def test_date_is_refused_openly(self, mcp):
        out = mcp.call("lire_texte_legal", id=ID_ORD, article="9", date="2016-05-01")
        assert out.startswith("⚠ Anomalie : `date` ignorée") and "Légifrance" in out

    def test_text_without_articles_is_given_whole(self, mcp, lexis):
        lexis.documents[ID_ORD] = html("<h1>Circulaire</h1><p>Les services veilleront à l'application du texte.</p>")
        out = mcp.call("lire_texte_legal", id=ID_ORD)
        assert "Les services veilleront" in out and "Anomalie" not in out
        asked = mcp.call("lire_texte_legal", id=ID_ORD, article="2")
        assert asked.startswith("⚠ Anomalie : article 2 introuvable") and "Les services veilleront" in asked

    def test_collective_agreement(self, mcp):
        out = mcp.call("lire_texte_legal", nature="convention collective", numero="1486")
        assert out.startswith("## Convention collective des Bureaux d'études techniques")
        assert "`CC_SCC-301800_0_0QCZ`" in out and "Préavis de trois mois" in out

    @pytest.mark.parametrize("found", [["CC_SCC-1", "CC_SCC-2"], ["CC_SCC-1"]])
    def test_unknown_collective_agreement_lists_candidates(self, mcp, lexis, found):
        """Une fiche d'un autre IDCC, même seule, n'est pas celle demandée."""
        lexis.index("CONVENTION_COLLECTIVE", [
            hit(i, "SOURCES_CONVCOLL", f"Convention {i}", signatures=["7#TT_LCCOLNAT|44"]) for i in found], q="IDCC 9999")
        out = mcp.call("lire_texte_legal", nature="convention collective", numero="9999")
        assert out.startswith("IDCC 9999 : aucune fiche à cet IDCC") and ids(out) == found

    def test_collective_agreement_number_with_leading_zeros(self, mcp, lexis):
        lexis.index("CONVENTION_COLLECTIVE", [hit("CC_SCC-301800_0_0QCZ", "SOURCES_CONVCOLL", "Convention des transports",
                                                  signatures=["7#TT_LCCOLNAT|16"])], q="IDCC 0016")
        assert mcp.call("lire_texte_legal", numero="0016").startswith("## Convention des transports\n")

    def test_nature_alone_is_not_enough(self, mcp, lexis):
        for nature, wanted in (("arrêté", "`numero`"), ("convention collective", "IDCC")):
            assert wanted in mcp.call("lire_texte_legal", nature=nature)
        assert not lexis.requests

    def test_ambiguous_text_lists_candidates(self, mcp, lexis):
        lexis.index("LEGISLATION_FRANCAISE", [text_hit(f"LG_FULLTNC-SLD-JORFTEXT00000000000{n}_0Y6X", f"Décret n° 2099-{n}", "2025-01-01")
                                              for n in (2, 3)], q="2099-1")
        out = mcp.call("lire_texte_legal", nature="décret", numero="2099-1")
        assert out.startswith("Référence ambiguë ou introuvable (décret n° 2099-1).") and len(ids(out)) == 2


class TestOldTexts:
    """Sans borne de date, les textes qui citent une loi ancienne passent avant elle ; et la borne
    par défaut (1970) excluait les plus anciennes."""

    @pytest.fixture(autouse=True)
    def old_texts(self, lexis):
        lexis.index("LEGISLATION_FRANCAISE", [*CITING_TEXTS, *OLD_TEXTS])
        for text in OLD_TEXTS:
            lexis.documents[text["id"]] = lexis.documents[ID_SAPIN]

    @pytest.mark.parametrize("args, title", [
        ({"nature": "loi", "numero": "89-462"}, "Loi n° 89-462 du 6 juillet 1989"),
        ({"nature": "loi", "numero": "91-647"}, "Loi n° 91-647 du 10 juillet 1991"),
        ({"nature": "loi", "numero": "78-17"}, "Loi n° 78-17 du 6 janvier 1978"),
        ({"nature": "loi", "numero": "65-557"}, "Loi n° 65-557 du 10 juillet 1965"),  # avant 1970
        ({"nature": "ordonnance", "numero": "58-1067"}, "Ordonnance n° 58-1067 du 7 novembre 1958"),
        ({"numero": "n°\u00a089‑462"}, "Loi n° 89-462 du 6 juillet 1989"),  # espace et trait d'union insécables
        ({"reference": "loi n° 89-462 du 6 juillet 1989, art. 17"}, "Loi n° 89-462 du 6 juillet 1989"),
        ({"reference": "loi du 29 juillet 1881 sur la liberté de la presse"}, "Loi du 29 juillet 1881"),
    ])
    @pytest.mark.parametrize("tool", ["lire_texte_legal", "jurisprudence_citant", "doctrine_liee"])
    def test_found_by_number_or_date(self, mcp, tool, args, title):
        assert title in "\n".join(line for line in mcp.call(tool, **args).split("\n") if line.startswith("## "))

    def test_one_search_is_enough(self, mcp, lexis):
        mcp.call("lire_texte_legal", nature="loi", numero="65-557")
        assert len(lexis.paths("/search")) == 1
        body = lexis.last_search.body
        assert (int(body["from"]), int(body["to"])) == (ms("1965-01-01"), ms("1966-01-01") - 1)

    @pytest.mark.parametrize("args", [
        {"reference": "loi n° 89-462 du 7 juillet 1989"},  # bon numéro, mauvaise date
        {"nature": "décret", "numero": "89-462"},  # bon numéro, mauvaise nature
    ])
    def test_a_contradiction_is_never_resolved_silently(self, mcp, args):
        assert mcp.call("lire_texte_legal", **args).startswith("Référence ambiguë ou introuvable")

    def test_impossible_date(self, mcp):
        assert mcp.call("lire_texte_legal", reference="loi du 31 février 1990").startswith("❌ Date invalide")

    def test_the_first_text_named_is_the_one_searched(self, mcp, lexis):
        arrete = text_hit(ID_ORD, "Arrêté du 21 avril 2022 pris pour l'application de la loi n° 89-462", "2022-04-21")
        lexis.index("LEGISLATION_FRANCAISE", [arrete])
        out = mcp.call("lire_texte_legal", reference="arrêté du 21 avril 2022 pris pour l'application de la loi n° 89-462")
        assert out.startswith("## Arrêté du 21 avril 2022")


class TestCandidates:

    def test_text_dated_outside_the_year_of_its_number(self, mcp, lexis):
        """La recherche dans l'année n'est qu'un premier essai."""
        lexis.index("LEGISLATION_FRANCAISE", [text_hit(ID_ORD, "Décret n° 67-999 du 2 janvier 1968", "1968-01-02")], q="67-999")
        assert mcp.call("lire_texte_legal", nature="décret", numero="67-999").startswith("## Décret n° 67-999")

    def test_only_the_requested_nature(self, mcp, lexis):
        """Demander une loi ne propose pas les décrets qui la citent."""
        law = text_hit("LG_FULLTNC-SLD-JORFTEXT000000000001_0Y6X", "LOI n° 2016-1000 du 1er août 2016", "2016-08-01")
        lexis.index("LEGISLATION_FRANCAISE", [*CITING_TEXTS, law], q="2016-99999")
        lexis.index("LEGISLATION_FRANCAISE", CITING_TEXTS, q="2017-99999")
        assert ids(mcp.call("lire_texte_legal", nature="loi", numero="2016-99999")) == [law["id"]]
        others = mcp.call("lire_texte_legal", nature="loi", numero="2017-99999")
        assert "Aucun texte de nature « loi »" in others and "AUTRE nature" in others and len(ids(others)) == 5


class TestUncertainReference:
    """La recherche plein texte rend toujours quelque chose : un résultat voisin n'est pas la référence demandée."""
    ARRETE = "LG_FULLTNC-SLD-JORFTEXT000043000001_0Y6X"
    AUTRE = "LG_FULLTNC-SLD-JORFTEXT000043000002_0Y6X"

    @pytest.fixture(autouse=True)
    def one_arrete(self, lexis):
        lexis.index("LEGISLATION_FRANCAISE", [
            text_hit(self.ARRETE, "Arrêté du 5 mai 2021 relatif aux tarifs", "2021-05-05", nor="TREL2100001A")])
        for doc_id in (self.ARRETE, self.AUTRE):
            lexis.documents[doc_id] = lexis.documents[ID_ORD]

    @pytest.mark.parametrize("tool, args", [(tool, args) for args in [
        {"reference": "arrêté du 12 mars 2020"},  # autre date
        {"reference": "arrêté du 5 mai 2021 relatif aux masques"},  # même date, autre objet
        {"nor": "ABCD0000000A"},
        {"nature": "arrêté", "numero": "2021-5"},
        {"nature": "décret", "numero": "2021-5"},
    ] for tool in ["lire_texte_legal", "jurisprudence_citant", "doctrine_liee",
                   *([] if "reference" in args else ["plan_texte"])]])  # plan_texte : pas de citation libre
    def test_lists_candidates(self, mcp, tool, args):
        out = mcp.call(tool, **args)
        assert not out.startswith("#") and ids(out) == [self.ARRETE] and "rappelez avec `id`" in out

    @pytest.mark.parametrize("args", [
        {"reference": "arrêté du 5 mai 2021 relatif aux tarifs"}, {"nor": "TREL2100001A"}, {"nor": "trel2100001a"}])
    def test_verified_reference_is_certain(self, mcp, args):
        assert mcp.call("lire_texte_legal", **args).startswith("## Arrêté du 5 mai 2021 relatif aux tarifs\n")

    @pytest.mark.parametrize("tool", ["lire_texte_legal", "jurisprudence_citant", "doctrine_liee"])
    def test_a_date_alone_is_said_to_be_uncertain(self, mcp, tool):
        first, _, rest = mcp.call(tool, reference="arrêté du 5 mai 2021").partition("\n\n")
        assert first.startswith("⚠ Anomalie : référence incertaine") and "Arrêté du 5 mai 2021 relatif aux tarifs" in rest

    def test_two_texts_of_the_same_day(self, mcp, lexis):
        lexis.index("LEGISLATION_FRANCAISE", [
            text_hit(self.AUTRE, "Arrêté du 5 mai 2021 relatif aux masques", "2021-05-05")])
        assert ids(mcp.call("lire_texte_legal", reference="arrêté du 5 mai 2021")) == [self.ARRETE, self.AUTRE]
        assert mcp.call("lire_texte_legal", reference="arrêté du 5 mai 2021 relatif aux masques").startswith(
            "## Arrêté du 5 mai 2021 relatif aux masques")

    def test_number_of_a_cited_text_is_not_its_own(self, mcp, lexis):
        """La loi de ratification cite l'ordonnance : elle n'est pas l'ordonnance."""
        lexis.index("LEGISLATION_FRANCAISE", [text_hit(
            self.AUTRE, "LOI n° 2018-287 du 20 avril 2018 ratifiant l'ordonnance n° 2099-9 du 10 février 2016", "2018-04-20")], q="2099-9")
        out = mcp.call("lire_texte_legal", numero="2099-9")
        assert out.startswith("Référence ambiguë") and self.AUTRE in ids(out)

    def test_code_wins_over_contradictory_fields(self, mcp):
        first, _, rest = mcp.call("lire_texte_legal", code="Code civil", article="1240", nature="arrêté").partition("\n\n")
        assert first.startswith("⚠ Anomalie : ") and "`nature` ignoré" in first
        assert rest.startswith("## Code civil, art. 1240")

    def test_id_wins_over_another_article_number(self, mcp):
        first, _, rest = mcp.call("lire_texte_legal", id=ID_1240, article="1241").partition("\n\n")
        assert "celui de l'article 1240, pas de l'article 1241" in first and rest.startswith("## Code civil, art. 1240")
        assert mcp.call("lire_texte_legal", id=ID_1240, article="1240") == rest


@pytest.mark.parametrize("args, message", [
    ({}, "Précisez `code` + `article`"),
    ({"code": "Code civil"}, "plan_texte(code=\"Code civil\")"),
    ({"code": "code du travial", "article": "L. 1"}, "Libellés proches : Code du travail"),
    ({"nature": "loi", "numero": "2099-1"}, "Aucun texte pour « loi n° 2099-1 »"),
    ({"nor": "XXXX0000000X"}, "Aucun texte pour le NOR XXXX0000000X"),
    ({"id": "coucou toi"}, "Identifiant « coucou toi » non reconnu"),
    ({"id": "LEGIARTI000000000001"}, "Aucun document Lexis pour l'id"),
    ({"id": ID_DECISION}, "utilisez `lire_doctrine`, `lire_decision`"),
])
def test_unusable_designations_are_explained(mcp, args, message):
    out = mcp.call("lire_texte_legal", **args)
    assert message in out and "Détails techniques" not in out


@pytest.mark.parametrize("tool, args", [
    ("lire_texte_legal", {"date": "01/01/2019"}),
    ("jurisprudence_citant", {"depuis": "hier"}),
    ("jurisprudence_citant", {"jusqua": "2024-13-01"}),
])
def test_invalid_dates_are_explained(mcp, tool, args):
    out = mcp.call(tool, code="Code civil", article="1240", **args)
    assert out.startswith("❌ Date invalide") and "AAAA-MM-JJ" in out and "Détails techniques" not in out


# ──────────────────────────────────────────────
# plan_texte
# ──────────────────────────────────────────────


class TestPlanTexte:
    LIVRE_I = "LG_SLD-LEGISCTA000032227358_0WJN"

    def test_root(self, mcp):
        out = mcp.call("plan_texte", code=CONSO)
        assert out.startswith(f"## Plan — {CONSO}\n")
        assert "- Partie législative nouvelle [LIMINAIRE → L. 823-2] `LG_SLD-LEGISCTA000032227360_0WJN`" in out
        assert "- Partie réglementaire nouvelle" in out and "Livre Ier" not in out

    def test_node_and_depth(self, mcp, lexis):
        shallow = mcp.call("plan_texte", code=CONSO, noeud=self.LIVRE_I)
        assert shallow.startswith(f"## Plan — {CONSO} › Livre Ier : INFORMATION")
        assert "- Titre Ier : INFORMATION" in shallow and "Chapitre" not in shallow
        assert "  - Chapitre Ier : Obligation générale" in mcp.call(
            "plan_texte", code=CONSO, noeud=self.LIVRE_I, profondeur=2)
        assert "partie" not in shallow.lower()
        assert len(lexis.paths("/navigation/codes/")) == 1  # arbre gardé en mémoire

    def test_legifrance_section_id(self, mcp):
        assert "› Livre Ier" in mcp.call("plan_texte", code=CONSO, noeud="LEGISCTA000032227358")

    @pytest.mark.parametrize("target", [
        {"nature": "loi", "numero": "2016-1691"}, {"id": ID_SAPIN}, {"nor": "ECFM1605542L"}])
    def test_uncodified_text(self, mcp, target):
        out = mcp.call("plan_texte", **target)
        assert out.startswith("## Plan — LOI n° 2016-1691") and "Chapitre III" in out and "(art. 17–18)" in out

    @pytest.mark.parametrize("args, message", [
        ({}, "Précisez `code`"),
        ({"code": CONSO, "noeud": "LG_SLD-LEGISCTA000000000000_0WJN"}, "introuvable dans Code de la consommation"),
        ({"code": "code du travial"}, "Libellés proches : Code du travail"),
        ({"nature": "loi", "numero": "2099-1"}, "Aucun texte pour « loi n° 2099-1 »"),
        ({"id": ID_DECISION}, "n'a pas d'arborescence"),
    ])
    def test_unusable_requests_are_explained(self, mcp, args, message):
        assert message in mcp.call("plan_texte", **args)

    def test_empty_tree(self, mcp, lexis):
        lexis.trees.clear()
        lexis.fail("/navigation/codes/", Resp(200, "{}"))
        assert mcp.call("plan_texte", code=CONSO).startswith("⚠ Anomalie : plan indisponible pour « Code de la consommation »")

    def test_node_without_children(self, mcp, lexis):
        """Normal pour un article du plan ; anormal pour une section."""
        article, section = "LG_SLD-LEGIARTI000000000009_0WJN", "LG_SLD-LEGISCTA000000000009_0WJN"
        lexis.trees[TOC_CONSO] = {"root": [{"doc_id_stable": article, "title": "Article L. 1", "children": []},
                                           {"doc_id_stable": section, "title": "Titre vide", "children": []}]}
        out = mcp.call("plan_texte", code=CONSO, noeud=article)
        assert f"lire_texte_legal(id=\"{article}\")" in out and "Anomalie" not in out
        assert mcp.call("plan_texte", code=CONSO, noeud=section).startswith("⚠ Anomalie : section vide côté Lexis")


# ──────────────────────────────────────────────
# jurisprudence_citant
# ──────────────────────────────────────────────


class TestJurisprudenceCitant:

    @pytest.fixture(autouse=True)
    def decisions(self, lexis):
        lexis.index("JURISPRUDENCE", [
            decision("JP_2019", "Cour de cassation, 1 mars 2019 – n° 18-1", "2019-03-01"),
            decision("JP_2024_0KRH", "Cour de cassation, 1 mars 2024 – n° 23-1", "2024-03-01", codePublication="CPU_CPUBBULL"),
            decision("JP_2024_1_0KRH", "Cour de cassation, 1 mars 2024 – n° 23-1", "2024-03-01"),  # analyse du même arrêt
            decision("JU_2025", "Cour d'appel de Lyon, 5 mai 2025 – n° 24/1", "2025-05-05", court="Cour d'appel"),
        ], citing=ID_1240)

    def cite(self, mcp, **args) -> str:
        return mcp.call("jurisprudence_citant", code="Code civil", article="1240", **args)

    def test_most_recent_first_without_duplicates(self, mcp, lexis):
        out = self.cite(mcp)
        assert out.startswith("## Décisions citant Code civil, art. 1240\n4 décisions — page 1\n")
        assert ids(out) == ["JU_2025", "JP_2024_0KRH", "JP_2019"]
        assert "_1 document de même titre qu'une décision ci-dessus, non répété : `JP_2024_1_0KRH`._" in out
        assert "`JP_2024_0KRH` [publié au Bulletin]" in out and "CPU_" not in out
        assert lexis.last_search.filters == {"typeDoc": ["JURISPRUDENCE"], "legiFiltre": [ID_1240]}

    @pytest.mark.parametrize("target, doc_id", DESIGNATIONS)
    def test_every_way_to_designate_a_text(self, mcp, lexis, target, doc_id):
        mcp.call("jurisprudence_citant", **target)
        assert lexis.last_search.filters["legiFiltre"] == [doc_id]

    @pytest.mark.parametrize("args, expected", [
        ({"depuis": "2024-01-01"}, ["JU_2025", "JP_2024_0KRH"]),
        ({"jusqua": "2024-03-01"}, ["JP_2024_0KRH", "JP_2019"]),  # jour inclus
        ({"depuis": "2019-03-02", "jusqua": "2024-12-31"}, ["JP_2024_0KRH"]),
        ({"juridiction": "Cour d'appel"}, ["JU_2025"]),
        ({"juridiction": "Cass."}, ["JP_2024_0KRH", "JP_2019"]),
        ({"tri": "ancien"}, ["JP_2019", "JP_2024_0KRH", "JU_2025"]),
        ({"tri": "pertinence"}, ["JP_2019", "JP_2024_0KRH", "JU_2025"]),
        ({"taille": 1}, ["JU_2025"]),
        ({"taille": 1, "page": 2}, ["JP_2024_0KRH"]),
    ])
    def test_filters_sort_and_paging(self, mcp, args, expected):
        assert ids(self.cite(mcp, **args)) == expected

    def test_header_recalls_the_filters(self, mcp, lexis):
        out = self.cite(mcp, juridiction="CA", depuis="2024-01-01", jusqua="2025-12-31", q="référé")
        assert "(Cour d'appel, depuis 2024-01-01, jusqu'au 2025-12-31, mot-clé « référé »)" in out
        assert lexis.last_search.body["q"] == "référé"

    def test_next_page_is_announced(self, mcp):
        assert "`page=2`" in self.cite(mcp, taille=2)
        assert "page=" not in self.cite(mcp, taille=2, page=2)

    def test_over_the_lexis_cap(self, mcp, lexis):
        lexis.index("JURISPRUDENCE", [], citing=ID_1240, total=10_000)
        out = self.cite(mcp)
        assert "≥ 10 000 décisions" in out and "NON exhaustive" in out and "`q`" in out

    def test_no_decision(self, mcp):
        assert mcp.call("jurisprudence_citant", nature="loi", numero="2016-1691").endswith("\nAucune décision.")

    def test_past_version_does_not_restrict_the_list(self, mcp, lexis):
        """Lexis rend les mêmes décisions pour toutes les versions d'un article (constaté en direct)."""
        out = mcp.call("jurisprudence_citant", id=ID_700_V2)
        assert "jusqu'au 2013-12-31 seulement, mais Lexis ne distingue pas les versions" in out
        lexis.metadata[ID_700_V2]["legislation"]["dateFinValidite"] = ms("2999-01-01")  # fin connue, à venir
        assert "ne distingue pas" not in mcp.call("jurisprudence_citant", id=ID_700_V2)

    @pytest.mark.parametrize("typed, expected", [
        ("Cour d’appel", ["JU_2025"]), ("cour d\u2019Appel ", ["JU_2025"]), ("Cour\u00a0de\u202fcassation", ["JP_2024_0KRH", "JP_2019"]),
        ("C. cass.", ["JP_2024_0KRH", "JP_2019"])])
    def test_court_name_spelling(self, mcp, typed, expected):
        """Une apostrophe typographique donnait un faux « Aucune décision »."""
        assert ids(self.cite(mcp, juridiction=typed)) == expected

    @pytest.mark.parametrize("typed, near", [
        ("Tribunal de Narnia", "Tribunal"), ("Cour de casation", "Libellés proches : Cour de cassation"),
        ("Cour d'appel de Paris", "Libellés proches : Cour d'appel")])
    def test_unknown_court_is_an_error(self, mcp, lexis, typed, near):
        out = self.cite(mcp, juridiction=typed)
        assert out.startswith(f"❌ Juridiction « {typed} » inconnue de Lexis") and near in out
        assert "Aucune décision" not in out and not lexis.requests

    def test_article_of_a_law(self, mcp, lexis):
        """Lexis ne relie une décision qu'à la loi entière : l'article est cherché dans le texte, et c'est dit."""
        lexis.index("JURISPRUDENCE", [decision("JP_LOI", "Arrêt sur la loi", "2024-01-01")], citing=ID_SAPIN)
        lexis.index("JURISPRUDENCE", [decision("JP_ART_17", "Arrêt sur l'article 17", "2024-02-01")], citing=ID_SAPIN,
                    q='"article 17 de la loi"')
        out = mcp.call("jurisprudence_citant", nature="loi", numero="2016-1691", article="17", q="corruption OU trafic")
        assert out.startswith("⚠ Anomalie : liste approchée") and "« article 17 de la loi »" in out.split("\n")[0]
        assert "relative à la transparence, art. 17 (mot-clé" in out
        assert lexis.last_search.body["q"] == '"article 17 de la loi" ET (corruption OU trafic)'
        assert "Anomalie" not in mcp.call("jurisprudence_citant", nature="loi", numero="2016-1691")
        assert lexis.last_search.body["q"] == ""

    @pytest.mark.parametrize("args, phrase", [
        ({"nature": "ordonnance", "numero": "2016-131", "article": "9"}, "article 9 de l'ordonnance"),
        ({"nor": "ECFM1605542L", "article": "1"}, "article 1er de la loi"),
        ({"reference": "loi n° 2016-1691, art. 17"}, "article 17 de la loi"),
        ({"id": ID_SAPIN, "article": "17"}, "article 17 de la loi"),
    ])
    def test_article_phrase_for_each_designation(self, mcp, lexis, args, phrase):
        mcp.call("jurisprudence_citant", **args)
        assert lexis.last_search.body["q"] == f'"{phrase}"'

    def test_reversed_period_is_an_error(self, mcp, lexis):
        out = self.cite(mcp, depuis="2025-01-01", jusqua="2024-01-01")
        assert out.startswith("❌ Période vide") and not lexis.requests

    @pytest.mark.parametrize("args, message", [
        ({"code": "Code civil"}, "Indiquez un article précis"), ({}, "Précisez `code` + `article`"),
        ({"code": "Code civil", "article": "99999"}, "introuvable dans Code civil")])
    def test_unusable_designations_are_explained(self, mcp, args, message):
        assert message in mcp.call("jurisprudence_citant", **args)


# ──────────────────────────────────────────────
# doctrine_liee
# ──────────────────────────────────────────────


class TestDoctrineLiee:

    @pytest.fixture(autouse=True)
    def doctrine(self, lexis):
        q = '"L. 442-1" "code de commerce"'
        lexis.index("CODES", [article_hit(ID_442_1, "Code de commerce", "NC_CCOMMER", "L. 442-1", "2026-08-15")],
                    q="Code de commerce L. 442-1")
        lexis.index("DOCTRINE", [fascicule("EN_B", "Autre sujet", cites=["L. 441-1"]),
                                 fascicule("EN_A", "Fasc. 270 : Article L. 442-1", cites=["L. 442-1"])], q=q)
        lexis.index("REVUES", [hit("PS_C", "DOCTRINE_REVUE", "Chronique", "2025-03-01")], q=q)

    def test_citing_documents_first(self, mcp):
        out = mcp.call("doctrine_liee", code="Code de commerce", article="L. 442-1")
        assert out.startswith("## Doctrine liée à Code de commerce, art. L. 442-1\n2 résultats plein texte")
        assert ids(out) == ["EN_A", "EN_B"]
        assert "`EN_A` [JurisClasseur Commercial] (2026) ✓ cite l'article\n" in out
        assert out.count("✓ cite l'article") == 1

    def test_reviews(self, mcp, lexis):
        out = mcp.call("doctrine_liee", code="Code de commerce", article="L. 442-1", type_doc="revues")
        assert ids(out) == ["PS_C"] and lexis.last_search.filters == {"typeDoc": ["REVUES"]}

    @pytest.mark.parametrize("target, q", [
        ({"nature": "loi", "numero": "2016-1691"}, '"LOI n° 2016-1691"'),
        ({"nor": "ECFM1605542L"}, '"LOI n° 2016-1691"'),
        ({"nature": "ordonnance", "numero": "2016-131"}, '"Ordonnance n° 2016-131"'),
        ({"id": ID_1240}, '"1240" "code civil"'),
        ({"id": ID_700}, '"700" "code de procédure civile"'),
        ({"reference": "art. 1240 C. civ."}, '"1240" "code civil"'),
    ])
    def test_query_for_each_designation(self, mcp, lexis, target, q):
        mcp.call("doctrine_liee", **target)
        assert lexis.last_search.body["q"] == q

    def test_same_number_different_nature(self, mcp, lexis):
        texts = {"loi": "LOI n° 2099-7 du 1er mars 2099", "décret": "Décret n° 2099-7 du 1er mai 2099"}
        lexis.index("LEGISLATION_FRANCAISE", [
            text_hit(f"LG_FULLTNC-SLD-JORFTEXT00000000000{n}_0Y6X", title, "2025-01-01")
            for n, title in enumerate(texts.values())], q="2099-7")
        for nature, title in texts.items():
            out = mcp.call("doctrine_liee", nature=nature, numero="2099-7")
            assert out.startswith(f"## Doctrine liée à {title}")

    def test_page_and_size(self, mcp, lexis):
        lexis.index("DOCTRINE", [fascicule(f"EN_{n:02}", f"Fasc. {n}") for n in range(40)], q='"1240" "code civil"')
        first = ids(mcp.call("doctrine_liee", code="Code civil", article="1240", taille=5))
        second = ids(mcp.call("doctrine_liee", code="Code civil", article="1240", taille=5, page=2))
        assert len(first) == len(second) == 5 and not set(first) & set(second)

    @pytest.mark.parametrize("taille", [1, 4, 5])
    def test_pages_cover_every_result(self, mcp, lexis, taille):
        """Suivre `page=N+1` jusqu'au bout montre chaque document une fois, les citants en tête de leur fenêtre."""
        docs = [f"EN_{n:02}" for n in range(12)]
        lexis.index("DOCTRINE", [fascicule(d, f"Fasc. {d}", cites=["1240"] if n % 5 == 3 else []) for n, d in enumerate(docs)],
                    q='"1240" "code civil"')
        shown, page = [], 1
        while page:
            out = mcp.call("doctrine_liee", code="Code civil", article="1240", taille=taille, page=page)
            shown += ids(out)
            page = page + 1 if f"`page={page + 1}`" in out else 0
        assert sorted(shown) == docs
        if taille > 1:
            assert shown[0] == "EN_03"

    def test_text_without_number_or_date_is_searched_by_words(self, mcp, lexis):
        """80 caractères de titre cherchés comme une phrase exacte ne trouvaient jamais rien."""
        lexis.index("LEGISLATION_FRANCAISE", [text_hit(ID_ORD, "Avis relatif au tarif du gaz", "2021-05-05", nor="TREL2100001V")], q="TREL2100001V")
        mcp.call("doctrine_liee", nor="TREL2100001V")
        assert lexis.last_search.body["q"] == "Avis relatif au tarif du gaz"

    def test_fascicules_only_by_default(self, mcp, lexis):
        """Le filtre « DOCTRINE » de Lexis ramène aussi des articles de revue. Suivre les pages montre tout le reste."""
        docs = [fascicule(f"EN_{n:02}", f"Fasc. {n}") if n % 3 else hit(f"PS_{n:02}", "DOCTRINE_REVUE", f"Article {n}")
                for n in range(12)]
        docs[4:8] = [hit(f"PS_X{n}", "DOCTRINE_REVUE", "Article") for n in range(4)]  # une fenêtre entière écartée
        lexis.index("DOCTRINE", docs, q='"1240" "code civil"')
        shown, page = [], 1
        while page:
            out = mcp.call("doctrine_liee", code="Code civil", article="1240", taille=2, page=page)
            shown += ids(out)
            page = page + 1 if f"`page={page + 1}`" in out else 0
        assert sorted(shown) == [d["id"] for d in docs if d["id"].startswith("EN_")]
        assert "PS_00" in ids(mcp.call("doctrine_liee", code="Code civil", article="1240", type_doc="DOCTRINE"))

    def test_article_of_a_law_is_said_to_be_ignored(self, mcp):
        out = mcp.call("doctrine_liee", nature="loi", numero="2016-1691", article="17")
        assert out.startswith("⚠ Anomalie : `article` non pris en compte")

    @pytest.mark.parametrize("type_doc, sent", [
        ("fascicules", "DOCTRINE"), ("DOCTRINE", "DOCTRINE"), ("Revues", "REVUES"), ("DOCTRINE_REVUE", "REVUES")])
    def test_type_doc_variants(self, mcp, lexis, type_doc, sent):
        mcp.call("doctrine_liee", code="Code civil", article="1240", type_doc=type_doc)
        assert lexis.last_search.filters == {"typeDoc": [sent]}

    def test_unknown_type_doc_is_explained(self, mcp):
        out = mcp.call("doctrine_liee", code="Code civil", article="1240", type_doc="jurisprudence")
        assert out.startswith("❌ type_doc « jurisprudence » inconnu ici") and "fascicules, revues" in out

    @pytest.mark.parametrize("args, message", [
        ({"code": "Code civil"}, "Indiquez un article"), ({}, "Précisez `code` + `article`"),
        ({"code": "Code civil", "article": "1240"}, "Aucun résultat.")])
    def test_without_result(self, mcp, args, message):
        assert message in mcp.call("doctrine_liee", **args)


# ──────────────────────────────────────────────
# lister_codes
# ──────────────────────────────────────────────


def test_lister_codes(mcp, lexis):
    out = mcp.call("lister_codes")
    assert out.startswith("77 codes.") and "- Code civil  (abrév. : " in out
    filtered = mcp.call("lister_codes", filtre="travail")
    assert "- Code du travail " in filtered and "Code civil" not in filtered
    assert "Aucun code" in mcp.call("lister_codes", filtre="zzzz")
    assert "- Code de procédure civile " in mcp.call("lister_codes", filtre="CPC")  # abréviation affichée
    assert not lexis.requests


@pytest.mark.parametrize("nature", ["Loi", "LOI", " loi "])
def test_nature_is_read_whatever_its_case(mcp, nature):
    assert f"`{ID_SAPIN}`" in mcp.call("lire_texte_legal", nature=nature, numero="2016-1691")
