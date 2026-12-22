"""Erreurs telles que l'agent les reçoit par MCP.

Deux formes : un appel mal formé est refusé par le serveur (`isError`), une panne ou une saisie
invalide est une réponse normale qui commence par « ❌ » et dit quoi faire.
"""

import time

import pytest
from curl_cffi.requests.exceptions import CertificateVerifyError

from tests.conftest import make_jwt
from tests.fake_lexis import CONNECT, HANG, Resp, Stall
from tests.samples import ID_DECISION, ID_FASCICULE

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
LOCAL_TOOLS = {"guide", "lister_codes", "diagnostic", "signaler_probleme"}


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
    ("lire_doctrine", {"doc_id": "EN_X", "sections": 3}, "sections"),
])
def test_invalid_arguments(mcp, lexis, tool, args, message):
    out = mcp.refused(tool, **args)
    assert f"Error executing tool {tool}" in out and message in out
    assert not lexis.requests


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
    doctrine = tool in ("lire_doctrine", "doctrine_liee")
    assert (NO_DOCTRINE in out, OPENLEGI in out) == (doctrine, not doctrine)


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


def test_transient_failure_is_retried_silently(mcp, lexis):
    lexis.fail("/records/", HANG, Resp(502, "x"), None)
    assert "Attendu" in read(mcp) and len(lexis.requests) == 3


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
