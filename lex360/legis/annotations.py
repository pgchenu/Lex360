"""Annotations LexisNexis d'un article : découpage en sections numérotées (s1, s2…) et rendu."""

from __future__ import annotations

import re

from lex360.legis.html_text import para_text
from lex360.legis.normalize import norm
from lex360.notices import anomaly
from lex360.wording import agree, counted

_MODES_NONE = ("non", "aucune", "no", "none", "false")
_RE_PARTS = re.compile(r"\s*s\d+(\s*,\s*s\d+)*\s*", re.I)  # « s3,s5 »


# ── analyse ──

class _Sections:
    """Sections ouvertes au fil du document ; `stack` : titres en cours, par niveau."""

    def __init__(self) -> None:
        self.items: list[dict] = []
        self.stack: dict[int, str] = {}

    def open(self, level: int, title: str) -> None:
        self.stack = {k: v for k, v in self.stack.items() if k < level}
        self.stack[level] = title
        self._append(level, title, " › ".join(self.stack[k] for k in sorted(self.stack)), len(self.stack) - 1)

    def add_text(self, text: str) -> None:
        if not self.items:
            self._append(0, "(introduction)", "(introduction)", 0)
        self.items[-1]["text"].append(text)

    def _append(self, level: int, title: str, path: str, depth: int) -> None:
        self.items.append({"n": len(self.items) + 1, "level": level, "title": title, "path": path,
                           "depth": depth, "text": []})

    def finish(self) -> list[dict]:
        for s in self.items:
            s["text"] = "\n".join(s["text"])
            s["chars"] = len(s["text"])
        return [s for s in self.items if s["text"] or s["level"] in (1, 2)]


def parse_annotations(soup) -> list[dict]:
    """Annotations LexisNexis -> sections [{n, path, level, text}] (une section par titre)."""
    body = soup.select_one("div.annotationBody")
    if not body:
        return []
    for tag in body.select("a.paraNum"):
        tag.decompose()
    for p in body.find_all("p"):  # le HTML Lexis imbrique des <h2> dans des <p> : on les sort
        h = p.find("h2")
        if h is not None:
            p.insert_before(h.extract())
    sections = _Sections()
    for el in body.find_all(["h2", "p", "li"]):
        level = _title_level(el)
        if level is not None:
            sections.open(level, para_text(el))
        elif el.name != "p" or el.find_parent("li") is None:  # un <p> dans un <li> est déjà lu avec lui
            text = para_text(el)
            if text:
                sections.add_text(("• " if el.name == "li" else "") + text)
    return sections.finish()


def _title_level(el) -> int | None:
    """Niveau d'un titre `<h2 class="titleLvl2">` ; None pour tout autre élément."""
    if el.name != "h2":
        return None
    return next((int(c[-1]) for c in el.get("class") or [] if c.startswith("titleLvl")), None)


# ── rendu ──

def format_annotations(sections: list[dict], mode: str, updated: str | None = None, author: str | None = None) -> str:
    """mode : « non », « plan », « tout », « s3,s5 » (numéros du plan) ou mot-clé."""
    mode = (mode or "plan").strip()
    if mode.lower() in _MODES_NONE:
        return ""
    if not sections:
        return "_Pas d'annotation LexisNexis pour cette version._"
    total = sum(s["chars"] for s in sections)
    head = f"### Annotations LexisNexis ({total} car." + (f", {updated.lower()}" if updated else "") + ")"
    if author:
        head += f"\n_{author}_"
    if mode.lower() == "plan":
        return head + "\n" + _format_plan(sections)
    if mode.lower() == "tout":
        return "\n".join([head, *map(_format_section, sections)])
    wanted = _part_numbers(mode)
    if wanted:
        return "\n".join([head, *(_format_section(s) for s in sections if s["n"] in wanted)])
    return head + _format_matching(sections, mode)


def missing_parts_notice(sections: list[dict], mode: str) -> str:
    """Avis si `mode` (« s3,s99 ») demande des parties absentes du plan des annotations."""
    missing = sorted(_part_numbers(mode) - {s["n"] for s in sections})
    if not missing:
        return ""
    return anomaly(f"{counted(len(missing), 'partie')} d'annotation {agree(len(missing), 'introuvable')} : "
                   f"{', '.join(f's{n}' for n in missing)} (voir `annotations=\"plan\"`).")


def _part_numbers(mode: str) -> set[int]:
    """« s3,s5 » -> {3, 5} ; vide pour les autres modes."""
    return {int(x) for x in re.findall(r"\d+", mode)} if _RE_PARTS.fullmatch(mode) else set()


def _format_matching(sections: list[dict], keyword: str) -> str:
    """Suite de l'en-tête : les sections dont le titre ou le texte contient le mot-clé."""
    kw = norm(keyword)
    chosen = [s for s in sections if kw in norm(s["path"]) or kw in norm(s["text"])]
    if not chosen:
        return f"\nAucune section d'annotation ne contient « {keyword} » (essayez `annotations=\"plan\"`)."
    return "\n".join([f" — filtre « {keyword} » : {counted(len(chosen), 'section')}", *map(_format_section, chosen)])


def _format_plan(sections: list[dict]) -> str:
    lines = ["Plan (demandez une partie avec `annotations=\"s3\"`, `\"s3,s5\"`, un mot-clé, ou `\"tout\"`) :"]
    for s in sections:
        size = f" ({s['chars']} car.)" if s["chars"] else ""
        lines.append(f"{'  ' * s.get('depth', 0)}- s{s['n']} {s['title']}{size}")
    return "\n".join(lines)


def _format_section(s: dict) -> str:
    return f"\n**s{s['n']} {s['path']}**" + (f"\n{s['text']}" if s["text"] else "")
