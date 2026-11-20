"""The quote check: does each quote really appear in the passage it names? Plain code, not a model.

Real documents differ from what a model copies in small ways: curly and straight quotes,
dashes, a soft hyphen, a word broken across a line, doubled spaces. So both texts are
normalised first (Unicode NFKC, quote and dash folding, soft hyphens and line-break
hyphenation removed, whitespace collapsed) and the quote is searched for exactly. If that
fails, a fuzzy alignment is allowed only above a high similarity and for quotes of some
length, and is reported as such. The result keeps the character offsets in the original
passage, for highlighting, and how it matched.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

FOLD = str.maketrans({"‘": "'", "’": "'", "‚": "'", "‛": "'", "“": '"', "”": '"', "„": '"',
                      "–": "-", "—": "-", "−": "-", " ": " ", "­": None})
MIN_FUZZY_CHARS = 25
FUZZY_CUTOFF = 95.0


@dataclass(frozen=True)
class Located:
    found: bool
    how: str  # exact | normalised | fuzzy | not found
    start: int = -1  # offsets in the passage text
    end: int = -1
    score: float = 0.0


def normalise(text: str) -> tuple[str, list[int]]:
    """The normalised text, and for each of its characters the index in the original it came from."""
    text = unicodedata.normalize("NFKC", text)
    out: list[str] = []
    where: list[int] = []
    i = 0
    while i < len(text):
        ch = text[i].translate(FOLD)
        if ch == "-" and i + 1 < len(text) and text[i + 1] == "\n" and out and out[-1].isalpha():  # hyphenated across a line
            i += 2
            while i < len(text) and text[i] in " \t":
                i += 1
            continue
        if not ch:
            i += 1
            continue
        if ch.isspace():
            if out and out[-1] != " ":
                out.append(" ")
                where.append(i)
        else:
            out.append(ch.lower())
            where.append(i)
        i += 1
    return "".join(out).strip(), where


def locate(quote: str, passage: str) -> Located:
    if not quote.strip():
        return Located(False, "not found")
    i = passage.find(quote)
    if i >= 0:
        return Located(True, "exact", i, i + len(quote), 100.0)
    nq, _ = normalise(quote)
    nq = nq.strip(" .\"'")
    np_, where = normalise(passage)
    j = np_.find(nq)
    if j >= 0 and nq:
        return Located(True, "normalised", where[j], where[j + len(nq) - 1] + 1, 100.0)
    if len(nq) >= MIN_FUZZY_CHARS:
        from rapidfuzz import fuzz

        r = fuzz.partial_ratio_alignment(nq, np_, score_cutoff=FUZZY_CUTOFF)
        if r is not None:
            return Located(True, "fuzzy", where[r.dest_start], where[max(r.dest_end - 1, r.dest_start)] + 1, r.score)
    return Located(False, "not found")
