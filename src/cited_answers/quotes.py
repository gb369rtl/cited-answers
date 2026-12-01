"""The quote check: does each quote really appear in the passage it names? Plain code, not a model.

Real documents differ from what a model copies in small ways: curly and straight quotes,
dashes, a soft hyphen, a word broken across a line, doubled spaces. So both texts are
normalised first (Unicode NFKC, quote and dash folding, soft hyphens and line-break
hyphenation removed, whitespace collapsed) and the quote is searched for exactly. If that
fails, a fuzzy alignment is allowed only above a high similarity and for quotes of some
length, and is reported as such; even then it may not change a number, a negation or a modal verb ("ten" for
"five", "must" for "may"), the words that make a quotation false while it stays 95% similar. The result keeps the character offsets in the original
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
        if r is not None and same_facts(nq, np_[r.dest_start:r.dest_end]):
            return Located(True, "fuzzy", where[r.dest_start], where[max(r.dest_end - 1, r.dest_start)] + 1, r.score)
    return Located(False, "not found")


NUMBER_WORDS = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
                "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty", "thirty", "forty",
                "fifty", "sixty", "seventy", "eighty", "ninety", "hundred", "thousand", "million", "billion", "first",
                "second", "third", "fourth", "fifth", "half", "double", "twice", "once"}
NEGATIONS = {"not", "no", "never", "nor", "none", "nothing", "neither", "without", "cannot", "can't", "won't", "don't",
             "doesn't", "isn't", "aren't", "wasn't", "shall not", "mustn't", "shouldn't"}
MODALS = {"may", "must", "shall", "should", "will", "can", "might", "could", "would", "need", "required", "optional"}


def facts(text: str) -> list[str]:
    """The words a close match may not change: numbers, number words, negations and modal verbs, in order."""
    words = re.findall(r"\d+(?:[.,:]\d+)*|[a-z]+(?:'[a-z]+)?", text.lower())
    return [w for w in words if w[0].isdigit() or w in NUMBER_WORDS or w in NEGATIONS or w in MODALS]


def same_facts(quote: str, matched: str) -> bool:
    """A fuzzy match counts only if it changes no number, negation or modal verb: "ten days" is not "five days", and
    "may refuse" is not "must refuse", however similar the rest."""
    return facts(quote) == facts(matched)
