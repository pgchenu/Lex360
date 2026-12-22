"""Bugs connus, décrits par le comportement ATTENDU des outils (par MCP).

`xfail(strict=True)` : un bug corrigé fait échouer la suite, ce qui oblige à retirer la marque
et à ranger le test avec les autres (test_21 à test_25).
"""

import pytest


def bug(reason: str):
    return pytest.mark.xfail(strict=True, reason=f"bug: {reason}", raises=AssertionError)


# ── doc_id ──

@bug("doc_id n'est pas validé : « ../ » atteint un autre point d'accès de l'API avec le jeton")
@pytest.mark.parametrize("tool, param, doc_id", [
    *((tool, "doc_id", "../../user/whoami") for tool in (
        "lire_decision", "lire_doctrine", "lire_texte", "metadata_document", "liens_document", "table_des_matieres")),
    ("lire_texte_legal", "id", "LG_SLD-LEGIARTI/../../../user/whoami"),
    ("lire_article_code", "doc_id", "LG_SLD-LEGIARTI/../../../user/whoami"),
])
def test_malformed_doc_id_is_refused(mcp, lexis, tool, param, doc_id):
    out = mcp.call(tool, **{param: doc_id})
    assert not lexis.requests, f"requêtes envoyées : {lexis.paths()}"
    assert out.startswith("❌") or "non reconnu" in out
