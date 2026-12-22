"""Délais, budget et nombre de tentatives de chaque classe d'appel à Lexis."""

from __future__ import annotations

from dataclasses import dataclass

from lex360.settings import env_float


@dataclass(frozen=True)
class Policy:
    """Délais d'une classe d'endpoints (secondes, avant LEX360_TIMEOUT_SCALE).

    attempt : plafond total d'une tentative (connexion + réponse complète), appliqué
    par curl (CURLOPT_TIMEOUT_MS, exact à la milliseconde près). connect : plafond de
    la seule connexion (DNS + TCP + TLS). budget : plafond de l'appel, nouvelles
    tentatives comprises.

    Pas de détecteur « sans octet » (LOW_SPEED_TIME de curl, mode stream de
    curl_cffi) : curl calcule la vitesse sur une fenêtre glissante d'environ 6 s qui
    inclut les en-têtes, si bien qu'un blocage juste après les en-têtes n'était
    détecté qu'au bout de ~10 s pour 3 s configurées.
    """
    name: str
    attempt: float
    budget: float
    connect: float = 3.0
    max_attempts: int = 3


# Calibrées sur des mesures du 2026-12-06 (p99 ≈ 25 ms métadonnées, 0,26 s recherche,
# 0,19 s ToC, 0,76 s liens d'un article très cité) et du 2026-12-15 (records : premier
# octet 0,08-0,52 s, réponse complète ≤ 1,11 s pour 220 Ko). Voir docs/technique.md.
POLICY_LIGHT = Policy("light", 1.5, 8.0)
POLICY_SEARCH = Policy("search", 2.5, 10.0)
POLICY_TOC = Policy("toc", 3.0, 10.0)
# Liens : le 500 api-graph tombe à ~2 s ; on attend 3 s (le calcul continue côté Lexis et
# se met en cache), puis la seconde tentative a jusqu'à 8 s (succès « à chaud » : 3,7-4,4 s).
# Budget : 2 + 3,5 + 8 = 13,5 s -> 14 s au pire (voir docs/technique.md).
# Deux tentatives : le 500 est déterministe, une seule reprise suffit.
POLICY_LINKS = Policy("links", 8.0, 14.0, max_attempts=2)
# Contenu (SSE records) : quelques % des requêtes se figent après les en-têtes ou les
# premiers Ko (Lexis coupe le flux à ~60 s) ; attendre ne sert à rien, une requête neuve
# répond en ~0,2 s. 6 s par tentative = 5,4 fois le téléchargement sain le plus lent
# (220 Ko en 1,11 s) ; 4 tentatives et 3 reprises ≈ 24,5 s, sous le budget de 25 s.
# Pas d'allongement du plafond quand des octets sont arrivés : le blocage réel livre
# justement ~3 Ko avant de se figer. Pour une liaison très lente : LEX360_TIMEOUT_SCALE.
POLICY_DOCUMENT = Policy("document", 6.0, 25.0, max_attempts=4)


def policy_for(path: str) -> Policy:
    p = path.split("?", 1)[0]
    if p.startswith("/api/recherche"):
        return POLICY_SEARCH
    if p.startswith("/api/navigation/links/"):
        return POLICY_LINKS
    if p.startswith("/api/navigation/generate-toc"):
        return POLICY_TOC
    if p.startswith("/api/document/records/"):
        return POLICY_DOCUMENT
    return POLICY_LIGHT


def timeout_scale() -> float:
    """LEX360_TIMEOUT_SCALE : multiplicateur de tous les délais (défaut 1, 0,01 à 20)."""
    return env_float("LEX360_TIMEOUT_SCALE", 1.0, 0.01, 20.0)


def max_attempts() -> int:
    """LEX360_MAX_ATTEMPTS : plafond des tentatives par appel (1 à 6 ; sans la variable,
    celui de la classe : 4 pour le contenu, 2 pour les liens, 3 sinon)."""
    return int(env_float("LEX360_MAX_ATTEMPTS", 6, 1, 6))
