"""Rapport Markdown du diagnostic."""

from __future__ import annotations

import re

from lex360.diagnostic.findings import Finding
from lex360.diagnostic.labels import (
    POLICY_LABELS,
    R46,
    duration,
    home,
    local,
    ms,
    outcome_label,
    parse_utc,
    size,
)
from lex360.transport.curl_errors import TIMEOUT_LABELS
from lex360.wording import counted

ISSUES_URL = "https://github.com/pgchenu/Lex360/issues"


def render(d: dict) -> str:
    """Rapport Markdown compact, sans secret ni chemin personnel."""
    now = d["now"]
    sections = {
        "Interprétation": _render_findings(d["findings"]),
        "Version et environnement": [*_render_environment(d["env"], d["update"], d["cert"]),
                                     *_render_server(d, now)],
        "Jeton": _render_token(d["token"], now),
        "Connexion à Lexis 360 (test en direct)": _render_probe(d.get("probe"), now),
        "Journal des requêtes": _render_log(d["log"], now),
        "Cache disque": _render_cache(d["cache"]),
        "Réglages": _render_settings(d["settings"]),
    }
    out = ["# Diagnostic Lex360", "", f"_{local(now)}_"]
    for title, lines in sections.items():
        out += ["", f"## {title}", "", *lines]
    out += ["", "---",
            "_Ce rapport ne contient ni jeton, ni identifiant de document, ni recherche : il peut "
            f"être transmis tel quel au développeur (issue GitHub : {ISSUES_URL})._"]
    return home("\n".join(out))


def _render_findings(findings: list[Finding]) -> list[str]:
    return [f"- {level} {text}" for level, text in findings] or ["- ✅ Aucun problème détecté."]


def _render_environment(env: dict, up: dict, cert: dict) -> list[str]:
    if up["disabled"]:
        latest = "vérification des mises à jour désactivée"
    elif up["latest"]:
        latest = f"dernière publiée : {up['latest']}" + (
            f", vérifiée le {local(up['checked_at'])}" if up["checked_at"] else "")
    else:
        latest = "dernière version publiée pas encore connue"
    r46 = {True: f"{R46} présente ✅", False: f"{R46} absente ❌", None: "illisible ❌"}[cert["has_r46"]]
    return [
        f"- Lex360 {env['version']} ({latest}) — {env['install']}",
        f"- Python {env['python']} — {env['platform']}",
        f"- curl_cffi {env.get('curl_cffi')} (libcurl {env.get('libcurl')}, empreinte "
        f"{env['impersonate']}) — certifi {env.get('certifi')}",
        f"- Certificats : {cert['source']} ({home(cert['path'])}), {counted(cert['count'], 'racine')}, {r46}",
    ]


def _render_server(d: dict, now: float) -> list[str]:
    """État du serveur MCP (absent du rapport de la ligne de commande)."""
    parts = []
    if d.get("started"):
        parts.append(f"serveur démarré il y a {duration(now - d['started'])}")
    if d.get("in_flight") is not None:
        parts.append(f"appels Lexis en cours : {d['in_flight'][0]}/{d['in_flight'][1]}")
    line = " ; ".join(parts)
    return [f"- {line[0].upper()}{line[1:]}"] if line else []


_TOKEN_STATES = {
    "missing": "❌ absent", "placeholder": "❌ champ de l'extension vide",
    "malformed": "❌ mal formé", "unreadable": "❌ illisible", "expired": "❌ expiré",
    "expiring": "⚠️ valide, expire bientôt", "valid": "✅ valide",
}

_PROBE_LABELS = {
    "ok": "✅ jeton accepté", "unauth_ok": "✅ Lexis 360 joignable (jeton non testé)",
    "token_rejected": "❌ jeton refusé", "fingerprint": "❌ client bloqué (empreinte)",
    "certificate": "❌ certificat TLS non vérifié", "dns": "❌ DNS",
    "connect": "❌ connexion impossible", "tls": "❌ négociation TLS en échec",
    "timeout": "⚠️ délai dépassé", "server": "⚠️ erreur serveur Lexis",
    "http": "❌ réponse inattendue", "network": "❌ erreur réseau",
}


def _render_token(t: dict, now: float) -> list[str]:
    lines = [f"- État : {_TOKEN_STATES.get(t['state'], t['state'])}"]
    if t["exp"]:
        rel = (f"il y a {duration(now - t['exp'])}" if now >= t["exp"]
               else f"dans {duration(t['exp'] - now)}")
        lines[0] += f" — expiration {local(t['exp'])} ({rel})"
    if t["iat"]:
        lines.append(f"- Émis le {local(t['iat'])}")
    if t["state"] == "malformed":
        lines.append(f"- Texte reçu : {t['length']} caractères")
    src = {"LEX_TOKEN": "variable LEX_TOKEN (champ de l'extension)",
           "fichier": f"fichier {home(t['file_path'])}"}.get(t["source"] or "", "aucune")
    lines.append(f"- Source : {src} — LEX_TOKEN {t['env']}, fichier {t['file']}")
    if t["account"]:
        lines.append(f"- Compte (condensat) : {t['account']}")
    return lines


def _render_probe(p: dict | None, now: float) -> list[str]:
    if p is None:
        return ["- Non effectué (test_reseau=False / --hors-ligne)."]
    line = f"- {_PROBE_LABELS.get(p['outcome'], p['outcome'])}"
    extra = []
    if p["status"]:
        extra.append(f"HTTP {p['status']}")
    if p["http_version"] and p["status"]:
        extra.append(f"HTTP/{p['http_version']}")
    if p["timeout_kind"]:
        extra.append(TIMEOUT_LABELS.get(p["timeout_kind"], p["timeout_kind"]))
    if p["curl_code"] is not None:
        extra.append(f"curl {p['curl_code']}")
    if extra:
        line += f" ({', '.join(extra)})"
    if p.get("done_at"):
        line += f" — test effectué il y a {duration(now - p['done_at'])}"
    lines = [line]
    t = p["timings"]
    if t:
        lines.append(f"- Durées cumulées : DNS {ms(t.get('dns'))}, connexion {ms(t.get('connect'))}, "
                     f"TLS {ms(t.get('tls'))}, premier octet {ms(t.get('ttfb'))}, "
                     f"total {ms(t.get('total'))}")
    if p["error"]:
        lines.append(f"- Erreur : `{p['error']}`")
    if not p["authenticated"]:
        lines.append("- Sans jeton utilisable : test fait sans authentification.")
    return lines


def _render_log(log: dict, now: float) -> list[str]:
    s = log["all"]
    lines = []
    if log["disabled"]:
        lines.append("- Journal désactivé (LEX360_NO_REQUEST_LOG).")
    if s["count"] == 0:
        lines.append("- Aucune requête enregistrée.")
        return lines
    first, last = parse_utc(s["first"] or ""), parse_utc(s["last"] or "")
    span = f", du {local(first)} au {local(last)}" if first and last else ""
    r = log["recent"]
    ok_recent = sum(p["ok"] for p in r["policies"].values())
    recent = (f" ; 24 h : {r['count']}, {ok_recent / r['count']:.0%} de succès"
              if r["count"] else " ; aucune ces dernières 24 h")
    lines += [f"- {counted(s['count'], 'requête')}{span}{recent}", "", *_policy_table(s["policies"]), ""]
    lf = log["last_failure"]
    if lf:
        when = f"{local(lf['ts'])} (il y a {duration(now - lf['ts'])})" if lf["ts"] else "?"
        lines.append(f"- Dernier échec : {when}, {POLICY_LABELS.get(lf['policy'], lf['policy'])}, "
                     f"{outcome_label(lf['outcome'], lf['status'])}")
    if len(s["versions"]) > 1 or len(s["platforms"]) > 1:
        lines.append(f"- Versions : {', '.join(s['versions'])} ; plateformes : "
                     f"{', '.join(s['platforms'])}")
    return lines


def _policy_table(policies: dict[str, dict]) -> list[str]:
    lines = ["| Type | Requêtes | Succès | p50 | p95 | max | Relancées | Échecs |",
             "|---|---|---|---|---|---|---|---|"]
    for name, p in policies.items():
        fails = ", ".join(f"{outcome_label(k.split(' ')[0], _status_of(k))} ×{n}"
                          for k, n in sorted(p["failures"].items())) or "—"
        if p["not_found"]:  # comptés parmi les succès : Lexis a répondu
            fails += f" (documents introuvables : {p['not_found']})"
        lines.append(f"| {POLICY_LABELS.get(name, name)} | {p['count']} | {p['success_rate']:.0%} | "
                     f"{p['p50']:.2f} s | {p['p95']:.2f} s | {p['max']:.2f} s | "
                     f"{p['retry_share']:.0%} | {fails} |")
    return lines


def _status_of(key: str) -> int | None:
    """Statut HTTP d'une clé d'échec du journal : « http_5xx (503) » → 503."""
    m = re.search(r"\((\d+)\)", key)
    return int(m.group(1)) if m else None


_KIND_LABELS = {"decision": "décisions", "doctrine": "doctrine", "legis": "codes et textes",
                "graph": "liens et citations", "search": "recherches"}


def _render_cache(c: dict) -> list[str]:
    head = "- Désactivé (LEX360_NO_CACHE)" if c["disabled"] else "- Activé"
    if not c["exists"]:
        return [head + ", vide (aucun fichier)."]
    head += (f" : {counted(c['entries'], 'entrée')}, {size(c['bytes'])} sur {size(c['max_bytes'])} "
             f"(fichier {size(c['file_bytes'])})")
    lines = [head]
    if c["by_kind"]:
        lines.append("- " + ", ".join(
            f"{_KIND_LABELS.get(kind, kind)} {k['entries']} ({k['fresh']} à jour)"
            for kind, k in sorted(c["by_kind"].items())))
    cn = c["counters"]
    hits, misses = cn.get("hit", 0), cn.get("miss", 0) + cn.get("expired", 0)
    parts = []
    if hits + misses:
        parts.append(f"{hits / (hits + misses):.0%} des lectures servies par le cache "
                     f"({hits}/{hits + misses})")
    if cn.get("stale"):
        parts.append(f"{counted(cn['stale'], 'copie périmée servie')} pendant une panne de Lexis")
    if cn.get("evicted"):
        parts.append(f"{counted(cn['evicted'], 'entrée évincée')} (plafond)")
    if parts:
        lines.append("- " + " ; ".join(parts))
    return lines


def _render_settings(st: dict) -> list[str]:
    lines = []
    if st["knobs"]:
        lines.append("- " + ", ".join(f"{k}={v}" for k, v in st["knobs"].items()))
    if st["proxies"]:
        lines.append(f"- Proxy défini (valeur masquée) : {', '.join(st['proxies'])}")
    return lines or ["- Aucun réglage particulier."]
