"""Documents into passages: parse by heading, split by size, keep where each passage sits.

Each passage keeps the document title and its section path ("Leave policy > Sick leave >
Evidence") and its character span in the document, so gold answers stored as (document,
text) can be mapped onto whatever passages exist, at any passage size. A document's
content hash decides whether its passages need replacing.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

CHARS_PER_TOKEN = 4  # for sizing passages; the embedder counts its own tokens


@dataclass
class Document:
    name: str
    title: str
    text: str
    hash: str


@dataclass
class Passage:
    id: str  # document name + start offset: stable for one document version and one splitting
    document: str
    title: str
    section: str  # "Title > Section > Subsection"
    text: str
    start: int  # character offsets in the document
    end: int

    @property
    def indexed_text(self) -> str:
        """What is embedded and searched: where the passage sits, then what it says."""
        return f"{self.section}\n\n{self.text}"


def read_documents(folder: str | Path) -> tuple[list[Document], list[tuple[str, str]]]:
    """Every .md and .txt file in the folder. Returns the documents and the ones that failed, with why."""
    docs, failed = [], []
    for path in sorted(Path(folder).glob("*")):
        if path.suffix.lower() not in (".md", ".txt"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError) as exc:
            failed.append((path.name, f"could not be read: {exc}"))
            continue
        if not text.strip():
            failed.append((path.name, "is empty"))
            continue
        m = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
        docs.append(Document(path.name, m.group(1).strip() if m else path.stem, text, hashlib.sha256(text.encode()).hexdigest()[:16]))
    return docs, failed


HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)


def split(doc: Document, size_tokens: int = 350, overlap_tokens: int = 40) -> list[Passage]:
    """Split at headings first; a section longer than the size is cut further at paragraph or sentence ends."""
    size, overlap = size_tokens * CHARS_PER_TOKEN, overlap_tokens * CHARS_PER_TOKEN
    heads = [(m.start(), m.end(), len(m.group(1)), m.group(2)) for m in HEADING.finditer(doc.text)]
    sections: list[tuple[str, int, int]] = []
    path: list[str] = []
    for i, (h_start, h_end, level, name) in enumerate(heads):
        path = path[: level - 1] + [name]
        body_start = h_end
        body_end = heads[i + 1][0] if i + 1 < len(heads) else len(doc.text)
        if doc.text[body_start:body_end].strip():
            sections.append((" > ".join(path), body_start, body_end))
    if not heads:
        sections.append((doc.title, 0, len(doc.text)))
    out: list[Passage] = []
    for section, start, end in sections:
        while start < end and doc.text[start].isspace():
            start += 1
        pos = start
        while pos < end:
            stop = min(pos + size, end)
            if stop < end:  # end on a paragraph, then a sentence, then a word
                window = doc.text[pos:stop]
                for sep in ("\n\n", ". ", " "):
                    cut = window.rfind(sep)
                    if cut > size // 3:
                        stop = pos + cut + len(sep)
                        break
            text = doc.text[pos:stop].strip()
            if text:
                lead = len(doc.text[pos:stop]) - len(doc.text[pos:stop].lstrip())
                s = pos + lead
                out.append(Passage(f"{doc.name}:{s}", doc.name, doc.title, section, text, s, s + len(text)))
            if stop >= end:
                break
            pos = max(stop - overlap, pos + 1)
            while pos < stop and not doc.text[pos - 1].isspace():  # start the overlap on a word
                pos += 1
    return out


def locate(doc_text: str, quote: str) -> tuple[int, int] | None:
    """Where an exact gold text sits in its document."""
    i = doc_text.find(quote)
    return None if i < 0 else (i, i + len(quote))
