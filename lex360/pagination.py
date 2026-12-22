"""Découpage en pages des sorties longues (~8 000 caractères) renvoyées aux agents."""

from __future__ import annotations

import re

DEFAULT_CAP = 8000

# Lignes qui annoncent la suite (titre, en-tête de § ou de section, séparateur, ligne vide) :
# jamais en fin de page, reportées en tête de la page suivante avec ce qu'elles annoncent.
_LEADING_LINE_RE = re.compile(r"^(?:#{1,6}\s|<!--.*-->\s*$|---\s*$|\s*$)")


class _Pager:
    """Pages en cours de constitution : `pages` terminées, `cur` lignes de la page ouverte."""

    def __init__(self, cap: int):
        self.cap = cap
        self.pages: list[str] = []
        self.cur: list[str] = []
        self.size = 0

    def flush(self) -> None:
        """Ferme la page ouverte ; ses lignes d'en-tête finales passent à la suivante."""
        carry: list[str] = []
        while len(self.cur) > 1 and _LEADING_LINE_RE.match(self.cur[-1]):
            carry.insert(0, self.cur.pop())
        if any(not _LEADING_LINE_RE.match(x) for x in self.cur):
            self.pages.append("\n".join(self.cur).rstrip("\n"))
        else:  # page faite seulement d'en-têtes : gardée telle quelle
            self.pages.append("\n".join(self.cur + carry).rstrip("\n"))
            carry = []
        while carry and not carry[0].strip():  # pas de ligne vide en tête de page
            carry.pop(0)
        self.cur, self.size = carry, sum(len(x) + 1 for x in carry)

    def cut_long_line(self, line: str) -> str:
        """Coupe net une ligne plus longue qu'une page, après les en-têtes reportés ; reste."""
        if self.cur:
            self.flush()
        head = "\n".join(self.cur)
        room = max(self.cap - len(head) - 1, self.cap // 2) if self.cur else self.cap
        self.pages.append((head + "\n" if self.cur else "") + line[:room])
        line, self.cur, self.size = line[room:], [], 0
        while len(line) > self.cap:
            self.pages.append(line[:self.cap])
            line = line[self.cap:]
        return line

    def add(self, line: str) -> None:
        if len(line) > self.cap:
            line = self.cut_long_line(line)
        if self.size + len(line) + 1 > self.cap and self.cur:
            self.flush()
        self.cur.append(line)
        self.size += len(line) + 1


def _split_pages(text: str, cap: int) -> list[str]:
    pager = _Pager(cap)
    for line in text.split("\n"):
        pager.add(line)
    if pager.cur:
        pager.pages.append("\n".join(pager.cur).rstrip("\n"))
    return [p for p in pager.pages if p.strip()] or [text[:cap]]


def paginate(text: str, cap: int, page: int) -> str:
    """Découpe en pages de ~cap caractères (coupure sur saut de ligne) avec pied de page.

    Une page ne se termine jamais par un titre ou un en-tête (`<!-- § 6 — … -->`) dont le
    texte serait sur la page suivante. Une page inexistante donne un message explicite.
    """
    cap = max(1000, min(int(cap), 60000))
    page = max(1, int(page))
    pages = [text] if len(text) <= cap else _split_pages(text, cap)
    if page > len(pages):
        total = "1 page" if len(pages) == 1 else f"{len(pages)} pages"
        return (f"_Page {page} inexistante : {total} au total"
                + (f" (`page=1` à `page={len(pages)}`)." if len(pages) > 1 else " (`page=1`).") + "_")
    if len(pages) == 1:
        return text
    foot = f"\n\n_[page {page}/{len(pages)}"
    if page < len(pages):
        foot += f" — suite : même appel avec `page={page + 1}`"
    return pages[page - 1] + foot + "]_"
