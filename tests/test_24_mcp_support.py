"""Outils d'assistance (`guide`, `diagnostic`, `effacer_donnees_locales`, `signaler_probleme`) et
textes ajoutés aux réponses (avis de mise à jour, copie périmée), par MCP."""

import os
import re
import sqlite3
import threading
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from lex360 import disk_cache, issue_report, request_log, settings
from lex360 import update_check as uc
from lex360.doc_ids import FAMILIES, LEGIFRANCE_PREFIXES
from tests.fake_lexis import HANG, Resp
from tests.mcp_client import TIMEOUT
from tests.samples import ID_1240, ID_DECISION, html

NOTICE = "nouvelle version de Lex360"


@pytest.fixture
def user_files(lexis, tmp_path, monkeypatch):
    """Cache disque et journal actifs, dans un dossier temporaire."""
    for module, attr, name in ((disk_cache, "CACHE_PATH", "cache.sqlite3"), (request_log, "LOG_PATH", "requests.jsonl")):
        monkeypatch.delenv(module.ENV_DISABLE, raising=False)
        monkeypatch.setattr(module, attr, tmp_path / name)
    disk_cache.reset_state()
    yield tmp_path
    disk_cache.reset_state()


@pytest.fixture
def github(monkeypatch, tmp_path):
    """Vérification de mise à jour active ; `github.latest` : dernière version publiée ;
    GitHub ne répond qu'après `github.answer.set()`."""
    class GitHub:
        latest = "99.0.0"
        answer = threading.Event()

        def wait(self):
            """Laisse GitHub répondre et la vérification se terminer."""
            self.answer.set()
            uc._thread.join(TIMEOUT)

    fake = GitHub()

    def fetch_latest(*a, **kw):
        fake.answer.wait(TIMEOUT)
        return {"version": fake.latest, "url": uc.RELEASES_URL, "published_at": None}

    fake.answer = threading.Event()
    monkeypatch.delenv(uc.ENV_DISABLE, raising=False)
    monkeypatch.setattr(uc, "CACHE_PATH", tmp_path / "update_check.json")
    monkeypatch.setattr(uc, "fetch_latest", fetch_latest)
    uc._reset()
    yield fake
    if uc._thread is not None:
        fake.wait()
    uc._reset()


# ──────────────────────────────────────────────
# guide
# ──────────────────────────────────────────────


@pytest.mark.parametrize("contexte, tool, absent", [
    ("doctrine sur la responsabilité", "lire_doctrine", "plan_texte"),
    ("historique procédural d'un pourvoi en cassation", "frise_chronologique", "lire_doctrine"),
    ("quels textes sont visés par cette décision", "liens_document", "lire_doctrine"),
    ("trouver des décisions sur le licenciement", "rechercher", "plan_texte"),
    ("article du code civil sur la responsabilité", "lire_texte_legal", "frise_chronologique"),
])
def test_guide_recommends_the_right_tools(mcp, contexte, tool, absent):
    out = mcp.call("guide", contexte_juridique=contexte)
    assert out.startswith(f"# Guide Lexis 360 — « {contexte} »")
    recommended = out[out.index("## Outils recommandés"):out.index("## Méthode")]
    assert f"`{tool}" in recommended and absent not in recommended


def test_guide_overview(mcp, lexis):
    out = mcp.call("guide")
    assert "JurisClasseur d'abord" in out and out.index("### Doctrine") < out.index("### Législation")
    assert "Code du travail" in out and "OpenLégi" in out and "repli" in out
    assert "`diagnostic`" in out and "`signaler_probleme`" in out
    assert not lexis.requests


def test_guide_only_names_existing_tools(mcp):
    """Un outil renommé ou supprimé ne doit pas rester dans le guide."""
    catalog = mcp.call("guide")
    named = set(re.findall(r"`([a-z]+(?:_[a-z]+)+)`", catalog))
    tools = set(mcp.tools())
    parameters = {p for t in mcp.tools().values() for p in t.inputSchema["properties"]}
    assert "lire_texte_legal" in named and named <= tools | parameters, named - tools - parameters


# ──────────────────────────────────────────────
# diagnostic
# ──────────────────────────────────────────────


class TestDiagnostic:

    def test_healthy(self, mcp, lexis):
        out = mcp.call("diagnostic")
        assert out.startswith("# Diagnostic Lex360")
        assert "État : ✅ valide" in out and "✅ jeton accepté (HTTP 200, HTTP/2)" in out
        assert lexis.paths() == ["/api/user/whoami"]
        assert not any(part in out for part in (*lexis.token.split("."), "avocat@cabinet.fr", "Dupont", str(Path.home())))

    def test_without_network(self, mcp, lexis):
        assert "Non effectué" in mcp.call("diagnostic", test_reseau=False)
        assert not lexis.requests

    def test_token_rejected_by_lexis(self, mcp, lexis):
        lexis.token = "autre"
        assert "Lexis 360 refuse le jeton (HTTP 401) alors qu'il n'est pas expiré" in mcp.call("diagnostic")

    def test_missing_token(self, mcp, monkeypatch):
        monkeypatch.delenv("LEX_TOKEN")
        assert "❌ Aucun jeton Lexis 360" in mcp.call("diagnostic")

    def test_past_failures_are_reported(self, mcp, lexis, user_files):
        lexis.fail("/records/", HANG)
        for _ in range(5):
            mcp.call("lire_decision", doc_id=ID_DECISION)
        assert "Échecs fréquents sur « contenu » ces dernières 24 h : 100% (5/5)" in mcp.call("diagnostic")

    def test_missing_documents_are_not_failures(self, mcp, lexis, user_files):
        """La recherche des versions d'un article finit par un 404 : ce n'est pas une panne de Lexis."""
        for n in range(12):
            mcp.call("metadata_document", doc_id=f"JP_ABSENT_{n}")
        out = mcp.call("diagnostic", test_reseau=False)
        assert "Échecs fréquents" not in out and "Dernier échec" not in out
        assert "(documents introuvables : 12)" in out

    def test_reading_keeps_local_data(self, mcp, user_files):
        mcp.call("lire_decision", doc_id=ID_DECISION)
        mcp.call("diagnostic")
        assert request_log.LOG_PATH.exists() and disk_cache.stats()["entries"] == 1

    def test_no_longer_deletes_anything(self, mcp, user_files):
        mcp.call("lire_decision", doc_id=ID_DECISION)
        assert "`vider_cache`" in mcp.refused("diagnostic", vider_cache=True)
        assert disk_cache.stats()["entries"] == 1

    def test_new_version_is_reported_without_the_usual_notice(self, mcp, github):
        mcp.call("lister_codes")
        github.wait()
        out = mcp.call("diagnostic", test_reseau=False)
        assert "Mise à jour disponible : Lex360 99.0.0" in out and NOTICE not in out
        assert NOTICE in mcp.call("lister_codes")  # l'avis reste dû


# ──────────────────────────────────────────────
# effacer_donnees_locales
# ──────────────────────────────────────────────


class TestEffacerDonneesLocales:

    @pytest.mark.parametrize("args, done, kept", [
        ({"vider_cache": True}, ("Cache vidé : 2 entrées supprimées (", "Arbres de codes supprimés : 1 fichier ("), "journal"),
        ({"effacer_journal": True}, ("Journal effacé : 2 entrées supprimées (",), "cache"),
        ({"vider_cache": True, "effacer_journal": True}, ("Journal effacé", "Cache vidé"), ""),
        ({}, ("❌ Précisez `vider_cache=True`", "rien n'a été supprimé"), "cache journal"),
    ])
    def test_deletes_only_what_is_asked(self, mcp, user_files, args, done, kept):
        mcp.call("lire_decision", doc_id=ID_DECISION)
        mcp.call("plan_texte", code="Code de la consommation")
        out = mcp.call("effacer_donnees_locales", **args)
        assert all(line in out for line in done), out
        assert request_log.LOG_PATH.exists() is ("journal" in kept)
        assert bool(disk_cache.stats()["entries"]) is ("cache" in kept)
        assert bool(list(Path(settings.USER_DIR).glob("cache/tree_*.json"))) is ("cache" in kept)

    def test_documents_kept_in_memory_are_forgotten_too(self, mcp, lexis, user_files):
        read = {"code": "Code civil", "article": "1240"}
        mcp.call("lire_texte_legal", **read)
        mcp.call("effacer_donnees_locales", vider_cache=True)
        mcp.call("lire_texte_legal", **read)
        assert len(lexis.paths("/records/")) == 2

    def test_cache_held_by_another_process_is_kept(self, mcp, user_files):
        mcp.call("lire_decision", doc_id=ID_DECISION)
        other = sqlite3.connect(disk_cache.CACHE_PATH, isolation_level=None)
        disk_cache._connection().execute("PRAGMA busy_timeout=50")
        other.execute("BEGIN IMMEDIATE")
        try:
            assert "❌ Cache non vidé" in mcp.call("effacer_donnees_locales", vider_cache=True)
        finally:
            other.execute("ROLLBACK")
            other.close()
        assert disk_cache.stats()["entries"] == 1


# ──────────────────────────────────────────────
# signaler_probleme
# ──────────────────────────────────────────────


# Un identifiant par famille connue, plus un préfixe inconnu et ceux de Légifrance.
MASKED_IDS = [f"{prefix}KABC-0012345_0KRH" for prefix in (*FAMILIES, "ZZ_")] + [
    f"{prefix}TEXT000012345678" for prefix in LEGIFRANCE_PREFIXES]


@pytest.mark.parametrize("doc_id", MASKED_IDS)
def test_document_ids_are_masked_in_the_ticket(mcp, doc_id):
    out = mcp.call("signaler_probleme", description=f"échec sur {doc_id}.",
                   message_erreur=f"❌ GET /api/document/records/{doc_id} « {doc_id} » introuvable")
    assert doc_id not in out and "0012345" not in out
    assert "échec sur [id masqué]." in out and "/records/[id masqué] « [id masqué] » introuvable" in out


def test_settings_names_are_not_taken_for_ids(mcp):
    out = mcp.call("signaler_probleme", description="LEX360_NO_CACHE=1 et NO_PROXY sont définis")
    assert "LEX360_NO_CACHE=1 et NO_PROXY sont définis" in out


def test_truncated_document_never_reaches_the_ticket(mcp, lexis):
    lexis.streams[ID_DECISION] = "id: x\nevent: DOCVIEW\ndata: <html><body><p>Monsieur Exemple soutient"
    error = mcp.call("lire_decision", doc_id=ID_DECISION)
    assert error.startswith("❌") and "coupé avant la fin" in error
    assert "Monsieur Exemple" not in error + mcp.call("signaler_probleme", message_erreur=error)


def test_error_message_reduced_to_its_symbol(mcp):
    assert "problème" in mcp.call("signaler_probleme", message_erreur="❌")


def test_signaler_probleme(mcp, lexis):
    lexis.fail("/records/", Resp(503, "x"))
    error = mcp.call("lire_decision", doc_id=ID_DECISION)
    lexis.requests.clear()
    out = mcp.call("signaler_probleme", description="lire_decision échoue à chaque appel",
                   outil_concerne="lire_decision", message_erreur=f"{error}\nBearer {lexis.token}")
    assert "Rien n'a été envoyé" in out and "compte GitHub" in out and "ne le soumettez pas" in out
    url = re.search(r"\[Ouvrir le ticket pré-rempli\]\((\S+)\)", out).group(1)
    assert url.startswith(issue_report.NEW_ISSUE_URL + "?") and len(url) <= issue_report.MAX_URL
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert query["labels"] == "bug" and "lire_decision : " in query["title"]
    assert "lire_decision échoue à chaque appel" in query["body"] and "#### Interprétation" in query["body"]
    assert "/api/document/records/[id masqué]" in query["body"]
    for secret in (ID_DECISION, *lexis.token.split(".")):
        assert secret not in out and secret not in query["body"]


def test_signaler_probleme_without_argument(mcp):
    assert "[Ouvrir le ticket pré-rempli](" in mcp.call("signaler_probleme")


# ──────────────────────────────────────────────
# Avis de mise à jour
# ──────────────────────────────────────────────


class TestUpdateNotice:

    def test_never_waits_for_github_then_shown_once_at_the_end(self, mcp, github):
        before = mcp.call("lister_codes", filtre="travail")  # GitHub n'a pas encore répondu
        assert NOTICE not in before and uc._thread.is_alive()
        github.wait()
        out = mcp.call("lister_codes", filtre="travail")
        assert out.startswith(before + "\n\n---\nℹ️ Une nouvelle version de Lex360 est disponible (99.0.0")
        assert uc.RELEASES_URL in out and out.endswith("(Signalez-le à l'utilisateur.)")
        assert mcp.call("lister_codes", filtre="travail") == before

    def test_guide_always_shows_it(self, mcp, github):
        mcp.call("guide")
        github.wait()
        assert NOTICE in mcp.call("guide") and NOTICE in mcp.call("guide")
        assert NOTICE not in mcp.call("lister_codes")

    def test_silent_when_up_to_date(self, mcp, github):
        github.latest = "0.0.1"
        first = mcp.call("guide")
        github.wait()
        assert mcp.call("guide") == first and NOTICE not in first

    def test_last_after_error_details_and_hints(self, mcp, lexis, github):
        """❌ message → détails → repli OpenLégi → diagnostic / signalement → avis."""
        mcp.call("lister_codes")
        github.wait()
        lexis.fail("/records/", Resp(403, "<html>blocked</html>"), Resp(503, "x"))
        first = mcp.call("lire_decision", doc_id=ID_DECISION)
        assert first.index("❌") < first.index("Détails techniques") < first.index("`signaler_probleme`") < first.index(NOTICE)
        mcp.call("lire_decision", doc_id=ID_DECISION)
        repeated = mcp.call("lire_decision", doc_id=ID_DECISION)
        assert repeated.index("Détails techniques") < repeated.index("OpenLégi") < repeated.index("`signaler_probleme`")
        assert NOTICE not in repeated


# ──────────────────────────────────────────────
# Document trop gros pour le cache
# ──────────────────────────────────────────────


def test_document_too_big_for_the_cache_is_given_whole(mcp, lexis, user_files, monkeypatch):
    """Plus du quart du plafond une fois compressé : rendu en entier, jamais enregistré."""
    monkeypatch.setenv(disk_cache.ENV_MAX_MB, "1")
    paragraphs = [f"{n} : {os.urandom(1000).hex()}" for n in range(400)]  # incompressible : ~400 Ko
    lexis.documents[ID_DECISION] = html("".join(f"<p>{p}</p>" for p in paragraphs))
    assert len(zlib.compress(lexis.documents[ID_DECISION].encode())) > disk_cache.max_bytes() // 4

    def read() -> list[str]:
        out = [mcp.call("lire_decision", doc_id=ID_DECISION, max_car=60000)]
        while f"`page={len(out) + 1}`" in out[-1]:
            out.append(mcp.call("lire_decision", doc_id=ID_DECISION, max_car=60000, page=len(out) + 1))
        return out

    first = read()
    assert [line for page in first for line in page.split("\n") if re.match(r"\d+ : ", line)] == paragraphs
    assert disk_cache.stats()["entries"] == 0 and "⚠" not in "".join(first)
    asked = len(lexis.requests)
    assert asked == len(first) > 1 and read() == first and len(lexis.requests) == 2 * asked  # Lexis à chaque fois
    mcp.call("metadata_document", doc_id=ID_DECISION)
    assert disk_cache.stats()["entries"] == 1  # le cache sert encore aux autres réponses


# ──────────────────────────────────────────────
# Copie périmée servie pendant une panne
# ──────────────────────────────────────────────


class TestStaleCopy:
    DAY = 86400

    @pytest.fixture
    def later(self, user_files, monkeypatch):
        """Avance l'horloge du cache de n jours."""
        real = disk_cache._now
        return lambda days: monkeypatch.setattr(disk_cache, "_now", lambda: real() + days * self.DAY)

    @pytest.mark.parametrize("failure", [
        HANG, Resp(503, "x"), Resp(200, "id: x\ndata: {}\n"),
        Resp(200, "<!DOCTYPE html>\n<html><body>Maintenance</body></html>"),
        Resp(200, "id: x\nevent: DOCVIEW\ndata: <html><body><p>Attendu que"),
    ], ids=["sans réponse", "503", "document vide", "page HTML", "document coupé"])
    def test_served_with_a_note_first(self, mcp, lexis, later, failure):
        fresh = mcp.call("lire_decision", doc_id=ID_DECISION)
        assert mcp.call("lire_decision", doc_id=ID_DECISION) == fresh and len(lexis.requests) == 1  # cache
        later(31)
        lexis.fail("/records/", failure)
        out = mcp.call("lire_decision", doc_id=ID_DECISION)
        assert out.startswith("⚠ Anomalie : Lexis 360 ne répond pas : version en cache du ") and out.endswith("\n\n" + fresh)
        assert "OpenLégi" not in out and "❌" not in out

    def test_served_when_the_call_runs_out_of_time(self, mcp, lexis, later, monkeypatch):
        fresh = mcp.call("lire_decision", doc_id=ID_DECISION)
        later(31)
        monkeypatch.setenv("LEX360_CALL_TIMEOUT", "10")
        lexis.fail("/records/", HANG)
        head, _, text = mcp.call("lire_decision", doc_id=ID_DECISION).partition("\n\n")
        assert text == fresh
        late, stale = head.split("\n")
        assert "délai total de l'appel atteint (10 s)" in late and "version en cache du " in stale

    def test_no_note_on_an_error(self, mcp, lexis, later):
        """Une partie vient d'une copie périmée, l'autre manque : l'erreur suffit."""
        mcp.call("doctrine_liee", id=ID_1240)
        later(31)
        lexis.fail("/", HANG)
        out = mcp.call("lire_texte_legal", id=ID_1240)
        assert out.startswith("❌") and "version en cache" not in out and "OpenLégi" in out
