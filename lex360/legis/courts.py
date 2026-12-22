"""Juridictions : libellés du filtre `classeJuridiction` de Lexis, abréviations, saisie approchée.

Lexis répond « 0 résultat » à un libellé qu'il ne connaît pas : une faute de frappe passerait pour
une absence de jurisprudence. Seuls les libellés de la liste sont donc envoyés.
"""

from __future__ import annotations

import difflib

from lex360.exceptions import UserInputError
from lex360.legis.normalize import norm

# Agrégat CLASSEJURIDICTION de toute la jurisprudence, relevé le 2026-12-22 ; ordre : juridictions
# usuelles, puis les autres.
_MAIN = (
    "Cour de cassation", "Cour d'appel", "Conseil d'État", "Conseil constitutionnel", "Tribunal judiciaire",
    "Conseil de prud'hommes", "Tribunal de commerce", "Cour administrative d'appel", "Tribunal administratif",
    "Tribunal des conflits", "Cour de justice de l'Union européenne", "Tribunal de l'Union européenne",
    "Cour européenne des droits de l'homme",
)
_OTHERS = (
    "Autorité de contrôle prudentiel", "Autorité de la concurrence",
    "Autorité de régulation des communications électroniques et des postes", "Autorité de régulation des transports",
    "Autorité des marchés financiers", "Autorité nationale des jeux", "Bureau supérieur d'aide judiciaire",
    "Chambre régionale des comptes", "Commission de première instance du contentieux de la sécurité sociale",
    "Commission de régulation de l'énergie", "Commission nationale de discipline de la Fédération française de football",
    "Commission nationale de l'informatique et des libertés", "Commission nationale du droit de réponse",
    "Commission nationale technique de la sécurité sociale", "Commission régionale de la tarification sanitaire et sociale",
    "Conseil national de l'ordre des avocats", "Conseil national de l'ordre des médecins",
    "Conseil national de l'ordre des pharmaciens", "Conseil régional de l'ordre des médecins",
    "Conseil supérieur de l'audiovisuel", "Cour d'assises", "Cour d'assises des mineurs",
    "Cour de discipline budgétaire et financière", "Cour de justice de la République", "Cour des comptes",
    "Cour nationale du droit d'asile", "Cour régionale des pensions", "Cour supérieure d'arbitrage", "Défenseur des droits",
    "Fonds d'indemnisation des transfusés et hémophiles contaminés par le V.I.H.",
    "Institut national de la propriété industrielle", "Jurisprudence internationale", "Jurisprudence étrangère",
    "Tribunal arbitral", "Tribunal correctionnel", "Tribunal de la fonction publique", "Tribunal de police",
    "Tribunal des affaires de sécurité sociale", "Tribunal des pensions", "Tribunal paritaire des baux ruraux",
)
COURTS = _MAIN + _OTHERS

# Clés passées par `norm` (sans accents, points ni apostrophes).
_ALIASES = {
    "cass": "Cour de cassation", "c cass": "Cour de cassation", "ccass": "Cour de cassation",
    "ca": "Cour d'appel", "c a": "Cour d'appel", "ce": "Conseil d'État", "c e": "Conseil d'État",
    "cc": "Conseil constitutionnel", "cons const": "Conseil constitutionnel",
    "cph": "Conseil de prud'hommes", "prud hommes": "Conseil de prud'hommes", "conseil des prud hommes": "Conseil de prud'hommes",
    "tj": "Tribunal judiciaire",
    # Les jugements antérieurs à 2020 des tribunaux de grande instance portent ce libellé (vérifié en direct).
    "tgi": "Tribunal judiciaire", "tribunal de grande instance": "Tribunal judiciaire",
    "tc": "Tribunal de commerce", "t com": "Tribunal de commerce", "tcom": "Tribunal de commerce",
    "caa": "Cour administrative d'appel", "ta": "Tribunal administratif", "t confl": "Tribunal des conflits",
    "cjue": "Cour de justice de l'Union européenne", "cjce": "Cour de justice de l'Union européenne",
    "tue": "Tribunal de l'Union européenne", "tpice": "Tribunal de l'Union européenne",
    "cedh": "Cour européenne des droits de l'homme", "cour edh": "Cour européenne des droits de l'homme",
    "cnil": "Commission nationale de l'informatique et des libertés", "amf": "Autorité des marchés financiers",
    "cnda": "Cour nationale du droit d'asile", "inpi": "Institut national de la propriété industrielle",
    "tass": "Tribunal des affaires de sécurité sociale", "arcep": "Autorité de régulation des communications électroniques et des postes",
}
_BY_KEY = {**{norm(label): label for label in COURTS}, **_ALIASES}


def court_label(name: str) -> str:
    """Libellé Lexis d'une juridiction (casse, accents, apostrophes et abréviations indifférents) ;
    UserInputError, avec les libellés proches, si elle est inconnue."""
    key = norm(name)
    label = _BY_KEY.get(key)
    if label:
        return label
    close = difflib.get_close_matches(key, _BY_KEY, n=8, cutoff=0.6)
    # Un mot de la saisie dans un libellé : « Paris appel », « prudhommes de Lyon »…
    words = {w for w in key.split() if len(w) > 4} - {"tribunal", "conseil", "commission"}
    close += [k for k in _BY_KEY if words & set(k.split())]
    near = list(dict.fromkeys(_BY_KEY[k] for k in close))[:5]
    raise UserInputError(
        f"Juridiction « {name.strip()} » inconnue de Lexis : la recherche n'a pas été faite. "
        + (f"Libellés proches : {' ; '.join(near)}. " if near else "")
        + f"Libellés usuels : {' ; '.join(_MAIN)}. Pour une chambre ou une ville, gardez le libellé général et "
        "ajoutez-la dans `q`.")
