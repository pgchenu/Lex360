"""Ligne de commande `lex360` : enregistrer le jeton et lancer le diagnostic.

La recherche et la lecture passent par le serveur MCP (`lex360-mcp`).
"""

from __future__ import annotations

import getpass
import sys

import click

from lex360 import diagnostic as diag
from lex360.auth import (
    TokenManager,
    _strip_token,
    decode_jwt_payload,
    is_placeholder,
    is_token_expired,
    is_well_formed,
)


@click.group()
def main():
    """Installation et diagnostic du serveur MCP Lex360."""


@main.command()
@click.option("--token", "-t", help="Token JWT à sauvegarder (reste dans l'historique du terminal : "
                                    "préférez la saisie masquée, sans cette option)")
def login(token):
    """Sauvegarde un token JWT pour l'authentification."""
    tm = TokenManager()
    if token is None:
        invite = "Collez votre access_token (depuis le localStorage du navigateur)"
        if sys.stdin.isatty():
            token = getpass.getpass(f"{invite}, il ne s'affichera pas : ")
        else:  # jeton envoyé par un tube : `pbpaste | lex360 login`
            token = sys.stdin.readline()

    token = _strip_token(token or "")
    if not token or is_placeholder(token):
        click.echo("Erreur : token vide.", err=True)
        sys.exit(1)
    if not is_well_formed(token):
        click.echo(
            "Erreur : le texte collé n'est pas un jeton valide (attendu : trois blocs "
            "séparés par des points, commençant par « eyJ »). Rien n'a été sauvegardé.",
            err=True,
        )
        sys.exit(1)

    try:
        payload = decode_jwt_payload(token)
        name = payload.get("name", payload.get("sub", "inconnu"))
        click.echo(f"Token pour : {name}")
        if is_token_expired(token):
            click.echo("Attention : ce token est déjà expiré.", err=True)
    except Exception as e:
        click.echo(f"Attention : impossible de décoder le JWT ({type(e).__name__})", err=True)

    tm.save(token)
    click.echo(f"Token sauvegardé dans {tm._token_path}")


@main.command()
@click.option("--hors-ligne", "offline", is_flag=True,
              help="Sans le test de connexion à Lexis 360 (aucune requête réseau)")
@click.option("--effacer", is_flag=True, help="Supprime le journal des requêtes")
@click.option("--vider-cache", "vider_cache", is_flag=True,
              help="Vide le cache disque des documents (~/.lex360/cache.sqlite3)")
def diagnostic(offline, effacer, vider_cache):
    """Diagnostic : version, certificats, jeton, test de connexion, journal, cache.

    Même rapport que l'outil MCP `diagnostic`, sans secret ni identifiant de document :
    il peut être joint tel quel à une issue GitHub.
    """
    if effacer or vider_cache:
        click.echo(diag.maintenance(vider_cache=vider_cache, effacer_journal=effacer))
        return
    click.echo(diag.run(network=not offline))
