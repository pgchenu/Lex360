"""Table des matières, extraction de sections et de §, conversion HTML (lex360.text) ; l'outil
`lire_doctrine` lui-même : test_22_mcp_documents."""

from __future__ import annotations

import json

import pytest

from lex360.text import (
    build_toc,
    extract_sections,
    html_to_markdown,
    toc_to_dict,
)

SAMPLE_HTML = """
<html><body>
<h1>Introduction</h1>
<p>Texte d'intro.</p>

<h1>Régime juridique</h1>
<p>Présentation générale du régime.</p>

<h2>Conditions</h2>
<p>Première condition. Deuxième condition.</p>

<h3>Condition particulière</h3>
<p>Détails sur la condition particulière.</p>

<h2>Effets</h2>
<p>Effets juridiques.</p>

<h1>Sanctions</h1>
<p>Sanctions encourues.</p>
</body></html>
"""

# Saut de niveau h1 -> h3 sans h2 intermédiaire.
SKIPPED_LEVEL_HTML = """
<html><body>
<h1>Titre A</h1>
<h3>Titre A.1</h3>
<p>...</p>
<h1>Titre B</h1>
</body></html>
"""

SHORT_HTML = "<html><body><p>Quelques mots.</p></body></html>"


class TestBuildToc:

    def test_uids_hierarchical(self):
        roots, by_uid = build_toc(html_to_markdown(SAMPLE_HTML))
        # Trois h1 → s1, s2, s3
        assert [r.uid for r in roots] == ["s1", "s2", "s3"]
        assert roots[0].title == "Introduction"
        assert roots[1].title == "Régime juridique"
        # s2 a deux enfants h2 → s2.1, s2.2
        assert [c.uid for c in roots[1].children] == ["s2.1", "s2.2"]
        # s2.1 a un h3 → s2.1.1
        assert [c.uid for c in roots[1].children[0].children] == ["s2.1.1"]
        assert by_uid["s2.1.1"].title == "Condition particulière"

    def test_skipped_level_attaches_to_nearest_lower(self):
        roots, by_uid = build_toc(html_to_markdown(SKIPPED_LEVEL_HTML))
        # h1 → s1, h3 attaché à s1 → s1.1, h1 → s2
        assert "s1.1" in by_uid
        assert by_uid["s1.1"].title == "Titre A.1"
        assert by_uid["s1.1"].level == 3
        assert [r.uid for r in roots] == ["s1", "s2"]

    def test_no_headings(self):
        roots, by_uid = build_toc(html_to_markdown(SHORT_HTML))
        assert roots == []
        assert by_uid == {}

    def test_nested_headings_keep_their_own_text(self):
        """Forme des articles de revue : un titre dans un autre décalait toutes les sections suivantes."""
        md = html_to_markdown("<html><body><h2>Titre <h3>Sous-titre</h3></h2><p>Un.</p><h2>Suite</h2><p>Deux.</p></body></html>")
        roots, _ = build_toc(md)
        assert roots[-1].title == "Suite" and "Deux." in roots[-1].text and "Un." not in roots[-1].text

    def test_breadcrumb(self):
        _, by_uid = build_toc(html_to_markdown(SAMPLE_HTML))
        assert by_uid["s2.1.1"].breadcrumb == (
            "Régime juridique > Conditions > Condition particulière"
        )


class TestExtractSections:

    @pytest.fixture
    def by_uid(self):
        return build_toc(html_to_markdown(SAMPLE_HTML))[1]

    def test_subtree_includes_descendants(self, by_uid):
        out = extract_sections(["s2"], by_uid)
        assert out.startswith("<!-- s2 — Régime juridique -->")
        assert "Régime juridique" in out
        assert "Conditions" in out
        assert "Condition particulière" in out
        assert "Effets" in out
        # Pas de fuite dans s3
        assert "Sanctions" not in out

    def test_leaf_excludes_following_sibling(self, by_uid):
        out = extract_sections(["s2.1"], by_uid)
        assert "Conditions" in out
        assert "Condition particulière" in out  # descendant inclus
        assert "Effets" not in out  # frère, exclu
        assert out.startswith("<!-- s2.1 — Régime juridique > Conditions -->")

    def test_unknown_uid_marker(self, by_uid):
        out = extract_sections(["s99"], by_uid)
        assert out.startswith("⚠ Anomalie : ") and out.endswith("\n\n<!-- s99 not found -->")

    def test_multiple_sections_separated(self, by_uid):
        out = extract_sections(["s1", "s3"], by_uid)
        assert "Anomalie" not in out
        assert "<!-- s1 — Introduction -->" in out
        assert "<!-- s3 — Sanctions -->" in out
        assert "\n\n---\n\n" in out


class TestTocToDict:

    def test_shape(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, _ = build_toc(markdown)
        d = toc_to_dict(roots, markdown, doc_id="EN_TEST")

        assert d["doc_id"] == "EN_TEST"
        assert d["title"] == "Introduction"
        assert d["char_count_total"] == len(markdown)
        assert isinstance(d["sections"], list)
        assert d["sections"][0]["uid"] == "s1"
        assert "chars" in d["sections"][0]

    def test_chars_monotonic(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, _ = build_toc(markdown)
        d = toc_to_dict(roots, markdown)

        # s2 doit contenir au moins autant de caractères que la somme de ses enfants
        s2 = next(s for s in d["sections"] if s["uid"] == "s2")
        children_sum = sum(c["chars"] for c in s2.get("children", []))
        assert s2["chars"] >= children_sum

    def test_json_serializable(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, _ = build_toc(markdown)
        d = toc_to_dict(roots, markdown, doc_id="X")
        # Doit s'encoder sans erreur
        json.dumps(d, ensure_ascii=False)


# ──────────────────────────────────────────────
# Paragraphes « § » demandés, pagination
# ──────────────────────────────────────────────


class TestParagraphs:

    @pytest.mark.parametrize("spec, expected", [
        ("16", [16]), ("16-18", [16, 17, 18]), ("16 à 18", [16, 17, 18]), ("18-16", [16, 17, 18]),
        ("16,22 ; 30–31", [16, 22, 30, 31]), ("§ 5", [5]), ("1-50", list(range(1, 51))),
    ])
    def test_parse_paragraph_spec(self, spec, expected):
        from lex360.text import parse_paragraph_spec
        assert parse_paragraph_spec(spec) == expected

    @pytest.mark.parametrize("spec", ["abc", "", "16-x", "1-999999999"])
    def test_parse_paragraph_spec_rejects(self, spec):
        from lex360.text import parse_paragraph_spec
        with pytest.raises(ValueError):
            parse_paragraph_spec(spec)

    def test_paragraph_header_never_ends_a_page(self):
        """`<!-- § n — … -->` reporté avec son texte sur la page suivante."""
        from lex360.pagination import paginate
        blocks = [f"<!-- § {n} — Section -->\n§ {n} " + "Texte. " * 60 for n in range(1, 8)]
        text = "\n\n---\n\n".join(blocks)
        page, pages = 1, []
        while True:
            out = paginate(text, 1000, page)
            body = out.rsplit("\n\n_[page", 1)[0]
            pages.append(body)
            last = [x for x in body.split("\n") if x.strip()][-1]
            assert not last.startswith(("<!--", "---", "#")), (page, last)
            if "suite : même appel" not in out:
                break
            page += 1
        for n in range(1, 8):  # rien de perdu
            assert sum(p.count(f"<!-- § {n} — Section -->") for p in pages) == 1


# ──────────────────────────────────────────────
# Espaces entre éléments : jamais de mots soudés (formes réelles du HTML Lexis, contenu fictif)
# ──────────────────────────────────────────────

_WELDED_HTML = (
    '<html><body>'
    '<div class="contributeurs"><div class="contributeur">'
    '<span class="bold fontSize16">Jeanne  Exemple</span>'
    '<span class="bio"><br/>Professeure à l\'université</span></div></div>'
    '<h2 class="titleLvl1">I. <a class="noColor paraNum"> </a><span class="editable">'
    '<a class="noColor paraNum"> </a>Introduction</span><br/><a class="paraNum"> </a></h2>'
    '<h2 class="titleLvl3">1° <a class="paraNum"> </a><span><a class="paraNum"> </a>'
    'Obligation de loyauté</span></h2>'
    '<h2 class="titleLvl4"><a class="noColor paraNum"><span class="pnum">§ 2 </span> </a>'
    '<span class="editable"> Enjeu. Mise à jour</span><br/></h2>'
    '<div><a class="noColor paraNum"><span class="pnum">§ 3 </span></a>'
    '<span>Texte <b>gras</b> et <i> italique </i>suivi.</span></div>'
    '<!--line-->'
    '<table><tr><td><span>Cour</span> <span>d\'appel</span></td></tr></table>'
    '</body></html>'
)

_DECISION_HTML = (
    '<html><body><div id="jurisprudence">'
    '<div class="marginTop14"><h2><div>Cour de cassation</div><h2>Assemblée plénière</h2></h2>'
    '<h2>28 Juin 2024</h2><div class="headLine"><!--line--></div>'
    '<p>Attendu <span>que</span><span> le</span> moyen.</p></div></body></html>'
)


class TestNoWeldedWords:

    def test_markdown_headings_and_inline(self):
        md = html_to_markdown(_WELDED_HTML)
        assert "Jeanne Exemple Professeure à l'université" in md
        assert "\n# I. Introduction\n" in md
        assert "\n### 1° Obligation de loyauté\n" in md
        assert "\n#### § 2 Enjeu. Mise à jour\n" in md
        assert "§ 3 Texte **gras** et *italique* suivi." in md
        assert "Cour d'appel" in md
        assert "line" not in md  # commentaire HTML

    def test_toc_titles(self):
        _, by_uid = build_toc(html_to_markdown(_WELDED_HTML))
        assert {uid: node.title for uid, node in by_uid.items()} == {
            "s1": "I. Introduction", "s1.1": "1° Obligation de loyauté", "s1.1.1": "§ 2 Enjeu. Mise à jour"}

    def test_paragraph_regex_still_matches(self):
        from lex360.text import extract_paragraphs
        md = html_to_markdown(_WELDED_HTML)
        out = extract_paragraphs(md, [2, 3])
        assert "## § 2 Enjeu" in out and "§ 3 Texte" in out

    def test_decision_text(self):
        from lex360.text import html_to_text
        txt = html_to_text(_DECISION_HTML)
        assert "Cour de cassation Assemblée plénière" in txt
        assert "Attendu que le moyen." in txt
        assert "line" not in txt


class TestLineBreaks:

    @pytest.mark.parametrize("body, expected", [
        ("<p><br/>Un. <br/>Deux.</p>", "Un.\n\nDeux."),
        ("<p>Un. <b>Deux.<br/>Trois.</b></p>", "Un. **Deux.**\n\n**Trois.**"),  # gras de part et d'autre
        ("<p>Un.<br/><br/> <br/>Deux.</p>", "Un.\n\nDeux."),
        ("<div>Un.<br/>Deux.<p>Trois.</p></div>", "Un.\n\nDeux.\n\nTrois."),  # hors paragraphe
        ("<table><tr><td>a<br/>b</td></tr></table>", "| a b |\n| --- |"),
        ("<ul><li>a<br/>b</li></ul>", "- a b"),
        ("<h2>Titre<br/>long</h2><p>Un.</p>", "## Titre long\n\nUn."),
    ])
    def test_kept_as_paragraphs_on_demand(self, body, expected):
        page = f"<html><body>{body}</body></html>"
        assert html_to_markdown(page, keep_breaks=True) == expected
        assert "\ue000" not in html_to_markdown(page)

    def test_only_a_space_otherwise(self):
        assert html_to_markdown("<html><body><p>Un.<br/>Deux.</p></body></html>") == "Un. Deux."


_NESTED_LIST_HTML = (
    "<html><body><p>Trois catégories :</p><ul>"
    "<li><span>1. Le cours d'eau ;</span></li>"
    "<li><span>3. Les ouvrages, c'est-à-dire : </span>"
    "<ul><li>le canal,</li><li>le bras principal.</li></ul></li>"
    "<div>Note placée dans la liste</div>"
    "</ul><table><tr><td>a | b</td><td>c</td></tr></table></body></html>"
)


class TestNothingLost:
    """Constats du corpus local : le texte d'un <li> qui contient une sous-liste était perdu."""

    def test_markdown_list_item_with_sublist_keeps_its_text(self):
        md = html_to_markdown(_NESTED_LIST_HTML)
        assert "- 1. Le cours d'eau ;" in md
        assert "- 3. Les ouvrages, c'est-à-dire :\n  - le canal,\n  - le bras principal." in md
        assert "Note placée dans la liste" in md
        assert "| a \\| b | c |" in md

    def test_text_list_keeps_items_outside_li(self):
        from lex360.text import html_to_text
        txt = html_to_text(_NESTED_LIST_HTML)
        assert "3. Les ouvrages, c'est-à-dire : le canal, le bras principal." in txt
        assert "Note placée dans la liste" in txt
