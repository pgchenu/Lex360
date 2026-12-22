"""Tests des primitives ToC + extraction de sections (text.py + client + MCP)."""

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
        roots, by_uid = build_toc(SAMPLE_HTML)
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
        roots, by_uid = build_toc(SKIPPED_LEVEL_HTML)
        # h1 → s1, h3 attaché à s1 → s1.1, h1 → s2
        assert "s1.1" in by_uid
        assert by_uid["s1.1"].title == "Titre A.1"
        assert by_uid["s1.1"].level == 3
        assert [r.uid for r in roots] == ["s1", "s2"]

    def test_no_headings(self):
        roots, by_uid = build_toc(SHORT_HTML)
        assert roots == []
        assert by_uid == {}

    def test_breadcrumb(self):
        _, by_uid = build_toc(SAMPLE_HTML)
        assert by_uid["s2.1.1"].breadcrumb == (
            "Régime juridique > Conditions > Condition particulière"
        )


class TestExtractSections:

    def test_subtree_includes_descendants(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, by_uid = build_toc(SAMPLE_HTML)
        out = extract_sections(markdown, ["s2"], roots, by_uid)

        assert out.startswith("<!-- s2 — Régime juridique -->")
        assert "Régime juridique" in out
        assert "Conditions" in out
        assert "Condition particulière" in out
        assert "Effets" in out
        # Pas de fuite dans s3
        assert "Sanctions" not in out

    def test_leaf_excludes_following_sibling(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, by_uid = build_toc(SAMPLE_HTML)
        out = extract_sections(markdown, ["s2.1"], roots, by_uid)

        assert "Conditions" in out
        assert "Condition particulière" in out  # descendant inclus
        assert "Effets" not in out  # frère, exclu
        assert out.startswith("<!-- s2.1 — Régime juridique > Conditions -->")

    def test_unknown_uid_marker(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, by_uid = build_toc(SAMPLE_HTML)
        out = extract_sections(markdown, ["s99"], roots, by_uid)
        assert out == "<!-- s99 not found -->"

    def test_multiple_sections_separated(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, by_uid = build_toc(SAMPLE_HTML)
        out = extract_sections(markdown, ["s1", "s3"], roots, by_uid)
        assert "<!-- s1 — Introduction -->" in out
        assert "<!-- s3 — Sanctions -->" in out
        assert "\n\n---\n\n" in out


class TestTocToDict:

    def test_shape(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, _ = build_toc(SAMPLE_HTML)
        d = toc_to_dict(roots, markdown, doc_id="EN_TEST")

        assert d["doc_id"] == "EN_TEST"
        assert d["title"] == "Introduction"
        assert d["char_count_total"] == len(markdown)
        assert isinstance(d["sections"], list)
        assert d["sections"][0]["uid"] == "s1"
        assert "chars" in d["sections"][0]

    def test_chars_monotonic(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, _ = build_toc(SAMPLE_HTML)
        d = toc_to_dict(roots, markdown)

        # s2 doit contenir au moins autant de caractères que la somme de ses enfants
        s2 = next(s for s in d["sections"] if s["uid"] == "s2")
        children_sum = sum(c["chars"] for c in s2.get("children", []))
        assert s2["chars"] >= children_sum

    def test_json_serializable(self):
        markdown = html_to_markdown(SAMPLE_HTML)
        roots, _ = build_toc(SAMPLE_HTML)
        d = toc_to_dict(roots, markdown, doc_id="X")
        # Doit s'encoder sans erreur
        json.dumps(d, ensure_ascii=False)


# ──────────────────────────────────────────────
# Wiring MCP : _lire_doctrine_impl avec stub client
# ──────────────────────────────────────────────


class _StubClient:
    """Minimal stand-in pour Lex360Client : intercepte get_doctrine."""

    def __init__(self, html: str):
        self._html = html

    def get_doctrine(self, doc_id, *, sections=None):
        # Réutilise la logique réelle en simulant get_content
        from lex360.client import _TOC_FALLBACK_THRESHOLD
        from lex360.text import (
            build_toc,
            extract_sections,
            html_to_markdown,
            toc_to_dict,
        )

        markdown = html_to_markdown(self._html)
        roots, by_uid = build_toc(self._html)

        if sections == ["*"]:
            return markdown
        if sections:
            return extract_sections(markdown, sections, roots, by_uid)
        if not roots or len(markdown) < _TOC_FALLBACK_THRESHOLD:
            return markdown
        return toc_to_dict(roots, markdown, doc_id=doc_id)


# Document long pour forcer la ToC (au-dessus du seuil de 3000)
LONG_HTML = (
    "<html><body>"
    + "".join(
        f"<h1>Section {i}</h1><p>{'Lorem ipsum ' * 80}</p>"
        for i in range(1, 8)
    )
    + "</body></html>"
)


class TestLireDoctrineImpl:

    def test_default_returns_toc_json(self):
        from lex360.mcp_server import _lire_doctrine_impl
        out = _lire_doctrine_impl(_StubClient(LONG_HTML), "EN_TEST")
        assert isinstance(out, str)
        data = json.loads(out)
        assert data["doc_id"] == "EN_TEST"
        assert data["sections"][0]["uid"] == "s1"

    def test_sections_star_returns_full_markdown(self):
        from lex360.mcp_server import _lire_doctrine_impl
        out = _lire_doctrine_impl(_StubClient(LONG_HTML), "EN_TEST", sections=["*"])
        assert isinstance(out, str)
        assert "# Section 1" in out
        assert "# Section 7" in out
        # Pas du JSON
        with pytest.raises(json.JSONDecodeError):
            json.loads(out)

    def test_sections_uid_returns_subtree(self):
        from lex360.mcp_server import _lire_doctrine_impl
        out = _lire_doctrine_impl(_StubClient(LONG_HTML), "EN_TEST", sections=["s2"])
        assert out.startswith("<!-- s2 — Section 2 -->")
        assert "Section 2" in out
        assert "Section 3" not in out  # frère exclu

    def test_short_doc_fast_path(self):
        from lex360.mcp_server import _lire_doctrine_impl
        out = _lire_doctrine_impl(_StubClient(SHORT_HTML), "EN_TEST")
        # Fast-path : pas de JSON, retourne le markdown brut
        assert "Quelques mots." in out
        with pytest.raises(json.JSONDecodeError):
            json.loads(out)


# ──────────────────────────────────────────────
# Fascicule JurisClasseur : dates, paragraphes « § », pagination
# ──────────────────────────────────────────────

# Forme du HTML Lexis d'un fascicule (contenu fictif) : en-tête `dateDoc`, accès aux mises à jour,
# paragraphes `<span class="pnum">§ n </span>`, bloc de mise à jour titré « § n… » après le paragraphe.
FASCICULE_HTML = (
    '<html><body><div class="bold fascInfos">JurisClasseur Exemple</div>'
    '<div class="dateDoc"><span>Première publication : 15 février 2023</span><br/>'
    '<span>Dernière mise à jour : 1er mars 2026</span></div>'
    '<div><p>Accès direct aux sections mises à jour</p>'
    '<p>Mise à jour du 1er mars 2026 - § 2 Régime. Conditions</p></div>'
    '<h2>Introduction</h2>'
    '<div><a class="noColor paraNum" name="PNUM_1"><span class="pnum">§ 1 </span></a>'
    '<span>Notion. ' + "Texte du premier paragraphe. " * 40 + '</span></div>'
    '<h2>I. Régime</h2>'
    '<div><a class="noColor paraNum" name="PNUM_2"><span class="pnum">§ 2 </span></a>'
    '<span>Conditions. ' + "Texte du deuxième paragraphe. " * 40 + '</span>'
    '<p>Suite du deuxième paragraphe.</p></div>'
    '<h3>§ 2 Régime. Conditions</h3><p>Note de mise à jour : arrêt récent.</p>'
    '<div><a class="noColor paraNum" name="PNUM_3"><span class="pnum">§ 3 </span></a>'
    '<span>Effets. ' + "Texte du troisième paragraphe. " * 40 + '</span></div>'
    '<h2>II. Sanctions</h2>'
    '<div><a class="noColor paraNum" name="PNUM_12"><span class="pnum">§ 12 </span></a>'
    '<span>Sanctions. ' + "Texte du douzième paragraphe. " * 40 + '</span></div>'
    '</body></html>'
)


def _fascicule_client():
    from tests.conftest import sse_stream, stub_client
    return stub_client(get_text=sse_stream(FASCICULE_HTML))


class TestFascicule:

    def test_toc_carries_dates_and_paragraph_range(self):
        from lex360.mcp_server import _lire_doctrine_impl
        data = json.loads(_lire_doctrine_impl(_fascicule_client(), "EN_TEST"))
        assert data["premiere_publication"] == "15 février 2023"
        assert data["derniere_mise_a_jour"] == "1er mars 2026"
        assert data["paragraphes"] == "§ 1 à § 12"
        assert data["paragraphes_mis_a_jour"] == [2]
        assert list(data)[-1] == "sections" and data["sections"][0]["title"] == "Introduction"

    def test_paragraph_with_its_update_block(self):
        from lex360.mcp_server import _lire_doctrine_impl
        out = _lire_doctrine_impl(_fascicule_client(), "EN_TEST", paragraphes="2")
        assert out.startswith("<!-- § 2 — I. Régime -->\n§ 2")
        assert "Suite du deuxième paragraphe." in out
        assert "Note de mise à jour : arrêt récent." in out  # bloc « § 2 » rattaché
        assert "premier paragraphe" not in out and "troisième" not in out

    def test_paragraph_ranges_and_missing(self):
        from lex360.mcp_server import _lire_doctrine_impl
        out = _lire_doctrine_impl(_fascicule_client(), "EN_TEST", paragraphes="§ 1 à 3, 12, 99")
        for n in (1, 2, 3, 12):
            assert f"<!-- § {n} — " in out
        assert "<!-- § 99 not found -->" in out
        assert out.count("\n\n---\n\n") == 4
        assert "<!-- § 12 — II. Sanctions -->" in out

    @pytest.mark.parametrize("spec, expected", [
        ("16", [16]), ("16-18", [16, 17, 18]), ("16 à 18", [16, 17, 18]), ("18-16", [16, 17, 18]),
        ("16,22 ; 30–31", [16, 22, 30, 31]), ("§ 5", [5]), ("1-500", list(range(1, 41))),
    ])
    def test_parse_paragraph_spec(self, spec, expected):
        from lex360.text import parse_paragraph_spec
        assert parse_paragraph_spec(spec) == expected

    @pytest.mark.parametrize("spec", ["abc", "", "16-x"])
    def test_parse_paragraph_spec_rejects(self, spec):
        from lex360.text import parse_paragraph_spec
        with pytest.raises(ValueError):
            parse_paragraph_spec(spec)

    def test_markdown_is_paginated(self):
        from lex360.mcp_server import _lire_doctrine_impl
        c = _fascicule_client()
        p1 = _lire_doctrine_impl(c, "EN_TEST", sections=["*"], max_car=1000)
        assert "_[page 1/" in p1 and p1.endswith("— suite : même appel avec `page=2`]_")
        assert p1.count("page=2") == 1  # une seule indication de suite
        p2 = _lire_doctrine_impl(c, "EN_TEST", sections=["*"], max_car=1000, page=2)
        assert "_[page 2/" in p2 and p2 != p1
        # défaut 8000 : sections courtes non paginées
        assert "_[page" not in _lire_doctrine_impl(c, "EN_TEST", sections=["s1"])

    def test_toc_title_is_the_fascicle_title(self):
        """Méta `hierlev` (collection soudée au n° de fascicule) plutôt que « Points-clés »."""
        from lex360.mcp_server import _lire_doctrine_impl
        from tests.conftest import sse_stream, stub_client
        html = FASCICULE_HTML.replace(
            "<body>", '<body><div id="Fascicule"><meta name="hierlev" content="JurisClasseur '
            'ExempleFasc. 18-40 : Droit d&#x2019;exemple&#xA;   "/><h2>Points-clés</h2>', 1)
        data = json.loads(_lire_doctrine_impl(stub_client(get_text=sse_stream(html)), "EN_TEST"))
        assert data["title"] == "Fasc. 18-40 : Droit d’exemple"
        assert data["sections"][0]["title"] == "Points-clés"
        # sans méta (article de revue) : premier titre, comme avant
        data = json.loads(_lire_doctrine_impl(_fascicule_client(), "EN_TEST"))
        assert data["title"] == "Introduction"

    def test_page_beyond_last_is_explicit(self):
        from lex360.mcp_server import _lire_doctrine_impl
        c = _fascicule_client()
        p1 = _lire_doctrine_impl(c, "EN_TEST", sections=["*"], max_car=1000)
        total = int(p1.rsplit("_[page 1/", 1)[1].split(" ")[0])
        out = _lire_doctrine_impl(c, "EN_TEST", sections=["*"], max_car=1000, page=total + 5)
        assert out == f"_Page {total + 5} inexistante : {total} pages au total (`page=1` à `page={total}`)._"
        short = _lire_doctrine_impl(c, "EN_TEST", sections=["s1"], page=3)
        assert short == "_Page 3 inexistante : 1 page au total (`page=1`)._"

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
        assert "## I. Introduction" in md
        assert "## 1° Obligation de loyauté" in md
        assert "## § 2 Enjeu. Mise à jour" in md
        assert "§ 3 Texte **gras** et *italique* suivi." in md
        assert "Cour d'appel" in md
        assert "line" not in md  # commentaire HTML

    def test_toc_titles(self):
        roots, _ = build_toc(_WELDED_HTML)
        assert [r.title for r in roots] == ["I. Introduction", "1° Obligation de loyauté",
                                            "§ 2 Enjeu. Mise à jour"]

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
