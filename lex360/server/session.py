"""Client Lexis 360 partagé par tous les outils du serveur."""

from __future__ import annotations

import threading

from lex360.client import Lex360Client

_client: Lex360Client | None = None
# Les outils s'exécutent dans des threads (voir `tooling.tool`) : création du client et relecture
# du jeton sous verrou. Les deux sont locales (aucune requête réseau), le verrou est bref.
_client_lock = threading.Lock()


def get_client() -> Lex360Client:
    """Retourne un client Lex360 prêt à l'emploi (singleton lazy, sûr entre threads).

    À chaque appel, le jeton est relu (variable d'environnement / token.json)
    puis validé localement : un jeton remplacé est pris en compte sans
    redémarrage, et un jeton expiré donne un message explicite avant toute requête.
    """
    global _client
    with _client_lock:
        if _client is None or not _client._started:
            client = Lex360Client()
            client.start()  # lève une AuthError explicite si le jeton est inutilisable
            _client = client
            return client
        _client.refresh_token()
        return _client
