"""What changed between two versions of a document: the one a document says replaces it (`superseded_by`), or any two.

No model is involved, so nothing here can be invented: every change is shown as the two versions' own sentences, with
their offsets, so each side links to its place and quotes itself.

1. Both versions are cut into sections at their headings. A section is matched across versions by its heading path
   without the document's title ("Annual leave > Carrying over"), so a renamed title does not unmatch everything. The
   text before the first heading under the title is the "introduction".
2. A section in only one version is "added" or "removed" whole.
3. A section in both is compared sentence by sentence (case and spacing ignored): a sentence is "changed" (old and new
   side by side, the words that differ marked), "added" or "removed". Unchanged sentences are counted, not shown.

Moved text is not followed: a sentence moved to another section is "removed" there and "added" here. Tables (Word,
Excel, CSV) are compared row by row, since a row is a line.

Comparing a section is quadratic in the worst case (a section that is one sentence repeated thousands of times), so a
caller that holds a stranger's documents passes `max_sentences`; a section over it raises TooLarge, naming the section.
On your own machine there is no cap.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from .ingest import HEADING, Document

class TooLarge(ValueError):
    """A section has more sentences than the caller allows to be compared; the message says which and what to do."""


SENTENCE = re.compile(r"[^\n.!?]+(?:[.!?]+(?=\s|$)|$)|[^\n]+", re.MULTILINE)


@dataclass
class Piece:
    text: str
    start: int
    end: int


@dataclass
class Change:
    section: str  # the heading path, without the title ("" for the introduction)
    kind: str  # changed | added | removed | section added | section removed
    old: list[Piece] = field(default_factory=list)
    new: list[Piece] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"section": self.section or "introduction", "kind": self.kind,
                "old": [{"text": p.text, "start": p.start, "end": p.end} for p in self.old],
                "new": [{"text": p.text, "start": p.start, "end": p.end} for p in self.new]}


def sections(doc: Document) -> dict[str, tuple[str, int, int]]:
    """Heading path without the title -> (display, start, end) of the section's own text (up to the next heading)."""
    heads = [(m.start(), m.end(), len(m.group(1)), m.group(2)) for m in HEADING.finditer(doc.text, doc.body_start)]
    if doc.pages and not heads:  # a PDF: its pages are its sections
        return {f"page {n}": (f"Page {n}", s, e) for n, s, e in doc.pages}
    out: dict[str, tuple[str, int, int]] = {}
    first = heads[0][0] if heads else len(doc.text)
    top_is_title = bool(heads) and heads[0][2] == 1 and sum(1 for h in heads if h[2] == 1) == 1
    intro_start = heads[0][1] if top_is_title else doc.body_start
    intro_end = heads[1][0] if top_is_title and len(heads) > 1 else (len(doc.text) if top_is_title else first)
    if doc.text[intro_start:intro_end].strip():
        out[""] = ("Introduction", intro_start, intro_end)
    path: list[str] = []
    for i, (h0, h1, level, name) in enumerate(heads):
        path = path[: level - 1] + [name.strip()]
        if top_is_title and i == 0:
            continue
        shown = path[1:] if top_is_title else path
        end = heads[i + 1][0] if i + 1 < len(heads) else len(doc.text)
        key = " > ".join(p.lower() for p in shown)
        if key not in out:
            out[key] = (" > ".join(shown), h1, end)
    return out


def pieces(text: str, start: int, end: int) -> list[Piece]:
    out = []
    for m in SENTENCE.finditer(text, start, end):
        raw = m.group(0)
        s = raw.strip()
        if len(s) < 2:
            continue
        lead = len(raw) - len(raw.lstrip())
        out.append(Piece(s, m.start() + lead, m.start() + lead + len(s)))
    return out


def _key(p: Piece) -> str:
    return re.sub(r"\s+", " ", p.text.lower()).strip()


def compare(old: Document, new: Document, max_sentences: int | None = None) -> tuple[list[Change], int]:
    """The changes from `old` to `new`, in the new version's order, and how many sentences stayed the same. With
    `max_sentences`, a section of both versions that has more sentences than that in either raises TooLarge."""
    a, b = sections(old), sections(new)
    order = list(b)
    for i, k in enumerate(a):  # a section only the old version has goes where it was, among its neighbours
        if k not in b:
            before = next((order.index(x) + 1 for x in reversed(list(a)[:i]) if x in order), 0)
            order.insert(before, k)
    changes: list[Change] = []
    same = 0
    for k in order:
        if k not in a:
            shown, s, e = b[k]
            if pieces(new.text, s, e):  # a heading with no text of its own (only subsections) is not a change
                changes.append(Change(shown if k else "", "section added", [], pieces(new.text, s, e)))
            continue
        if k not in b:
            shown, s, e = a[k]
            if pieces(old.text, s, e):
                changes.append(Change(shown if k else "", "section removed", pieces(old.text, s, e), []))
            continue
        shown = b[k][0] if k else ""
        x, y = pieces(old.text, a[k][1], a[k][2]), pieces(new.text, b[k][1], b[k][2])
        if max_sentences is not None and max(len(x), len(y)) > max_sentences:
            raise TooLarge(f"The section \u201c{shown or 'Introduction'}\u201d has more than {max_sentences} "
                           f"sentence{'' if max_sentences == 1 else 's'} in one of the versions, which is more than this server "
                           f"compares. Compare these two versions on your own machine with `cited-answers changes` (no limit).")
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=[_key(p) for p in x], b=[_key(p) for p in y],
                                                          autojunk=False).get_opcodes():
            if op == "equal":
                same += i2 - i1
            elif op == "replace":
                changes.append(Change(shown, "changed", x[i1:i2], y[j1:j2]))
            elif op == "delete":
                changes.append(Change(shown, "removed", x[i1:i2], []))
            else:
                changes.append(Change(shown, "added", [], y[j1:j2]))
    return changes, same


def compare_json(old: Document, new: Document, max_sentences: int | None = None) -> dict[str, Any]:
    changes, same = compare(old, new, max_sentences)
    return {"old": {"document": old.name, "title": old.title, "status": old.meta.label, "effective": old.meta.effective},
            "new": {"document": new.name, "title": new.title, "status": new.meta.label, "effective": new.meta.effective},
            "changes": [c.as_dict() for c in changes], "unchanged_sentences": same,
            "method": "Sections matched by heading, sentences compared in code; no model. Every change is the two "
                      "versions' own words, with their offsets."}


def newer_of(doc: Document, documents: dict) -> Document | None:
    """The version that replaces `doc`, if it names one that is among `documents`."""
    return documents.get(doc.meta.superseded_by) if doc.meta.superseded_by else None
