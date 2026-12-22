"""Contenu du faux Lexis : fixtures publiques, réponses fictives de même forme, corpus local."""

from __future__ import annotations

import datetime as dt
import functools
import json
import os
from pathlib import Path

from tests.fake_lexis import FakeLexis

FIXTURES = Path(__file__).parent / "fixtures"

ID_1240 = "LG_SLD-LEGIARTI000032041571_0WJN"
ID_700 = "LG_SLD-LEGIARTI000045268436_0WJN"  # en vigueur depuis le 27/02/2022
ID_700_V2 = "LG_SLD-LEGIARTI000006411120_0WJN"  # 1992-2013
ID_ORD = "LG_FULLTNC-SLD-JORFTEXT000032004939_0Y6X"
ID_SAPIN = "LG_FULLTNC-SLD-JORFTEXT000033558528_0Y6X"
TOC_CONSO = "SLD-LEGITEXT000006069565"
ID_FASCICULE = "EN_KEJC-238100_0KR8"
ID_DECISION = "JP_KODCASS-0519779_0KRH"


def ms(day: str) -> int:
    """« 2024-06-28 » → millisecondes de Lexis (minuit UTC)."""
    return int(dt.datetime.fromisoformat(day).replace(tzinfo=dt.UTC).timestamp() * 1000)


@functools.cache
def read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def load_json(name: str):
    return json.loads(read(name))


def html(body: str) -> str:
    return f"<html><head></head><body>{body}</body></html>"


# ── texte non codifié (forme de l'arrêté du 30 mars 2021, CCAG Travaux ; contenu fictif) ──

def text_article(number: str, text: str) -> str:
    """Article d'un texte non codifié ; `number` vide pour un bloc sans numéro."""
    return (f'<div class="marginTopBottom14"><span class="bold textAlignCenter"><a name="article_{number}"> </a>'
            f'<span>Article  {number} <a id="etl_designum_0" class="noColor"> </a>.-</span></span>'
            f'<p class=" marginTopBottom14  editable"><br/>{text}</p></div>')


def text_section(title: str, *content: str) -> str:
    """Intertitre et ce qu'il contient (articles, sous-sections)."""
    return ('<div class="marginTopBottom14"><p class="textAlignCenter"><div class="bold textAlignCenter">'
            f'{title}<a id="etl_title_0" name="etl_title_0" class="noColor"> </a></div>{"".join(content)}</p></div>')


def text_paragraphs(*lines: str) -> str:
    """Bloc sans marque d'article : visas, signatures, travaux préparatoires."""
    return ('<div class="marginTopBottom14">' + "".join(f'<p class=" marginTopBottom14  editable">{line}</p>' for line in lines)
            + "</div>")


def full_text(title: str, *content: str) -> str:
    """Texte non codifié entier : en-tête, contenu, mention de la DILA."""
    return html('<main><div id="content"><div id="Legislation"><div class="textAlignCenter">'
                f'<div class="marginTop14 textAlignCenter"><b>{title}</b></div>'
                '<div class="marginTop14 textAlignCenter">Journal Officiel  du 7 janvier 1978</div></div>'
                f'{"".join(content)}<p class="textAlignCenter marginTop14">'
                "© Direction légale de l'information administrative - DILA</p></div></div></main>")


# ── résultats de recherche (formes de docs/api-lexis360.md) ──

def hit(doc_id: str, type_: str, title: str, day: str | None = "2026-02-18", *, signatures=(), **source) -> dict:
    document = {"id": doc_id, "type": type_, "title": title, "signatures": list(signatures)}
    if day:
        document["date"] = ms(day)
    return {"id": doc_id, "score": 1.0, "source": {"document": document, **source}}


def decision(doc_id: str, title: str, day: str, *, court="Cour de cassation", numero="", **jp) -> dict:
    type_ = "JURISPRUDENCE_COURCASSATION" if court == "Cour de cassation" else "JURISPRUDENCE_COUAPPEL"
    return hit(doc_id, type_, title, day, signatures=[f"3#{day}|CJ_X|{numero}"] if numero else [],
               jurisprudence={"classeJuridiction": court, **jp})


def fascicule(doc_id: str, title: str, *, cites=(), collection="JurisClasseur Commercial", **kw) -> dict:
    return hit(doc_id, "DOCTRINE_FASCICULE", title, encyclo={"codePublicationLabel": collection},
               taxo={"leg_refcited_article": list(cites)}, **kw)


_TRAVAIL = {"codePublication": "ENOI_ELNFTT0", "codePublicationLabel": "JurisClasseur Travail Traité"}
_CIVIL = {"codePublication": "ENOI_ELNFCC0", "codePublicationLabel": "JurisClasseur Civil Code"}
DOCTRINE_HITS = [
    hit("EN_TT_1", "DOCTRINE_FASCICULE", "Fasc. 18-40 : Droit disciplinaire",
        encyclo={**_TRAVAIL, "matricule": "18-40", "type": "FASCICULE", "auteur": ["Jeanne DUPONT"]},
        taxo={"contrib_date": ["2023-02-15T00:00:00Z"]}),
    hit("EF_TT_2", "DOCTRINE_SYNTHESE", "Synthèse - Exécution du contrat de travail",
        encyclo={**_TRAVAIL, "type": "SYNTHESE"}, signatures=["ENOI_ELNFTT0|100"]),
    hit("EN_CC_3", "DOCTRINE_FASCICULE", "Fasc. 10 : Responsabilité",
        encyclo={**_CIVIL, "matricule": "10", "type": "FASCICULE",
                 "auteur": ["Paul MARTIN", "Anne PETIT", "Luc ROUX", "Marc BLANC"]},
        taxo={"contrib_date": ["2026-02-18T00:00:00Z"]}),
]
REVUE_HIT = hit("PS_REV_4", "DOCTRINE_REVUE", "Être ou ne pas être une sanction disciplinaire", "2025-11-12",
                revue={"matiere": "La Semaine Juridique - Social (JCP S)", "numeroLabel": "46"})
PRATIQUE_HIT = hit("FP_FP-5", "PRATIQUE", "Sanctionner un salarié", "2024-01-15")


# ── documents ──

# Métadonnées d'un fascicule (docs/api-lexis360.md, « metadata d'encyclopédie »).
FASCICULE_META = {
    "_id": ID_FASCICULE,
    "doctrine": {"thematique": "Public"},
    "document": {
        "date": 1719792000000, "creationDate": 1725494400000, "thematique": "CT_CTFR",
        "docIdStable": ID_FASCICULE, "id": ID_FASCICULE,
        "title": "Fasc. 212 : Droit de l'eau en Alsace-Moselle", "type": "DOCTRINE_FASCICULE",
        "signatures": ["ENOI_ELNFAL0|212"],
    },
    "encyclo": {
        "type": "FASCICULE", "codePublication": "ENOI_ELNFAL0",
        "codePublicationLabel": "JurisClasseur Alsace-Moselle", "matricule": "212",
        "auteur": ["Elsa WOELFLI", "Jean-Materne STAUB"], "typeContribution": "COMMENTAIRE",
    },
    "from": "rdf",
}

DECISION_META = {
    "_id": ID_DECISION,
    "document": {
        "docIdStable": ID_DECISION, "id": ID_DECISION, "type": "JURISPRUDENCE_COURCASSATION",
        "title": "Cour de cassation, Assemblée plénière, 28 Juin 2024 – n° 22-84.760",
        "date": ms("2024-06-28"), "signatures": ["3#2024-06-28|CJ_IJCASS|22-84.760"], "thematique": "CT_CTFR",
    },
    "jurisprudence": {
        "classeJuridiction": "Cour de cassation", "dateDeDecision": ms("2024-06-28"),
        "numeroJurisprudence": ["22-84.760"], "solutionJuridique": "SO_SLCASPAR",
        "solutionJuridiqueLabel": "Cassation partielle", "typeLitiges": ["Responsabilité civile"],
    },
}

REVUE_META = {
    "_id": "PS_KPRE-715798_0KU0",
    "document": {"id": "PS_KPRE-715798_0KU0", "title": "Panorama de jurisprudence", "type": "DOCTRINE_REVUE",
                 "date": ms("2026-02-12")},
    "revue": {"date": ms("2026-02-12"), "matiereCode": "PNO_RJCPEA", "numero": [7], "numeroLabel": "7",
              "matiere": "La Semaine Juridique - Entreprise et affaires (JCP E)"},
}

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

# Titres d'un vrai fascicule (EN_KEJC-235018_0KSW, contenu fictif) : tous des <h2>, le niveau est dans la
# classe ; la note de mise à jour du § 22 et l'encadré <h1> sont placés au milieu de leur section.
LEVELS_ID = "EN_KEJC-235018_0KSW"
LEVELS_HTML = html(
    '<div class="blockInfos"><h2 class="titleLvl1">Points-clés</h2><ul><li>Un motif réel et sérieux.</li></ul></div>'
    '<div><h2 class="titleLvl1 marginTop32"><a class="paraNum"> </a>I. Caractère réel et sérieux</h2>'
    '<h2 class="titleLvl2 marginTop32">A. Obligations préalables à la rupture</h2>'
    '<h2 class="titleLvl3 marginTop24">1° Adaptation</h2><p><span class="pnum">§ 9 </span>Adaptation du poste.</p>'
    '<h2 class="titleLvl3 marginTop24">2° Reclassement</h2><p><span class="pnum">§ 22 </span>Offres écrites.</p>'
    '<h1 class="titleLvl5 titleWithIcon">Attention</h1><p>Fin du § 22.</p>'
    '<div class="marginTop14"><h2 class="textAlignCentertitleLvl3 marginTop24">§ 22 Reclassement. Offres</h2><p>Note récente.</p></div>'
    '<p><span class="pnum">§ 23 </span>Périmètre du groupe.</p>'
    '<h2 class="titleLvl2 marginTop32">B. Office du juge</h2><p><span class="pnum">§ 38 </span>Preuve.</p>'
    '<h2 class="titleLvl1 marginTop32">II. Cause économique</h2><p><span class="pnum">§ 60 </span>'
    + "Difficultés économiques. " * 400 + '</p></div>')

# Article de revue (contenu fictif) : comme dans les vrais PS_*, un titre en contient un autre.
REVUE_HTML = html(
    '<main><h2 class="fontSize14"><span class="bold editable">Le contrôle du juge</span><br/></h2>'
    '<h2 class="marginTop14"><h2>Commentaire par Jeanne EXEMPLE</h2></h2>'
    + "".join(f'<div><h2 class="marginTop14"><a class="noColor"></a><span class="bold editable">{n}. Partie {n}</span></h2>'
              f'<p>Développement {n}. ' + "Phrase de l'article. " * 80 + '</p></div>' for n in (1, 2, 3))
    + '</main>')

DECISION_HTML = html("<div id='jurisprudence'><h2>Cour de cassation</h2><p>Attendu que la responsabilité "
                     "suppose une faute ;</p><p>PAR CES MOTIFS, REJETTE le pourvoi.</p></div>")


def article_hit(doc_id: str, code: str, nc: str, article: str, start: str, end_ms: int = 32472144000000) -> dict:
    """Article de code dans les résultats de recherche (et dans les métadonnées)."""
    return hit(doc_id, "SOURCES_CODE", f"{code} - Article {article}", start, legislation={
        "type": "ARTICLE", "nomCode": nc, "nomCodeLabel": code, "numeroArticle": article,
        "dateDebutValidite": ms(start), "dateFinValidite": end_ms, "statutJuridique": "VIGUEUR"})


def text_hit(doc_id: str, title: str, day: str, *, nor: str = "") -> dict:
    """Loi, décret, arrêté… dans les résultats de recherche."""
    return hit(doc_id, "SOURCES_LEGISLATION", title, day, signatures=[f"15#{day}|TT_LX|{nor}"] if nor else [],
               legislation={"dateDebutValidite": ms(day)})


# Lois anciennes : titres, dates et ids réels (2026-12-22). `document.date` est la date de signature,
# négative avant 1970 ; `signatures` est souvent absent.
OLD_TEXTS = [
    text_hit("LG_FULLTNC-SLD-JORFTEXT000000509310_0Y6X", "Loi n° 89-462 du 6 juillet 1989 tendant à améliorer les rapports "
             "locatifs et portant modification de la loi n° 86-1290 du 23 décembre 1986", "1989-07-06"),
    text_hit("LG_FULLTNC-SLD-JORFTEXT000000537611_0Y6X", "Loi n° 91-647 du 10 juillet 1991 relative à l'aide juridique", "1991-07-10"),
    text_hit("LG_FULLTNC-SLD-JORFTEXT000000880200_0Y6X", "Loi n° 65-557 du 10 juillet 1965 fixant le statut de la copropriété "
             "des immeubles bâtis", "1965-07-10"),
    text_hit("LG_FULLTNC-SLD-JORFTEXT000000886460_0Y6X", "Loi n° 78-17 du 6 janvier 1978 relative à l'informatique, aux fichiers "
             "et aux libertés", "1978-01-06"),
    text_hit("LG_FULLTNC-SLD-JORFTEXT000000705065_0Y6X", "Ordonnance n° 58-1067 du 7 novembre 1958 portant loi organique sur le "
             "Conseil constitutionnel", "1958-11-07"),
    text_hit("LG_FULLTNC-SLD-JORFTEXT000000877119_0Y6X", "Loi du 29 juillet 1881 sur la liberté de la presse", "1881-07-29"),
]
# Ce que Lexis classe avant elles sans borne de date : des textes récents qui ne font que les citer.
CITING_TEXTS = [
    text_hit(f"LG_FULLTNC-SLD-JORFTEXT0000460000{n:02}_0Y6X", f"Décret n° 2022-{600 + n} du 2 mai 2022 pris pour l'application "
             "de la loi n° 89-462 du 6 juillet 1989, de la loi n° 91-647 du 10 juillet 1991, de la loi n° 65-557, de la loi "
             "n° 78-17, de l'ordonnance n° 58-1067 et de la loi du 29 juillet 1881", "2022-05-02") for n in range(12)]

# Décision dont le n° JurisData n'est entier que dans `ror` et `numeroJurisprudence` (forme réelle).
JURISDATA_HIT = hit(
    "JP_KODCASS-0540779_1_0KRH", "JURISPRUDENCE_COURCASSATION",
    "Cour de cassation, 1re chambre civile, 15 Octobre 2025 – n° 24-15.901", "2025-10-15",
    signatures=["3#2025-10-15|CJ_IJCASS|24-15.901", "8#PNO_RJURISDATA|2025|017611"],
    jurisprudence={"classeJuridiction": "Cour de cassation", "numeroJurisprudence": ["24-15.901", "2025-017611"]})
JURISDATA_HIT["source"]["document"]["ror"] = ["J.D. 2025-017611", "JurisData 2025-017611", "2025-017611"]
# Arrêt de 1963 : pas de n° dans une signature en clair, date négative.
VAN_GEND_HIT = hit(
    "EU_KED-11168891_0ODD", "JURISPRUDENCE_COURJUSTICEUNIONEURO", "Cour de justice de l'Union européenne. Affaire 26-62.",
    "1963-02-05", signatures=["1#61962CJ0026"],
    jurisprudence={"classeJuridiction": "Cour de justice de l'Union européenne", "numeroJurisprudence": ["26-62."]})


def load_default_content(lexis: FakeLexis) -> None:
    """Contenu présent dans tous les tests : 1240 C. civ., 700 CPC (et son histoire), ordonnance
    2016-131, loi Sapin II, convention Syntec, Code de la consommation, une décision, un fascicule."""
    for name, q in (("search_codes_1240", "Code civil"), ("search_codes_700", "Code de procédure civile")):
        lexis.index("CODES", load_json(f"{name}.json")["data"]["hits"], q=q, total=2700)
    lexis.index("LEGISLATION_FRANCAISE", load_json("search_legis_ord_2016_131.json")["data"]["hits"], q="2016-131")
    sapin = text_hit(ID_SAPIN, "LOI n° 2016-1691 du 9 décembre 2016 relative à la transparence", "2016-12-09",
                     nor="ECFM1605542L")
    lexis.index("LEGISLATION_FRANCAISE", [sapin], q="2016-1691")
    lexis.index("LEGISLATION_FRANCAISE", [sapin], q="ECFM1605542L")
    lexis.index("CONVENTION_COLLECTIVE", load_json("search_cc_1486.json")["data"]["hits"], q="IDCC 1486")
    lexis.metadata |= load_json("metadata_cpc700.json")
    lexis.metadata |= {ID_FASCICULE: FASCICULE_META, ID_DECISION: DECISION_META, REVUE_META["_id"]: REVUE_META}
    lexis.documents |= {
        ID_1240: read("article_1240.html"), ID_700: read("article_700_trimmed.html"),
        ID_700_V2: read("article_700_v1992.html"), ID_ORD: read("ordonnance_2016_131.html"),
        ID_SAPIN: read("loi_sapin2_extract.html"),
        ID_FASCICULE: FASCICULE_HTML, ID_DECISION: DECISION_HTML, "PS_KPRE-715798_0KU0": REVUE_HTML,
        "CC_SCC-301800_0_0QCZ": html("<h1>Bureaux d'études techniques</h1><p>IDCC 1486. Préavis de trois mois.</p>"),
    }
    lexis.trees[TOC_CONSO] = load_json("tree_conso_small.json")
    lexis.citations |= {ID_700: 2_305_745, ID_1240: 107_886}  # ordres de grandeur réels


# ── corpus local (hors dépôt, jamais en CI) ──

def corpus_dir() -> Path:
    env = os.environ.get("LEX360_CORPUS_DIR", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".lex360" / "corpus"


def corpus_ids(*prefixes: str) -> list[str]:
    """Documents du corpus (par préfixe d'id) ; liste vide si le corpus est absent."""
    folder = corpus_dir()
    return sorted(p.stem for p in folder.glob("*.sse") if p.name.startswith(prefixes or "")) if folder.is_dir() else []


def corpus_stream(doc_id: str) -> str:
    return (corpus_dir() / f"{doc_id}.sse").read_text(encoding="utf-8")
