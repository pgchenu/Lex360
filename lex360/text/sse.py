"""Flux text/event-stream de Lexis 360 : événements et HTML du document."""

from __future__ import annotations

import re

from lex360.exceptions import IncompleteResponseError

_SSE_LINE_RE = re.compile(r"\r\n|\r|\n")


def sse_events(raw: str) -> list[tuple[str, str]]:
    """Événements d'un flux text/event-stream : liste de (type, données).

    Selon la spécification SSE (WHATWG) : lignes terminées par CRLF, LF ou CR ; un
    événement se termine par une ligne vide ; les lignes `data` d'un même événement sont
    jointes par "\\n" ; un seul espace est retiré après les deux-points ; les lignes
    commençant par « : » sont des commentaires ; type par défaut « message ».
    """
    events: list[tuple[str, str]] = []
    data: list[str] = []
    event = ""
    for line in _SSE_LINE_RE.split(raw):
        if not line:
            if data:
                events.append((event or "message", "\n".join(data)))
            data, event = [], ""
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if name == "data":
            data.append(value)
        elif name == "event":
            event = value
    if data:  # flux tronqué sans ligne vide finale
        events.append((event or "message", "\n".join(data)))
    return events


def parse_sse(raw: str) -> str:
    """
    Parse une réponse text/event-stream et extrait le contenu HTML.

    Le flux de /api/document/records/{docId} compte un événement par bloc, chacun sur une
    seule ligne `data:` (observé) :
        id: DOC_ID
        event: DOCVIEW
        data: <html>...</html>

    puis EXTERNAL_LINKS, DIRECT_LINKS (JSON de liens) et COMPLETE. Seules les données des
    événements DOCVIEW sont gardées ; sans DOCVIEW (flux inattendu), toutes les données,
    dans l'ordre.
    """
    events = sse_events(raw)
    doc = [d for e, d in events if e == "DOCVIEW"]
    return "".join(doc if doc else (d for _, d in events))


def document_html(raw: str, doc_id: str) -> str:
    """HTML d'un flux SSE `records` : événement DOCVIEW, coupé après `</html>`.

    Lève IncompleteResponseError si Lexis a répondu sans le contenu (pas de `<body`), ou l'a
    coupé en route (ni `</html>`, ni événement final COMPLETE) : l'agent croirait que le document
    n'a pas de texte, ou qu'une décision n'a pas de dispositif.
    """
    html = parse_sse(raw)
    end = html.find("</html>")
    if end >= 0:
        html = html[: end + 7]
    has_body = "<body" in html
    if has_body and (end >= 0 or any(name == "COMPLETE" for name, _ in sse_events(raw))):
        return html
    problem = ("a été coupé avant la fin" if has_body else "a été renvoyé sans son contenu")
    raise IncompleteResponseError(
        f"Le document « {doc_id} » {problem} par Lexis 360 (réponse incomplète). "
        "Réessayez dans quelques secondes.",
        # Jamais le texte reçu : ce message peut finir dans un ticket public.
        status_code=200, body=f"flux de {len(raw)} caractères, `<body` {'présent' if has_body else 'absent'}, "
                              f"`</html>` {'présent' if end >= 0 else 'absent'}",
    ).with_context(method="GET", path=f"/api/document/records/{doc_id}")
