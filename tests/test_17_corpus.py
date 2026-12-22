"""Non-régression de la conversion HTML → Markdown/texte sur un corpus local de vrais documents.

Le corpus (flux SSE bruts de Lexis 360) vit HORS du dépôt : `LEX360_CORPUS_DIR`, sinon
`~/.lex360/corpus/`, constitué par `scripts/corpus.py` (voir docs/technique.md, « Corpus
local »). Sans corpus, tous ces tests sont ignorés (cas de la CI). Marqueur : `corpus`.

Principe : un espace en trop vaut mieux qu'un mot soudé ou un paragraphe perdu. Le texte
de référence est celui qu'afficherait un navigateur (blancs du HTML, saut aux éléments de
bloc) : une soudure déjà présente chez Lexis (« domaniauxObligation ») n'est pas imputée
à la conversion.
"""

from __future__ import annotations

import json
import re

import pytest
from bs4 import BeautifulSoup, NavigableString, Tag

from lex360.legis.article import parse_article_html
from lex360.text import (
    document_html,
    fascicule_info,
    fascicule_title,
    html_to_markdown,
    html_to_text,
)
from tests.samples import corpus_dir, corpus_ids, corpus_stream

pytestmark = pytest.mark.corpus

IDS = corpus_ids()
if not IDS:
    pytest.skip(f"corpus absent ({corpus_dir()}) : voir scripts/corpus.py", allow_module_level=True)

# Éléments qu'un navigateur affiche sur leur propre ligne.
_BLOCK = {"p", "div", "section", "article", "aside", "header", "footer", "main", "nav",
          "figure", "figcaption", "blockquote", "pre", "hr", "table", "tr", "td", "th",
          "caption", "ul", "ol", "li", "dl", "dt", "dd", "h1", "h2", "h3", "h4", "h5", "h6",
          "br", "title"}

# Soudures typiques : minuscule puis majuscule (« contratLe »), fin de phrase collée
# (« contrat.Le »), numéro de paragraphe collé (« § 12Le »).
WELD_RES = [
    re.compile(r"[a-zà-ÿ][A-ZÀ-Ý]"),
    re.compile(r"[a-zà-ÿ]{2}[.;:!?][A-ZÀ-Ý][a-zà-ÿ]"),
]
PNUM_WELD_RE = re.compile(r"§\s?\d+[A-Za-zÀ-ÿ]")
_EDGE = "\"'«»()[]{}.,;:!?…*_^|#>-–—“”‘’"
_MD = re.compile(r"[*^|]")


def _html(doc_id: str) -> str:
    return document_html(corpus_stream(doc_id), doc_id)


def reference_text(html: str) -> str:
    """Texte « navigateur » : les blancs du HTML, un saut de ligne autour des blocs."""
    soup = BeautifulSoup(html, "html.parser")
    for t in soup.find_all(["style", "script", "link", "head"]):
        t.decompose()
    out: list[str] = []

    def walk(el: Tag) -> None:
        for child in el.children:
            if type(child) is NavigableString:
                out.append(str(child))
            elif isinstance(child, Tag):
                block = child.name in _BLOCK
                if block:
                    out.append("\n")
                walk(child)
                if block:
                    out.append("\n")

    walk(soup.find("body") or soup)
    return "".join(out)


def _tokens(text: str) -> set[str]:
    return {t.strip(_EDGE) for t in _MD.sub("", text).split()}


def introduced_welds(output: str, reference: str) -> list[str]:
    """Mots soudés de `output` absents du texte de référence (soudure due à la conversion)."""
    ref = _tokens(reference)
    found = set()
    for tok in _tokens(output):
        if tok and tok not in ref and any(r.search(tok) for r in WELD_RES):
            found.add(tok)
    return sorted(found)


_TEXT_BLOCKS = ["p", "li", "td", "th", "dd", "dt", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"]
_NESTED = ("p", "ul", "ol", "table", "blockquote")


def _own_text(el: Tag) -> str:
    """Texte propre d'un bloc, sans celui de ses paragraphes, listes ou tableaux imbriqués."""
    out = []
    for s in el.find_all(string=True):
        if type(s) is not NavigableString:
            continue
        p = s.parent
        while p is not None and p is not el and p.name not in _NESTED:
            p = p.parent
        if p is el:
            out.append(str(s))
    return "".join(out)


def lost_paragraphs(output: str, html: str, min_chars: int = 20) -> list[str]:
    """Blocs du HTML (paragraphes, éléments de liste, cellules, titres) dont le texte propre
    (blancs et balisage Markdown ignorés) manque dans `output`."""
    squash = re.compile(r"[\s*^|>#\\]+")
    out = squash.sub("", output)
    soup = BeautifulSoup(html, "html.parser")
    for t in soup.find_all(["style", "script", "head"]):
        t.decompose()
    lost = []
    for el in (soup.find("body") or soup).find_all(_TEXT_BLOCKS):
        txt = squash.sub("", _own_text(el))
        if len(txt) >= min_chars and txt not in out:
            lost.append(f"<{el.name}> " + _own_text(el).strip()[:100])
    return lost


def _render(doc_id: str, html: str) -> str:
    """Rendu servi à l'agent pour ce type de document (Markdown ou texte)."""
    if doc_id.startswith(("EN_", "PS_", "FP_", "FO_", "KC_")):
        return html_to_markdown(html)
    if doc_id.startswith("LG_"):
        art = parse_article_html(html)
        nota = f"NOTA : {art['nota']}" if art["nota"] else ""
        return "\n\n".join([*art["banner"], art["corps"], nota, *art["related"], art["ann_author"] or "",
                            *(f"{s['title']}\n{s['text']}" for s in art["annotations"])])
    return html_to_text(html)


@pytest.fixture(scope="module")
def docs():
    cache: dict[str, tuple[str, str]] = {}

    def get(doc_id: str) -> tuple[str, str]:
        if doc_id not in cache:
            html = _html(doc_id)
            cache[doc_id] = (html, _render(doc_id, html))
        return cache[doc_id]

    return get


@pytest.mark.parametrize("doc_id", IDS)
def test_not_empty(docs, doc_id):
    html, out = docs(doc_id)
    if doc_id.startswith("LG_"):  # un article peut tenir en une phrase (C. trav. L. 1332-5)
        assert parse_article_html(html)["corps"].strip(), out[:300]
    else:
        assert len(out.strip()) > 200, out[:300]


@pytest.mark.parametrize("doc_id", IDS)
def test_no_welded_words(docs, doc_id):
    html, out = docs(doc_id)
    welds = introduced_welds(out, reference_text(html))
    assert not welds, f"{len(welds)} mot(s) soudé(s) par la conversion : {welds[:30]}"


@pytest.mark.parametrize("doc_id", IDS)
def test_no_welded_paragraph_number(docs, doc_id):
    _, out = docs(doc_id)
    bad = sorted({m.group(0) for m in PNUM_WELD_RE.finditer(out)})
    assert not bad, f"numéros de paragraphe collés au texte : {bad[:20]}"


@pytest.mark.parametrize("doc_id", IDS)
def test_no_lost_paragraph(docs, doc_id):
    html, out = docs(doc_id)
    lost = lost_paragraphs(out, html)
    if doc_id.startswith("LG_"):
        # Écartés exprès par legis : mention de copyright de la DILA ; le titre « Annotations
        # LexisNexis » est remplacé par l'en-tête de format_annotations.
        lost = [x for x in lost if "© Direction légale" not in x and "Annotations LexisNexis" not in x]
    assert not lost, f"{len(lost)} paragraphe(s) perdu(s) : {lost[:5]}"


@pytest.mark.parametrize("doc_id", [i for i in IDS if not i.startswith("LG_")])
@pytest.mark.parametrize("convert", [html_to_markdown, html_to_text], ids=["markdown", "texte"])
def test_both_converters(docs, doc_id, convert):
    """`Lex360Client.get_document` peut rendre tout document dans l'un ou l'autre mode."""
    html, _ = docs(doc_id)
    out = convert(html)
    assert len(out) > 200
    assert not introduced_welds(out, reference_text(html))
    assert not lost_paragraphs(out, html)


@pytest.mark.parametrize("doc_id", [i for i in IDS if i.startswith("LG_")])
def test_article_block_is_complete(docs, doc_id):
    """Chaque mot de l'article (tableaux et NOTA compris) est rendu ; seuls ses titres et la mention DILA manquent."""
    html, out = docs(doc_id)
    block = BeautifulSoup(html, "html.parser").select_one("div.articleBlock")
    for el in block.select("p"):
        if set(el.get("class") or []) & {"titleLvl1", "titleLvl2", "titleLvl3", "grayPara"} or "© Direction" in el.get_text():
            el.decompose()
    missing = {w for w in _tokens(reference_text(str(block))) if w and w not in out}
    assert not missing


FASCICULES = [i for i in IDS if i.startswith("EN_")]


@pytest.mark.parametrize("doc_id", FASCICULES)
def test_paragraph_range_matches_pnum(docs, doc_id):
    html, md = docs(doc_id)
    soup = BeautifulSoup(html, "html.parser")
    nums = [int(m.group(0)) for s in soup.select("span.pnum") if (m := re.search(r"\d+", s.get_text()))]
    if not nums:
        pytest.skip("pas de § numérotés")
    info = fascicule_info(md)
    assert info.get("paragraphes") == f"§ {min(nums)} à § {max(nums)}"


@pytest.mark.parametrize("doc_id", FASCICULES)
def test_toc_title_is_fascicle_title(mcp, lexis, doc_id):
    lexis.streams[doc_id] = corpus_stream(doc_id)
    out = mcp.call("lire_doctrine", doc_id=doc_id)
    if not out.startswith("{"):
        pytest.skip("document court : rendu entier, sans table des matières")
    expected = fascicule_title(_html(doc_id))
    if not expected:
        pytest.skip("pas de titre « Fasc. » dans hierlev")
    title = json.loads(out)["title"]
    assert title == expected and re.match(r"Fasc\. ?\S+ ?: \S", title)
