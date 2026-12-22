"""Constats automatiques tirés des données du diagnostic : causes probables et action à faire.

Un constat est un couple (niveau, texte), niveau ∈ {"❌", "⚠️", "ℹ️"}.
"""

from __future__ import annotations

from collections.abc import Iterator

from lex360.diagnostic.labels import POLICY_LABELS, R46, duration, outcome_label

type Finding = tuple[str, str]

_LEVELS = ("❌", "⚠️", "ℹ️")  # du plus grave au moins grave
_FIX = ("collez un nouveau jeton (favori « Lex360 token ») dans Paramètres → Application de "
        "bureau → Extensions → Lex360 → « Configurer »")


def interpret(d: dict) -> list[Finding]:
    """Constats du diagnostic, les plus graves d'abord."""
    found = [*_token(d), *_certificates(d["cert"]), *_connection(d), *_request_log(d["log"]),
             *_update(d), *_settings(d["settings"]["knobs"])]
    return sorted(found, key=lambda f: _LEVELS.index(f[0]))


# ── jeton ──

_TOKEN_FINDINGS = {
    "missing": ("❌", "Aucun jeton Lexis 360 : {fix}."),
    "placeholder": ("❌", "Le champ « Jeton Lexis 360 » de l'extension est vide (Claude Desktop "
                          "transmet le gabarit brut) : {fix}."),
    "malformed": ("❌", "Le jeton n'a pas la forme attendue (trois blocs commençant par « eyJ ») : "
                        "il a sans doute été mal copié ; {fix}."),
    "unreadable": ("❌", "Le jeton est illisible : {fix}."),
    "expired": ("❌", "Jeton expiré il y a {delay} : reconnectez-vous à Lexis 360 puis {fix}."),
    "expiring": ("⚠️", "Le jeton expire dans {delay} : prévoyez de le renouveler."),
}


def _token(d: dict) -> Iterator[Finding]:
    tok = d["token"]
    if tok["state"] in _TOKEN_FINDINGS:
        level, text = _TOKEN_FINDINGS[tok["state"]]
        delay = duration(tok["exp"] - d["now"]) if tok["exp"] is not None else ""
        yield level, text.format(fix=_FIX, delay=delay)
    if tok["env"] == "non remplie" and tok["source"] == "fichier":
        yield "ℹ️", ("Le champ jeton de l'extension est vide ; le jeton vient du fichier "
                     "~/.lex360/token.json.")


# ── certificats ──

def _certificates(cert: dict) -> Iterator[Finding]:
    for var in cert["ignored"]:
        yield "⚠️", f"{var} désigne un fichier introuvable : variable ignorée."
    if cert["error"]:
        yield "❌", f"Fichier de certificats illisible ({cert['error']}) : mettez à jour Lex360."
    elif cert["has_r46"] is False:
        if cert["source"] == "certifi":
            yield "❌", (f"La liste de certificats ne contient pas {R46} (racine de Lexis "
                         "360) : mettez à jour Lex360.")
        else:
            yield "⚠️", (f"Le fichier désigné par {cert['source']} ne contient pas {R46} "
                         "(racine de Lexis 360) : il ne suffit que derrière un proxy qui "
                         "réémet les certificats.")


# ── test de connexion ──

_UNREACHABLE = ("❌", "Connexion à Lexis 360 impossible : réseau, VPN, proxy ou pare-feu.{proxy}")
_FAILED = ("❌", "Test de connexion en échec ({reason}).")
_PROBE_FINDINGS = {
    "token_rejected": ("❌", "Lexis 360 refuse le jeton (HTTP {status}) alors qu'il n'est pas "
                             "expiré : session fermée ou ouverte ailleurs ; reconnectez-vous à "
                             "Lexis 360 puis {fix}."),
    "fingerprint": ("❌", "Lexis 360 bloque le client (empreinte navigateur non reconnue) : "
                          "mettez à jour Lex360 ; si c'est déjà la dernière version, signalez-le."),
    "outdated_bundle": ("❌", "Certificat de Lexis 360 non vérifié : liste de certificats trop "
                              "ancienne ; mettez à jour Lex360."),
    "certificate": ("❌", "Certificat de Lexis 360 non vérifié alors que la liste de "
                          "certificats est à jour : un proxy d'entreprise ou un antivirus "
                          "inspecte sans doute les connexions HTTPS ; demandez au service "
                          "informatique son certificat (.pem) et indiquez son chemin dans "
                          "SSL_CERT_FILE."),
    "dns": ("❌", "Nom de domaine de Lexis 360 introuvable : pas d'Internet, DNS ou "
                  "proxy en cause."),
    "connect": _UNREACHABLE,
    "tls": _UNREACHABLE,
    "timeout": ("⚠️", "Lexis 360 n'a pas répondu au test dans le délai (problème connu de "
                      "leur côté) : réessayez dans quelques minutes."),
    "server": ("⚠️", "Lexis 360 renvoie une erreur serveur (HTTP {status}) : panne "
                     "temporaire de leur côté."),
    "network": _FAILED,
    "http": _FAILED,
}


def _connection(d: dict) -> Iterator[Finding]:
    pr, cert = d.get("probe"), d["cert"]
    if pr is None:
        return
    outcome = pr["outcome"]
    if outcome == "timeout" and pr["timeout_kind"] == "connect":
        outcome = "connect"
    elif outcome == "certificate" and cert["has_r46"] is False and cert["source"] == "certifi":
        outcome = "outdated_bundle"
    if outcome in _PROBE_FINDINGS:  # sinon : test réussi
        level, text = _PROBE_FINDINGS[outcome]
        status = pr["status"]
        yield level, text.format(
            fix=_FIX, status=status, reason=f"HTTP {status}" if status else pr["error"] or "erreur",
            proxy=" Un proxy est configuré (voir Réglages)." if d["settings"]["proxies"] else "")


# ── journal des requêtes ──

_MIN_REQUESTS = 5  # en dessous, un taux d'échec ne veut rien dire


def _request_log(log: dict) -> Iterator[Finding]:
    """Échecs et relances fréquents, sur 24 h si assez de requêtes, sinon sur tout le journal."""
    recent = log["recent"]["count"] >= _MIN_REQUESTS
    summary = log["recent"] if recent else log["all"]
    window = "ces dernières 24 h" if recent else "dans le journal"
    for name, p in summary["policies"].items():
        if p["count"] < _MIN_REQUESTS:
            continue
        label = POLICY_LABELS.get(name, name)
        fails = p["count"] - p["ok"]
        if p["success_rate"] < 0.9 and fails >= 2:
            yield "⚠️", (f"Échecs fréquents sur « {label} » {window} : "
                         f"{1 - p['success_rate']:.0%} ({fails}/{p['count']})"
                         f"{_main_failure(p['failures'])}.")
        elif p["retry_share"] >= 0.2:
            yield "ℹ️", (f"Lexis 360 a souvent dû être relancé pour « {label} » {window} "
                         f"({p['retry_share']:.0%} des requêtes) : réponses lentes ou ignorées de "
                         "leur côté, compensées par les nouvelles tentatives.")


def _main_failure(failures: dict[str, int]) -> str:
    if not failures:
        return ""
    top = max(failures, key=lambda k: failures[k])
    return f", surtout « {outcome_label(top.split(' ')[0])} »"


# ── mise à jour, réglages ──

def _update(d: dict) -> Iterator[Finding]:
    up = d["update"]
    if up["available"]:
        yield "⚠️", (f"Mise à jour disponible : Lex360 {up['latest']} (installée : "
                     f"{d['env']['version']}). Fichier .mcpb sur "
                     "https://github.com/pgchenu/Lex360/releases/latest.")


def _below(knobs: dict[str, str], name: str, threshold: float) -> bool:
    """Vrai si le réglage est défini, lisible et inférieur au seuil."""
    try:
        return float(knobs.get(name, threshold)) < threshold
    except ValueError:
        return False


def _settings(knobs: dict[str, str]) -> Iterator[Finding]:
    if _below(knobs, "LEX360_TIMEOUT_SCALE", 1):
        yield "⚠️", "LEX360_TIMEOUT_SCALE < 1 : délais raccourcis, échecs plus fréquents."
    if _below(knobs, "LEX360_CALL_TIMEOUT", 25):
        yield "⚠️", ("LEX360_CALL_TIMEOUT < 25 s : un document que Lexis tarde à envoyer (25 s au pire, "
                     "nouvelles tentatives comprises) sera abandonné plus tôt.")
    if knobs.get("LEX360_MAX_ATTEMPTS") in ("1", "2"):
        yield "ℹ️", ("LEX360_MAX_ATTEMPTS limite les nouvelles tentatives : les blocages "
                     "passagers de Lexis deviennent des erreurs.")
