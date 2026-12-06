"""Tests de la recherche : hors réseau (corps de requête, filtrage) puis intégration."""

import json

import pytest

from lex360.models import SearchResponse
from lex360.search import detect_number_type
from tests.conftest import FIXTURES, stub_client

SEARCH_JSON = json.loads((FIXTURES / "search_codes_1240.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("text, expected", [
    ("22-84.760", "pourvoi"),
    ("24-15.901", "pourvoi"),
    ("2025-017611", "jurisdata"),
    ("19/01466", "rg"),
    ("1900123", "requete"),
    ("licenciement abusif", None),
    ("", None),
])
def test_detect_number_type(text, expected):
    assert detect_number_type(text) == expected


class TestSearchOffline:

    def test_body_and_alias_postfilter(self):
        """Un alias typeDoc part vers l'API sous sa valeur parente, avec 3x plus de hits, puis post-filtre."""
        c = stub_client(post=SEARCH_JSON)
        res = c.search("responsabilité", filters=[{"name": "typeDoc", "values": ["SOURCES_CODE"]}],
                       sort="DOCUMENT_DATE", size=2, offset=4)
        _, path, body = c.transport.calls[0]
        assert path == "/api/recherche//search"  # double slash intentionnel
        assert body["filters"] == [{"name": "typeDoc", "values": ["CODES"]}]
        assert (body["size"], body["offset"]) == (6, 4)
        assert body["sorts"][0]["field"] == "DOCUMENT_DATE"
        assert isinstance(res, SearchResponse) and len(res.data.hits) == 2  # tronqué à `size`

    def test_search_by_number_strict_keeps_only_the_decision_itself(self):
        c = stub_client(post=SEARCH_JSON)  # aucun hit ne porte ce numéro
        assert c.search_by_number("22-84.760").data.hits == []
        assert c.transport.calls[0][2]["q"] == '"22-84.760"'
        assert len(c.search_by_number("22-84.760", strict=False).data.hits) == 6


@pytest.mark.integration
class TestSearchLive:

    def test_search_with_type_filter(self, client):
        result = client.search(
            "responsabilité civile",
            filters=[{"name": "typeDoc", "values": ["JURISPRUDENCE"]}],
            size=3,
        )
        assert isinstance(result, SearchResponse)
        assert result.data.total > 0
        assert 0 < len(result.data.hits) <= 3
        for hit in result.data.hits:
            assert hit.id and hit.title
            assert "JURISPRUDENCE" in hit.doc_type

    def test_search_pagination_and_sort(self, client):
        page1 = client.search("contrat", sort="DOCUMENT_DATE", size=2, offset=0)
        page2 = client.search("contrat", sort="DOCUMENT_DATE", size=2, offset=2)
        assert page1.data.hits[0].id != page2.data.hits[0].id

    def test_search_by_pourvoi(self, client):
        result = client.search_by_number("22-84.760")
        assert result.data.total > 0
        assert any("JURISPRUDENCE" in h.doc_type for h in result.data.hits)
