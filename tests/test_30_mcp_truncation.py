"""Aucune réponse abrégée en silence : une limite de Lex360 dit ce qui manque et comment l'obtenir, et
une page que Lexis n'a pas remplie porte un avis d'anomalie."""

import re

import pytest

from lex360.notices import PREFIX
from tests.fake_lexis import Resp
from tests.samples import (
    ID_1240,
    ID_DECISION,
    ID_ORD,
    TOC_CONSO,
    decision,
    fascicule,
    hit,
    html,
    text_hit,
)

CONSO = "Code de la consommation"
Q_1240 = '"1240" "code civil"'


def pages(mcp, tool: str, **args) -> list[str]:
    """Toutes les pages, en suivant l'indication de la page précédente."""
    out = [mcp.call(tool, **args)]
    while f"`page={len(out) + 1}`" in out[-1]:
        out.append(mcp.call(tool, **args, page=len(out) + 1))
    return out


def long_text(articles: int, headings: bool) -> str:
    """Texte non codifié (forme réelle) : un article par intertitre."""
    return html("".join(
        (f'<div class="bold textAlignCenter">Chapitre {n} : des dispositions diverses<a id="etl_title_{n}"></a></div>' if headings else "")
        + f'<span class="bold textAlignCenter"><a name="article_{n}"></a>Article {n}</span><p>Texte {n}.</p>'
        for n in range(1, articles + 1)))


# ──────────────────────────────────────────────
# Plans et textes : pages
# ──────────────────────────────────────────────


def test_every_node_of_a_deep_plan_is_reachable(mcp, lexis):
    created = []

    def nodes(count: int, *below: int) -> list[dict]:
        """`count` sections, chacune avec les niveaux `below` ; ids notés dans l'ordre du plan."""
        out = []
        for _ in range(count):
            created.append(f"LG_SLD-LEGISCTA{len(created):012}_0WJN")
            out.append({"doc_id_stable": created[-1], "title": f"Section {len(created)}", "children": []})
            out[-1]["children"] = nodes(*below) if below else []
        return out

    lexis.trees[TOC_CONSO] = {"root": nodes(3, 4, 5, 4)}
    out = pages(mcp, "plan_texte", code=CONSO, profondeur=4)
    listed = [i for page in out for i in re.findall(r"^ *- .*?`(LG_[^`]+)`", page, re.M)]
    assert listed == created and len(listed) == 315
    assert len(out) > 1 and all(f"_[page {n}/{len(out)}" in page for n, page in enumerate(out, 1))


@pytest.mark.parametrize("tool", ["plan_texte", "lire_texte_legal"])
def test_plan_of_a_long_text(mcp, lexis, tool):
    lexis.documents[ID_ORD] = long_text(300, headings=True)
    listed = [int(n) for page in pages(mcp, tool, id=ID_ORD) for n in re.findall(r"^- Chapitre (\d+) ", page, re.M)]
    assert listed == list(range(1, 301))


@pytest.mark.parametrize("tool, args", [("plan_texte", {}), ("lire_texte_legal", {}), ("lire_texte_legal", {"article": "999"})])
def test_articles_of_a_text_without_headings(mcp, lexis, tool, args):
    """Sans intertitre, ou si l'article demandé n'existe pas : tous les numéros."""
    lexis.documents[ID_ORD] = long_text(150, headings=False)
    out = mcp.call(tool, id=ID_ORD, **args)
    assert "150 articles" in out and ", ".join(map(str, range(1, 151))) in out


def test_related_links_are_counted_then_given_whole(mcp, lexis):
    related = [f"Décret n° 2020-{n} relatif à l'application de cet article" for n in range(30)]
    lexis.documents[ID_1240] = html('<div class="articleBlock"><p>Texte.</p>' + "".join(
        f'<div class="moreLinksBlock"><p>{x}</p></div>' for x in related) + "</div>")
    assert "**Liens relatifs** : 30, à lire avec `annotations=\"tout\"`." in mcp.call("lire_texte_legal", id=ID_1240)
    assert " / ".join(related) in mcp.call("lire_texte_legal", id=ID_1240, annotations="tout")


def test_every_link_of_a_document_is_reachable(mcp, lexis):
    lexis.links[ID_DECISION] = [{"title": "Commentaires", "links": [
        {"docId": f"EN_{n:03}", "title": f"Fasc. {n} : commentaire de la décision", "type": "DOCTRINE_FASCICULE"} for n in range(400)]}]
    out = pages(mcp, "liens_document", doc_id=ID_DECISION)
    assert len(out) > 1 and re.findall(r"`(EN_\d+)`", "\n".join(out)) == [f"EN_{n:03}" for n in range(400)]


# ──────────────────────────────────────────────
# Paramètres ramenés à leur maximum
# ──────────────────────────────────────────────


@pytest.mark.parametrize("tool, args, note", [
    ("jurisprudence_citant", {"id": ID_1240, "taille": 100}, "_`taille` : 25 au lieu de 100 (de 1 à 25)._"),
    ("jurisprudence_citant", {"id": ID_1240, "taille": 0}, "_`taille` : 1 au lieu de 0 (de 1 à 25)._"),
    ("doctrine_liee", {"id": ID_1240, "taille": 100}, "_`taille` : 20 au lieu de 100 (de 1 à 20)._"),
    ("doctrine_liee", {"id": ID_1240, "taille": 100, "page": 9}, "_`taille` : 20 au lieu de 100 (de 1 à 20)._"),
    ("plan_texte", {"code": CONSO, "profondeur": 9}, "_`profondeur` : 4 au lieu de 9 (de 1 à 4)._"),
])
def test_reduced_parameter_is_said(mcp, lexis, tool, args, note):
    lexis.index("JURISPRUDENCE", [decision(f"JP_{n}", f"Arrêt n° {n}", "2024-03-01") for n in range(40)], citing=ID_1240)
    lexis.index("DOCTRINE", [fascicule(f"EN_{n}", f"Fasc. {n}") for n in range(60)], q=Q_1240)
    out = mcp.call(tool, **args)
    assert note in out.split("\n") and PREFIX not in out
    accepted = {**args, **({"taille": 10} if "taille" in args else {"profondeur": 4})}
    assert "au lieu de" not in mcp.call(tool, **accepted)


# ──────────────────────────────────────────────
# Listes de résultats
# ──────────────────────────────────────────────


class TestSearch:

    @pytest.fixture(autouse=True)
    def results(self, lexis):
        """70 fascicules de deux collections, et 70 synthèses, alternés."""
        lexis.index("DOCTRINE", [
            fascicule(f"EN_{n}", f"Fasc. {n}", collection="JurisClasseur Commercial" if n % 2 else "JurisClasseur Travail")
            if n < 70 else hit(f"EF_{n}", "DOCTRINE_SYNTHESE", f"Synthèse {n}") for n in range(140)], q="bail")
        lexis.index("REVUES", [hit("PS_1", "DOCTRINE_REVUE", "Article")], q="bail")

    @pytest.mark.parametrize("args, first, last", [
        ({}, "**140 résultats** (affichage des 10 premiers)",
         "_… 130 autres résultats : `limite` plus grand (50 au plus) ou requête plus précise._"),
        ({"limite": 50}, "**140 résultats** (affichage des 50 premiers)", "_… 90 autres résultats : requête plus précise._"),
        ({"type_doc": "FASCICULE", "limite": 5},
         "**15 résultats du type demandé** (affichage des 5 premiers) parmi les 15 premiers examinés (sur 140, tous types confondus)",
         "_… 10 autres résultats : `limite` plus grand (50 au plus) ou requête plus précise._"),
        ({"collection": "commercial", "limite": 1},
         "**25 résultats de la collection « commercial »** (affichage du premier) parmi les 50 premiers examinés (sur 140)",
         "_… 24 autres résultats : `limite` plus grand (50 au plus) ou requête plus précise._"),
        ({"collection": "travail", "type_doc": "FASCICULE", "limite": 24},
         "**25 résultats de la collection « travail »** (affichage des 24 premiers) parmi les 50 premiers du type demandé examinés",
         "_… 1 autre résultat : `limite` plus grand (50 au plus) ou requête plus précise._"),
    ])
    def test_results_left_out_are_counted(self, mcp, args, first, last):
        lines = mcp.call("rechercher", requete="bail", **{"type_doc": "DOCTRINE", **args}).split("\n")
        assert lines[0].startswith(first) and lines[-1] == last
        assert sum(line.startswith("   ID : ") for line in lines) == args.get("limite", 10)

    def test_complete_list(self, mcp):
        out = mcp.call("rechercher", requete="bail", type_doc="REVUES")
        assert out.startswith("**1 résultat** (affichage du premier)\n") and "autre" not in out

    def test_lexis_cap(self, mcp, lexis):
        lexis.index("DOCTRINE", [], q="bail", total=10_000)
        lexis.index("DOCTRINE", [fascicule("EN_A", "Fasc. 1")] * 20, q=Q_1240, total=10_000)
        lines = mcp.call("rechercher", requete="bail", type_doc="DOCTRINE").split("\n")
        assert lines[0].startswith("**≥ 10 000 résultats (plafond Lexis)** (affichage des 10 premiers)")
        assert lines[-1].startswith("_D'autres résultats existent : ")
        assert "\n≥ 10 000 résultats (plafond Lexis) plein texte" in mcp.call("doctrine_liee", id=ID_1240)

    def test_collections_left_out_are_counted(self, mcp, lexis):
        lexis.index("DOCTRINE", [fascicule(f"EN_C{n}", "Fasc.", collection=f"Collection {n:02}") for n in range(12)], q="divers")
        out = mcp.call("rechercher", requete="divers", type_doc="DOCTRINE", limite=20)
        assert "Collection 05 (1) ; … et 6 autres\n" in out
        assert mcp.call("rechercher", requete="divers", collection="Alsace").endswith("Collection 07 (1) ; … et 4 autres")

    def test_decisions_left_out_are_counted(self, mcp, lexis):
        lexis.index("JURISPRUDENCE", [decision(f"JU_{n}", f"Cour d'appel – n° 19/01466 ({n})", "2020-03-01") for n in range(12)],
                    q='"19/01466"')
        out = mcp.call("rechercher_decision", numero="19/01466")
        assert out.startswith("**12 résultats** (affichage des 10 premiers)") and "\n_… 2 autres résultats : `limite` plus grand" in out


@pytest.mark.parametrize("tool, args, message", [
    ("rechercher", {"requete": "faute", "type_doc": "JURISPRUDENCE"}, "n'a renvoyé que 3 résultats sur les 10"),
    ("rechercher", {"requete": "faute", "type_doc": "JURISPRUDENCE_COURCASSATION"}, "n'a renvoyé que 3 résultats sur les 30"),
    ("rechercher_decision", {"numero": "22-84.760"}, "n'a renvoyé que 3 résultats sur les 50"),
    ("jurisprudence_citant", {"id": ID_1240}, "annonce 80 résultats mais n'en a renvoyé que 3 sur 10"),
    ("doctrine_liee", {"id": ID_1240}, "annonce 80 résultats mais n'en a renvoyé que 3 sur 20"),
])
def test_page_not_filled_by_lexis(mcp, lexis, tool, args, message):
    found = [decision(f"JP_{n}", f"Arrêt n° 22-84.760 ({n})", "2024-03-01") for n in range(3)]
    for q, citing in (("faute", ""), ('"22-84.760"', ""), ("", ID_1240)):
        lexis.index("JURISPRUDENCE", found, q=q, citing=citing, total=80)
    lexis.index("DOCTRINE", [fascicule(f"EN_{n}", f"Fasc. {n}") for n in range(3)], q=Q_1240, total=80)
    head = mcp.call(tool, **args).partition("\n\n")[0]
    assert head.startswith(PREFIX) and message in head and "liste incomplète, à redemander" in head and "\n" not in head


def test_last_page_is_not_an_anomaly(mcp, lexis):
    lexis.index("JURISPRUDENCE", [decision(f"JP_{n}", f"Arrêt n° {n}", "2024-03-01") for n in range(13)], citing=ID_1240)
    out = pages(mcp, "jurisprudence_citant", id=ID_1240)
    assert len(out) == 2 and "".join(out).count("- Arrêt") == 13 and PREFIX not in "".join(out)


# ──────────────────────────────────────────────
# Candidats
# ──────────────────────────────────────────────


@pytest.mark.parametrize("count, last", [
    (5, None), (6, "_… et 1 autre, non montré : précisez la référence (numéro, date, NOR)._"),
    (9, "_… et 4 autres, non montrés : précisez la référence (numéro, date, NOR)._")])
def test_candidates_left_out_are_counted(mcp, lexis, count, last):
    lexis.index("LEGISLATION_FRANCAISE", [
        text_hit(f"LG_FULLTNC-SLD-JORFTEXT00000000000{n}_0Y6X", f"Décret n° 2099-10{n}", "2025-01-01") for n in range(count)], q="2099-1")
    lines = mcp.call("lire_texte_legal", nature="décret", numero="2099-1").split("\n")
    assert sum(line.startswith("- ") for line in lines) == 5
    assert lines[-1] == last if last else "autre" not in lines[-1]


def test_code_names_left_out_are_counted(mcp):
    out = mcp.call("plan_texte", code="procédure")
    assert "Libellés proches : " in out and "autre" not in out  # tous montrés
    assert re.search(r" ; … et \d\d autres$", mcp.call("plan_texte", code="code d"))


# ──────────────────────────────────────────────
# Messages d'erreur et ticket
# ──────────────────────────────────────────────


def test_long_error_body_is_cut_with_a_mark(mcp, lexis):
    lexis.fail("/metadata/", Resp(200, "pas du json " * 200))
    out = mcp.call("metadata_document", doc_id=ID_DECISION)
    assert out.startswith("❌") and re.search(r"Réponse : (pas du json )+[a-z ]*…", out)


def test_long_refused_value_is_cut_with_a_mark(mcp):
    assert f"« {'x' * 79}… » n'est pas accepté" in mcp.refused("rechercher", requete="bail", tri="x" * 200)


def test_ticket_says_what_was_shortened(mcp):
    whole = mcp.call("signaler_probleme", description="échec")
    assert "_(rapport de diagnostic complet, inclus dans le lien)_" in whole
    # Accents : chacun compte pour six caractères dans le lien.
    long = mcp.call("signaler_probleme", description="é" * 1900, message_erreur="è" * 2900)
    assert "_(rapport de diagnostic trop long pour le lien : à coller, voir ci-dessous)_" in long
    assert "## Rapport de diagnostic à coller dans le ticket" in long
    assert "é… _(texte raccourci pour tenir dans le lien)_" in long and "è… _(texte raccourci pour tenir dans le lien)_" in long
