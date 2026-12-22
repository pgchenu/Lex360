"""Durée totale d'un appel d'outil, toutes requêtes comprises.

Le budget de `policies` borne une requête ; un outil peut en enchaîner une quinzaine (historique
des versions). `limit_call` pose l'échéance de l'appel, et chaque requête n'utilise que ce qu'il
en reste (`attempts.RequestRun`). Choix de la durée : docs/technique.md (« Durée totale d'un appel »).
"""

from __future__ import annotations

import contextlib
import contextvars
import math
import time
from collections.abc import Iterator
from dataclasses import dataclass

from lex360.exceptions import CallTimeoutError
from lex360.notices import anomaly
from lex360.settings import env_float
from lex360.transport.policies import timeout_scale

ENV = "LEX360_CALL_TIMEOUT"
# Au-dessus du pire cas d'un document (25 s) suivi du calcul des liens (14 s), et sous les 60 s
# au bout desquelles l'application de bureau de Claude abandonne un appel.
DEFAULT_SECONDS = 45.0


@dataclass
class CallLimit:
    """Échéance d'un appel d'outil. L'objet est partagé entre la boucle et le thread de l'outil."""
    seconds: float
    end: float
    exceeded: bool = False  # une requête a été écourtée ou refusée

    def notice(self) -> str:
        """Avis pour une réponse rendue malgré tout ; "" si l'échéance n'a rien empêché."""
        return anomaly(f"délai total de l'appel atteint ({self.seconds:.0f} s), Lexis 360 répond trop lentement : la réponse "
                       "peut être incomplète. Réessayez dans quelques instants.") if self.exceeded else ""


# Copiée par anyio dans le thread de l'outil ; absente hors d'un outil (client Python) : pas de limite.
_current: contextvars.ContextVar[CallLimit | None] = contextvars.ContextVar("lex360_call_limit", default=None)


def call_timeout() -> float:
    """LEX360_CALL_TIMEOUT, en secondes (10 à 3 600) ; sans la variable, 45 s × LEX360_TIMEOUT_SCALE."""
    return env_float(ENV, DEFAULT_SECONDS * timeout_scale(), 10.0, 3600.0)


@contextlib.contextmanager
def limit_call() -> Iterator[None]:
    """Fait courir la durée totale, dès la réception de l'appel : l'attente d'une place compte aussi."""
    seconds = call_timeout()
    token = _current.set(CallLimit(seconds, time.monotonic() + seconds))
    try:
        yield
    finally:
        _current.reset(token)


def current() -> CallLimit | None:
    return _current.get()


def remaining() -> float:
    """Secondes restantes pour l'appel en cours ; infini sans limite."""
    limit = _current.get()
    return limit.end - time.monotonic() if limit else math.inf


def exceeded() -> CallTimeoutError:
    """Note le dépassement (voir `CallLimit.notice`) et rend l'erreur à lever."""
    limit = _current.get()
    assert limit is not None
    limit.exceeded = True
    return CallTimeoutError(limit.seconds)
