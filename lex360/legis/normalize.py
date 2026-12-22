"""Normalisation des saisies : libellés, numéros d'article, dates."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata

from lex360.exceptions import UserInputError

NO_END_MS = 3e13  # au-delà, une date de fin de Lexis signifie « sans fin »


def norm(s: str) -> str:
    """Minuscules, sans accents ni ponctuation (pour comparer des libellés)."""
    s = unicodedata.normalize("NFKD", (s or "").lower().replace("\u00a0", " "))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[’'`]", " ", s)
    s = re.sub(r"[^a-z0-9 -]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_article(a: str) -> str:
    """« l1234-9 » / « L 1234-9 » -> « L. 1234-9 » ; « 1240 » inchangé."""
    a = re.sub(r"^\s*(?:art(?:icles?|\.)?)\s*", "", (a or "").replace("\u00a0", " "), flags=re.I).strip()
    m = re.match(r"^([LRDAlrda])\.?\s*(\d.*)$", a)
    if m:
        rest = re.sub(r"\s+", " ", m.group(2)).strip()
        return f"{m.group(1).upper()}. {rest}"
    return re.sub(r"\s+", " ", a)


def article_key(a: str) -> str:
    """Clé de comparaison d'un numéro d'article (sans espaces ni points)."""
    return re.sub(r"[\s.]", "", (a or "")).lower()


def ms_date(t: int | None) -> str | None:
    """Millisecondes de Lexis -> AAAA-MM-JJ ; None si la date est absente ou « sans fin »."""
    if t is None or t > NO_END_MS:
        return None
    return dt.datetime.fromtimestamp(t / 1000, dt.UTC).strftime("%Y-%m-%d")


def iso_to_ms(d: str) -> int:
    return int(dt.datetime.fromisoformat(d).replace(tzinfo=dt.UTC).timestamp() * 1000)


def check_date(d: str) -> str:
    """La date telle quelle si elle est au format ISO ; UserInputError sinon."""
    try:
        dt.date.fromisoformat(d)
    except ValueError as e:
        raise UserInputError(f"Date invalide « {d} » : utilisez le format ISO AAAA-MM-JJ (ex. 2019-01-01).") from e
    return d
