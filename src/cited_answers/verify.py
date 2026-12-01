"""Find a quote anywhere in the documents, or say plainly that it is not there and show the closest text.

The answer pipeline checks a quote against the one passage its sentence names (quotes.py). Here a quote comes
from outside: an agent's own draft, a brief, a report. So it is looked for in every document the reader may see:

1. exactly, in each document's text (a C-level search, so it scales to large folders);
2. failing that, in the passages that share the most words with it (the word search, BM25), widened on both sides
   so a quote that runs across two passages is still found, with the same rule as the answer check: after
   normalising quotes, dashes, hyphenation and spaces, then a fuzzy alignment at 95% or better for quotes of 25
   characters or more that changes no number, negation or modal verb;
3. failing that, the closest text found in those passages is reported with its similarity, so a reader can see
   what the document really says.

No model is involved. A current document is preferred over an outdated one when a quote is in both, and the
result says which status the document has, since a quote from an archived policy is a different claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .access import EVERYONE, Viewer
from .ingest import Document
from .quotes import FUZZY_CUTOFF, MIN_FUZZY_CHARS, normalise, same_facts

CANDIDATES = 12  # passages, by shared words, in which a quote that is not exactly in any document is looked for
CLOSEST_FLOOR = 60.0  # below this similarity the "closest text" is noise, and is not shown


@dataclass
class QuoteCheck:
    quote: str
    found: bool
    how: str  # exact | normalised | fuzzy | not found | empty
    score: float = 0.0
    document: str | None = None
    start: int = -1  # character offsets in the document's text
    end: int = -1
    text: str = ""  # the document's own text at that place (the closest text, when not found)

    def where(self, documents: dict[str, Document], store) -> dict[str, Any]:
        """The place as a reader needs it: title, section (the passage it starts in), page, status."""
        if self.document is None:
            return {}
        d = documents.get(self.document)
        meta = d.meta if d else None
        viewer = Viewer(frozenset(meta.access or ())) if meta else EVERYONE  # the caller already checked who may read it
        p = next((p for p in store.document_passages(self.document, viewer) if p.start <= self.start < p.end), None)
        out: dict[str, Any] = {"document": self.document, "title": d.title if d else self.document,
                               "section": p.section if p else None, "passage_id": p.id if p else None,
                               "page": d.page_at(self.start) if d else None, "start": self.start, "end": self.end}
        if d is not None and d.meta.outdated:
            out["status"] = d.meta.label
            out["superseded_by"] = d.meta.superseded_by
        return out


def _variants(quote: str) -> list[str]:
    """The quote as given, and without the quotation marks and full stop a writer puts around it."""
    q = quote.strip()
    out = [q]
    bare = q.strip(" .,;:\"'“”‘’«»")
    if bare and bare != q:
        out.append(bare)
    return out


def find_quote(quote: str, documents: dict[str, Document], store, viewer: Viewer = EVERYONE) -> QuoteCheck:
    """Where `quote` is in the documents `viewer` may read, or the closest text to it. See the module's docstring."""
    if not quote.strip():
        return QuoteCheck(quote, False, "empty")
    docs = sorted((d for d in documents.values() if viewer.can_see(d.meta)), key=lambda d: (d.meta.outdated, d.name))
    for variant in _variants(quote):  # 1. exactly
        for d in docs:
            i = d.text.find(variant, d.body_start)
            if i >= 0:
                return QuoteCheck(quote, True, "exact", 100.0, d.name, i, i + len(variant), variant)
    nq = normalise(quote)[0].strip(" .,;:\"'«»")
    if not nq:
        return QuoteCheck(quote, False, "empty")
    # 2. in the passages that share the most words with it, widened by the quote's length on each side
    ranked = [pid for pid, _ in store.search_words(quote, CANDIDATES, viewer)]
    windows: list[tuple[Document, int, int]] = []
    for pid in ranked:
        p = store.passage(pid)
        d = documents.get(p.document)
        if d is None:
            continue
        pad = len(quote) + 40
        windows.append((d, max(p.start - pad, d.body_start), min(p.end + pad, len(d.text))))
    windows.sort(key=lambda w: w[0].meta.outdated)  # stable: current documents first, word rank within each
    for d, s0, s1 in windows:
        nt, where = normalise(d.text[s0:s1])
        j = nt.find(nq)
        if j >= 0:
            start, end = s0 + where[j], s0 + where[j + len(nq) - 1] + 1
            return QuoteCheck(quote, True, "normalised", 100.0, d.name, start, end, d.text[start:end])
    from rapidfuzz import fuzz

    best: QuoteCheck | None = None
    matched = ""
    for d, s0, s1 in windows:
        nt, where = normalise(d.text[s0:s1])
        if not nt:
            continue
        r = fuzz.partial_ratio_alignment(nq, nt)
        if r is None or (best is not None and r.score <= best.score):
            continue
        start, end = _whole_words(d.text, s0 + where[r.dest_start], s0 + where[max(r.dest_end - 1, r.dest_start)] + 1)
        best, matched = QuoteCheck(quote, False, "not found", r.score, d.name, start, end, d.text[start:end]), nt[r.dest_start:r.dest_end]
    if best is not None and len(nq) >= MIN_FUZZY_CHARS and best.score >= FUZZY_CUTOFF and same_facts(nq, matched):
        best.found, best.how = True, "fuzzy"
        return best
    if best is not None and best.score >= CLOSEST_FLOOR:
        return best  # not found; the closest text, for the reader
    return QuoteCheck(quote, False, "not found")


def _whole_words(text: str, start: int, end: int) -> tuple[int, int]:
    """A fuzzy alignment widened to whole words, with a full stop that ends its last one, so the text shown reads."""
    while start > 0 and text[start - 1].isalnum():
        start -= 1
    while end < len(text) and text[end].isalnum():
        end += 1
    if end < len(text) and text[end] in ".;:!?,":
        end += 1
    return start, end


HOW = {"exact": "found exactly", "normalised": "found after normalising quotes, dashes and spaces",
       "fuzzy": "found as a close match", "not found": "not found in the documents", "empty": "empty"}


def describe(check: QuoteCheck) -> str:
    """A check in a few words: "found exactly", "close match (97%)", "not found in the documents"."""
    if check.how == "fuzzy":
        return f"found as a close match ({check.score:.0f}%)"
    return HOW[check.how]
