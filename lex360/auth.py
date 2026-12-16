"""Gestion des tokens JWT pour Lexis 360."""

from __future__ import annotations

import base64
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from lex360.exceptions import (
    AuthError,
    ExpiredTokenError,
    MalformedTokenError,
    MissingTokenError,
)
from lex360.private_files import restrict, write_private

logger = logging.getLogger(__name__)

DEFAULT_TOKEN_PATH = Path.home() / ".lex360" / "token.json"

# Marge de sécurité avant expiration (5 minutes)
EXPIRY_BUFFER_SECONDS = 300


_BEARER_RE = re.compile(r"^bearer\s+", re.IGNORECASE)
_B64URL_RE = re.compile(r"^[A-Za-z0-9_\-]+={0,2}$")

FIX_DESKTOP = (
    "Dans Claude Desktop : Paramètres → Application de bureau → Extensions → Lex360 "
    "(« Configurer »), collez le jeton copié avec le favori « Lex360 token » "
    "(voir INSTALL.md), puis redémarrez Claude Desktop."
)


def _strip_token(token: str) -> str:
    """Nettoie un jeton collé : espaces, guillemets, préfixe `Bearer `."""
    t = token.strip()
    for _ in range(2):  # guillemets autour de « Bearer ... » ou du jeton seul
        if len(t) >= 2 and t[0] == t[-1] and t[0] in ("'", '"'):
            t = t[1:-1].strip()
        t = _BEARER_RE.sub("", t).strip()
    return t


def is_placeholder(value: str | None) -> bool:
    """Vrai si la valeur est un gabarit non substitué (`${user_config.lex_token}`)."""
    return bool(value) and value.strip().strip("'\"").startswith("${")


def is_well_formed(token: str) -> bool:
    """Vrai si le texte ressemble à un JWT : trois blocs base64url non vides."""
    parts = token.split(".")
    return len(parts) == 3 and all(p and _B64URL_RE.match(p) for p in parts)


def format_local(ts: float) -> str:
    """Date/heure locale lisible."""
    return datetime.fromtimestamp(ts).strftime("%d/%m/%Y à %H:%M")


def decode_jwt_payload(token: str) -> dict:
    """Décode le payload d'un JWT sans vérifier la signature."""
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise MalformedTokenError("Format JWT invalide (attendu 3 parties séparées par des points)")
        payload_b64 = parts[1]
        # Ajouter le padding base64 manquant
        padding = 4 - len(payload_b64) % 4
        if padding != 4:
            payload_b64 += "=" * padding
        payload_bytes = base64.urlsafe_b64decode(payload_b64)
        return json.loads(payload_bytes)
    except (IndexError, ValueError, TypeError, json.JSONDecodeError) as e:
        raise MalformedTokenError("Impossible de décoder le JWT (contenu illisible).") from e


def get_token_expiry(token: str) -> float | None:
    """Retourne le timestamp d'expiration du JWT, ou None si absent."""
    payload = decode_jwt_payload(token)
    exp = payload.get("exp")
    return float(exp) if exp is not None else None


def is_token_expired(token: str) -> bool:
    """Vérifie si le token est expiré (avec marge de sécurité)."""
    exp = get_token_expiry(token)
    if exp is None:
        return False
    return time.time() > (exp - EXPIRY_BUFFER_SECONDS)


class TokenManager:
    """
    Gère le stockage et le chargement des tokens JWT.

    Sources de token (par ordre de priorité) :
    1. Variable d'environnement LEX_TOKEN
    2. Fichier ~/.lex360/token.json
    3. Token passé explicitement
    """

    def __init__(self, token_path: Path | str = DEFAULT_TOKEN_PATH):
        self._token_path = Path(token_path)
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self.source: str | None = None  # "LEX_TOKEN", chemin du fichier, ou "manuel"
        self._announced: str | None = None
        self._env_state = "absente"  # absente | vide | non remplie | utilisée
        self._file_state = "absent"  # absent | illisible | sans jeton | utilisé
        # Outils MCP exécutés en parallèle dans des threads : relecture et lecture du jeton
        # exclusives (réentrant : access_token appelle load).
        self._lock = threading.RLock()

    @property
    def access_token(self) -> str:
        """Retourne le access_token courant, ou lève MissingTokenError."""
        with self._lock:
            if self._access_token is None:
                self.load()
            if self._access_token is None:
                raise MissingTokenError(self.missing_message())
            return self._access_token

    def missing_message(self) -> str:
        """Message expliquant où le jeton a été cherché et comment en obtenir un."""
        env = {
            "absente": "variable LEX_TOKEN absente",
            "vide": "variable LEX_TOKEN vide",
            "non remplie": (
                "variable LEX_TOKEN non remplie (Claude Desktop a transmis le texte "
                "brut ${user_config.lex_token} : le champ « Jeton Lexis 360 » de l’extension "
                "Lex360 est vide)"
            ),
        }.get(self._env_state, "variable LEX_TOKEN inutilisable")
        path = str(self._token_path).replace(str(Path.home()), "~")
        fil = {
            "absent": "fichier absent",
            "illisible": "fichier illisible",
            "sans jeton": "fichier sans jeton",
        }.get(self._file_state, "fichier inutilisable")
        return (
            f"Aucun jeton Lexis 360 trouvé. Recherché : {env} ; {path} ({fil}). "
            + FIX_DESKTOP
            + " En ligne de commande : `lex360 login`."
        )

    def validated_token(self) -> str:
        """Retourne le jeton après contrôle local (format, expiration), sans réseau.

        Lève MissingTokenError, MalformedTokenError ou ExpiredTokenError.
        """
        token = self.access_token
        if not is_well_formed(token):
            raise MalformedTokenError(
                "Le texte collé n'est pas un jeton valide : un jeton Lexis 360 est une "
                "longue suite de caractères commençant par « eyJ » et composée de trois "
                f"blocs séparés par des points (« . ») (texte reçu : {len(token)} caractères). "
                "Recopiez-le en entier avec le favori « Lex360 token ». "
                + self._fix_hint()
            )
        try:
            exp = get_token_expiry(token)
        except AuthError:
            exp = None  # contenu illisible : on laisse le serveur trancher
        if exp is not None:
            now = time.time()
            if now >= exp:
                raise ExpiredTokenError(
                    f"Votre jeton Lexis 360 a expiré le {format_local(exp)} "
                    f"(source : {self.source or 'inconnue'}). Reconnectez-vous à Lexis 360, "
                    "copiez un nouveau jeton avec le favori, puis mettez-le à jour. "
                    + self._fix_hint(),
                    expired_at=exp,
                )
            if now > exp - EXPIRY_BUFFER_SECONDS:
                logger.warning(
                    "Le jeton Lexis 360 expire à %s (dans moins de %d minutes).",
                    format_local(exp), EXPIRY_BUFFER_SECONDS // 60,
                )
        return token

    def _fix_hint(self) -> str:
        if self.source and self.source not in ("LEX_TOKEN", "manuel"):
            return f"Mettez à jour {self.source} (`lex360 login`), ou : " + FIX_DESKTOP
        return FIX_DESKTOP

    def refresh(self) -> bool:
        """Relit la source du jeton. Retourne True si le jeton a changé.

        Sous verrou : sans lui, un autre thread pouvait lire `_access_token` à None
        pendant la relecture et conclure à tort à l'absence de jeton.
        """
        with self._lock:
            old = self._access_token
            self._access_token = None
            self.load()
            return self._access_token != old

    @property
    def is_expired(self) -> bool:
        """Vérifie si le token courant est expiré."""
        if self._access_token is None:
            return True
        return is_token_expired(self._access_token)

    def load(self) -> str | None:
        """Charge le token depuis l'environnement ou le fichier."""
        # 1. Variable d'environnement
        raw = os.environ.get("LEX_TOKEN")
        if raw is None:
            self._env_state = "absente"
        elif is_placeholder(raw):
            self._env_state = "non remplie"
            logger.info("LEX_TOKEN contient un gabarit non substitué : traité comme absent.")
        elif not _strip_token(raw):
            self._env_state = "vide"
        else:
            self._env_state = "utilisée"
            self._access_token = _strip_token(raw)
            self.source = "LEX_TOKEN"
            logger.debug("Token chargé depuis la variable d'environnement LEX_TOKEN.")
            return self._access_token

        # 2. Fichier token.json
        self._file_state = "absent"
        if self._token_path.exists():
            self._file_state = "illisible"
            restrict(self._token_path)  # jeton écrit en 0644 par une version antérieure
            try:
                data = json.loads(self._token_path.read_text(encoding="utf-8"))
                at = data.get("access_token")
                rt = data.get("refresh_token")
                self._access_token = _strip_token(at) if at else None
                self._refresh_token = _strip_token(rt) if rt else None
                if self._access_token:
                    self._file_state = "utilisé"
                    self.source = str(self._token_path)
                    msg = "LEX_TOKEN %s : jeton lu dans %s" % (self._env_state, self._token_path)
                    if self._announced != self.source:
                        self._announced = self.source
                        print(f"[lex360] {msg}", file=sys.stderr)
                    logger.info(msg)
                else:
                    self._file_state = "sans jeton"
                return self._access_token
            except (json.JSONDecodeError, OSError, AttributeError) as e:
                logger.warning("Impossible de lire %s : %s", self._token_path, type(e).__name__)

        return None

    def save(self, access_token: str, refresh_token: str | None = None) -> None:
        """Sauvegarde les tokens dans le fichier."""
        access_token = _strip_token(access_token)
        self._access_token = access_token
        if refresh_token:
            self._refresh_token = _strip_token(refresh_token)

        data = {"access_token": access_token}
        if self._refresh_token:
            data["refresh_token"] = self._refresh_token

        # Ajouter expires_at si décodable
        exp = get_token_expiry(access_token)
        if exp:
            data["expires_at"] = exp

        # Dossier 0700, fichier 0600 écrit atomiquement : le jeton n'est jamais lisible
        # par un autre compte, ni à moitié écrit pour un lecteur parallèle.
        write_private(self._token_path, json.dumps(data, indent=2, ensure_ascii=False))
        logger.info("Token sauvegardé dans %s", self._token_path)

    def set_token(self, token: str) -> None:
        """Définit le token manuellement (sans sauvegarder)."""
        self._access_token = _strip_token(token)
        self.source = "manuel"

    def get_token_info(self) -> dict:
        """Retourne les informations du token courant (payload JWT décodé)."""
        return decode_jwt_payload(self.access_token)
