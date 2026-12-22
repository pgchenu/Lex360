"""Outils d'assistance : diagnostic et préparation d'un ticket GitHub."""

from typing import Annotated

from mcp.types import ToolAnnotations
from pydantic import Field

from lex360.exceptions import redact
from lex360.server.app import STARTED
from lex360.server.tooling import in_flight, tool


@tool(
    network=False,  # hors du limiteur : le diagnostic doit répondre même si 4 appels sont bloqués
    notice=False,
    title="Diagnostic de Lex360",
    # Pas en lecture seule : `vider_cache` et `effacer_journal` suppriment des fichiers locaux
    # (répéter l'appel n'ajoute rien). Monde ouvert : le test de connexion joint Lexis.
    hints=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True,
                          openWorldHint=True),
    description=(
        "Diagnostic de Lex360, à appeler quand les outils échouent de façon répétée, sont lents ou "
        "quand l'utilisateur le demande (« lance le diagnostic Lex360 »). Rapport Markdown : version "
        "et mise à jour disponible, certificats, état du jeton (présence, source, expiration — jamais "
        "le jeton), test de connexion en direct à Lexis 360 (durées DNS/TLS/premier octet, ≤ 6 s), "
        "statistiques des dernières requêtes (succès, durées, blocages), cache disque, réglages, et "
        "une interprétation avec les actions à faire. Sans secret ni identifiant de document : "
        "l'utilisateur peut le transmettre au développeur. `test_reseau=False` : sans requête. "
        "`vider_cache` et `effacer_journal` suppriment des données locales : ne les mettre à True "
        "QUE si l'utilisateur le demande explicitement."
    ),
)
def diagnostic(
    test_reseau: Annotated[bool, Field(description="Tester la connexion à Lexis 360 (une requête légère, ≤ 6 s).")] = True,
    vider_cache: Annotated[bool, Field(description="Vider le cache disque des documents. Uniquement sur demande explicite de l'utilisateur.")] = False,
    effacer_journal: Annotated[bool, Field(description="Effacer le journal des requêtes. Uniquement sur demande explicite de l'utilisateur.")] = False,
) -> str:
    """Diagnostic (jeton, réseau, certificats, journal, cache) ou maintenance explicite."""
    from lex360 import diagnostic as diag

    try:
        if vider_cache or effacer_journal:
            done = diag.maintenance(vider_cache=vider_cache, effacer_journal=effacer_journal)
            return f"{done}\n\nRelancez `diagnostic` pour un nouvel état."
        return diag.run(network=test_reseau, in_flight=in_flight(), started=STARTED)
    except Exception as e:  # pragma: no cover - garde-fou
        return f"❌ Diagnostic impossible ({type(e).__name__}) : {redact(e)}"


@tool(
    network=False,
    notice=False,
    title="Préparer un ticket GitHub",  # lecture seule : construit un lien, sans contacter GitHub
    description=(
        "Prépare un ticket GitHub pré-rempli pour signaler un problème de Lex360 au développeur : "
        "renvoie un lien à donner à l'utilisateur (rien n'est envoyé ; il relit et soumet lui-même, "
        "compte GitHub requis) et un aperçu. Le ticket contient le diagnostic (sans secret) et le "
        "message d'erreur (jeton et identifiants de documents masqués). À proposer quand une erreur "
        "persiste ou semble être un bug, ou sur demande. `description` : résumé TECHNIQUE de ce "
        "qui s'est passé (outil, symptôme, fréquence) ; n'y mettez JAMAIS d'élément confidentiel "
        "(noms de parties, faits d'une affaire, termes de recherche, identifiants de documents) "
        "sauf si l'utilisateur l'a lui-même écrit pour le ticket."
    ),
)
def signaler_probleme(
    description: Annotated[str, Field(description="Résumé technique du problème, sans élément confidentiel.")] = "",
    outil_concerne: Annotated[str, Field(description="Nom de l'outil Lex360 en échec, ex. « lire_decision ».")] = "",
    message_erreur: Annotated[str, Field(description="Message d'erreur reçu (copié tel quel ; il sera nettoyé).")] = "",
) -> str:
    """Lien GitHub « nouvelle issue » pré-rempli, avec le diagnostic."""
    from lex360 import issue_report

    try:
        return issue_report.run(description, outil_concerne, message_erreur)
    except Exception as e:  # pragma: no cover - garde-fou
        return f"❌ Signalement impossible ({type(e).__name__}) : {redact(e)}"
