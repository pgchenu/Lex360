"""Normalisation des saisies : libellés, numéros d'article, dates."""

from __future__ import annotations

import datetime as dt
import re
import unicodedata

from lex360.exceptions import UserInputError
from lex360.models import ms_to_datetime
from lex360.typography import clean

NO_END_MS = 3e13  # au-delà, une date de fin de Lexis signifie « sans fin »

RE_DATE_FR = re.compile(
    r"(\d{1,2}|1er)\s+(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+(\d{4})", re.I)
_MONTHS = ("jan", "fev", "mar", "avr", "mai", "juin", "juil", "aou", "sep", "oct", "nov", "dec")


def norm(s: str) -> str:
    """Minuscules, sans accents ni ponctuation (pour comparer des libellés)."""
    s = unicodedata.normalize("NFKD", clean(s).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 -]", " ", s)).strip()


def norm_article(a: str) -> str:
    """« l1234-9 » / « L 1234-9 » -> « L. 1234-9 » ; « 1er », « premier » -> « 1 » ; « 1240 » inchangé."""
    a = re.sub(r"^(?:art(?:icles?|\.)?)\s*", "", clean(a), flags=re.I)
    a = re.sub(r"^(?:1\s?er|premier)(?![\w-])", "1", a, flags=re.I)
    m = re.match(r"^([LRDA])\.?\s*(\d.*)$", a, re.I)
    return f"{m.group(1).upper()}. {m.group(2)}" if m else a


def article_key(a: str) -> str:
    """Clé de comparaison d'un numéro d'article (sans espaces ni points ; « 1er » et « 1 » sont le même)."""
    return re.sub(r"[\s.]", "", norm_article(a)).lower()


def french_date(text: str) -> str:
    """Première date en toutes lettres (« 1er mars 2020 ») au format AAAA-MM-JJ ; "" sinon."""
    m = RE_DATE_FR.search(text or "")
    if not m:
        return ""
    day, month, year = m.groups()
    number = next(i for i, name in enumerate(_MONTHS, 1) if norm(month).startswith(name))
    return f"{year}-{number:02d}-{int(day.lower().removesuffix('er')):02d}"


def ms_date(t: int | None) -> str | None:
    """Millisecondes de Lexis -> AAAA-MM-JJ ; None si la date est absente ou « sans fin »."""
    day = ms_to_datetime(t) if t is None or t <= NO_END_MS else None
    return day.date().isoformat() if day else None


def iso_to_ms(d: str) -> int:
    return int(dt.datetime.fromisoformat(d).replace(tzinfo=dt.UTC).timestamp() * 1000)


def end_of_day_ms(d: str) -> int:
    """Dernière milliseconde du jour, pour une borne de recherche qui l'inclut."""
    return iso_to_ms(d) + 86_399_999


def check_date(d: str) -> str:
    """La date telle quelle si elle est au format ISO ; UserInputError sinon."""
    try:
        dt.date.fromisoformat(d)
    except ValueError as e:
        raise UserInputError(f"Date invalide « {d} » : utilisez le format ISO AAAA-MM-JJ (ex. 2019-01-01).") from e
    return d
