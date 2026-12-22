"""Fascicules JurisClasseur : paragraphes numérotés (§), titre et dates."""

from __future__ import annotations

import html as html_mod
import re

from lex360.exceptions import UserInputError
from lex360.notices import anomaly, prepend
from lex360.text.dom import WS_RE
from lex360.text.toc import HEADING_LINE_RE
from lex360.wording import agree

# Un paragraphe de fascicule est rendu en début de ligne « § 16 Diversité des sanctions… »
# (`<span class="pnum">§ 16 </span>` dans le HTML de Lexis). Les blocs « Mise à jour » propres
# à un paragraphe sont des titres « ## § 16Exercice du pouvoir… » placés après lui.
_PNUM_RE = re.compile(r"^(#{1,6}\s+)?§\s*(\d+)(?!\d)")
_MAX_PARAGRAPHS = 40  # lus en un appel


def parse_paragraph_spec(spec: str) -> list[int]:
    """« 16 », « 16-18 », « 16, 22, 30-31 » → numéros triés. UserInputError si illisible."""
    out: set[int] = set()
    spec = re.sub(r"\s*(?:-|–|\bà\b)\s*", "-", (spec or "").replace("§", " ").strip())
    for part in re.split(r"[,;\s]+", spec):
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,4})(?:[-–à](\d{1,4}))?", part)
        if not m:
            raise UserInputError(f"Paragraphe illisible : « {part} » (ex. « 16 », « 16-18 », « 16,22 »).")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if b < a:
            a, b = b, a
        out.update(range(a, b + 1))
    if not out:
        raise UserInputError("Indiquez au moins un numéro de paragraphe (ex. « 16 » ou « 16-18 »).")
    return sorted(out)


def extract_paragraphs(full_markdown: str, numbers: list[int]) -> str:
    """Markdown des paragraphes « § n » demandés (avec leurs blocs de mise à jour).

    Un paragraphe court de sa ligne « § n » jusqu'au prochain « § m » ou au prochain titre
    qui n'est pas un bloc de mise à jour de ce même paragraphe. Chaque groupe est précédé
    du dernier titre de section rencontré. Numéros absents : `<!-- § n not found -->`. Un avis
    en tête signale les numéros absents, et ceux qui dépassent le plafond par appel.
    """
    numbers = sorted(numbers)
    wanted, left = set(numbers[:_MAX_PARAGRAPHS]), numbers[_MAX_PARAGRAPHS:]
    blocks: dict[int, list[str]] = {}
    heading = ""
    current: int | None = None
    for line in full_markdown.split("\n"):
        m = _PNUM_RE.match(line)
        if m:
            current = int(m.group(2))
            if current in wanted and current not in blocks:
                blocks[current] = [f"<!-- § {current}" + (f" — {heading}" if heading else "") + " -->"]
        elif HEADING_LINE_RE.match(line):
            current = None
            heading = line.lstrip("#").strip()
        if current in wanted:
            blocks[current].append(line)
    parts = []
    for n in sorted(wanted):
        parts.append("\n".join(blocks[n]).rstrip() if n in blocks else f"<!-- § {n} not found -->")
    missing = sorted(wanted - blocks.keys())
    return prepend([
        anomaly(f"{_MAX_PARAGRAPHS} paragraphes au plus par appel : la suite, à partir du § {left[0]}, n'est pas donnée ici. "
                f"Pour la lire : même appel avec `paragraphes=\"{left[0]}-{left[-1]}\"`.") if left else "",
        anomaly(f"{agree(len(missing), 'paragraphe introuvable')} dans ce document : § {', '.join(map(str, missing))}.") if missing else "",
    ], "\n\n---\n\n".join(parts))


_HIERLEV_RE = re.compile(r'<meta\s+name="hierlev"\s+content="([^"]*)"')
_FASC_TITLE_RE = re.compile(r"(Fasc\.\s*[^\s:]+\s*:\s*\S.*)$", re.S)


def fascicule_title(html: str) -> str:
    """Titre d'un fascicule JurisClasseur (« Fasc. 18-40 : Droit disciplinaire »), lu dans la
    méta `hierlev` (« JurisClasseur Travail TraitéFasc. 18-40 : Droit disciplinaire ») ; "" sinon.

    Le premier titre du corps est souvent « Points-clés » : il ne nomme pas le document.
    """
    m = _HIERLEV_RE.search(html)
    if not m:
        return ""
    t = _FASC_TITLE_RE.search(html_mod.unescape(m.group(1)))
    return WS_RE.sub(" ", t.group(1)).strip() if t else ""


_DATE_FR = r"(\d{1,2}(?:er)?\s+[^\W\d_]+\s+\d{4})"


def fascicule_info(full_markdown: str) -> dict:
    """Dates (première publication, dernière mise à jour), plage des § et § mis à jour d'un fascicule.

    Lues dans l'en-tête rendu (« Première publication : 15 février 2023 Dernière mise à jour :
    18 février 2026 », « Mise à jour du … - § 16 … »). Clés absentes si l'information manque.
    """
    info: dict = {}
    head = full_markdown[:6000]
    for key, label in (("premiere_publication", "Première publication"),
                       ("derniere_mise_a_jour", "Dernière mise à jour")):
        m = re.search(label + r"\s*:\s*" + _DATE_FR, head)
        if m:
            info[key] = m.group(1)
    nums = [int(m.group(2)) for line in full_markdown.split("\n")
            if (m := _PNUM_RE.match(line)) and not m.group(1)]
    if nums:
        info["paragraphes"] = f"§ {min(nums)} à § {max(nums)}"
    updated = sorted({int(n) for n in re.findall(r"^Mise à jour du [^\n]*? - §\s*(\d+)", full_markdown, re.M)})
    if updated:
        info["paragraphes_mis_a_jour"] = updated
    return info
