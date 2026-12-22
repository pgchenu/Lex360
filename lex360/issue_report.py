"""Signalement d'un problème : lien GitHub « nouvelle issue » pré-rempli.

Rien n'est envoyé : l'outil renvoie un lien (titre et corps dans l'URL) que l'utilisateur
ouvre, relit, modifie puis soumet lui-même depuis son compte GitHub.

Le corps reprend la description technique rédigée par l'agent, l'outil concerné, le message
d'erreur (dans les deux textes : jeton et identifiants de documents masqués, dossier personnel
remplacé par `~`) et le rapport de `diagnostic` (sans test réseau, sauf résultat récent réutilisé).

Longueur : GitHub et les navigateurs tronquent ou refusent les URL trop longues ; au-delà de
MAX_URL caractères, le diagnostic est raccourci (interprétation, version, jeton, connexion),
puis retiré du lien et renvoyé à part dans la réponse de l'outil, à coller dans l'issue.
"""

from __future__ import annotations

import re
from itertools import product
from urllib.parse import urlencode

from lex360 import diagnostic, doc_ids
from lex360.exceptions import redact

NEW_ISSUE_URL = "https://github.com/pgchenu/Lex360/issues/new"
LABEL = "bug"  # étiquette existante du dépôt (appliquée seulement si GitHub l'autorise)
MAX_URL = 7500
REUSE_PROBE = 900.0  # secondes : réutilise un test de connexion récent de `diagnostic`

# Sections du diagnostic gardées quand le lien serait trop long.
_KEEP = ("Interprétation", "Version et environnement", "Jeton", "Connexion")


def sanitize(text: str, limit: int = 3000) -> str:
    """Jeton et identifiants de documents masqués, dossier personnel remplacé par `~`. Un
    identifiant désigne le document demandé, donc parfois l'affaire d'un client."""
    return redact(doc_ids.mask(diagnostic.home(text or "")), limit)


def short_report(report: str) -> str:
    """Diagnostic réduit aux sections essentielles."""
    parts = re.split(r"(?m)^(?=## )", report)
    head, sections = parts[0], parts[1:]
    kept = [s for s in sections if s[3:].startswith(_KEEP)]
    return (head + "".join(kept)).rstrip() + "\n\n_(diagnostic raccourci)_"


def _body(description: str, outil: str, erreur: str, diag: str) -> str:
    out = ["## Ce qui s'est passé", "",
           description.strip() or "_(à compléter : ce qui ne fonctionne pas, sans détail confidentiel)_",
           ""]
    if outil:
        out += [f"**Outil concerné** : `{outil}`", ""]
    if erreur:
        # Le message contient souvent son propre bloc ``` (détails techniques) : clôture plus
        # longue que la plus longue suite d'accents graves qu'il contient.
        runs = [len(m) for m in re.findall(r"`+", erreur)]
        fence = "`" * max(3, max(runs, default=0) + 1)
        out += ["## Message d'erreur", "", fence, erreur.strip(), fence, ""]
    out += ["## Pour reproduire", "",
            "1. _(à compléter : ce qui a été demandé, sans nom de partie ni fait d'une affaire)_",
            "", "**Attendu** : _(à compléter)_", "", "**Obtenu** : _(à compléter)_", "",
            "## Diagnostic", "", _demote(diag)]
    return "\n".join(out)


def _demote(report: str) -> str:
    """Titres du rapport abaissés de deux niveaux (sous « ## Diagnostic » de l'issue)."""
    return re.sub(r"(?m)^(#{1,4}) ", lambda m: "#" * (len(m.group(1)) + 2) + " ", report)


def _url(title: str, body: str) -> str:
    return NEW_ISSUE_URL + "?" + urlencode({"title": title, "labels": LABEL, "body": body})


def _title(desc: str, outil: str, erreur: str) -> str:
    """« [version] outil : première ligne de l'erreur (ou de la description) », 100 caractères."""
    from lex360 import __version__

    text = (erreur or desc).strip().lstrip("❌⚠️ \n")
    first = text.splitlines()[0] if text else ""
    title = f"[{__version__}] " + (f"{outil} : " if outil else "") + (first or "problème")
    return title if len(title) <= 100 else title[:99] + "…"


def _shortened(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "… _(texte raccourci pour tenir dans le lien)_"


def _fit_without_report(title: str, desc: str, outil: str, erreur: str) -> tuple[str, str]:
    """(url, corps) sans le diagnostic ; description puis message d'erreur raccourcis tant que
    le lien dépasse MAX_URL."""
    placeholder = ("_(rapport trop long pour le lien : collez ici le rapport de diagnostic "
                   "fourni par Claude)_")
    url = body = ""
    for e, d in product((erreur, _shortened(erreur, 1500), _shortened(erreur, 500)), (desc, _shortened(desc, 1500), _shortened(desc, 500))):
        body = _body(d, outil, e, placeholder)
        url = _url(title, body)
        if len(url) <= MAX_URL:
            break
    return url, body


def build(description: str = "", outil: str = "", message_erreur: str = "", *,
          diag: str | None = None) -> dict:
    """{"url", "title", "body", "report", "short", "detached"} ; `short` : diagnostic réduit à
    l'essentiel dans le lien ; `detached` : diagnostic hors du lien."""
    desc = sanitize(description, 2000)
    outil = re.sub(r"[^\w\-]", "", outil or "")[:40]
    erreur = sanitize(message_erreur, 3000)
    report = diag if diag is not None else diagnostic.run(network=False, reuse_probe=REUSE_PROBE)
    report = report.split("\n---\n_Ce rapport")[0].rstrip()  # mention de partage : inutile ici

    title = _title(desc, outil, erreur)
    body = _body(desc, outil, erreur, report)
    url = _url(title, body)
    short = len(url) > MAX_URL
    if short:
        body = _body(desc, outil, erreur, short_report(report))
        url = _url(title, body)
    detached = len(url) > MAX_URL
    if detached:
        url, body = _fit_without_report(title, desc, outil, erreur)
    return {"url": url, "title": title, "body": body, "report": report, "short": short and not detached,
            "detached": detached}


def render(r: dict) -> str:
    """Réponse de l'outil `signaler_probleme`."""
    diag = ("trop long pour le lien : à coller, voir ci-dessous" if r["detached"] else
            "raccourci pour tenir dans le lien ; rapport complet : outil `diagnostic`" if r["short"] else
            "complet, inclus dans le lien")
    out = [
        "# Signaler le problème sur GitHub", "",
        f"**[Ouvrir le ticket pré-rempli]({r['url']})**", "",
        "Rien n'a été envoyé. Ce lien ouvre le formulaire « New issue » du dépôt Lex360 avec le "
        "titre et le texte ci-dessous déjà remplis : l'utilisateur le relit, complète les parties "
        "« à compléter », retire tout détail confidentiel, puis clique sur « Submit new issue ». "
        "Il faut un compte GitHub (gratuit) ; sans compte, copier le texte ci-dessous et le "
        "transmettre au développeur par un autre moyen.", "",
        "_Pour l'agent : donnez ce lien à l'utilisateur (cliquable) et résumez ce que contient "
        "le ticket ; ne l'ouvrez pas et ne le soumettez pas à sa place._", "",
        f"## Aperçu — {r['title']}", "", "~~~~markdown",
        r["body"].split("\n## Diagnostic\n")[0].rstrip(),
        "", "## Diagnostic", "", f"_(rapport de diagnostic {diag})_", "~~~~",
    ]
    if r["detached"]:
        out += ["", "## Rapport de diagnostic à coller dans le ticket", "",
                "Le rapport complet ne tient pas dans le lien : copiez ce bloc dans l'issue, à "
                "la place de la mention « collez ici le rapport ».", "",
                "~~~~markdown", r["report"], "~~~~"]
    return "\n".join(out)


def run(description: str = "", outil: str = "", message_erreur: str = "") -> str:
    return render(build(description, outil, message_erreur))
