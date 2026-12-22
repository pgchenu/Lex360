"""Appels simultanés par MCP : parallélisme, file d'attente, outils locaux, annulation.

Aucune durée mesurée : `lexis.hold` retient les requêtes, et chaque test vérifie ce qui se
passe pendant qu'elles sont retenues. Un serveur qui sérialiserait les appels ferait échouer
l'attente, quelle que soit la vitesse de la machine.
"""

import threading

import pytest
from mcp import types

from lex360 import legis
from lex360 import update_check as uc
from lex360.server import tooling
from lex360.server.tooling import MAX_CONCURRENT_CALLS
from tests.mcp_client import TIMEOUT
from tests.samples import DECISION_HTML

DOCS = [f"JP_{n}" for n in range(2 * MAX_CONCURRENT_CALLS)]


@pytest.fixture(autouse=True)
def documents(lexis):
    lexis.documents |= {doc: DECISION_HTML.replace("Attendu", doc) for doc in DOCS}


def start(mcp, docs):
    return [mcp.start("lire_decision", doc_id=doc) for doc in docs]


def assert_all_read(futures, docs):
    for future, doc in zip(futures, docs, strict=True):
        assert doc in future.result(TIMEOUT)


def test_calls_overlap_outside_the_event_loop(mcp, lexis):
    async def loop_thread():
        return threading.get_ident()

    with lexis.hold("/records/") as gate:
        futures = start(mcp, DOCS[:2])
        assert gate.wait_entered(2)  # la 2e requête part sans attendre la 1re
        mcp.run(mcp.session.send_ping)  # et le serveur répond pendant ce temps
        assert mcp.run(loop_thread) not in gate.threads and len(gate.threads) == 2
    assert_all_read(futures, DOCS[:2])


def test_at_most_four_calls_reach_lexis(mcp, lexis):
    with lexis.hold("/records/") as gate:
        futures = start(mcp, DOCS)
        assert gate.wait_entered(MAX_CONCURRENT_CALLS)
        mcp.run(mcp.session.send_ping)  # les autres appels ont été reçus par le serveur
        assert not gate.wait_entered(MAX_CONCURRENT_CALLS + 1, timeout=0.05)
    assert_all_read(futures, DOCS)  # la file d'attente se vide ensuite
    assert gate.peak == MAX_CONCURRENT_CALLS and gate.entered == len(DOCS)


def test_local_tools_answer_while_every_slot_is_taken(mcp, lexis):
    """diagnostic doit répondre surtout quand Lexis est bloqué."""
    with lexis.hold("/records/") as gate:
        futures = start(mcp, DOCS[:MAX_CONCURRENT_CALLS + 1])
        assert gate.wait_entered(MAX_CONCURRENT_CALLS)
        assert "Code du travail" in mcp.call("lister_codes", filtre="travail")
        assert mcp.call("guide").startswith("#")
        assert f"appels Lexis en cours : 4/{MAX_CONCURRENT_CALLS}" in mcp.call("diagnostic")
        assert "Ouvrir le ticket pré-rempli" in mcp.call("signaler_probleme", description="lent")
        assert not any(f.done() for f in futures)
    assert_all_read(futures, DOCS[:MAX_CONCURRENT_CALLS + 1])


def cancel_last_call(mcp) -> None:
    async def cancel():
        await mcp.session.send_notification(types.ClientNotification(types.CancelledNotification(
            params=types.CancelledNotificationParams(requestId=mcp.session._request_id - 1))))
    mcp.run(cancel)


def test_cancelled_local_tool_that_fails_does_not_stop_the_server(mcp, monkeypatch):
    """Les exceptions d'un outil local ne sont pas traduites : elles arrivent après l'annulation."""
    started, release = threading.Event(), threading.Event()

    def broken(filtre):
        started.set()
        release.wait(TIMEOUT)
        raise RuntimeError("table illisible")

    monkeypatch.setattr(legis, "format_codes", broken)
    cancelled = mcp.start("lister_codes")
    assert started.wait(TIMEOUT)
    cancel_last_call(mcp)
    with pytest.raises(Exception, match="cancelled"):
        cancelled.result(TIMEOUT)
    release.set()
    assert mcp.call("guide").startswith("#")
    mcp.run(mcp.session.send_ping)


def test_cancelled_call_ends_cleanly(mcp, lexis, caplog):
    """Le client annule : la requête va au bout, rend sa place, sans erreur ni réponse en double."""
    caplog.set_level("INFO")
    with lexis.hold("/records/") as gate:
        cancelled = mcp.start("lire_decision", doc_id=DOCS[0])
        assert gate.wait_entered(1)
        cancel_last_call(mcp)
        with pytest.raises(Exception, match="cancelled"):
            cancelled.result(TIMEOUT)
        assert tooling.in_flight()[0] == 1  # place gardée tant que la requête court
    assert gate.wait_empty()
    assert_all_read(start(mcp, DOCS), DOCS)  # les quatre places sont bien rendues
    assert tooling.in_flight()[0] == 0
    assert not [r for r in caplog.records if r.levelname in ("WARNING", "ERROR")]


def test_cancelled_call_frees_its_slot_at_the_limit(mcp, lexis):
    """La durée totale vaut aussi pour un appel annulé, qui garde sa place jusqu'au bout."""
    with lexis.hold("/search") as gate:
        cancelled = mcp.start("lire_texte_legal", code="Code civil", article="1240")
        assert gate.wait_entered(1)
        cancel_last_call(mcp)
        with pytest.raises(Exception, match="cancelled"):
            cancelled.result(TIMEOUT)
        lexis.clock.sleep(45)
    assert gate.wait_empty()
    assert_all_read(start(mcp, DOCS), DOCS)
    assert tooling.in_flight()[0] == 0
    assert len(lexis.requests) == 1 + len(DOCS)  # la lecture qui suivait la recherche n'est pas partie


def test_update_notice_appears_once_among_simultaneous_calls(mcp, lexis, monkeypatch):
    monkeypatch.delenv(uc.ENV_DISABLE)
    monkeypatch.setattr(uc, "_latest", "99.0.0")
    monkeypatch.setattr(uc, "_shown", False)
    monkeypatch.setattr(uc, "_thread", threading.Thread())  # vérification déjà faite
    with lexis.hold("/records/") as gate:
        futures = start(mcp, DOCS)
        assert gate.wait_entered(MAX_CONCURRENT_CALLS)
    assert sum("nouvelle version de Lex360" in f.result(TIMEOUT) for f in futures) == 1
