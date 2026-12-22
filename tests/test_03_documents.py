"""Tests des endpoints documents : formats (hors réseau) puis métadonnées/contenu réels."""

import pytest

from lex360.exceptions import IncompleteResponseError
from lex360.models import DocumentMetadata
from lex360.server.tools.documents import read_doctrine
from lex360.text import document_html, parse_sse, sse_events
from tests.conftest import (
    DOC_ID_FASCICULE,
    DOC_ID_JP_CASS,
    FIXTURES,
    sse_stream,
    stub_client,
)

ARTICLE_HTML = (FIXTURES / "article_1240.html").read_text(encoding="utf-8")


class TestGetDocumentFormats:
    """Le contenu arrive en SSE ; le format ne dépend que du type du docId et de `format`."""

    @pytest.fixture
    def c(self):
        return stub_client(get_text=sse_stream(ARTICLE_HTML))

    def test_html_is_returned_untouched(self, c):
        assert c.get_document(DOC_ID_FASCICULE, format="html") == ARTICLE_HTML.replace("\n", "")

    def test_text_and_markdown_have_no_markup(self, c):
        for fmt in ("text", "markdown"):
            out = c.get_document(DOC_ID_FASCICULE, format=fmt)
            assert "Tout fait quelconque" in out and "<html" not in out.lower(), fmt

    def test_auto_picks_markdown_for_doctrine_and_text_for_decisions(self, c):
        assert c.get_document(DOC_ID_FASCICULE) == c.get_document(DOC_ID_FASCICULE, format="markdown")
        assert c.get_document(DOC_ID_JP_CASS) == c.get_document(DOC_ID_JP_CASS, format="text")
        assert c.transport.calls[0][1] == f"/api/document/records/{DOC_ID_FASCICULE}"


class TestSSE:
    """Flux `records` : spécification SSE, seul DOCVIEW gardé, document vide = erreur."""

    def test_data_lines_of_one_event_joined_by_newline(self):
        assert parse_sse("data: <p>le\ndata: contrat</p>") == "<p>le\ncontrat</p>"

    def test_single_space_removed_and_crlf(self):
        raw = "event: DOCVIEW\r\ndata:  <p>a</p>\r\ndata:<p>b</p>\r\n\r\n"
        assert sse_events(raw) == [("DOCVIEW", " <p>a</p>\n<p>b</p>")]

    def test_comments_and_default_event_type(self):
        assert sse_events(": ping\ndata: x\n\ndata\n\n") == [("message", "x"), ("message", "")]

    def test_only_docview_is_kept(self):
        """Flux réel : DOCVIEW, EXTERNAL_LINKS, DIRECT_LINKS, COMPLETE (une ligne data chacun)."""
        raw = ("id: D\nevent: DOCVIEW\ndata: <html><body><p>x</p></body></html>\n\n"
               'id: D\nevent: EXTERNAL_LINKS\ndata: {"links": [1]}\n\n'
               'id: D\nevent: DIRECT_LINKS\ndata: {"links": [2]}\n\n'
               "id: D\nevent: COMPLETE\ndata: COMPLETE\n\n")
        assert parse_sse(raw) == "<html><body><p>x</p></body></html>"
        c = stub_client(get_text=raw)
        assert c.get_document(DOC_ID_JP_CASS, format="html") == "<html><body><p>x</p></body></html>"

    def test_cut_after_html_end(self):
        raw = "data: <html><body>x</body></html>{\"queue\": 1}\n"
        assert document_html(raw, "D") == "<html><body>x</body></html>"

    @pytest.mark.parametrize("read,doc_id", [
        (lambda c, doc_id: c.get_document(doc_id, format="text"), DOC_ID_JP_CASS),  # lire_decision
        (read_doctrine, DOC_ID_FASCICULE),
        (lambda c, doc_id: c.get_document(doc_id), DOC_ID_FASCICULE),  # lire_texte
    ])
    def test_document_without_body_raises(self, read, doc_id):
        c = stub_client(get_text="id: x\nevent: DOCVIEW\n")
        with pytest.raises(IncompleteResponseError) as ei:
            read(c, doc_id)
        assert doc_id in str(ei.value)


@pytest.mark.integration
class TestDocumentsLive:

    def test_metadata_fascicule(self, client):
        meta = client.get_metadata(DOC_ID_FASCICULE)
        assert isinstance(meta, DocumentMetadata)
        assert meta.document.id == DOC_ID_FASCICULE
        assert meta.document.type == "DOCTRINE_FASCICULE"
        assert meta.document.title
        assert meta.encyclo is not None and meta.encyclo.code_publication_label
        assert len(meta.encyclo.auteur) > 0

    def test_metadata_jurisprudence(self, client):
        meta = client.get_metadata(DOC_ID_JP_CASS)
        assert meta.document.type == "JURISPRUDENCE_COURCASSATION"
        assert meta.jurisprudence.classe_juridiction == "Cour de cassation"
        assert len(meta.jurisprudence.numero_jurisprudence) > 0

    def test_fascicule_content_is_markdown(self, client):
        """Un vrai flux SSE de /records est parsé en Markdown (titres, aucune balise HTML)."""
        content = client.get_document(DOC_ID_FASCICULE)
        assert len(content) > 100 and "#" in content
        assert "<html" not in content.lower() and "<div" not in content.lower()
