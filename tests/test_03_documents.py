"""Contenu d'un document : flux SSE et formats du client (les outils de lecture : test_22_mcp_documents)."""

from lex360.text import document_html, parse_sse, sse_events
from tests.conftest import stub_client
from tests.fake_lexis import sse_stream
from tests.samples import ID_FASCICULE, read


def test_client_formats():
    """`format` explicite : HTML intact, ou sans balises."""
    html = read("article_1240.html")
    c = stub_client(get_text=sse_stream(html))
    assert c.get_document(ID_FASCICULE, format="html") == html.replace("\n", "")
    for fmt in ("text", "markdown"):
        out = c.get_document(ID_FASCICULE, format=fmt)
        assert "Tout fait quelconque" in out and "<html" not in out.lower(), fmt


class TestSSE:
    """Flux `records` : spécification SSE, seul DOCVIEW gardé."""

    def test_data_lines_of_one_event_joined_by_newline(self):
        assert parse_sse("data: <p>le\ndata: contrat</p>") == "<p>le\ncontrat</p>"

    def test_single_space_removed_and_crlf(self):
        raw = "event: DOCVIEW\r\ndata:  <p>a</p>\r\ndata:<p>b</p>\r\n\r\n"
        assert sse_events(raw) == [("DOCVIEW", " <p>a</p>\n<p>b</p>")]

    def test_comments_and_default_event_type(self):
        assert sse_events(": ping\ndata: x\n\ndata\n\n") == [("message", "x"), ("message", "")]

    def test_only_docview_is_kept(self):
        """Flux réel : DOCVIEW, EXTERNAL_LINKS, DIRECT_LINKS, COMPLETE."""
        html = "<html><body><p>x</p></body></html>"
        assert parse_sse(sse_stream(html)) == html

    def test_cut_after_html_end(self):
        raw = "data: <html><body>x</body></html>{\"queue\": 1}\n"
        assert document_html(raw, "D") == "<html><body>x</body></html>"
