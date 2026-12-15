"""Interface en ligne de commande pour Lexis 360."""

from __future__ import annotations

import json
import os
import sys

import click

from lex360.auth import (
    TokenManager, _strip_token, decode_jwt_payload, is_placeholder, is_token_expired,
    is_well_formed,
)
from lex360.client import Lex360Client
from lex360.exceptions import (
    Lex360Error, debug_enabled, full_traceback, redact, technical_details,
)
from lex360.search import detect_number_type


def _make_client() -> Lex360Client:
    """Crée un client Lex360."""
    return Lex360Client()


def _json(data) -> None:
    """Affiche des données en JSON formaté."""
    if hasattr(data, "model_dump"):
        data = data.model_dump(by_alias=True, exclude_none=True)
    click.echo(json.dumps(data, indent=2, ensure_ascii=False, default=str))


class _FriendlyGroup(click.Group):
    """Affiche les erreurs Lexis 360 en français, sans traceback."""

    def invoke(self, ctx):
        try:
            return super().invoke(ctx)
        except Lex360Error as e:
            click.echo(f"Erreur : {redact(e, 1500)}", err=True)
            if debug_enabled():
                details = technical_details(e)
                if details:
                    click.echo(f"\nDétails techniques :\n{details}", err=True)
                click.echo(f"\n{full_traceback(e)}", err=True)
            sys.exit(1)


def _set_debug(ctx, param, value):
    if value:
        os.environ["LEX360_DEBUG"] = "1"


@click.group(cls=_FriendlyGroup)
@click.option("--debug", is_flag=True, expose_value=False, is_eager=True, callback=_set_debug,
              help="Affiche les détails techniques des erreurs (équivaut à LEX360_DEBUG=1)")
def main():
    """Client CLI pour l'API Lexis 360 Intelligence."""


# ──────────────────────────────────────────────
# Auth
# ──────────────────────────────────────────────

@main.command()
@click.option("--token", "-t", help="Token JWT à sauvegarder")
def login(token):
    """Sauvegarde un token JWT pour l'authentification."""
    tm = TokenManager()
    if token is None:
        click.echo("Collez votre access_token (depuis le localStorage du navigateur) :")
        token = click.get_text_stream("stdin").readline().strip()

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


# ──────────────────────────────────────────────
# Recherche
# ──────────────────────────────────────────────

@main.command()
@click.argument("query")
@click.option("--type", "-t", "doc_type", help="Filtre par type : JURISPRUDENCE, REVUES, DOCTRINE_FASCICULE (encyclopédies), FORMULE, FICHES_PRATIQUES, PUBLICATION_OFFICIELLE, ACTUALITIES")
@click.option("--limit", "-l", default=10, help="Nombre de résultats")
@click.option("--sort", "-s", type=click.Choice(["score", "date"]), default="score")
@click.option("--strict/--no-strict", default=True, help="Recherche par numéro : --strict (défaut) ne garde que les décisions portant ce numéro ; --no-strict inclut aussi les décisions qui le citent")
@click.option("--json", "-j", "as_json", is_flag=True, help="Sortie JSON brute")
def search(query, doc_type, limit, sort, strict, as_json):
    """Recherche full-text sur Lexis 360.

    Détecte automatiquement les numéros de pourvoi (22-84.760),
    JurisData (2025-017611) et numéros RG (19/01466).
    """
    with _make_client() as client:
        # Détection automatique de numéro
        num_type = detect_number_type(query)
        if num_type:
            click.echo(f"Recherche par {num_type} : {query}", err=True)
            result = client.search_by_number(query, size=limit, strict=strict)
        else:
            filters = []
            if doc_type:
                filters.append({"name": "typeDoc", "values": [doc_type]})
            sort_field = "SCORE" if sort == "score" else "DOCUMENT_DATE"
            result = client.search(query, filters=filters, sort=sort_field, size=limit)

        if as_json:
            _json(result)
        else:
            n_hits = len(result.data.hits)
            total = result.data.total_text or result.data.total
            click.echo(f"{total} résultats" + (f" ({n_hits} après filtrage)" if num_type and strict else ""))
            for i, hit in enumerate(result.data.hits, 1):
                date_str = f" ({hit.date_dt:%d/%m/%Y})" if hit.date_dt else ""
                click.echo(f"  {i}. [{hit.doc_type}] {hit.title}{date_str}")
                click.echo(f"     {hit.id}")


# ──────────────────────────────────────────────
# Documents
# ──────────────────────────────────────────────

@main.group()
def doc():
    """Opérations sur les documents."""


@doc.command("meta")
@click.argument("doc_id")
def doc_metadata(doc_id):
    """Affiche les métadonnées d'un document (JSON)."""
    with _make_client() as client:
        meta = client.get_metadata(doc_id)
        _json(meta)


@doc.command("read")
@click.argument("doc_id")
@click.option("--format", "-f", "fmt", type=click.Choice(["auto", "markdown", "text", "html"]), default="auto")
@click.option("--output", "-o", "output_file", help="Fichier de sortie")
def doc_read(doc_id, fmt, output_file):
    """Récupère le contenu d'un document.

    Par défaut : Markdown pour les docs structurés (fascicules, articles),
    texte brut pour la jurisprudence.
    """
    with _make_client() as client:
        content = client.get_document(doc_id, format=fmt)

        if output_file:
            with open(output_file, "w", encoding="utf-8") as f:
                f.write(content)
            click.echo(f"Sauvegardé dans {output_file} ({len(content)} octets)", err=True)
        else:
            click.echo(content)


# ──────────────────────────────────────────────
# Navigation / liens
# ──────────────────────────────────────────────

@main.command()
@click.argument("doc_id")
@click.option("--jp/--no-jp", default=False, help="Mode jurisprudence (décisions liées, commentaires)")
@click.option("--json", "-j", "as_json", is_flag=True, help="Sortie JSON brute")
def links(doc_id, jp, as_json):
    """Liens de navigation d'un document.

    --jp : active le mode jurisprudence (commentaires, décisions liées,
    articles citant, textes visés dans les motifs).
    """
    with _make_client() as client:
        from lex360 import legis
        legis.guard_links(client, doc_id)
        sections = client.get_links(doc_id, jp=jp)

        if as_json:
            _json([s.model_dump(by_alias=True, exclude_none=True) for s in sections])
        else:
            for section in sections:
                click.echo(f"\n{'─' * 40}")
                click.echo(f"{section.title} ({len(section.links)} liens)")
                click.echo(f"{'─' * 40}")
                for link in section.links:
                    date_str = ""
                    if link.date_dt:
                        date_str = f" ({link.date_dt:%d/%m/%Y})"
                    click.echo(f"  [{link.type}] {link.title}{date_str}")
                    click.echo(f"  {link.doc_id}")


@main.command()
@click.argument("doc_id")
@click.option("--json", "-j", "as_json", is_flag=True, help="Sortie JSON brute")
def timeline(doc_id, as_json):
    """Frise chronologique procédurale d'une décision."""
    with _make_client() as client:
        result = client.get_timeline([doc_id])

        if as_json:
            data = {
                k: [e.model_dump(by_alias=True, exclude_none=True) for e in v]
                for k, v in result.items()
            }
            _json(data)
        else:
            entries = result.get(doc_id, [])
            if not entries:
                click.echo("Aucune chronologie trouvée.")
                return
            for entry in entries:
                date_str = ""
                if entry.date:
                    date_str = f"{entry.date[2]:02d}/{entry.date[1]:02d}/{entry.date[0]}"
                solution = f" → {entry.solution_label}" if entry.solution_label else ""
                nums = f" n° {', '.join(entry.numeros)}" if entry.numeros else ""
                click.echo(f"  {date_str} | {entry.classe_juridiction} {entry.siege}{nums}{solution}")
                if entry.doc_id:
                    click.echo(f"           {entry.doc_id}")


@main.command()
@click.argument("code_id", required=False)
@click.option("--json", "-j", "as_json", is_flag=True, help="Sortie JSON brute")
def codes(code_id, as_json):
    """Arborescence d'un code.

    CODE_ID : identifiant stable (ex: SLD-LEGITEXT000006070721 pour le Code civil).
    """
    if not code_id:
        click.echo("Usage : lex360 codes <code_id>")
        click.echo("Exemple : lex360 codes SLD-LEGITEXT000006070721")
        return

    with _make_client() as client:
        tree = client.get_code_tree(code_id)
        if as_json:
            _json(tree)
        else:
            click.echo(f"Code : {tree.title}")
            _print_tree(tree.root, indent=0)


def _print_tree(nodes: list, indent: int = 0) -> None:
    """Affiche une arborescence de code."""
    prefix = "  " * indent
    for node in nodes:
        click.echo(f"{prefix}- {node.title}")
        if node.children:
            _print_tree(node.children, indent + 1)


# ──────────────────────────────────────────────
# Diagnostic
# ──────────────────────────────────────────────

def _size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} Mo"
    return f"{n / 1024:.1f} Ko" if n < 10 * 1024 else f"{n / 1024:.0f} Ko"


def _echo_cache_stats() -> None:
    from lex360 import disk_cache

    s = disk_cache.stats()
    click.echo(f"Cache disque : {s['path']}")
    if s["disabled"]:
        click.echo("  désactivé (LEX360_NO_CACHE est défini).")
    if not s["exists"]:
        click.echo("  vide (aucun fichier).")
        return
    click.echo(f"  {s['entries']} entrée(s), {_size(s['bytes'])} compressés "
               f"(fichier {_size(s['file_bytes'])}, plafond {_size(s['max_bytes'])})")
    labels = {"decision": "décisions", "doctrine": "doctrine", "legis": "codes et textes",
              "graph": "liens et citations", "search": "recherches"}
    for kind, k in sorted(s["by_kind"].items()):
        click.echo(f"    {labels.get(kind, kind)} : {k['entries']} ({k['fresh']} à jour), "
                   f"{_size(k['bytes'])}")
    c = s["counters"]
    hits, misses = c.get("hit", 0), c.get("miss", 0) + c.get("expired", 0)
    if hits + misses:
        click.echo(f"  lectures : {hits} depuis le cache, {misses} depuis Lexis "
                   f"({hits / (hits + misses):.0%} de réussite du cache)")
    if c.get("stale"):
        click.echo(f"  copies périmées servies pendant une panne de Lexis : {c['stale']}")
    if c.get("evicted"):
        click.echo(f"  entrées évincées (plafond atteint) : {c['evicted']}")


@main.command()
@click.option("--effacer", is_flag=True, help="Supprime le journal des requêtes")
@click.option("--vider-cache", "vider_cache", is_flag=True,
              help="Vide le cache disque des documents (~/.lex360/cache.sqlite3)")
def diagnostic(effacer, vider_cache):
    """Diagnostic hors ligne du journal des requêtes et du cache disque (~/.lex360)."""
    from lex360 import __version__, disk_cache, request_log
    from lex360.transport_curl import ca_bundle

    if effacer or vider_cache:
        if effacer:
            n = request_log.clear()
            click.echo(f"Journal effacé : {n} entrée(s) supprimée(s) ({request_log.LOG_PATH})")
        if vider_cache:
            n = disk_cache.clear()
            click.echo(f"Cache vidé : {n} entrée(s) supprimée(s) ({disk_cache.CACHE_PATH})")
        return

    entries = request_log.read_entries()
    s = request_log.summarize(entries)
    click.echo(f"Journal des requêtes : {request_log.LOG_PATH}")
    if s["count"] == 0:
        click.echo("Aucune entrée" + (" (journal désactivé : LEX360_NO_REQUEST_LOG est défini)."
                                      if request_log.disabled() else "."))
    else:
        span = f" de {s['first']} à {s['last']} (UTC)" if s["first"] else ""
        click.echo(f"{s['count']} entrée(s){span} "
                   f"(plafond : {request_log.MAX_ENTRIES} entrées, ~{request_log.MAX_BYTES // 1024} Ko)")
        for name, p in s["policies"].items():
            click.echo(
                f"  {name} : {p['count']} requête(s), {p['success_rate']:.0%} de succès, "
                f"durée p50 {p['p50']:.2f} s / p95 {p['p95']:.2f} s / max {p['max']:.2f} s, "
                f"{p['retry_share']:.0%} avec nouvelle tentative"
            )
            for kind, n in sorted(p["failures"].items()):
                click.echo(f"    échec {kind} : {n}")
        if s["versions"]:
            click.echo(f"  versions lex360 : {', '.join(s['versions'])}")
        if s["platforms"]:
            click.echo(f"  plateformes : {', '.join(s['platforms'])}")
    _echo_cache_stats()
    click.echo(f"lex360 {__version__} — plateforme {sys.platform} — certificats : {ca_bundle()}")
    if request_log.disabled():
        click.echo("Journal désactivé (LEX360_NO_REQUEST_LOG est défini).")
