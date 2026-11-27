"""Documents into passages: parse by heading, split by size, keep where each passage sits.

Each passage keeps the document title and its section path ("Leave policy > Sick leave >
Evidence") and its character span in the document, so gold answers stored as (document,
text) can be mapped onto whatever passages exist, at any passage size. A document's
content hash decides whether its passages need replacing.

A document can say what it is in YAML front matter, before its first heading:

    ---
    status: archived            # current (the default), draft or archived
    effective: 2024-01-01       # the date it took effect
    superseded_by: leave-policy.md
    access: [hr, directors]     # who may read it; no list means everyone
    ---

The front matter stays in the document's text, so offsets are offsets in the file, but it
is never part of a passage. Front matter that cannot be used (bad YAML, an unknown status)
keeps the document out of the index, with the reason, rather than guessing.
"""

from __future__ import annotations

import datetime
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CHARS_PER_TOKEN = 4  # for sizing passages; the embedder counts its own tokens
STATUSES = ("current", "draft", "archived")
FRONT_MATTER = re.compile(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)", re.DOTALL | re.MULTILINE)


@dataclass(frozen=True)
class DocMeta:
    """What a document declares about itself. The defaults describe a current document."""

    status: str = "current"
    effective: str | None = None  # ISO date
    superseded_by: str | None = None  # the name of the document that replaces it
    access: tuple[str, ...] | None = None  # the groups that may read it; None means everyone (see access.py)

    @property
    def outdated(self) -> bool:
        """Not the version to answer from by default: a draft, an archived document, or one replaced by another."""
        return self.status != "current" or self.superseded_by is not None

    @property
    def label(self) -> str:
        return self.status if self.status != "current" else ("superseded" if self.superseded_by else "current")


def parse_meta(data: dict[str, Any]) -> DocMeta:
    status = str(data.get("status") or "current").strip().lower()
    if status not in STATUSES:
        raise ValueError(f"status is {status!r}; it must be current, draft or archived")
    effective = data.get("effective")
    if isinstance(effective, datetime.datetime):
        effective = effective.date()
    if effective is not None and not isinstance(effective, datetime.date):
        try:
            effective = datetime.date.fromisoformat(str(effective).strip())
        except ValueError:
            raise ValueError(f"effective is {effective!r}; write it as a date, YYYY-MM-DD") from None
    by = data.get("superseded_by")
    access = data.get("access")
    if isinstance(access, str):
        access = [access]
    if access is not None and not (isinstance(access, list) and all(isinstance(g, str) and g.strip() for g in access)):
        raise ValueError("access must be a list of group names, such as [hr, directors]")
    return DocMeta(status, effective.isoformat() if effective else None, str(by).strip() if by else None,
                   tuple(g.strip() for g in access) if access is not None else None)


def front_matter(text: str) -> tuple[DocMeta, int]:
    """The document's declared metadata and where its body starts. Raises ValueError if the front matter cannot be used."""
    m = FRONT_MATTER.match(text)
    if not m:
        return DocMeta(), 0
    try:
        data = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"its front matter is not valid YAML ({str(exc).splitlines()[0]})") from None
    if not isinstance(data, dict):
        raise ValueError("its front matter is not a list of key: value lines")
    return parse_meta(data), m.end()


@dataclass
class Document:
    name: str
    title: str
    text: str
    hash: str
    meta: DocMeta = field(default_factory=DocMeta)
    body_start: int = 0  # where the text after any front matter begins


@dataclass
class Passage:
    id: str  # document name + start offset: stable for one document version and one splitting
    document: str
    title: str
    section: str  # "Title > Section > Subsection"
    text: str
    start: int  # character offsets in the document
    end: int
    meta: DocMeta = field(default_factory=DocMeta)  # the document's, carried on every passage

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
        try:
            meta, body = front_matter(text)
        except ValueError as exc:
            failed.append((path.name, f"was not indexed because {exc}"))
            continue
        if not text[body:].strip():
            failed.append((path.name, "is empty"))
            continue
        m = re.compile(r"^#\s+(.+)$", re.MULTILINE).search(text, body)
        docs.append(Document(path.name, m.group(1).strip() if m else path.stem, text, hashlib.sha256(text.encode()).hexdigest()[:16],
                             meta, body))
    return docs, failed


HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)


def split(doc: Document, size_tokens: int = 350, overlap_tokens: int = 40) -> list[Passage]:
    """Split at headings first; a section longer than the size is cut further at paragraph or sentence ends."""
    size, overlap = size_tokens * CHARS_PER_TOKEN, overlap_tokens * CHARS_PER_TOKEN
    heads = [(m.start(), m.end(), len(m.group(1)), m.group(2)) for m in HEADING.finditer(doc.text, doc.body_start)]
    sections: list[tuple[str, int, int]] = []
    path: list[str] = []
    for i, (h_start, h_end, level, name) in enumerate(heads):
        path = path[: level - 1] + [name]
        body_start = h_end
        body_end = heads[i + 1][0] if i + 1 < len(heads) else len(doc.text)
        if doc.text[body_start:body_end].strip():
            sections.append((" > ".join(path), body_start, body_end))
    if not heads:
        sections.append((doc.title, doc.body_start, len(doc.text)))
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
                out.append(Passage(f"{doc.name}:{s}", doc.name, doc.title, section, text, s, s + len(text), doc.meta))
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
