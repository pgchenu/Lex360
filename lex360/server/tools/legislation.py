"""Outils de législation : textes, plans, décisions et doctrine liées, table des codes."""

from typing import Annotated, Any, Literal, get_args

from pydantic import BeforeValidator, Field

from lex360 import legis
from lex360.legis.normalize import norm
from lex360.server import session
from lex360.server.tooling import tool

# Champs communs aux outils qui désignent un texte. Pas d'alias `type X = …` ici : pydantic
# en ferait des `$ref` dans le schéma des paramètres envoyé aux clients MCP.
Nature = Literal[
    "loi", "loi organique", "loi constitutionnelle", "ordonnance", "décret", "décret-loi",
    "arrêté", "circulaire", "instruction", "convention collective",
]
_P_CODE = Annotated[str, Field(description="Libellé exact d'un code (voir `lister_codes`), ex. « Code civil », « Code du travail ». Abréviations usuelles acceptées (C. civ., CPC, CSP…).")]


def _read_nature(value: Any) -> Any:
    """« Loi », « decret », « DÉCRET » → valeur de la liste ; une autre valeur est laissée telle quelle, donc refusée."""
    if not isinstance(value, str):
        return value
    return next((n for n in get_args(Nature) if norm(n) == norm(value)), value) if value.strip() else None


_P_NATURE = Annotated[Nature | None, BeforeValidator(_read_nature), Field(description="Nature d'un texte non codifié (avec `numero`).")]
_P_NUMERO = Annotated[str, Field(description="Numéro du texte, ex. « 2016-1691 » ; pour une convention collective, son IDCC (« 1486 »).")]
_P_ARTICLE = Annotated[str, Field(description="Numéro d'article, ex. « 1240 », « L. 1234-9 », « R. 123-4 », « 17 ».")]
_P_NOR = Annotated[str, Field(description="Numéro NOR d'un texte, ex. « ECFM1605542L ».")]
_P_ID = Annotated[str, Field(description="Id Lexis (LG_SLD-LEGIARTI…_0WJN, LG_FULLTNC-…) ou id Légifrance (LEGIARTI…, JORFTEXT…, LEGITEXT…) ; prioritaire sur les autres champs.")]
_P_REF = Annotated[str, Field(description="Secours : citation collée telle quelle (« art. 1240 C. civ. »). Préférer les champs structurés.")]

_CIBLE = (
    "Le texte se désigne par champs structurés, SANS recherche préalable : `code` + `article`, ou `nature` + `numero` "
    "(+ `article`), ou `nor`, ou `id`. Si la référence est ambiguë ou introuvable, la réponse liste des candidats avec "
    "leur `id` : rappelez l'outil avec `id=`."
)


@tool(
    title="Lire un article ou un texte de loi",
    description=(
        "Lit un article de code ou de texte (loi, ordonnance, décret, arrêté, circulaire, convention collective) "
        "en droit positif, avec les ANNOTATIONS LexisNexis (commentaire, jurisprudence citée, renvois JurisClasseur). "
        + _CIBLE + " "
        "Exemples : lire_texte_legal(code=\"Code civil\", article=\"1240\") ; "
        "lire_texte_legal(code=\"Code du travail\", article=\"L. 1234-9\", date=\"2015-06-01\") (version à une date, codes seulement) ; "
        "lire_texte_legal(nature=\"loi\", numero=\"2016-1691\", article=\"17\") ; "
        "lire_texte_legal(nature=\"convention collective\", numero=\"1486\"). "
        "`annotations` : \"plan\" (défaut : titres numérotés s1, s2… avec taille), \"tout\", \"non\", \"s3,s5\" (parties du plan) "
        "ou un mot-clé (« référé »). Sans `article`, un texte non codifié renvoie son plan. `historique=True` liste les versions. "
        "Sortie ~8 000 car. max, `page=2` pour la suite. Textes non codifiés : consolidation courante seulement. "
        "Si Lexis ne peut pas fournir une version ancienne (articles très cités : 700 CPC, 1240 C. civ.…), la réponse le dit "
        "et renvoie vers un MCP Légifrance (id Légifrance fourni). "
        "Question de fond : partez du fascicule JurisClasseur (doctrine_liee, rechercher DOCTRINE), puis vérifiez ici "
        "chaque texte cité dans sa version en vigueur."
    ),
)
def lire_texte_legal(
    code: _P_CODE = "", article: _P_ARTICLE = "", nature: _P_NATURE = None, numero: _P_NUMERO = "",
    date: Annotated[str, Field(description="AAAA-MM-JJ : version de l'article de code en vigueur à cette date.")] = "",
    nor: _P_NOR = "", id: _P_ID = "", reference: _P_REF = "",
    annotations: Annotated[str, Field(description="plan | tout | non | s3,s5 | mot-clé")] = "plan",
    historique: Annotated[bool, Field(description="Lister les versions connues de l'article.")] = False,
    max_car: Annotated[int, Field(description="Taille de page en caractères (défaut 8000).")] = 8000,
    page: int = 1,
) -> str:
    """Article de code ou de texte légal avec annotations."""
    return legis.read_legal(
        session.get_client(), code=code, nature=nature or "", numero=numero, article=article, date=date, nor=nor,
        id=id, reference=reference, annotations=annotations, historique=historique, max_car=max_car, page=page)


@tool(
    title="Plan d'un code ou d'un texte",
    description=(
        "Table des matières PARESSEUSE d'un code ou d'un texte : un niveau à la fois, avec la plage d'articles de chaque "
        "section et les `id` à réutiliser. Sans `noeud` : parties et livres. Avec `noeud` (id d'une section reçu plus haut) : "
        "ses sous-éléments ; `profondeur` (1 à 4) en montre davantage. Sortie ~8 000 car. max, `page=2` pour la suite. "
        "Exemples : plan_texte(code=\"Code de la consommation\") ; "
        "plan_texte(code=\"Code de la consommation\", noeud=\"LG_SLD-LEGISCTA000032227021_0WJN\", profondeur=2) ; "
        "plan_texte(nature=\"décret\", numero=\"2019-1333\") pour un texte non codifié. "
        "Les articles du plan se lisent avec lire_texte_legal(id=…)."
    ),
)
def plan_texte(
    code: _P_CODE = "", noeud: Annotated[str, Field(description="Id d'une section (LG_SLD-LEGISCTA…) obtenue par un appel précédent.")] = "",
    profondeur: int = 1, nature: _P_NATURE = None, numero: _P_NUMERO = "", id: _P_ID = "", nor: _P_NOR = "", page: int = 1,
) -> str:
    """Plan paresseux d'un code ou d'un texte."""
    return legis.plan(session.get_client(), code=code, nature=nature or "", numero=numero, nor=nor, id=id,
                      noeud=noeud, profondeur=profondeur, page=page)


@tool(
    title="Décisions citant un article ou un texte",
    description=(
        "Décisions de justice qui CITENT un article ou un texte (le plus récent d'abord), avec filtres. "
        + _CIBLE + " "
        "Exemples : jurisprudence_citant(code=\"Code civil\", article=\"1240\", juridiction=\"Cour de cassation\", depuis=\"2024-01-01\") ; "
        "jurisprudence_citant(code=\"Code de procédure civile\", article=\"700\", juridiction=\"Cour d'appel\", q=\"référé provision\", depuis=\"2025-01-01\") ; "
        "jurisprudence_citant(nature=\"loi\", numero=\"2016-1691\", article=\"17\"). "
        "ATTENTION : les articles très cités (700 CPC, 1240 C. civ., L. 1235-3 C. trav., art. 37 loi 1991…) dépassent le "
        "plafond de 10 000 décisions : la liste n'est alors PAS exhaustive ; restreignez avec `juridiction` (Cour de cassation, "
        "Cour d'appel, Conseil d'État, Tribunal judiciaire, Conseil de prud'hommes…), `depuis`/`jusqua` (AAAA-MM-JJ) et un mot-clé `q`. "
        "Article de code : toutes ses versions sont mêlées (vérifiez laquelle la décision applique). Article d'une loi ou d'un "
        "décret : Lexis ne relie que le texte entier, l'article est cherché dans les mots de la décision, donc de façon approchée. "
        "`tri` : \"date\" (défaut), \"ancien\", \"pertinence\". Lire une décision : lire_decision(id)."
    ),
)
def jurisprudence_citant(
    code: _P_CODE = "", article: _P_ARTICLE = "", nature: _P_NATURE = None, numero: _P_NUMERO = "",
    nor: _P_NOR = "", id: _P_ID = "", reference: _P_REF = "",
    juridiction: Annotated[str, Field(description="Libellé de juridiction (« Cour de cassation », « Cour d'appel »…) ; abréviations Cass., CA, CE acceptées.")] = "",
    depuis: Annotated[str, Field(description="AAAA-MM-JJ")] = "", jusqua: Annotated[str, Field(description="AAAA-MM-JJ")] = "",
    q: Annotated[str, Field(description="Mot-clé à retrouver dans les décisions citantes.")] = "",
    page: int = 1, taille: Annotated[int, Field(description="Décisions par page (1 à 25).")] = 10,
    tri: Literal["date", "ancien", "pertinence"] = "date",
) -> str:
    """Décisions citant un article ou un texte."""
    return legis.citing_decisions(
        session.get_client(), code=code, nature=nature or "", numero=numero, article=article, nor=nor, id=id,
        reference=reference, juridiction=juridiction, depuis=depuis, jusqua=jusqua, q=q, page=page, taille=taille,
        tri=tri)


@tool(
    title="Doctrine commentant un article ou un texte",
    description=(
        "Doctrine qui commente un article ou un texte : fascicules JurisClasseur (collection, n° de fascicule) ou, avec "
        "type_doc=\"revues\", articles de revue. Pour un article, c'est la voie vers le fascicule qui le commente : "
        "à consulter AVANT la jurisprudence. Les résultats qui citent expressément l'article sont marqués ✓ et classés en tête. "
        + _CIBLE + " "
        "Exemples : doctrine_liee(code=\"Code de commerce\", article=\"L. 442-1\") ; "
        "doctrine_liee(code=\"Code civil\", article=\"1240\", type_doc=\"revues\") ; "
        "doctrine_liee(nature=\"loi\", numero=\"2016-1691\"). Lire ensuite : lire_doctrine(id) (table des matières d'abord)."
    ),
)
def doctrine_liee(
    code: _P_CODE = "", article: _P_ARTICLE = "", nature: _P_NATURE = None, numero: _P_NUMERO = "",
    nor: _P_NOR = "", id: _P_ID = "", reference: _P_REF = "",
    type_doc: Annotated[str, Field(description="fascicules (défaut) ou revues")] = "fascicules",
    page: int = 1, taille: Annotated[int, Field(description="Documents par page (1 à 20).")] = 10,
) -> str:
    """Doctrine liée à un article ou un texte."""
    return legis.related_doctrine(
        session.get_client(), code=code, nature=nature or "", numero=numero, article=article, nor=nor, id=id,
        reference=reference, type_doc=type_doc, page=page, taille=taille)


@tool(
    network=False,
    title="Liste des codes",
    description=(
        "Liste des codes juridiques disponibles (77 libellés Lexis) avec abréviations usuelles. "
        "Le libellé exact se passe dans le paramètre `code` des outils de législation. "
        "Exemples : lister_codes() ; lister_codes(filtre=\"travail\")."
    ),
)
def lister_codes(filtre: str = "") -> str:
    """Libellés des codes acceptés."""
    return legis.format_codes(filtre)
