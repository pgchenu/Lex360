"""Endpoints documents /api/document/."""

from __future__ import annotations

from lex360.models import DocumentMetadata
from lex360.text import document_html
from lex360.transport import Transport


def get_metadata(transport: Transport, doc_id: str) -> DocumentMetadata:
    """
    Récupère les métadonnées d'un document.

    Endpoint : GET /api/document/metadata/{docId}
    """
    data = transport.get(f"/api/document/metadata/{doc_id}")
    return DocumentMetadata.model_validate(data)


def get_content(transport: Transport, doc_id: str) -> str:
    """
    Récupère le contenu HTML d'un document (parsing SSE).

    Endpoint : GET /api/document/records/{docId}
    Retourne du text/event-stream : seul l'événement DOCVIEW est gardé, coupé après
    `</html>` (le JSON de liens qui suit n'est pas analysé). Lève
    IncompleteResponseError si la réponse n'a pas de contenu (`<body` absent).
    """
    raw = transport.get_text(f"/api/document/records/{doc_id}")
    return document_html(raw, doc_id)
