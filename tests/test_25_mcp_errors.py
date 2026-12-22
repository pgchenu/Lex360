"""Erreurs telles que l'agent les reçoit par MCP.

Deux formes : un appel mal formé est refusé par le serveur (`isError`), une panne ou une saisie
invalide est une réponse normale qui commence par « ❌ » et dit quoi faire.
"""

import re
import time

import anyio
import pytest
from curl_cffi.requests.exceptions import CertificateVerifyError

from lex360.server import tooling
from lex360.server.tooling import MAX_CONCURRENT_CALLS
from lex360.transport import build_url
from tests.conftest import make_jwt
from tests.fake_lexis import CONNECT, HANG, Late, Resp, Stall
from tests.mcp_client import TIMEOUT
from tests.samples import ID_700, ID_DECISION, ID_FASCICULE, ID_ORD, text_hit

OPENLEGI = "serveur MCP OpenLégi (Légifrance) est connecté"
NO_DOCTRINE = "OpenLégi ne contient pas de doctrine"
REPORT = "`signaler_probleme` prépare un ticket"

# Un appel valide par outil qui interroge Lexis.
NETWORK_CALLS = {
    "rechercher": {"requete": "faute"},
    "rechercher_decision": {"numero": "22-84.760"},
    "lire_doctrine": {"doc_id": ID_FASCICULE},
    "lire_decision": {"doc_id": ID_DECISION},
    "lire_texte": {"doc_id": "JO_X"},
    "metadata_document": {"doc_id": ID_DECISION},
    "liens_document": {"doc_id": ID_DECISION},
    "frise_chronologique": {"doc_id": ID_DECISION},
    "table_des_matieres": {"doc_id": ID_FASCICULE},
    "lire_texte_legal": {"code": "Code civil", "article": "1240"},
    "lire_article_code": {"doc_id": "LEGIARTI000032041571"},
    "plan_texte": {"code": "Code de la consommation"},
    "jurisprudence_citant": {"code": "Code civil", "article": "1240"},
    "doctrine_liee": {"code": "Code civil", "article": "1240"},
}
LOCAL_TOOLS = {"guide", "lister_codes", "diagnostic", "effacer_donnees_locales", "signaler_probleme"}


def read(mcp) -> str:
    return mcp.call("lire_decision", doc_id=ID_DECISION)


# ──────────────────────────────────────────────
# Appels refusés par le serveur
# ──────────────────────────────────────────────


@pytest.mark.parametrize("tool, args, message", [
    ("rechercher", {}, "requete"),
    ("lire_decision", {}, "doc_id"),
    ("rechercher", {"requete": "x", "limite": "beaucoup"}, "limite"),
    ("lire_texte_legal", {"nature": "bulle", "numero": "1"}, "'convention collective'"),  # valeurs admises
    ("lire_doctrine", {"doc_id": "EN_X", "sections": 3}, "`sections` : « 3 » n'est pas accepté : il faut une liste."),
    ("rechercher", {"requete": "x", "limite": 0}, "`limite` : « 0 » n'est pas accepté (minimum 1)."),
    ("rechercher", {"requete": "x", "tri": "recent"}, "`tri` : « recent » n'est pas accepté. Valeurs : 'pertinence'"),
])
def test_invalid_arguments(mcp, lexis, tool, args, message):
    """Message français, sans le texte brut de Pydantic ni son lien."""
    out = mcp.refused(tool, **args)
    assert f"Appel de `{tool}` refusé, l'outil n'a pas été exécuté." in out and message in out
    assert "validation error" not in out and "pydantic" not in out
    assert not lexis.requests


@pytest.mark.parametrize("tool, args, unknown", [
    ("lire_texte_legal", {"code": "Code civil", "article": "1240", "datte": "2015-01-01"}, "`datte`"),
    ("lire_decision", {"doc_id": ID_DECISION, "format": "html", "Page": 2}, "`format`, `Page`"),
    ("lister_codes", {"filter": "travail"}, "`filter`"),
])
def test_unknown_argument_is_refused(mcp, lexis, tool, args, unknown):
    """Ignoré, un `date` mal orthographié rendrait la version actuelle à la place de l'ancienne."""
    out = mcp.refused(tool, **args)
    assert f"Paramètre inconnu de `{tool}` : {unknown}. L'outil n'a pas été exécuté." in out
    accepted = re.findall(r"`(\w+)`", out[out.index("Paramètres acceptés"):])
    assert accepted == list(mcp.tools()[tool].inputSchema["properties"])
    assert not lexis.requests


def test_unknown_arguments_are_declared_forbidden(mcp):
    assert all(t.inputSchema["additionalProperties"] is False for t in mcp.tools().values())


@pytest.mark.parametrize("tool, args", [
    ("rechercher", {"requete": "x", "limite": 0}), ("rechercher", {"requete": "x", "limite": 1000}),
    ("rechercher", {"requete": "x", "tri": "récent"}),
    ("jurisprudence_citant", {"code": "Code civil", "article": "1240", "tri": "récent"}),
])
def test_values_outside_the_declared_range(mcp, lexis, tool, args):
    """Refusées ici : Lexis répondrait par une erreur 500, prise pour une panne."""
    mcp.refused(tool, **args)
    assert not lexis.requests


# ──────────────────────────────────────────────
# Identifiants de documents
# ──────────────────────────────────────────────

# Tous les paramètres qui reçoivent un identifiant, avec les autres arguments d'un appel valide.
ID_PARAMS = [
    *((tool, "doc_id", {}) for tool in (
        "lire_doctrine", "lire_decision", "lire_texte", "metadata_document", "liens_document",
        "frise_chronologique", "table_des_matieres", "lire_article_code")),
    *((tool, "id", {}) for tool in ("lire_texte_legal", "plan_texte", "jurisprudence_citant", "doctrine_liee")),
    ("plan_texte", "noeud", {"code": "Code de la consommation"}),
]
BAD_IDS = {
    "remontée": "../../user/whoami", "remontée après préfixe": "LG_SLD-LEGIARTI/../../../user/whoami",
    "encodé": "JP_KODCASS-0519779_0KRH%2F..%2F..", "requête": "JP_KODCASS-0519779_0KRH?jp=true",
    "fragment": "JP_KODCASS-0519779_0KRH#x", "sous-ressource": "JP_KODCASS-0519779_0KRH/pdf",
    "espace": "JP_KODCASS 0519779", "saut de ligne": "JP_KODCASS\n0519779", "chiffres arabes": "JP_KODCASS-٠٥١٩",
    "texte": "coucou", "trop long": "JP_" + "0" * 500,
}


def test_every_id_parameter_is_listed_here(mcp):
    declared = {(name, p) for name, t in mcp.tools().items() for p in t.inputSchema["properties"]
                if p in ("doc_id", "id", "noeud")}
    assert declared == {(tool, param) for tool, param, _ in ID_PARAMS}


@pytest.mark.parametrize("doc_id", BAD_IDS.values(), ids=BAD_IDS)
@pytest.mark.parametrize("tool, param, others", ID_PARAMS, ids=[f"{t}-{p}" for t, p, _ in ID_PARAMS])
def test_malformed_id_is_refused_before_any_request(mcp, lexis, tool, param, others, doc_id):
    out = mcp.call(tool, **others, **{param: doc_id})
    assert not lexis.requests, f"requêtes envoyées : {lexis.paths()}"
    assert out.startswith("❌ Identifiant « ") and "non reconnu. Attendu : un id Lexis" in out
    assert "Détails techniques" not in out and REPORT not in out and len(out) < 600


@pytest.mark.parametrize("tool", ["lire_doctrine", "lire_decision", "metadata_document", "liens_document"])
def test_missing_id_is_refused(mcp, lexis, tool):
    assert re.match(r"❌ Identifiant «\s+» non reconnu", mcp.call(tool, doc_id="  "))
    assert not lexis.requests


@pytest.mark.parametrize("copied", ["{}", " {}\n", "`{}`", "« {} »", '"{}"'])
def test_id_copied_with_its_quotes_is_accepted(mcp, lexis, copied):
    assert "Attendu" in mcp.call("lire_decision", doc_id=copied.format(ID_DECISION))
    assert lexis.paths() == [f"/api/document/records/{ID_DECISION}"]


def test_legifrance_id_is_accepted_by_document_tools(mcp, lexis):
    url = "https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000032041571"
    assert "faute" in mcp.call("lire_texte", doc_id=url)
    assert lexis.paths() == ["/api/document/records/LG_SLD-LEGIARTI000032041571_0WJN"]


def test_api_paths_are_checked_a_second_time():
    for path in ("/api/document/records/../../user/whoami", "/api/x?y=1", "/api/%2e%2e/x", ""):
        with pytest.raises(ValueError):
            build_url(path)
    assert build_url("/api/recherche//search").endswith("/api/recherche//search")


def test_unknown_tool(mcp):
    assert mcp.refused("arborescence_code") == "Unknown tool: arborescence_code"


# ──────────────────────────────────────────────
# Tous les outils
# ──────────────────────────────────────────────


def test_every_tool_is_listed_here(mcp):
    assert set(NETWORK_CALLS) | LOCAL_TOOLS == set(mcp.tools())


@pytest.mark.parametrize("tool", NETWORK_CALLS)
def test_lexis_outage(mcp, lexis, tool):
    """Lexis ne répond pas : message clair, sans exception brute, avec le repli possible."""
    lexis.fail("/", HANG)
    out = mcp.call(tool, **NETWORK_CALLS[tool])
    assert out.startswith("❌ Lexis 360 n'a pas répondu") and "Réessayez" in out
    assert "\n\nDétails techniques :\n```\n" in out and "aucun octet reçu (curl 28)" in out
    doctrine = tool in ("lire_doctrine", "doctrine_liee", "table_des_matieres")
    lexis_only = tool in ("liens_document", "frise_chronologique")  # rien à proposer à la place
    assert (NO_DOCTRINE in out, OPENLEGI in out) == (doctrine, not doctrine and not lexis_only)


@pytest.mark.parametrize("tool", NETWORK_CALLS)
def test_expired_token(mcp, lexis, monkeypatch, tool):
    monkeypatch.setenv("LEX_TOKEN", make_jwt(time.time() - 7200))
    out = mcp.call(tool, **NETWORK_CALLS[tool])
    assert out.startswith("❌") and "expiré le" in out and "OpenLégi" not in out and REPORT not in out
    assert not lexis.requests


@pytest.mark.parametrize("args, doctrine", [
    ({"type_doc": "DOCTRINE"}, True), ({"type_doc": " doctrine "}, True), ({"collection": "Travail"}, True),
    ({"type_doc": "JURISPRUDENCE"}, False)])
def test_search_fallback_depends_on_the_document_type(mcp, lexis, args, doctrine):
    lexis.fail("/", HANG)
    out = mcp.call("rechercher", requete="x", **args)
    assert (NO_DOCTRINE in out, OPENLEGI in out) == (doctrine, not doctrine)


# ──────────────────────────────────────────────
# Jeton
# ──────────────────────────────────────────────


@pytest.mark.parametrize("value, message", [
    (None, "LEX_TOKEN"), ("", "vide"), ("${user_config.lex_token}", "non remplie"),
    ("motdepassecolle-secret", "pas un jeton valide")])
def test_unusable_token(mcp, lexis, monkeypatch, value, message):
    if value is None:
        monkeypatch.delenv("LEX_TOKEN")
    else:
        monkeypatch.setenv("LEX_TOKEN", value)
    out = read(mcp)
    assert out.startswith("❌") and message in out and "motdepasse" not in out
    assert not lexis.requests


def test_new_token_is_used_without_restart(mcp, lexis, monkeypatch):
    assert "Attendu" in read(mcp)
    lexis.token = make_jwt(time.time() + 7200)  # l'ancien n'est plus accepté
    assert read(mcp).startswith("❌")
    monkeypatch.setenv("LEX_TOKEN", f"Bearer {lexis.token}")
    assert "Attendu" in read(mcp)


# ──────────────────────────────────────────────
# Réponses HTTP en erreur
# ──────────────────────────────────────────────


@pytest.mark.parametrize("answer, message, openlegi, report", [
    (Resp(401, '{"error":"unauthorized"}'), "jeton", False, False),
    (Resp(403, "<html>blocked</html>"), "ce n'est pas votre jeton", False, True),
    (Resp(404, ""), ID_DECISION, False, False),
    (Resp(429, "", {"retry-after": "30"}), "", False, False),
    (Resp(500, "{}"), "", True, False),
    (Resp(503, "x"), "", True, False),
    (Resp(418, "x"), "418", False, True),
    (Resp(200, "id: x\nevent: DOCVIEW\n"), "sans son contenu", True, False),
    (CONNECT, "Impossible d'établir la connexion", True, False),
    (Stall(3274), "s'est interrompu", True, False),
    (OSError("Could not resolve host: x"), "Impossible de joindre Lexis 360", True, False),
    (CertificateVerifyError("SSL certificate problem", 60), "certificat de sécurité (TLS)", True, True),
], ids=["401", "403 html", "404", "429", "500", "503", "418", "vide", "connexion", "interrompu", "dns", "certificat"])
def test_failure_messages(mcp, lexis, answer, message, openlegi, report):
    lexis.fail("/records/", answer)
    out = read(mcp)
    assert out.startswith("❌ ") and message in out.split("\n\n")[0]
    assert (OPENLEGI in out) is openlegi and (REPORT in out) is report


def test_report_is_suggested_from_the_second_outage(mcp, lexis):
    lexis.fail("/records/", Resp(503, "x"))
    assert REPORT not in read(mcp)
    assert REPORT in read(mcp)
    lexis.recover()
    read(mcp)
    lexis.fail("/records/", Resp(503, "x"))
    assert REPORT not in read(mcp)  # Lexis a répondu entre-temps : pas une panne persistante


def test_transient_failure_is_retried_silently(mcp, lexis):
    lexis.fail("/records/", HANG, Resp(502, "x"), None)
    assert "Attendu" in read(mcp) and len(lexis.requests) == 3


# ──────────────────────────────────────────────
# Durée totale d'un appel (temps virtuel : `lexis.clock`)
# ──────────────────────────────────────────────

LATE = "Délai total de l'appel dépassé"
LATE_NOTICE = "⚠ Anomalie : délai total de l'appel atteint"
HISTORY = {"code": "CPC", "article": "700", "historique": True}  # recherche, texte, versions voisines, liens


def test_default_limit_leaves_a_document_all_its_attempts(mcp, lexis):
    lexis.fail("/records/", HANG)
    out = read(mcp)
    assert "4 tentatives" in out and LATE not in out
    assert 24 < lexis.clock.now <= 25


def test_every_tool_stops_at_the_limit(mcp, lexis, monkeypatch):
    """Lexis ignore toutes les requêtes : aucun outil ne dépasse la durée totale."""
    monkeypatch.setenv("LEX360_CALL_TIMEOUT", "10")
    lexis.fail("/", HANG)
    for tool, args in NETWORK_CALLS.items():
        start = lexis.clock.now
        assert mcp.call(tool, **args).startswith("❌"), tool
        assert lexis.clock.now - start <= 10 + 1e-6, tool  # arrondi des flottants


def test_error_when_the_limit_cuts_the_only_request(mcp, lexis, monkeypatch):
    monkeypatch.setenv("LEX360_CALL_TIMEOUT", "10")
    lexis.fail("/records/", HANG)
    out = read(mcp)
    assert out.startswith(f"❌ {LATE} (10 s") and OPENLEGI in out
    assert f"GET /api/document/records/{ID_DECISION}" in out and "#2 " in out and "budget total épuisé" in out
    assert lexis.clock.now == pytest.approx(10)
    lexis.recover()
    assert "Attendu" in read(mcp)  # l'appel suivant a sa propre durée


def test_partial_answer_says_so(mcp, lexis, monkeypatch):
    """Le texte de l'article est lu ; les anciennes versions et les liens, non."""
    monkeypatch.setenv("LEX360_CALL_TIMEOUT", "10")
    lexis.citations[ID_700] = 1000
    lexis.fail("/metadata/", HANG)
    lexis.fail("/links/", HANG)
    out = mcp.call("lire_texte_legal", **HISTORY)
    head, _, text = out.partition("\n\n")
    assert head.startswith(f"{LATE_NOTICE} (10 s)") and "\n⚠ Anomalie : historique incomplet" in head
    assert text.startswith("## Code de procédure civile, art. 700") and "Le juge condamne la partie" in text
    assert lexis.clock.now == pytest.approx(10)


def test_no_request_is_sent_after_the_limit(mcp, lexis, monkeypatch):
    """Délai épuisé par les versions voisines : ni décompte, ni liens, et l'outil répond aussitôt."""
    monkeypatch.setenv("LEX360_CALL_TIMEOUT", "10")
    lexis.citations[ID_700] = 1000
    lexis.fail("/metadata/", Late(9.8))
    out = mcp.call("lire_texte_legal", **HISTORY)
    assert out.startswith(LATE_NOTICE) and "Le juge condamne la partie" in out
    assert len(lexis.paths("/metadata/")) == 1 and not lexis.paths("/links/") and not lexis.paths("/aggregate")


def test_complete_answer_just_before_the_limit_has_no_notice(mcp, lexis, monkeypatch):
    monkeypatch.setenv("LEX360_CALL_TIMEOUT", "10")
    lexis.fail("/records/", Late(9.8))
    assert "⚠" not in mcp.call("lire_texte_legal", code="Code civil", article="1240")


class TestStagedSearch:
    """Texte non codifié : recherche au jour de signature, puis dans l'année, puis sans borne."""
    INTERRUPTED = "⚠ Anomalie : recherche interrompue"

    @pytest.fixture(autouse=True)
    def texts(self, lexis):
        """`near` : autre loi, trouvée dès la recherche dans l'année ; le décret ne l'est qu'à la dernière étape."""
        self.near = "LG_FULLTNC-SLD-JORFTEXT000000000001_0Y6X"
        lexis.index("LEGISLATION_FRANCAISE", [text_hit(self.near, "LOI n° 2016-1000 du 1er août 2016", "2016-08-01")], q="2016-99999")
        lexis.index("LEGISLATION_FRANCAISE", [text_hit(ID_ORD, "Décret n° 67-999 du 2 janvier 1968", "1975-01-01")], q="67-999")

    def test_three_slow_searches_and_a_slow_document_fit_in_the_limit(self, mcp, lexis):
        lexis.fail("/search", *[HANG, HANG, None] * 3)
        lexis.fail("/records/", HANG, HANG, None)
        out = mcp.call("lire_texte_legal", reference="décret n° 67-999 du 2 janvier 1968")
        assert out.startswith("## Décret n° 67-999") and "⚠" not in out
        assert len(lexis.paths("/search")) == 9 and 25 < lexis.clock.now < 40

    def test_neighbours_already_found_are_kept(self, mcp, lexis):
        lexis.fail("/search", None, HANG)
        head, _, text = mcp.call("lire_texte_legal", nature="loi", numero="2016-99999").partition("\n\n")
        assert head.startswith(self.INTERRUPTED) and "\n" not in head and "refaites l'appel" in head
        assert text.startswith("Référence ambiguë ou introuvable") and self.near in text

    def test_interrupted_by_the_limit(self, mcp, lexis, monkeypatch):
        monkeypatch.setenv("LEX360_CALL_TIMEOUT", "10")
        lexis.fail("/search", Late(9), HANG)
        head, _, text = mcp.call("lire_texte_legal", nature="loi", numero="2016-99999").partition("\n\n")
        late, interrupted = head.split("\n")
        assert late.startswith(LATE_NOTICE) and interrupted.startswith(self.INTERRUPTED) and self.near in text
        assert lexis.clock.now == pytest.approx(10)

    def test_nothing_found_before_the_failure_is_an_error(self, mcp, lexis):
        """Sinon : « Aucun texte », alors que la recherche n'a pas abouti."""
        lexis.fail("/search", None, HANG)
        assert mcp.call("lire_texte_legal", nature="décret", numero="67-999").startswith("❌ Lexis 360 n'a pas répondu")


def test_waiting_for_a_slot_counts(mcp, lexis):
    """Un client compte le temps depuis l'envoi : un appel resté en file 45 s répond aussitôt."""
    async def queued_call():
        """Rend la main quand un appel attend une place."""
        with anyio.fail_after(TIMEOUT):
            while not tooling._limiter().statistics().tasks_waiting:
                await anyio.sleep(0.001)

    with lexis.hold("/records/") as gate:
        running = [mcp.start("lire_decision", doc_id=ID_DECISION) for _ in range(MAX_CONCURRENT_CALLS)]
        assert gate.wait_entered(MAX_CONCURRENT_CALLS)
        waiting = mcp.start("metadata_document", doc_id=ID_DECISION)
        mcp.run(queued_call)
        lexis.clock.sleep(45)
    out = waiting.result(TIMEOUT)
    assert out.startswith(f"❌ {LATE} (45 s") and "aucune : délai total de l'appel déjà écoulé" in out
    assert not lexis.paths("/metadata/")
    assert all("Attendu" in f.result(TIMEOUT) for f in running)  # réponses arrivées : rendues


def test_technical_details_never_leak_secrets(mcp, lexis):
    lexis.fail("/records/", Resp(500, f'{{"error":"boom","token":"{lexis.token}"}}', {
        "x-request-id": "req-123", "set-cookie": "sid=SECRETCOOKIE", "authorization": f"Bearer {lexis.token}"}))
    out = read(mcp)
    assert f"GET /api/document/records/{ID_DECISION}" in out and "Statut HTTP : 500" in out
    assert "x-request-id: req-123" in out and "boom" in out and "[masqué]" in out
    assert lexis.token not in out and "SECRETCOOKIE" not in out


def test_unexpected_error_is_explained(mcp, lexis):
    """Réponse d'une forme inconnue : ni exception brute ni silence."""
    lexis.fail("/metadata/", Resp(200, '{"document": 3}', {"content-type": "application/json"}))
    out = mcp.call("metadata_document", doc_id=ID_DECISION)
    assert out.startswith("❌ Erreur inattendue (ValidationError)") and REPORT in out
