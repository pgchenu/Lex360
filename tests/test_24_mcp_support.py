"""Outils d'assistance (`guide`, `diagnostic`, `signaler_probleme`) et textes ajoutés aux
réponses (avis de mise à jour, copie périmée), par MCP."""

import re
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from lex360 import disk_cache, issue_report, request_log, settings
from lex360 import update_check as uc
from tests.fake_lexis import HANG, Resp
from tests.mcp_client import TIMEOUT
from tests.samples import ID_1240, ID_DECISION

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

    def test_reading_keeps_local_data(self, mcp, user_files):
        mcp.call("lire_decision", doc_id=ID_DECISION)
        mcp.call("diagnostic")
        assert request_log.LOG_PATH.exists() and disk_cache.stats()["entries"] == 1

    @pytest.mark.parametrize("args, done, kept", [
        ({"vider_cache": True}, ("Cache vidé : 2 entrée(s)", "Arbres de codes supprimés : 1 fichier(s)"), "journal"),
        ({"effacer_journal": True}, ("Journal effacé : 2 entrée(s)",), "cache"),
        ({"vider_cache": True, "effacer_journal": True}, ("Journal effacé", "Cache vidé"), ""),
    ])
    def test_maintenance_on_request(self, mcp, user_files, args, done, kept):
        mcp.call("lire_decision", doc_id=ID_DECISION)
        mcp.call("plan_texte", code="Code de la consommation")
        out = mcp.call("diagnostic", **args)
        assert all(line in out for line in done), out
        assert request_log.LOG_PATH.exists() is (kept == "journal")
        assert bool(disk_cache.stats()["entries"]) is (kept == "cache")
        assert bool(list(Path(settings.USER_DIR).glob("cache/tree_*.json"))) is (kept == "cache")

    def test_new_version_is_reported_without_the_usual_notice(self, mcp, github):
        mcp.call("lister_codes")
        github.wait()
        out = mcp.call("diagnostic", test_reseau=False)
        assert "Mise à jour disponible : Lex360 99.0.0" in out and NOTICE not in out
        assert NOTICE in mcp.call("lister_codes")  # l'avis reste dû


# ──────────────────────────────────────────────
# signaler_probleme
# ──────────────────────────────────────────────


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
# Copie périmée servie pendant une panne
# ──────────────────────────────────────────────


class TestStaleCopy:
    DAY = 86400

    @pytest.fixture
    def later(self, user_files, monkeypatch):
        """Avance l'horloge du cache de n jours."""
        real = disk_cache._now
        return lambda days: monkeypatch.setattr(disk_cache, "_now", lambda: real() + days * self.DAY)

    @pytest.mark.parametrize("failure", [HANG, Resp(503, "x"), Resp(200, "id: x\ndata: {}\n")],
                             ids=["sans réponse", "503", "document vide"])
    def test_served_with_a_note_first(self, mcp, lexis, later, failure):
        fresh = mcp.call("lire_decision", doc_id=ID_DECISION)
        assert mcp.call("lire_decision", doc_id=ID_DECISION) == fresh and len(lexis.requests) == 1  # cache
        later(31)
        lexis.fail("/records/", failure)
        out = mcp.call("lire_decision", doc_id=ID_DECISION)
        assert out.startswith("⚠ Anomalie : Lexis 360 ne répond pas : version en cache du ") and out.endswith("\n\n" + fresh)
        assert "OpenLégi" not in out and "❌" not in out

    def test_no_note_on_an_error(self, mcp, lexis, later):
        """Une partie vient d'une copie périmée, l'autre manque : l'erreur suffit."""
        mcp.call("doctrine_liee", id=ID_1240)
        later(31)
        lexis.fail("/", HANG)
        out = mcp.call("lire_texte_legal", id=ID_1240)
        assert out.startswith("❌") and "version en cache" not in out and "OpenLégi" in out
