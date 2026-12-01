"""Check a draft: every quotation in it is found in the documents or flagged, with the closest text. No model.

A brief, a report or an AI's answer quotes documents. Courts now sanction fabricated quotations, including quotations
from a party's own record, and every one of them could have been caught by looking for the words in the documents.
That is what this does, deterministically:

1. **Quotations** are taken from the draft: text in curly or straight double quotes, in guillemets, in curly single
   quotes (not apostrophes), and block quotes (lines that start with `>`). A quotation inside another is checked as
   part of it. One of fewer than `min_words` words ("not covered", a scare quote) is counted as skipped, not checked.
2. Writers elide and alter quotations: "The tenant shall ... pay rent", "[t]he tenant". So a quotation is cut at each
   ellipsis and each bracketed alteration, and every piece must be found, in order, in one document.
3. **Citations** may be marked in the draft as `[document]`, `[document, p. 3]` or `[document, page 3]`, naming an
   indexed document by file name, name without extension or title. A quotation in a sentence that carries one must be
   in that document (and on that page, for a PDF). A cited sentence with no quotation is compared with the cited
   document by the labelled heuristic (every number in it must be in the best-matching passage, and most of its
   words), which is a stand-in for reading it, not a judgement.

Each item says where its words are (document, section, page, offsets, how it matched) or that they are not there, with
the closest text the documents do hold. A quotation must be verbatim: one found only as a close match (95% similar,
the answer check's rule) is flagged "close", with the words that differ, and one that changes a number, a negation or
a modal verb ("ten" for "five", "must" for "may") is "not found" however similar it is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MIN_WORDS = 3
MAX_DRAFT_CHARS = 200_000
MAX_ITEMS = 500

# Opening and closing marks; a straight quote may run over one line break but not a blank line.
QUOTE_PATTERNS = [
    re.compile(r"“((?:[^”\n]|\n(?![ \t]*\n)){2,4000}?)”"),
    re.compile(r'"((?:[^"\n]|\n(?![ \t]*\n)){2,4000}?)"'),
    re.compile(r"«\s?((?:[^»\n]|\n(?![ \t]*\n)){2,4000}?)\s?»"),
    re.compile(r"(?<![\w’'])‘((?:[^’\n]|’(?=\w)|\n(?![ \t]*\n)){2,4000}?)’(?!\w)"),
]
BLOCK = re.compile(r"(?:^[ \t]*>[ \t]?.*(?:\n|$))+", re.MULTILINE)
GAP = re.compile(r"\s*(?:\.\s?\.\s?\.|…|\[[^\]\n]{0,40}\])\s*")  # an ellipsis or a bracketed alteration
MARKER = re.compile(r"\[(?!\^)([^\[\]\n]{1,160})\](?!\()")  # [name] or [name, p. 3]; not a Markdown link or footnote
PAGE = re.compile(r"^(.*?)[,;\s]+(?:p\.?|pp\.?|page|pages)\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*$", re.IGNORECASE)
SENTENCE_END = re.compile(r"[.!?](?=[\s”\"’)\]]|$)")


@dataclass
class Citation:
    document: str | None  # the indexed document's name; None when the marker names no indexed document
    label: str  # the marker as written
    first_page: int | None = None
    last_page: int | None = None


@dataclass
class DraftItem:
    kind: str  # quotation | cited sentence
    text: str
    start: int  # offsets in the draft
    end: int
    line: int
    sentence: str
    cited: Citation | None = None
    # found | close (a 95% match that differs in some words: a quotation should be verbatim) | not_found | other_document
    # | other_page | unknown_document | consistent | inconsistent (the last two: the heuristic, for cited sentences)
    status: str = ""
    verdict: str = ""
    check: dict[str, Any] = field(default_factory=dict)
    pieces: list[dict[str, Any]] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return self.status not in ("found", "consistent")

    def as_dict(self) -> dict[str, Any]:
        out = {"kind": self.kind, "text": self.text, "line": self.line, "draft_offsets": [self.start, self.end],
               "sentence": self.sentence, "status": self.status, "flagged": self.flagged, "verdict": self.verdict}
        if self.cited is not None:
            out["cited"] = {"label": self.cited.label, "document": self.cited.document, "first_page": self.cited.first_page,
                            "last_page": self.cited.last_page}
        if self.check:
            out["check"] = self.check
        if len(self.pieces) > 1:
            out["pieces"] = self.pieces
        return out


@dataclass
class DraftReport:
    items: list[DraftItem]
    skipped_short: list[str]
    chars: int
    documents: int
    truncated: bool = False

    @property
    def flagged(self) -> list[DraftItem]:
        return [i for i in self.items if i.flagged]

    def summary(self) -> dict[str, Any]:
        quotes = [i for i in self.items if i.kind == "quotation"]
        return {"quotations": len(quotes), "found": sum(i.status == "found" for i in quotes),
                "close": sum(i.status == "close" for i in quotes),
                "not_found": sum(i.status == "not_found" for i in quotes),
                "found_elsewhere": sum(i.status in ("other_document", "other_page") for i in quotes),
                "cited_sentences": sum(i.kind == "cited sentence" for i in self.items),
                "flagged": len(self.flagged), "skipped_short": len(self.skipped_short)}

    def as_dict(self) -> dict[str, Any]:
        return {"summary": self.summary(), "items": [i.as_dict() for i in self.items], "skipped_short": self.skipped_short,
                "draft_chars": self.chars, "documents_checked": self.documents, "truncated": self.truncated,
                "method": "Quotations found in the documents in code (exact, after normalising quotes, dashes and spaces, "
                          "or a 95% close match); no model was used."}


DRAFT_TYPES = (".txt", ".md", ".markdown", ".html", ".htm", ".pdf", ".docx")


def draft_text(name: str, data: bytes, read_binary=None) -> str:
    """A draft file's text. `read_binary(data, ext)` returns a PDF's or a Word file's text (the hosted app reads them in a
    child process). Raises ValueError with a reason a person can act on."""
    from .ingest import html_text

    ext = Path(name or "").suffix.lower()
    if ext not in DRAFT_TYPES:
        raise ValueError(f"{name or 'the file'}: a draft is read from a .txt, .md, .html, .pdf or .docx file")
    if ext in (".pdf", ".docx"):
        if (ext == ".pdf" and b"%PDF-" not in data[:1024]) or (ext == ".docx" and not data.startswith(b"PK\x03\x04")):
            raise ValueError(f"{name}: not a {'PDF' if ext == '.pdf' else 'Word'} file: its contents do not begin like one")
        if read_binary is not None:
            return read_binary(data, ext)
        if ext == ".pdf":
            from .ingest import pdf_text

            return pdf_text(data)[0]
        from .office import docx_text

        try:
            return docx_text(data)[0]
        except ValueError as exc:
            raise ValueError(f"{name}: {exc}") from None
    if b"\x00" in data:
        raise ValueError(f"{name}: not a text file: it holds binary data")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{name}: not UTF-8 text") from None
    return html_text(text)[0] if ext in (".html", ".htm") else text


def _spans(text: str) -> list[tuple[int, int, str, bool]]:
    """Every quotation as (start, end, words inside the marks, is a block quote), outermost first, in the draft's order."""
    found: list[tuple[int, int, str, bool]] = []
    for m in BLOCK.finditer(text):
        inner = "\n".join(re.sub(r"^[ \t]*>[ \t]?", "", ln) for ln in m.group(0).rstrip("\n").split("\n"))
        found.append((m.start(), m.start() + len(m.group(0).rstrip("\n")), inner, True))
    for pattern in QUOTE_PATTERNS:
        for m in pattern.finditer(text):
            found.append((m.start(), m.end(), m.group(1), False))
    found.sort(key=lambda s: (s[0], -s[1]))
    out: list[tuple[int, int, str, bool]] = []
    for s in found:
        if out and s[0] < out[-1][1]:  # inside (or overlapping) one already taken: it is checked as part of that
            continue
        out.append(s)
    return out


CLOSERS = "\"”’»)"
LINE_OF_ITS_OWN = re.compile(r"^[ \t]*(?:#{1,6}[ \t]|>|[-*+][ \t]|\d+[.)][ \t]).*$", re.MULTILINE)  # heading, quote, list item


def masked(text: str) -> str:
    """The draft with each citation marker's inside blanked, so "p. 3" in [lease.pdf, p. 3] does not end a sentence."""
    return MARKER.sub(lambda m: "[" + "_" * (len(m.group(0)) - 2) + "]", text)


def _sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """The bounds of the sentence around text[start:end] in `text` (masked: see `masked`): back to the last sentence end
    (or paragraph, heading or list line), on to the next. A quotation that ends with its own full stop ends its sentence."""
    begin = 0
    for m in SENTENCE_END.finditer(text, 0, start):
        begin = m.end()
    para = text.rfind("\n\n", 0, start)
    begin = max(begin, para + 2 if para >= 0 else 0)
    for m in LINE_OF_ITS_OWN.finditer(text, 0, start):  # a heading or list line above is not part of this sentence
        if m.end() < start and not (m.start() <= start < m.end()):
            begin = max(begin, m.end() + 1)
        elif m.start() <= start <= m.end():
            begin = max(begin, m.start())
    # what follows a sentence end that is not a new sentence: closing marks and a citation marker
    lead = re.match(r"[\s" + CLOSERS + r"]*(?:\[[^\[\]\n]{1,160}\][\s]*)*", text[begin:start])
    begin += lead.end() if lead else 0
    inner = text[start:end].rstrip().rstrip(CLOSERS)
    if inner.endswith((".", "!", "?")):
        stop = end
    else:
        m = SENTENCE_END.search(text, end)
        stop = m.end() if m else len(text)
    for brk in ("\n\n",):
        nxt = text.find(brk, end)
        if 0 <= nxt < stop:
            stop = nxt
    line_end = text.find("\n", end)
    if LINE_OF_ITS_OWN.match(text, text.rfind("\n", 0, start) + 1) and 0 <= line_end < stop:
        stop = line_end  # a list item or heading ends at its line
    # closing marks and a citation marker right after the end belong to this sentence
    tail = re.match(r"[" + CLOSERS + r"]*[ \t]*(?:\[[^\[\]\n]{1,160}\][ \t]*)*[.]?", text[stop:])
    return begin, stop + (tail.end() if tail else 0)


def _resolve(label: str, documents: dict) -> Citation:
    """A marker's text as a citation of an indexed document, by file name, name without extension or title."""
    name, first, last = label.strip(), None, None
    m = PAGE.match(name)
    if m:
        name, first = m.group(1).strip(), int(m.group(2))
        last = int(m.group(3)) if m.group(3) else first
    key = name.lower().strip()
    for n, d in documents.items():
        if key in (n.lower(), Path(n).stem.lower(), Path(n).name.lower(), Path(n).with_suffix("").name.lower(), d.title.lower()):
            return Citation(n, label, first, last)
    return Citation(None, label, first, last)


def _markers(text: str, documents: dict) -> list[tuple[int, int, Citation]]:
    """The citation markers that name an indexed document, or look like a file name (an unknown document)."""
    from .ingest import DOCUMENT_TYPES

    out = []
    for m in MARKER.finditer(text):
        c = _resolve(m.group(1), documents)
        looks_like_file = bool(re.search(r"\.(?:" + "|".join(t.lstrip(".") for t in DOCUMENT_TYPES) + r"|docx|xlsx|csv)\b",
                                         m.group(1), re.IGNORECASE))
        if c.document is not None or looks_like_file:
            out.append((m.start(), m.end(), c))
    return out


def pieces_of(quote: str) -> list[str]:
    """The quotation cut at ellipses and bracketed alterations, each piece of at least two characters."""
    return [p.strip() for p in GAP.split(quote) if len(p.strip(" .,;:")) >= 2]


def check_draft(text: str, lib, min_words: int = MIN_WORDS) -> DraftReport:
    """Every quotation and every cited sentence in `text`, checked against the library's documents (library.Library)."""
    from .answer import heuristic_support
    from .store import tokens

    truncated = len(text) > MAX_DRAFT_CHARS
    text = text[:MAX_DRAFT_CHARS]
    documents = lib.documents
    markers = _markers(text, documents)
    plain = masked(text)  # for finding sentence ends
    items: list[DraftItem] = []
    skipped: list[str] = []
    quoted_sentences: set[tuple[int, int]] = set()

    def line_of(i: int) -> int:
        return text.count("\n", 0, i) + 1

    def cited_in(s0: int, s1: int) -> Citation | None:
        inside = [c for a, b, c in markers if s0 <= a and b <= s1]
        return inside[0] if inside else None

    for start, end, inner, block in _spans(text):
        quote = inner.strip()
        if len(re.findall(r"\w+", quote)) < min_words:
            skipped.append(quote)
            continue
        s0, s1 = (start, end) if block else _sentence(plain, start, end)
        if block:  # a citation marker on the line after a block quote names its source
            tail = re.match(r"\n?[ \t]*(?:\[[^\[\]\n]{1,160}\][ \t]*)+", text[end:])
            s1 = end + (tail.end() if tail else 0)
        quoted_sentences.add((s0, s1))
        item = DraftItem("quotation", quote, start, end, line_of(start), text[s0:s1].strip(), cited_in(s0, s1))
        _check_quotation(item, lib)
        items.append(item)
        if len(items) >= MAX_ITEMS:
            truncated = True
            break
    # Cited sentences without a quotation: the heuristic, against the cited document
    for a, b, c in markers:
        s0, s1 = _sentence(plain, a, b)
        if any(q0 <= a and b <= q1 for q0, q1 in quoted_sentences) or len(items) >= MAX_ITEMS:
            continue
        quoted_sentences.add((s0, s1))
        sentence = text[s0:s1].strip()
        claim = re.sub(r"\s+([.,;:!?])", r"\1", MARKER.sub("", sentence)).strip()
        item = DraftItem("cited sentence", claim, s0, s1, line_of(s0), sentence, c)
        if c.document is None:
            item.status, item.verdict = "unknown_document", f"cites {c.label}, which is not among the documents"
        else:
            words = set(tokens(claim))
            passages = [p for p in lib.store.document_passages(c.document, _viewer(documents[c.document]))
                        if _on_pages(documents[c.document], p.start, p.end, c)]
            best = max(passages, key=lambda p: (len(words & set(tokens(p.text))), -p.start), default=None)
            if best is None:
                item.status, item.verdict = "inconsistent", f"{c.label}: no text on the page cited"
            else:
                ok = heuristic_support(claim, best.text)
                overlap = len(words & set(tokens(best.text))) / max(len(words), 1)
                item.status = "consistent" if ok else "inconsistent"
                item.verdict = (f"its numbers and {overlap:.0%} of its words are in {best.section} (heuristic, not a reading)"
                                if ok else f"a number or most of its words are not in the cited document; the closest "
                                           f"passage is {best.section} ({overlap:.0%} of its words; heuristic)")
                item.check = lib.passage_json(best)
        items.append(item)
    items.sort(key=lambda i: i.start)
    return DraftReport(items, skipped, len(text), len(documents), truncated)


def _viewer(doc):
    from .access import Viewer

    return Viewer(frozenset(doc.meta.access or ()))


def _on_pages(doc, start: int, end: int, c: Citation) -> bool:
    if c.first_page is None or not doc.pages:
        return True
    first, last = doc.page_at(start), doc.page_at(max(end - 1, start))
    return any(p is not None and c.first_page <= p <= (c.last_page or c.first_page) for p in (first, last))


def _check_quotation(item: DraftItem, lib) -> None:
    """Find the quotation (each piece, in order, in one document) and set its status against any citation."""
    pieces = pieces_of(item.text) or [item.text]
    c = item.cited
    if len(pieces) == 1:
        result = lib.check(pieces[0])
        item.pieces = [result]
    else:
        item.pieces = [lib.check(p) for p in pieces]
        docs = {p.get("document") for p in item.pieces if p["found"]}
        in_order = all(a["found"] and b["found"] and a["document"] == b["document"] and a["end"] <= b["start"]
                       for a, b in zip(item.pieces, item.pieces[1:]))
        if all(p["found"] for p in item.pieces) and len(docs) == 1 and in_order:
            first, last = item.pieces[0], item.pieces[-1]
            result = {**first, "end": last["end"], "match": "with omissions" if first["match"] == "exact" else first["match"],
                      "verdict": f"found, with the omissions marked ({len(pieces)} pieces in order)"}
        else:
            missing = next((p for p in item.pieces if not p["found"]), None)
            result = missing or {**item.pieces[0], "found": False, "match": "not found",
                                 "verdict": "its pieces are not in one document in this order"}
            result = {**result, "found": False}
    item.check = result
    if not result["found"]:
        item.status, item.verdict = "not_found", result.get("verdict", "not found in the documents")
        return
    if c is not None and c.document is None:
        item.status, item.verdict = "unknown_document", (f"found in {result['title']}, but the draft cites {c.label}, which "
                                                          f"is not among the documents")
        return
    if c is not None and c.document != result["document"]:
        # It may also be in the cited document (the first match was elsewhere): look there.
        alt = _in_document(lib, item.text, c.document)
        if alt is None:
            item.status, item.verdict = "other_document", (f"found in {result['title']}, not in {lib.documents[c.document].title}, "
                                                            f"which the draft cites")
            return
        result = item.check = alt
    if c is not None and c.first_page is not None and lib.documents[result["document"]].pages:
        page = result.get("page")
        if page is None or not (c.first_page <= page <= (c.last_page or c.first_page)):
            item.status = "other_page"
            item.verdict = f"found on page {page}, not on the page cited ({c.label})"
            return
    if result.get("match") == "fuzzy":
        item.status = "close"
        item.verdict = (f"close to {result['title']} ({result.get('similarity', 0):.0f}%), but not word for word: a "
                        f"quotation should be verbatim, with changes marked by brackets or an ellipsis")
        return
    item.status, item.verdict = "found", result["verdict"]


def _in_document(lib, quote: str, document: str) -> dict[str, Any] | None:
    """The quote located in one named document, the same way the answer check does, or None."""
    from .quotes import locate

    d = lib.documents[document]
    pos, spans, how = d.body_start, [], "exact"
    for piece in pieces_of(quote) or [quote]:
        loc = locate(piece, d.text[pos:])
        if not loc.found:
            return None
        spans.append((pos + loc.start, pos + loc.end))
        how = loc.how if loc.how != "exact" else how
        pos += loc.end
    start, end = spans[0][0], spans[-1][1]
    p = next((p for p in lib.store.document_passages(document, _viewer(d)) if p.start <= start < p.end), None)
    return {"quote": quote, "found": True, "match": how if len(spans) == 1 else "with omissions",
            "verdict": f"found in {d.title}" + (f", with the omissions marked ({len(spans)} pieces in order)" if len(spans) > 1 else ""),
            "document": document, "title": d.title, "section": p.section if p else None,
            "passage_id": p.id if p else None, "page": d.page_at(start), "start": start, "end": end}


def word_diff(quote: str, closest: str) -> list[tuple[str, str]]:
    """The quote against the closest text, word by word: ("same" | "draft" | "document", words)."""
    import difflib

    a, b = quote.split(), closest.split()

    def key(w: str) -> str:  # compared without case or punctuation: "year." and "Year" are the same word
        return re.sub(r"[^\w]", "", w.lower().translate(str.maketrans("’‘", "''")))

    out: list[tuple[str, str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=[key(w) for w in a], b=[key(w) for w in b],
                                                      autojunk=False).get_opcodes():
        if op == "equal":
            out.append(("same", " ".join(b[j1:j2])))
            continue
        if i2 > i1:
            out.append(("draft", " ".join(a[i1:i2])))
        if j2 > j1:
            out.append(("document", " ".join(b[j1:j2])))
    return out
