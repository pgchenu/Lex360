"""Tests de navigation : formatage MCP rejoué hors réseau, puis intégration (liens, frise, table des matières)."""

import pytest

from lex360 import mcp_server
from lex360.models import NavigationSection
from tests.conftest import DOC_ID_FASCICULE, DOC_ID_JP_CASS, stub_client

LINKS = [{"title": "Commentaires", "links": [
    {"docId": "EN_A", "title": "Fasc. 10", "type": "DOCTRINE_FASCICULE", "date": 1719532800000},
    {"docId": "EN_B", "title": "Fasc. 11", "type": "DOCTRINE_FASCICULE"},
]}]
TIMELINE = {"directs": {"JP_X": [{
    "docId": "JP_Y", "title": "Arrêt", "classeJuridiction": "Cour de cassation",
    "date": [2024, 6, 28], "numeros": ["22-84.760"], "solutionLabel": "Cassation",
}]}}


class TestNavigationOffline:

    def test_links_parsed_and_formatted(self):
        c = stub_client(get=LINKS)
        sections = c.get_links("JP_X", jp=True)
        assert isinstance(sections[0], NavigationSection) and len(sections[0].links) == 2
        assert c.transport.calls[0][2] == {"jp": "true"}
        out = mcp_server._liens_document_impl(c, "JP_X", jurisprudence=True)
        assert "## Commentaires" in out and "`EN_A`" in out and "**Fasc. 11**" in out

    def test_no_links_message(self):
        assert "Aucun lien" in mcp_server._liens_document_impl(stub_client(get={}), "X")

    def test_timeline_formatted(self):
        out = mcp_server._frise_chronologique_impl(stub_client(post=TIMELINE), "JP_X")
        assert "Cour de cassation" in out and "Cassation" in out and "22-84.760" in out

    def test_empty_timeline_message(self):
        assert "Aucune frise" in mcp_server._frise_chronologique_impl(stub_client(post={}), "JP_X")


@pytest.mark.integration
class TestNavigationLive:

    def test_links_jurisprudence(self, client):
        sections = client.get_links(DOC_ID_JP_CASS, jp=True)
        assert isinstance(sections, list)
        for section in sections:  # le graphe de Lexis peut répondre vide : on ne fige pas son contenu
            assert isinstance(section, NavigationSection) and section.title

    def test_timeline(self, client):
        assert isinstance(client.get_timeline([DOC_ID_JP_CASS]), dict)

    def test_toc(self, client):
        assert isinstance(client.get_toc(DOC_ID_FASCICULE), dict)
