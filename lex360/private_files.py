"""Fichiers privés de l'utilisateur sous ~/.lex360 (jeton, arbres de codes, cache).

Dossier en 0700, fichiers en 0600, écriture atomique (fichier temporaire propre au
processus et au thread puis `os.replace`) : un lecteur parallèle ne voit jamais un fichier
à moitié écrit, et le jeton n'est jamais lisible par un autre compte de la machine.

Sous Windows, `os.chmod` ne gère que l'attribut lecture seule : les droits y viennent des
ACL du profil utilisateur. Les appels de droits sont donc tentés sans jamais lever.
"""

from __future__ import annotations

import contextlib
import os
import threading
from pathlib import Path

# Windows : un descripteur ouvert par `os.open` sans O_BINARY est en mode texte côté CRT,
# qui ajouterait un second « \r » à chaque fin de ligne déjà traduite par Python.
O_BINARY = getattr(os, "O_BINARY", 0)


def secure_dir(d: Path) -> None:
    """Crée le dossier en 0700 (avec ses parents) ; resserre ses droits s'il est trop ouvert."""
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    restrict(d, 0o700)


def restrict(path: Path, mode: int = 0o600) -> None:
    """Retire les droits groupe/autres d'un fichier ou dossier existant. Ne lève jamais."""
    if os.name == "nt":
        return
    try:
        if path.stat().st_mode & 0o077:
            os.chmod(path, mode)
    except OSError:
        pass


def write_private(path: Path, text: str) -> None:
    """Écrit `text` (UTF-8) dans `path` en 0600, atomiquement. Lève OSError en cas d'échec."""
    secure_dir(path.parent)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | O_BINARY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        restrict(tmp)  # umask ou fichier temporaire préexistant
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise
