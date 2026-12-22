"""Tests hors réseau de la couche législation (résolution, ids, alias, formatage, annotations).

Les réponses de l'API sont rejouées depuis tests/fixtures/ (données juridiques publiques,
aucun jeton ni donnée personnelle).
"""

import json
import os
import re
from pathlib import Path

import pytest

from lex360 import disk_cache, legis, settings
from lex360.exceptions import APIError, GraphTimeoutError, LexisHangError, NotFoundError
from lex360.legis import fetch, links_graph, tree
from lex360.legis.annotations import format_annotations
from lex360.legis.article import parse_article_html
from lex360.legis.citing import juridiction_label
from lex360.legis.codes import ABBR, find_code, load_codes
from lex360.legis.ids import kind_of_id, legi_of, lexis_id_from_legi, normalize_id
from lex360.legis.normalize import norm_article
from lex360.legis.reference import parse_reference
from lex360.legis.uncodified import find_article
from lex360.pagination import paginate
from lex360.server import session
from lex360.server.errors import handle_error
from lex360.server.guide import build_guide
from lex360.server.search import api_type_doc
from lex360.server.tools.documents import lire_article_code

FX = Path(__file__).parent / "fixtures"
ID_1240 = "LG_SLD-LEGIARTI000032041571_0WJN"
ID_700 = "LG_SLD-LEGIARTI000045268436_0WJN"
ID_700_V1 = "LG_SLD-LEGIARTI000006411119_0WJN"
ID_700_V2 = "LG_SLD-LEGIARTI000006411120_0WJN"
ID_ORD = "LG_FULLTNC-SLD-JORFTEXT000032004939_0Y6X"
ID_SAPIN = "LG_FULLTNC-SLD-JORFTEXT000033558528_0Y6X"


def jload(name):
    return json.loads((FX / name).read_text(encoding="utf-8"))


def sse(html, tail=True):
    """Reproduit le flux SSE de /records : HTML + JSON de liens en queue (à supprimer)."""
    body = html + ('[][{"docId":"JP_X","title":"' + "x" * 5000 + '"}][]' if tail else "")
    return "id: x\nevent: DOCVIEW\n" + "\n".join("data: " + line for line in body.split("\n")) + "\n"


class FakeTransport:
    """Transport rejoué : enregistre les appels (pour vérifier que /links n'est pas utilisé)."""

    def __init__(self, citing_total=10000):
        self.calls = []
        self.citing_total = citing_total
        self.meta = jload("metadata_cpc700.json")
        self.searches = {
            "1240": jload("search_codes_1240.json"), "700": jload("search_codes_700.json"),
            "ord": jload("search_legis_ord_2016_131.json"), "cc": jload("search_cc_1486.json"),
        }
        for resp in self.searches.values():  # metadata synthétique pour chaque hit
            for h in resp["data"]["hits"]:
                self.meta.setdefault(h["id"], {"document": h["source"]["document"], "legislation": h["source"].get("legislation", {})})
        self.html = {
            ID_1240: (FX / "article_1240.html").read_text(encoding="utf-8"),
            ID_700: (FX / "article_700_trimmed.html").read_text(encoding="utf-8"),
            ID_700_V2: (FX / "article_700_v1992.html").read_text(encoding="utf-8"),
            ID_ORD: (FX / "ordonnance_2016_131.html").read_text(encoding="utf-8"),
            ID_SAPIN: (FX / "loi_sapin2_extract.html").read_text(encoding="utf-8"),
        }
        self.meta[ID_SAPIN] = {"document": {"title": "LOI n° 2016-1691 du 9 décembre 2016 relative à la transparence", "type": "SOURCES_LEGISLATION"}, "legislation": {}}
        self.meta[ID_ORD] = {"document": {"title": "Ordonnance n° 2016-131 du 10 février 2016 portant réforme du droit des contrats", "type": "SOURCES_LEGISLATION"}, "legislation": {}}
        self.tree = jload("tree_conso_small.json")
        self.last_search_body = None
        self.search_hits_override = None

    def get(self, path, params=None):
        self.calls.append(("GET", path))
        if path.startswith("/api/navigation/links/"):
            raise GraphTimeoutError("délai dépassé côté serveur (api-graph Gateway Timeout)")
        if path.startswith("/api/document/metadata/"):
            i = path.rsplit("/", 1)[-1]
            if i not in self.meta:
                raise NotFoundError("introuvable", doc_id=i)
            return self.meta[i]
        if path.startswith("/api/navigation/codes/"):
            return self.tree
        raise AssertionError(path)

    def get_text(self, path):
        self.calls.append(("TEXT", path))
        i = path.rsplit("/", 1)[-1]
        if i not in self.html:
            raise NotFoundError("introuvable", doc_id=i)
        return sse(self.html[i])

    def post(self, path, body=None):
        self.calls.append(("POST", path))
        self.last_search_body = body
        if path.endswith("/aggregate"):  # compte exact des décisions citantes (le search plafonne à 10 000)
            return [{"key": "typeDoc", "buckets": [
                {"code": "JURISPRUDENCE", "docType": "JURISPRUDENCE", "count": self.citing_total, "key": "Jurisprudence"}]}, {}]
        names = {f["name"]: f["values"] for f in body["filters"]}
        if self.search_hits_override is not None and (names.get("typeDoc") or [""])[0] in ("JURISPRUDENCE", "DOCTRINE", "REVUES"):
            return self.search_hits_override
        if "legiFiltre" in names:
            return {"data": {"total": self.citing_total, "totalText": "+500", "hits": []}}
        td = (names.get("typeDoc") or [""])[0]
        if td == "CODES":
            return self.searches["700" if "700" in body["q"] else "1240"]
        if td == "LEGISLATION_FRANCAISE":
            return self.searches["ord"]
        if td == "CONVENTION_COLLECTIVE":
            return self.searches["cc"]
        return {"data": {"total": 0, "hits": []}}


class FakeClient:
    def __init__(self, **kw):
        self.transport = FakeTransport(**kw)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "USER_DIR", tmp_path)
    tree._tree_mem.clear()
    fetch._html_cache.clear()
    links_graph._links_failed.clear()
    links_graph._links_permanent.clear()


@pytest.fixture
def fc():
    return FakeClient()


# ──────────────────────────────────────────────
# Ids
# ──────────────────────────────────────────────

class TestIds:
    def test_lexis_from_legi(self):
        assert lexis_id_from_legi("LEGIARTI000032041571") == ID_1240
        assert lexis_id_from_legi("LEGISCTA000032227021") == "LG_SLD-LEGISCTA000032227021_0WJN"
        assert lexis_id_from_legi("JORFTEXT000033558528") == ID_SAPIN
        assert lexis_id_from_legi("LEGITEXT000006069565") == "SLD-LEGITEXT000006069565"
        assert lexis_id_from_legi("FOO") is None

    def test_legi_of_roundtrip(self):
        assert legi_of(ID_1240) == "LEGIARTI000032041571"
        assert legi_of(ID_SAPIN) == "JORFTEXT000033558528"
        assert legi_of("SLD-LEGITEXT000006069565") == "LEGITEXT000006069565"
        assert legi_of("JP_KODCASS-0519779_0KRH") is None

    def test_normalize_id(self):
        assert normalize_id("LEGIARTI000032041571") == ID_1240
        assert normalize_id(ID_1240) == ID_1240
        assert normalize_id("https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000032041571") == ID_1240
        assert normalize_id("n'importe quoi") is None
        assert normalize_id("") is None

    def test_kind_of_id(self):
        assert kind_of_id(ID_1240) == "article"
        assert kind_of_id(ID_SAPIN) == "texte"
        assert kind_of_id("CC_SCC-301800_0_0QCZ") == "convention"
        assert kind_of_id("SLD-LEGITEXT000006069565") == "code"


# ──────────────────────────────────────────────
# Table des codes et alias
# ──────────────────────────────────────────────

class TestCodes:
    def test_snapshot_loaded(self):
        codes = load_codes()
        assert len(codes) >= 70
        assert all(c["nc"].startswith("NC_") and c["label"] and c["toc"].startswith("SLD-LEGITEXT") for c in codes)

    def test_every_abbreviation_points_to_a_known_code(self):
        known = {c["nc"] for c in load_codes()}
        assert {nc for nc in ABBR.values()} <= known

    def test_every_label_resolves_to_itself(self):
        for c in load_codes():
            got, _ = find_code(c["label"])
            assert got and got["nc"] == c["nc"], c["label"]

    @pytest.mark.parametrize("txt,label", [
        ("C. civ.", "Code civil"), ("CPC", "Code de procédure civile"), ("c. trav.", "Code du travail"),
        ("code de commerce", "Code de commerce"), ("Code de l'environnement", "Code de l'environnement"),
        ("code de l’environnement", "Code de l'environnement"), ("CSP", "Code de la santé publique"),
        ("LPF", "Livre des procédures fiscales"), ("code de la conso", "Code de la consommation"),
    ])
    def test_aliases(self, txt, label):
        got, _ = find_code(txt)
        assert got and got["label"] == label

    def test_unknown_code_gives_close_candidates(self):
        got, cands = find_code("code du travial")
        assert got is None and any(c["label"] == "Code du travail" for c in cands)

    def test_format_codes(self):
        out = legis.format_codes()
        assert "Code civil" in out and "(abrév. :" in out
        assert "Code du travail" in legis.format_codes("travail")
        assert "Aucun code" in legis.format_codes("zzzz")
        assert ";" in legis.format_codes(compact=True)


# ──────────────────────────────────────────────
# Normalisation et analyse d'une citation (repli)
# ──────────────────────────────────────────────

class TestParse:
    @pytest.mark.parametrize("raw,exp", [
        ("L1234-9", "L. 1234-9"), ("l. 1234-9", "L. 1234-9"), ("art. 1240", "1240"),
        ("R 1454-14", "R. 1454-14"), ("700", "700"), ("D.441-1", "D. 441-1"),
    ])
    def test_norm_article(self, raw, exp):
        assert norm_article(raw) == exp

    @pytest.mark.parametrize("text,exp", [
        ("art. 1240 C. civ.", {"code": "c civ", "article": "1240"}),
        ("C. trav., art. L. 1234-9", {"code": "c trav", "article": "L. 1234-9"}),
        ("l'article 700 du CPC", {"article": "700"}),
        ("D. 441-1 C. trav.", {"article": "D. 441-1"}),  # collision D./décret
        ("loi n° 2016-1691 art. 17", {"nature": "loi", "numero": "2016-1691", "article": "17"}),
        ("ord. 2016-131 art. 9", {"nature": "ordonnance", "numero": "2016-131", "article": "9"}),
        ("décret n° 2019-1333", {"nature": "décret", "numero": "2019-1333"}),
        ("ECFM1605542L", {"nor": "ECFM1605542L"}),
        ("LEGIARTI000032041571", {"id": ID_1240}),
        ("arrêté du 8 octobre 2020 relatif aux masques", {"nature": "arrêté"}),
    ])
    def test_parse_reference(self, text, exp):
        got = parse_reference(text)
        for k, v in exp.items():
            assert got.get(k) == v, (text, got)


# ──────────────────────────────────────────────
# Résolution
# ──────────────────────────────────────────────

class TestResolve:
    def test_code_article_exact(self, fc):
        r = legis.resolve(fc, code="Code civil", article="1240")
        assert r.target and r.target.id == ID_1240 and r.target.kind == "article"
        assert r.target.legi == "LEGIARTI000032041571" and r.target.debut == "2016-10-01"
        # la recherche est filtrée sur le code (libellé Lexis)
        names = {f["name"]: f["values"] for f in fc.transport.last_search_body["filters"]}
        assert names["typeDoc"] == ["CODES"] and names["code"] == ["Code civil"]

    def test_abbreviation_and_cpc_700(self, fc):
        r = legis.resolve(fc, code="CPC", article="700")
        assert r.target and r.target.id == ID_700 and r.target.nc == "NC_CPROCV"

    def test_not_found_returns_candidates_not_exception(self, fc):
        r = legis.resolve(fc, code="Code civil", article="99999")
        assert r.target is None and r.candidates and "introuvable" in r.message
        assert "`LG_SLD-LEGIARTI" in legis.format_candidates(r)

    def test_unknown_code_message(self, fc):
        r = legis.resolve(fc, code="code du travial", article="L. 1")
        assert r.target is None and "lister_codes" in r.message and "Code du travail" in r.message

    def test_code_without_article_is_a_code_target(self, fc):
        r = legis.resolve(fc, code="Code de la consommation")
        assert r.target.kind == "code" and r.target.toc.startswith("SLD-LEGITEXT")

    def test_text_by_nature_and_number_reranks_ratification_law(self, fc):
        r = legis.resolve(fc, nature="ordonnance", numero="2016-131")
        assert r.target and r.target.id == ID_ORD
        assert "ratifi" not in r.target.label.lower()

    def test_text_ambiguous_returns_candidates(self, fc):
        r = legis.resolve(fc, nature="loi", numero="2099-1")
        assert r.target is None

    def test_nature_invalid(self, fc):
        r = legis.resolve(fc, nature="bulle", numero="1")
        assert r.target is None and "Nature" in r.message

    def test_id_legifrance_mapped_and_checked(self, fc):
        r = legis.resolve(fc, id="LEGIARTI000045268436")
        assert r.target.id == ID_700 and r.target.kind == "article" and r.target.article == "700"

    def test_id_unknown(self, fc):
        r = legis.resolve(fc, id="LEGIARTI000000000001")
        assert r.target is None and "Aucun document" in r.message

    def test_id_garbage(self, fc):
        assert "non reconnu" in legis.resolve(fc, id="coucou toi").message

    def test_convention_by_idcc(self, fc):
        r = legis.resolve(fc, nature="convention collective", numero="1486")
        assert r.target and r.target.kind == "convention" and r.target.id.startswith("CC_SCC-")

    def test_reference_fallback(self, fc):
        r = legis.resolve(fc, reference="art. 1240 C. civ.")
        assert r.target and r.target.id == ID_1240

    def test_nothing_given(self, fc):
        assert "Précisez" in legis.resolve(fc).message


# ──────────────────────────────────────────────
# Contenu et annotations
# ──────────────────────────────────────────────

class TestContent:
    def test_fetch_html_drops_trailing_link_json(self, fc):
        html = fetch.fetch_html(fc, ID_1240)
        assert html.rstrip().endswith("</html>") and "JP_X" not in html and len(html) < 20000

    def test_fetch_html_does_not_retry_on_top_of_transport(self, fc, monkeypatch):
        """Le transport rejoue déjà (4 tentatives) : fetch_html ne double pas l'attente."""
        calls = []

        def hang(path):
            calls.append(path)
            raise LexisHangError(4, 24.5, ["no_byte"] * 4)
        monkeypatch.setattr(fc.transport, "get_text", hang)
        with pytest.raises(LexisHangError):
            fetch.fetch_html(fc, ID_1240)
        assert len(calls) == 1

    @pytest.mark.parametrize("raw", ["", "id: x\nevent: DOCVIEW\ndata: <html><head></head>\n"])
    def test_fetch_html_without_body_raises_and_is_not_cached(self, fc, monkeypatch, raw):
        calls = []
        monkeypatch.setattr(fc.transport, "get_text", lambda path: calls.append(path) or raw)
        for _ in range(2):
            with pytest.raises(APIError, match="sans son contenu") as ei:
                fetch.fetch_html(fc, ID_1240)
        assert ID_1240 in str(ei.value) and len(calls) == 2  # jamais mis en cache
        assert ID_1240 not in fetch._html_cache

    def test_parse_article(self):
        p = parse_article_html((FX / "article_1240.html").read_text(encoding="utf-8"))
        assert p["corps"].startswith("Tout fait quelconque de l'homme")
        assert "Article 1240" not in p["corps"] and "Direction légale" not in p["corps"]
        assert any("Version en vigueur depuis le 1 octobre 2016" in b for b in p["banner"])
        assert p["meta"]["lnf-branchversion"] == "LEGIARTI000006437044"
        assert len(p["annotations"]) == 1 and p["annotations"][0]["title"] == "NB"

    @pytest.fixture
    def cpc(self):
        return parse_article_html((FX / "article_700_trimmed.html").read_text(encoding="utf-8"))

    def test_annotation_sections_and_paths(self, cpc):
        secs = cpc["annotations"]
        assert secs[0]["title"] == "Bibliographie" and secs[0]["chars"] > 500
        assert any(s["path"].startswith("I - Domaine › A - Quant aux juridictions › ") for s in secs)
        assert all(s["text"] or s["level"] in (1, 2) for s in secs)

    def test_annotations_plan_is_compact(self, cpc):
        out = format_annotations(cpc["annotations"], "plan", cpc["ann_updated"], cpc["ann_author"])
        total = sum(s["chars"] for s in cpc["annotations"])
        assert len(out) < total / 3 and "- s1 Bibliographie" in out and "annotations=" in out

    def test_annotations_tout_non_section_keyword(self, cpc):
        secs = cpc["annotations"]
        assert format_annotations(secs, "non") == ""
        full = format_annotations(secs, "tout")
        assert len(full) > sum(s["chars"] for s in secs)
        one = format_annotations(secs, "s1")
        assert "Bibliographie" in one and len(one) < len(full)
        kw = format_annotations(secs, "référés")
        assert "filtre « référés »" in kw and len(kw) < len(full)
        assert "Aucune section" in format_annotations(secs, "zzzzqqq")

    def test_no_annotations_message(self):
        assert "Pas d'annotation" in format_annotations([], "plan")

    def test_paginate(self):
        text = "\n".join(f"ligne {i} " + "x" * 80 for i in range(200))
        p1 = paginate(text, 3000, 1)
        p2 = paginate(text, 3000, 2)
        assert "page 1/" in p1 and "`page=2`" in p1 and p1 != p2
        assert len(p1) < 3300
        assert paginate("court", 3000, 1) == "court"
        assert "page 99" not in paginate(text, 3000, 99)  # page hors bornes ramenée à la dernière


# ──────────────────────────────────────────────
# lire_texte_legal (codes)
# ──────────────────────────────────────────────

class TestReadCode:
    def test_read_current_article(self, fc):
        out = legis.read_legal(fc, code="Code civil", article="1240")
        assert ID_1240 in out and "Légifrance LEGIARTI000032041571" in out
        assert "Tout fait quelconque" in out and "Annotations LexisNexis" in out
        assert not any("links" in p for _, p in fc.transport.calls)  # jamais /links pour un article courant

    def test_annotations_non(self, fc):
        out = legis.read_legal(fc, code="Code civil", article="1240", annotations="non")
        assert "Annotations" not in out

    def test_old_version_found_without_links(self, fc):
        out = legis.read_legal(fc, code="CPC", article="700", date="2005-01-01")
        assert ID_700_V2 in out and "Version en vigueur du 1 janvier 1992 au 31 décembre 2013" in out
        assert "← lue" in out
        # le texte courant n'est pas servi à la place
        assert "Le juge condamne la partie tenue aux dépens" not in out

    def test_hot_article_dated_gap_degrades_clearly(self, fc):
        out = legis.read_legal(fc, code="CPC", article="700", date="2019-01-01")
        assert "non récupérable" in out and "Légifrance" in out and "NE PAS" in out.upper().replace("PAS", "PAS")
        assert "2013-12-31 → 2022-02-27" in out  # le trou est explicité
        # /links a été tenté une seule fois en dernier recours, puis mémorisé
        n_links = sum(1 for _, p in fc.transport.calls if "/links/" in p)
        assert n_links == 1
        legis.read_legal(fc, code="CPC", article="700", date="2019-01-01")
        assert sum(1 for _, p in fc.transport.calls if "/links/" in p) == 1

    def test_over_a_million_citations_never_calls_links(self):
        fc = FakeClient(citing_total=2_305_745)
        out = legis.read_legal(fc, code="CPC", article="700", date="2019-01-01")
        assert not any("/links/" in p for _, p in fc.transport.calls)
        assert "non récupérable" in out and "NE PAS" in out.upper() and "plus d’un million de fois" in out
        assert "limite connue de Lexis" in out
        legis.read_legal(fc, code="CPC", article="700", date="2019-01-01")  # mémorisé : plus de compte non plus
        assert not any("/links/" in p for _, p in fc.transport.calls)
        assert ID_700 in links_graph._links_permanent

    def test_under_a_million_citations_still_calls_links(self):
        fc = FakeClient(citing_total=999_999)
        out = legis.read_legal(fc, code="CPC", article="700", date="2019-01-01")
        assert sum(1 for _, p in fc.transport.calls if "/links/" in p) == 1
        assert "plus d’un million" not in out and "très cité" in out
        assert ID_700 not in links_graph._links_permanent and ID_700 in links_graph._links_failed

    def test_date_after_head_start_is_plain_current(self, fc):
        out = legis.read_legal(fc, code="CPC", article="700", date="2024-05-01")
        assert "non récupérable" not in out and "Le juge condamne" in out

    def test_invalid_date(self, fc):
        with pytest.raises(ValueError, match="AAAA-MM-JJ"):
            legis.read_legal(fc, code="Code civil", article="1240", date="01/01/2019")

    def test_annotations_keyword_and_pagination(self, fc):
        out = legis.read_legal(fc, code="CPC", article="700", annotations="tout", max_car=3000)
        assert "page 1/" in out and len(out) < 3600
        out2 = legis.read_legal(fc, code="CPC", article="700", annotations="tout", max_car=3000, page=2)
        assert out2 != out

    def test_unresolved_returns_candidates_text(self, fc):
        out = legis.read_legal(fc, code="Code civil", article="99999")
        assert "introuvable" in out and "LG_SLD-LEGIARTI" in out

    def test_code_only_points_to_plan(self, fc):
        assert "plan_texte" in legis.read_legal(fc, code="Code civil")


# ──────────────────────────────────────────────
# Textes non codifiés
# ──────────────────────────────────────────────

class TestLinksGuard:
    """liens_document / CLI : pré-contrôle du nombre de décisions citantes (articles de code seulement)."""

    def test_code_article_over_a_million_is_refused_without_links(self):
        fc = FakeClient(citing_total=2_305_745)
        with pytest.raises(GraphTimeoutError) as ei:
            legis.guard_links(fc, ID_700)
        assert ei.value.permanent and "plus d’un million de fois" in str(ei.value)
        assert "inutile de réessayer" in str(ei.value) and "jurisprudence_citant" in str(ei.value)
        assert not any("/links/" in p for _, p in fc.transport.calls)
        out = handle_error(ei.value)
        assert out.startswith("❌") and "plus d’un million" in out and "Statut HTTP" not in out
        n = len(fc.transport.calls)
        with pytest.raises(GraphTimeoutError):  # mémorisé : plus aucune requête
            legis.guard_links(fc, ID_700)
        assert len(fc.transport.calls) == n

    def test_code_article_under_a_million_passes(self):
        fc = FakeClient(citing_total=107_886)
        legis.guard_links(fc, ID_1240)
        assert sum(1 for m, p in fc.transport.calls if p.endswith("/aggregate")) == 1

    def test_non_code_ids_cost_no_request(self):
        fc = FakeClient(citing_total=5_000_000)
        legis.guard_links(fc, "JP_KODCASS-0519779_0KRH")
        assert fc.transport.calls == []

    def test_count_failure_means_unknown_and_passes(self):
        fc = FakeClient()
        fc.transport.post = lambda *a, **k: (_ for _ in ()).throw(GraphTimeoutError())
        legis.guard_links(fc, ID_700)

    def test_citing_count_is_exact_beyond_search_cap(self):
        assert links_graph.citing_count(FakeClient(citing_total=2_305_745), ID_700) == 2_305_745

    def test_messages(self):
        t, p = GraphTimeoutError(), GraphTimeoutError(permanent=True)
        assert not t.permanent and p.permanent and isinstance(t, Exception)
        assert str(t) == ("Lexis 360 n’a pas fini de calculer les liens de ce document (article très cité : "
                          "premier calcul trop long côté serveur). Le calcul se poursuit chez Lexis : "
                          "réessayez dans quelques secondes à une minute.")
        assert "inutile de réessayer" not in str(t)


class TestReadText:
    def test_ordonnance_article_9(self, fc):
        out = legis.read_legal(fc, nature="ordonnance", numero="2016-131", article="9")
        assert "Les dispositions de la présente ordonnance entreront en vigueur le 1er octobre 2016" in out
        assert "JORFTEXT000032004939" in out and "précédent : 8" in out and "suivant : 10" in out
        assert "Article 9.- (Modifié par" in out

    def test_sapin_article_17(self, fc):
        fc.transport.searches["ord"] = {"data": {"total": 1, "hits": [{
            "id": ID_SAPIN, "source": {"document": {"title": "LOI n° 2016-1691 du 9 décembre 2016 relative à la transparence", "type": "SOURCES_LEGISLATION"}}}]}}
        out = legis.read_legal(fc, nature="loi", numero="2016-1691", article="17")
        assert "plan de vigilance" not in out and "prendre les mesures destinées à prévenir" in out

    def test_without_article_gives_outline(self, fc):
        out = legis.read_legal(fc, id=ID_SAPIN)
        assert "article(s)" in out and "Chapitre III" in out

    def test_unknown_article_lists_available(self, fc):
        out = legis.read_legal(fc, id=ID_ORD, article="99")
        assert "introuvable" in out

    def test_date_ignored_with_warning(self, fc):
        out = legis.read_legal(fc, id=ID_ORD, article="9", date="2016-05-01")
        assert "`date` ignorée" in out and "Légifrance" in out

    def test_find_article_variants(self):
        arts = {"1": "a", "L. 12": "b", "3-1": "c"}
        assert find_article(arts, "1")[1] == "a"
        assert find_article(arts, "premier")[1] == "a"
        assert find_article(arts, "L12")[1] == "b"
        assert find_article(arts, "3-1")[1] == "c"
        assert find_article(arts, "7")[1] is None


# ──────────────────────────────────────────────
# Plan paresseux
# ──────────────────────────────────────────────

class TestPlan:
    def test_root_names_both_parts_with_ranges(self, fc):
        out = legis.plan(fc, code="Code de la consommation")
        assert "Partie législative nouvelle" in out and "Partie réglementaire nouvelle" in out
        assert "→" in out and "`LG_SLD-LEGISCTA" in out

    def test_drill_down_and_cache(self, fc):
        root = legis.plan(fc, code="Code de la consommation")
        first = re.search(r"`(LG_SLD-LEGISCTA\d+_0WJN)`", root).group(1)
        n_before = sum(1 for _, p in fc.transport.calls if "/navigation/codes/" in p)
        out = legis.plan(fc, code="Code de la consommation", noeud=first, profondeur=2)
        assert out.startswith("## Plan — Code de la consommation ›")
        assert sum(1 for _, p in fc.transport.calls if "/navigation/codes/" in p) == n_before  # arbre en cache

    def test_unknown_node(self, fc):
        assert "introuvable" in legis.plan(fc, code="Code de la consommation", noeud="LG_SLD-LEGISCTA000000000000_0WJN")

    def test_cap(self, fc):
        out = legis.plan(fc, code="Code de la consommation", profondeur=4, cap=5)
        assert "tronqué" in out

    def test_text_outline(self, fc):
        out = legis.plan(fc, id=ID_SAPIN)
        assert "Chapitre III" in out and "art. 17–18" in out

    def test_needs_target(self, fc):
        assert "Précisez" in legis.plan(fc)


class TestTreeCache:
    """Arbres de codes : LEX360_NO_CACHE respecté, fichiers privés et plafonnés, vidage."""

    TOC = "SLD-LEGITEXT000006069565"

    def _fetches(self, fc):
        return sum(1 for _, p in fc.transport.calls if "/navigation/codes/" in p)

    def test_no_file_when_cache_disabled(self, fc, tmp_path, monkeypatch):
        monkeypatch.setenv(disk_cache.ENV_DISABLE, "1")
        assert tree.code_tree(fc, self.TOC).get("root")
        assert not (tmp_path / "cache").exists()
        tree._tree_mem.clear()
        (tmp_path / "cache").mkdir()
        (tmp_path / "cache" / f"tree_{self.TOC}.json").write_text('{"root": "ancien"}', encoding="utf-8")
        assert tree.code_tree(fc, self.TOC)["root"] != "ancien"  # fichier existant ignoré
        assert self._fetches(fc) == 2

    @pytest.mark.skipif(os.name == "nt", reason="droits POSIX")
    def test_private_file_reused(self, fc, tmp_path, monkeypatch):
        import stat
        monkeypatch.delenv(disk_cache.ENV_DISABLE, raising=False)
        tree.code_tree(fc, self.TOC)
        f = tmp_path / "cache" / f"tree_{self.TOC}.json"
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        assert stat.S_IMODE(f.parent.stat().st_mode) == 0o700
        tree._tree_mem.clear()
        tree.code_tree(fc, self.TOC)
        assert self._fetches(fc) == 1

    @pytest.mark.skipif(os.name == "nt", reason="droits POSIX")
    def test_old_world_readable_file_restricted_on_read(self, fc, tmp_path, monkeypatch):
        import stat
        monkeypatch.delenv(disk_cache.ENV_DISABLE, raising=False)
        d = tmp_path / "cache"
        d.mkdir(mode=0o755)
        os.chmod(d, 0o755)
        f = d / f"tree_{self.TOC}.json"
        f.write_text('{"root": "ancien"}', encoding="utf-8")
        os.chmod(f, 0o644)  # écrit par une version antérieure
        assert tree.code_tree(fc, self.TOC)["root"] == "ancien"
        assert self._fetches(fc) == 0
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        assert stat.S_IMODE(d.stat().st_mode) == 0o700

    def test_caps_and_clear(self, fc, tmp_path, monkeypatch):
        monkeypatch.delenv(disk_cache.ENV_DISABLE, raising=False)
        monkeypatch.setattr(tree, "_TREE_FILES_MAX", 3)
        monkeypatch.setattr(tree, "_TREE_MEM_MAX", 2)
        for i in range(5):
            tree.code_tree(fc, f"T{i}")
        assert len(list((tmp_path / "cache").glob("tree_*.json"))) == 3
        assert list(tree._tree_mem) == ["T3", "T4"]
        tree.code_tree(fc, "T3")  # LRU : T3 remis en tête
        assert list(tree._tree_mem) == ["T4", "T3"]
        assert tree.clear_tree_cache() == 3
        assert not tree._tree_mem and not list((tmp_path / "cache").glob("tree_*.json"))


def test_links_memos_are_capped(monkeypatch):
    monkeypatch.setattr(links_graph, "_LINKS_MEMO_MAX", 3)
    memo: set[str] = set()
    for i in range(3):
        links_graph._memo_add(memo, f"A{i}")
    assert len(memo) == 3
    links_graph._memo_add(memo, "A3")  # plafond atteint : le mémo repart de zéro
    assert memo == {"A3"}


class TestHtmlCache:
    def test_lru_and_stale_not_kept(self, fc, monkeypatch):
        monkeypatch.setattr(fetch, "_HTML_CACHE_MAX", 2)
        fetch.fetch_html(fc, ID_1240)
        fetch.fetch_html(fc, ID_700)
        fetch.fetch_html(fc, ID_1240)  # relu : remis en tête
        fetch.fetch_html(fc, ID_ORD)
        assert list(fetch._html_cache) == [ID_1240, ID_ORD]
        fetch._html_cache.clear()
        monkeypatch.setattr(disk_cache, "stale_count", iter([0, 1]).__next__)
        fetch.fetch_html(fc, ID_700)  # copie périmée : pas gardée en mémoire
        assert ID_700 not in fetch._html_cache


# ──────────────────────────────────────────────
# Jurisprudence et doctrine citantes
# ──────────────────────────────────────────────

def _jp_hit(i, title, **jp):
    return {"id": i, "source": {"document": {"title": title, "date": 1790000000000}, "jurisprudence": jp}}


class TestCiting:
    def test_filters_and_hot_warning(self, fc):
        fc.transport.search_hits_override = {"data": {"total": 10000, "totalText": "+500", "hits": [
            _jp_hit("JP_A_0KRH", "Cour de cassation, 1re chambre civile, 2 Décembre 2026 – n° 25-1.1"),
            _jp_hit("JP_A_1_0KRH", "Cour de cassation, 1re chambre civile, 2 Décembre 2026 – n° 25-1.1"),
            _jp_hit("JP_B_0KRH", "Cour de cassation, Chambre sociale, 1 Décembre 2026 – n° 25-2.2", codePublication="CPU_CPUBBULL"),
        ]}}
        out = legis.citing_decisions(fc, code="CPC", article="700", juridiction="Cass.", depuis="2024-01-01",
                                     jusqua="2024-12-31", q="référé")
        body = fc.transport.last_search_body
        names = {f["name"]: f["values"] for f in body["filters"]}
        assert names["legiFiltre"] == [ID_700] and names["classeJuridiction"] == ["Cour de cassation"]
        assert body["q"] == "référé" and body["sorts"] == [{"field": "DOCUMENT_DATE", "order": "DESC"}]
        assert int(body["from"]) > 0 and int(body["to"]) > int(body["from"])
        assert "≥ 10 000" in out and "NON exhaustive" in out and "`q`" in out
        assert out.count("n° 25-1.1") == 1  # doublon texte/analyse écarté
        assert "[CPU_CPUBBULL]" in out

    def test_exact_total_and_paging(self, fc):
        fc.transport.search_hits_override = {"data": {"total": 44, "hits": [_jp_hit(f"JP_{i}_0KRH", f"Décision {i}") for i in range(10)]}}
        out = legis.citing_decisions(fc, id=ID_1240, taille=10, page=2)
        assert "44 décision(s)" in out and "page=3" in out
        assert fc.transport.last_search_body["offset"] == 10

    def test_bad_date(self, fc):
        with pytest.raises(ValueError):
            legis.citing_decisions(fc, id=ID_1240, depuis="hier")

    def test_juridiction_aliases(self):
        assert juridiction_label("CA") == "Cour d'appel"
        assert juridiction_label("Conseil d'État") == "Conseil d'État"
        assert juridiction_label("Tribunal de commerce") == "Tribunal de commerce"


class TestDoctrine:
    def test_ranking_marks_citing_documents(self, fc):
        def dh(i, title, cited):
            return {"id": i, "source": {"document": {"title": title, "date": 1700000000000, "type": "DOCTRINE_FASCICULE"},
                                        "encyclo": {"codePublicationLabel": "JurisClasseur Commercial"},
                                        "taxo": {"leg_refcited_article": cited}}}
        fc.transport.search_hits_override = {"data": {"total": 713, "hits": [
            dh("EN_B", "Autre sujet", ["L. 441-1"]), dh("EN_A", "Fasc. 270 : Article L. 442-1, I, 1°", ["L. 442-1"])]}}
        fc.transport.meta["LG_SLD-LEGIARTI000054716237_0WJN"] = {
            "document": {"title": "Code de commerce - Article L. 442-1", "type": "SOURCES_CODE"},
            "legislation": {"type": "ARTICLE", "nomCode": "NC_CCOMMER", "nomCodeLabel": "Code de commerce", "numeroArticle": "L. 442-1",
                            "dateDebutValidite": 1787000000000, "dateFinValidite": 32472144000000}}
        out = legis.related_doctrine(fc, id="LEGIARTI000054716237")
        assert out.index("EN_A") < out.index("EN_B") and "✓ cite l'article" in out
        assert fc.transport.last_search_body["q"] == '"L. 442-1" "code de commerce"'
        assert fc.transport.last_search_body["filters"] == [{"name": "typeDoc", "values": ["DOCTRINE"]}]


# ──────────────────────────────────────────────
# Serveur MCP : alias typeDoc et alias déprécié
# ──────────────────────────────────────────────

class TestServerGlue:
    def test_type_doc_aliases(self):
        assert api_type_doc("SOURCES_CODE") == "CODES"
        assert api_type_doc("codes") == "CODES"
        assert api_type_doc("legislation") == "LEGISLATION_FRANCAISE"
        assert api_type_doc("convention collective") == "CONVENTION_COLLECTIVE"
        assert api_type_doc("JORF") == "JORF"
        assert api_type_doc("DOCTRINE") == "DOCTRINE"

    def test_deprecated_alias_redirects(self, fc, monkeypatch):
        monkeypatch.setenv("LEX360_NO_UPDATE_CHECK", "1")
        monkeypatch.setattr(session, "get_client", lambda: fc)
        out = lire_article_code(ID_1240)
        assert "Tout fait quelconque" in out and "Annotations LexisNexis" in out
        assert "Annotations" not in lire_article_code(ID_1240, annotations=False)

    def test_guide_lists_codes_and_new_tools(self):
        out = build_guide("article du code civil")
        assert "lire_texte_legal" in out and "Code du travail" in out
