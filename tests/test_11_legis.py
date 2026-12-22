"""Couche législation, sous le niveau des outils : ids, codes, citations, annotations, caches.

La résolution, la lecture, les versions, les plans et les documents citants sont testés par les
outils (test_23_mcp_legislation).
"""

import os
import stat

import pytest

from lex360 import disk_cache, settings
from lex360.client import Lex360Client
from lex360.exceptions import APIError, GraphTimeoutError, LexisHangError
from lex360.legis import fetch, links_graph, tree
from lex360.legis.annotations import format_annotations
from lex360.legis.article import parse_article_html
from lex360.legis.codes import ABBR, find_code, load_codes
from lex360.legis.courts import COURTS, court_label
from lex360.legis.ids import kind_of_id, legi_of, lexis_id_from_legi, normalize_id
from lex360.legis.normalize import iso_to_ms, norm_article
from lex360.legis.reference import parse_reference
from lex360.legis.titles import own_date, own_nature, own_number, short_title
from lex360.legis.uncodified import TextArticle, find_articles
from lex360.legis.versions import VersionLookup, version_at
from lex360.models import LegisVersion
from lex360.pagination import paginate
from lex360.search import API_TYPES, TYPEDOC_ALIASES, resolve_typedoc
from tests.fake_lexis import HANG, Resp
from tests.samples import (
    ID_700,
    ID_1240,
    ID_ORD,
    ID_SAPIN,
    TOC_CONSO,
    load_json,
    read,
)


@pytest.fixture
def client(lexis):
    """Vrai client devant le faux Lexis."""
    c = Lex360Client()
    c.start()
    return c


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
# Table des codes, alias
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


def test_type_doc_aliases():
    for value, api in (("SOURCES_CODE", "CODES"), ("codes", "CODES"), ("Législation", "LEGISLATION_FRANCAISE"),
                       ("convention collective", "CONVENTION_COLLECTIVE"), ("JORF", "JORF"), ("DOCTRINE", "DOCTRINE")):
        assert resolve_typedoc(value).api == api, value
    # Sous-types que l'API ne sait pas filtrer (500) : triés à la réception.
    for value, api in (("fascicule", "DOCTRINE"), ("synthèse", "DOCTRINE"), ("JURISPRUDENCE_COURCASSATION", "JURISPRUDENCE")):
        assert resolve_typedoc(value).api == api and resolve_typedoc(value).hit_type, value
    assert {t.api for t in TYPEDOC_ALIASES.values()} == set(API_TYPES)


@pytest.mark.parametrize("title, nature, number, day, short", [
    ("LOI n° 2018-287 du 20 avril 2018 ratifiant l'ordonnance n° 2016-131 du 10 février 2016",
     "loi", "2018-287", "2018-04-20", "LOI n° 2018-287"),
    ("Loi organique n° 2001-692 du 1er août 2001", "loi organique", "2001-692", "2001-08-01", "Loi organique n° 2001-692"),
    ("Arrêté du 5 mai 2021 pris pour l'application du décret n° 2020-1 du 3 mars 2020",
     "arrêté", "", "2021-05-05", "Arrêté du 5 mai 2021"),
    ("Décret-loi du 30 octobre 1935", "décret-loi", "", "1935-10-30", "Décret-loi du 30 octobre 1935"),
    ("Avis relatif au tarif", "", "", "", ""),
])
def test_a_title_names_its_own_text(title, nature, number, day, short):
    """Numéro et date du texte lui-même, jamais ceux des textes que son titre cite."""
    assert (own_nature(title), own_number(title), own_date(title), short_title(title)) == (nature, number, day, short)


@pytest.mark.parametrize("typed, label", [
    ("CA", "Cour d'appel"), ("Conseil d'État", "Conseil d'État"), ("conseil d’etat", "Conseil d'État"),
    ("Tribunal de commerce", "Tribunal de commerce"), ("C. cass.", "Cour de cassation"), ("TGI", "Tribunal judiciaire"),
    ("Prud’hommes", "Conseil de prud'hommes"), ("Cour\u00a0des comptes", "Cour des comptes"), ("CJCE", "Cour de justice de l'Union européenne"),
])
def test_court_names(typed, label):
    assert court_label(typed) == label


def test_every_court_label_is_reachable_by_its_own_name():
    """Une abréviation ne doit pas en masquer un autre."""
    assert [court_label(c) for c in COURTS] == list(COURTS)


# ──────────────────────────────────────────────
# Normalisation et analyse d'une citation (repli)
# ──────────────────────────────────────────────

class TestParse:
    @pytest.mark.parametrize("raw,exp", [
        ("L1234-9", "L. 1234-9"), ("l. 1234-9", "L. 1234-9"), ("art. 1240", "1240"),
        ("R 1454-14", "R. 1454-14"), ("700", "700"), ("D.441-1", "D. 441-1"),
        ("1er", "1"), ("article premier", "1"), ("1er bis", "1 bis"), ("11", "11"), ("L. 1234‑9", "L. 1234-9"),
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
        ("arrêté du 8 octobre 2020 relatif aux masques",
         {"nature": "arrêté", "date_texte": "8 octobre 2020", "titre": "relatif aux masques", "article": None}),
        ("arrêté du 8 octobre 2020, art. 3", {"nature": "arrêté", "titre": "", "article": "3"}),
        ("art. 3 de l'arrêté du 8 octobre 2020", {"nature": "arrêté", "titre": "", "article": "3"}),
        ("arrêté du 8 octobre 2020 pris pour l'application de l'article L. 123-4", {"article": None}),
        ("loi du 29 juillet 1881 sur la liberté de la presse, art. 29",
         {"nature": "loi", "date_texte": "29 juillet 1881", "titre": "sur la liberté de la presse", "article": "29"}),
        ("article 1er de la loi du 1er juillet 1901", {"nature": "loi", "date_texte": "1er juillet 1901", "article": "1"}),
        ("décret-loi du 30 octobre 1935", {"nature": "décret-loi", "date_texte": "30 octobre 1935"}),
        ("art. 15 de la loi n° 89‑462", {"nature": "loi", "numero": "89-462", "article": "15"}),
        # Le texte cherché est le premier cité ; sa date est celle qui suit son numéro.
        ("arrêté du 21 avril 2022 pris pour l'application de la loi n° 89-462",
         {"nature": "arrêté", "date_texte": "21 avril 2022", "numero": None}),
        ("loi n° 2018-287 ratifiant l'ordonnance n° 2016-131 du 10 février 2016",
         {"nature": "loi", "numero": "2018-287", "date_texte": None}),
        ("art. L. 1233-3 du code du travail issu de la loi du 8 août 2016", {"article": "L. 1233-3", "nature": None}),
    ])
    def test_parse_reference(self, text, exp):
        got = parse_reference(text)
        for k, v in exp.items():
            assert got.get(k) == v, (text, got)

    def test_find_article_variants(self):
        arts = [TextArticle(n, (), "") for n in ("1", "L. 12", "3-1", "1er")]
        assert find_articles(arts, "1") == find_articles(arts, "premier") == [0, 3]
        assert find_articles(arts, "L12") == [1]
        assert find_articles(arts, "3-1") == [2]
        assert find_articles(arts, "7") == find_articles(arts, "?") == []

    def test_find_article_never_swaps_two_letters(self):
        arts = [TextArticle(n, (), "") for n in ("L. 123-4", "17")]
        assert find_articles(arts, "R. 123-4") == []
        assert find_articles(arts, "123-4") == [0]  # lettre omise dans la demande
        assert find_articles(arts, "L. 17") == [1]  # ou dans le texte

    @pytest.mark.parametrize("text, exp", [
        ("art. L. 1234-9 CT", {"code": "ct", "article": "L. 1234-9"}),
        ("D. 123-4 CP", {"code": "cp", "article": "D. 123-4"}),
        ("art. L. 1234-9", {"titre": "art. L. 1234-9"}),  # sans code : à préciser, pas une loi
        ("L. 91-650", {"nature": "loi", "numero": "91-650"}),
        ("L. n° 2016-1691, art. 17", {"nature": "loi", "numero": "2016-1691", "article": "17"}),
        ("D. 2019-1333", {"nature": "décret", "numero": "2019-1333"}),
    ])
    def test_article_number_is_not_a_law_number(self, text, exp):
        assert parse_reference(text) == exp

    def test_version_with_unknown_end_is_not_certain(self):
        """Sans date de fin, la plus ancienne version l'emportait pour toute date."""
        def version(vid, start, end):
            return LegisVersion(vid, iso_to_ms(start), iso_to_ms(end) if end else None)
        lookup = VersionLookup([version("V1", "2000-01-01", None), version("V2", "2010-01-01", "2016-01-01"),
                                version("V3", "2016-01-01", None)], "liens")
        for date, expected in (("2012-06-01", "V2"), ("2020-06-01", "V3")):
            found, why = version_at(lookup, date)
            assert (found.id, why) == (expected, "")
        found, why = version_at(lookup, "2005-06-01")  # rendue, mais avec la réserve
        assert found.id == "V1" and "date de fin de la version du 2000-01-01 (`V1`) est inconnue" in why


# ──────────────────────────────────────────────
# Article et annotations
# ──────────────────────────────────────────────

class TestContent:
    def test_parse_article(self):
        p = parse_article_html(read("article_1240.html"))
        assert p["corps"].startswith("Tout fait quelconque de l'homme")
        assert "Article 1240" not in p["corps"] and "Direction légale" not in p["corps"]
        assert any("Version en vigueur depuis le 1 octobre 2016" in b for b in p["banner"])
        assert p["meta"]["lnf-branchversion"] == "LEGIARTI000006437044"
        assert len(p["annotations"]) == 1 and p["annotations"][0]["title"] == "NB"

    @pytest.fixture
    def cpc(self):
        return parse_article_html(read("article_700_trimmed.html"))

    def test_annotation_sections_and_paths(self, cpc):
        secs = cpc["annotations"]
        assert secs[0]["title"] == "Bibliographie" and secs[0]["chars"] > 500
        assert any(s["path"].startswith("I - Domaine › A - Quant aux juridictions › ") for s in secs)
        assert all(s["text"] or s["level"] in (1, 2) for s in secs)

    def test_annotations_plan_is_compact(self, cpc):
        out = format_annotations(cpc["annotations"], "plan", cpc["ann_updated"], cpc["ann_author"])
        total = sum(s["chars"] for s in cpc["annotations"])
        assert len(out) < total / 3 and "- s1 Bibliographie" in out and "annotations=" in out

    def test_annotations_keep_every_section(self, cpc):
        full = format_annotations(cpc["annotations"], "tout")
        assert len(full) > sum(s["chars"] for s in cpc["annotations"])

    def test_paginate(self):
        text = "\n".join(f"ligne {i} " + "x" * 80 for i in range(200))
        p1 = paginate(text, 3000, 1)
        p2 = paginate(text, 3000, 2)
        assert "page 1/" in p1 and "`page=2`" in p1 and p1 != p2
        assert len(p1) < 3300
        assert paginate("court", 3000, 1) == "court"


# ──────────────────────────────────────────────
# Contenu : cache en mémoire
# ──────────────────────────────────────────────

class TestFetchHtml:
    def test_does_not_retry_on_top_of_transport(self, client, lexis):
        """Le transport rejoue déjà (4 tentatives) : fetch_html ne double pas l'attente."""
        lexis.fail("/records/", HANG)
        with pytest.raises(LexisHangError):
            fetch.fetch_html(client, ID_1240)
        assert len(lexis.requests) == 4

    @pytest.mark.parametrize("raw", ["", "id: x\nevent: DOCVIEW\ndata: <html><head></head>\n"])
    def test_without_body_raises_and_is_not_cached(self, client, lexis, raw):
        lexis.fail("/records/", Resp(200, raw))
        for _ in range(2):
            with pytest.raises(APIError, match="sans son contenu") as ei:
                fetch.fetch_html(client, ID_1240)
        assert ID_1240 in str(ei.value) and len(lexis.requests) == 2  # jamais mis en cache
        assert ID_1240 not in fetch._html_cache

    def test_lru_and_stale_not_kept(self, client, monkeypatch):
        monkeypatch.setattr(fetch, "_HTML_CACHE_MAX", 2)
        fetch.fetch_html(client, ID_1240)
        fetch.fetch_html(client, ID_700)
        fetch.fetch_html(client, ID_1240)  # relu : remis en tête
        fetch.fetch_html(client, ID_ORD)
        assert list(fetch._html_cache) == [ID_1240, ID_ORD]
        fetch._html_cache.clear()
        monkeypatch.setattr(disk_cache, "stale_count", iter([0, 1]).__next__)
        fetch.fetch_html(client, ID_700)  # copie périmée : pas gardée en mémoire
        assert ID_700 not in fetch._html_cache

    def test_expires_in_a_long_running_server(self, client, lexis, monkeypatch):
        fetch.fetch_html(client, ID_1240)
        real = fetch._now
        monkeypatch.setattr(fetch, "_now", lambda: real() + fetch._HTML_TTL + 1)
        fetch.fetch_html(client, ID_1240)
        assert len(lexis.requests) == 2


# ──────────────────────────────────────────────
# Graphe de liens : comptes, mémos, messages
# ──────────────────────────────────────────────

class TestLinksGraph:
    def test_citing_count_is_exact_beyond_search_cap(self, client):
        assert links_graph.citing_count(client, ID_700) == 2_305_745

    def test_memo_is_capped(self, monkeypatch):
        monkeypatch.setattr(links_graph, "_LINKS_MEMO_MAX", 3)
        for i in range(3):
            assert links_graph._links_skipped(f"A{i}", 2_000_000)
        assert links_graph._links_permanent == {"A0", "A1", "A2"}
        assert links_graph._links_skipped("A3", 2_000_000)  # plafond atteint : le mémo repart de zéro
        assert links_graph._links_permanent == {"A3"}
        assert not links_graph._links_skipped("A4", None)  # décompte en échec : rien n'est retenu
        assert links_graph._links_permanent == {"A3"}

    def test_messages(self):
        t, p = GraphTimeoutError(), GraphTimeoutError(permanent=True)
        assert not t.permanent and p.permanent
        assert str(t) == ("Lexis 360 n’a pas fini de calculer les liens de ce document (article très cité : "
                          "premier calcul trop long côté serveur). Le calcul se poursuit chez Lexis : "
                          "réessayez dans quelques secondes à une minute.")


# ──────────────────────────────────────────────
# Arbres de codes
# ──────────────────────────────────────────────

class TestTreeCache:
    """Arbres de codes : LEX360_NO_CACHE respecté, fichiers privés et plafonnés, vidage."""

    @pytest.fixture
    def folder(self, client, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "USER_DIR", tmp_path)
        return tmp_path / "cache"

    @pytest.fixture
    def cache_on(self, monkeypatch, tmp_path):
        monkeypatch.delenv(disk_cache.ENV_DISABLE, raising=False)
        monkeypatch.setattr(disk_cache, "CACHE_PATH", tmp_path / "cache.sqlite3")
        disk_cache.reset_state()
        yield
        disk_cache.reset_state()

    def test_no_file_when_cache_disabled(self, client, lexis, folder):
        assert tree.code_tree(client, TOC_CONSO).get("root")
        assert not folder.exists()
        tree._tree_mem.clear()
        folder.mkdir()
        (folder / f"tree_{TOC_CONSO}.json").write_text('{"root": "ancien"}', encoding="utf-8")
        assert tree.code_tree(client, TOC_CONSO)["root"] != "ancien"  # fichier existant ignoré
        assert len(lexis.requests) == 2

    @pytest.mark.skipif(os.name == "nt", reason="droits POSIX")
    def test_private_file_reused(self, client, lexis, folder, cache_on):
        tree.code_tree(client, TOC_CONSO)
        f = folder / f"tree_{TOC_CONSO}.json"
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        tree._tree_mem.clear()
        tree.code_tree(client, TOC_CONSO)
        assert len(lexis.requests) == 1

    @pytest.mark.skipif(os.name == "nt", reason="droits POSIX")
    def test_old_world_readable_file_restricted_on_read(self, client, lexis, folder, cache_on):
        folder.mkdir()
        folder.chmod(0o755)
        f = folder / f"tree_{TOC_CONSO}.json"
        f.write_text('{"root": "ancien"}', encoding="utf-8")
        f.chmod(0o644)  # écrit par une version antérieure
        assert tree.code_tree(client, TOC_CONSO)["root"] == "ancien"
        assert not lexis.requests
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700

    def test_outage_copy_is_not_saved_as_new(self, client, lexis, folder, cache_on, monkeypatch):
        tree.code_tree(client, TOC_CONSO)
        tree.clear_tree_cache()
        real = disk_cache._now
        monkeypatch.setattr(disk_cache, "_now", lambda: real() + 2 * disk_cache.DAY)
        lexis.fail("/codes/", HANG)
        for _ in range(2):
            with disk_cache.track_stale() as served:
                assert tree.code_tree(client, TOC_CONSO).get("root")
            assert served  # la note « version en cache » accompagne chaque lecture
        assert not list(folder.glob("tree_*.json"))

    def test_memory_copy_expires(self, client, lexis, folder, monkeypatch):
        tree.code_tree(client, TOC_CONSO)
        real = tree._now
        monkeypatch.setattr(tree, "_now", lambda: real() + tree._TREE_TTL + 1)
        tree.code_tree(client, TOC_CONSO)
        assert len(lexis.requests) == 2

    def test_caps_and_clear(self, client, lexis, folder, cache_on, monkeypatch):
        monkeypatch.setattr(tree, "_TREE_FILES_MAX", 3)
        monkeypatch.setattr(tree, "_TREE_MEM_MAX", 2)
        lexis.trees |= {f"T{i}": load_json("tree_conso_small.json") for i in range(5)}
        for i in range(5):
            tree.code_tree(client, f"T{i}")
        assert len(list(folder.glob("tree_*.json"))) == 3
        assert list(tree._tree_mem) == ["T3", "T4"]
        tree.code_tree(client, "T3")  # LRU : T3 remis en tête
        assert list(tree._tree_mem) == ["T4", "T3"]
        assert tree.clear_tree_cache() == 3
        assert not tree._tree_mem and not list(folder.glob("tree_*.json"))
