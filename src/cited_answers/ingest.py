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

A PDF's text is extracted with pypdf, page by page, and each page becomes a section ("Fire
safety handbook > Page 2"), so a clipping can say which page it came from. Offsets are offsets
in the extracted text. A PDF cannot hold front matter, so its status and access can sit in a
file beside it, `handbook.pdf.yaml`, with the same keys. A PDF with no text that can be
extracted (a scan) is not indexed, with that reason.

An HTML page's text is taken with the standard library's parser: its headings become `#`
headings, so it is split by section like Markdown, and scripts, styles and the page's head are
left out. Nothing it links to is fetched. Offsets are offsets in that text, which the reader shows.
"""

from __future__ import annotations

import datetime
import hashlib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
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
    pages: list[tuple[int, int, int]] = field(default_factory=list)  # for a PDF: (page number, start, end) of each page with text
    file_sha256: str = ""  # the SHA-256 of the file's bytes, as received (a receipt names a document by it)
    extracted_with: str = ""  # how its text was taken from the file; offsets are offsets in that text

    def __post_init__(self) -> None:
        if not self.file_sha256:  # a document made from text: the text, as UTF-8, is the file
            self.file_sha256 = hashlib.sha256(self.text.encode("utf-8")).hexdigest()
        if not self.extracted_with:
            self.extracted_with = "pypdf" if self.pages else "UTF-8 text"

    @property
    def text_sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    def page_at(self, offset: int) -> int | None:
        """The PDF page an offset in the text falls on; None for a text document."""
        return next((n for n, start, end in self.pages if start <= offset < end), None)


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


DOCUMENT_TYPES = (".md", ".txt", ".pdf", ".html", ".htm", ".docx", ".xlsx", ".csv")
HTML_TYPES = (".html", ".htm")
OFFICE_TYPES = (".docx", ".xlsx", ".csv")  # read by office.py: tables kept as `| a | b |` rows
NO_TEXT = ("has no text that can be extracted: it may be a scan or a picture of text. Run it through OCR (for example "
           "ocrmypdf) and add the result")


def pdf_text(data: bytes, max_pages: int | None = None, max_chars: int | None = None
             ) -> tuple[str, list[tuple[int, int, int]], str | None]:
    """A PDF's text, its pages' spans in that text and its title. Raises ValueError with a reason a person can act on.

    `max_pages` and `max_chars` refuse a PDF with more pages, or more text, than that (the hosted app's limits)."""
    import io

    from pypdf import PdfReader
    from pypdf.errors import LimitReachedError, PyPdfError

    texts: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("is protected by a password; save an unprotected copy and add that")
        if max_pages is not None and len(reader.pages) > max_pages:
            raise ValueError(f"has {len(reader.pages)} pages; up to {max_pages} are read here")
        total = 0
        for page in reader.pages:
            texts.append((page.extract_text() or "").strip())
            total += len(texts[-1])
            if max_chars is not None and total > max_chars:
                raise ValueError(f"holds more than {max_chars:,} characters of text, more than is indexed here")
        title = str((reader.metadata or {}).get("/Title") or "").strip() or None
    except ValueError:
        raise
    except LimitReachedError:
        raise ValueError("expands to more data than is read here (it may be built to exhaust a reader)") from None
    except (PyPdfError, OSError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"could not be read as a PDF ({type(exc).__name__}: {str(exc)[:120]})") from None
    parts, pages, pos = [], [], 0
    for number, text in enumerate(texts, 1):
        if not text:
            continue
        if parts:
            parts.append("\n\n")
            pos += 2
        parts.append(text)
        pages.append((number, pos, pos + len(text)))
        pos += len(text)
    if not pages:
        raise ValueError(NO_TEXT)
    return "".join(parts), pages, title


def pdf_extractor() -> str:
    """How a PDF's text is taken, with the version: a receipt records it, since offsets depend on it."""
    from importlib.metadata import version

    return f"pypdf {version('pypdf')}"


def sidecar(path: Path, data: bytes) -> tuple[DocMeta, str]:
    """The metadata in a file beside a document that cannot hold front matter (`handbook.pdf.yaml`), and the hash that
    decides whether the document needs indexing again (the file's and the sidecar's)."""
    side = path.with_name(path.name + ".yaml")
    meta, digest = DocMeta(), hashlib.sha256(data)
    if side.exists():
        raw = side.read_bytes()
        digest.update(raw)
        try:
            loaded = yaml.safe_load(raw) or {}
        except yaml.YAMLError as exc:
            raise ValueError(f"its {side.name} is not valid YAML ({str(exc).splitlines()[0]})") from None
        if not isinstance(loaded, dict):
            raise ValueError(f"its {side.name} is not a list of key: value lines")
        meta = parse_meta(loaded)
    return meta, digest.hexdigest()[:16]


def read_pdf(path: Path) -> Document:
    data = path.read_bytes()
    text, pages, title = pdf_text(data)
    meta, digest = sidecar(path, data)
    return Document(path.name, title or path.stem, text, digest, meta, 0, pages, hashlib.sha256(data).hexdigest(),
                    pdf_extractor())


def office_document(name: str, data: bytes, meta: DocMeta | None = None, max_chars: int | None = None,
                    digest: str | None = None, extracted: tuple[str, str | None, str] | None = None) -> Document:
    """A Word, Excel or CSV file as a document (office.py), hashed on the file's bytes. `extracted` is (text, title, how)
    when the text was already taken out, as the hosted app does in a child process."""
    from .office import office_text

    text, title, how = extracted or office_text(name, data, max_chars)
    sha = hashlib.sha256(data).hexdigest()
    return Document(name, title or Path(name).stem, text, digest or sha[:16], meta or DocMeta(), 0, [], sha, how)


def text_document(name: str, text: str) -> Document:
    """A Markdown or plain-text document, with its front matter read. Raises ValueError with the reason it cannot be used."""
    try:
        meta, body = front_matter(text)
    except ValueError as exc:
        raise ValueError(f"was not indexed because {exc}") from None
    if not text[body:].strip():
        raise ValueError("is empty")
    m = re.compile(r"^#\s+(.+)$", re.MULTILINE).search(text, body)
    return Document(name, m.group(1).strip() if m else Path(name).stem, text, hashlib.sha256(text.encode()).hexdigest()[:16], meta, body)


def pdf_document(name: str, data: bytes, text: str, pages: list[tuple[int, int, int]], title: str | None,
                 meta: DocMeta | None = None) -> Document:
    """A PDF's extracted text as a document, hashed on the file's bytes."""
    return Document(name, title or Path(name).stem, text, hashlib.sha256(data).hexdigest()[:16], meta or DocMeta(), 0, pages,
                    hashlib.sha256(data).hexdigest(), pdf_extractor())


BLOCKS = {"address", "article", "aside", "blockquote", "dd", "details", "div", "dl", "dt", "figcaption", "figure", "footer",
          "form", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "summary", "table", "td", "th", "tr", "ul"}
SKIPPED = {"head", "script", "style", "noscript", "template", "svg", "math", "iframe", "object", "canvas", "select", "button"}


class _HTMLText(HTMLParser):
    """Collects an HTML page's text as blocks: headings as `#` lines, list items as `- ` lines, the rest as paragraphs."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self.current: list[str] = []
        self.prefix = ""
        self.skip = 0
        self.in_title = False
        self.title: list[str] = []
        self.h1: str | None = None

    def flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.current)).strip()
        if text:
            self.blocks.append(self.prefix + text)
            if self.prefix == "# " and self.h1 is None:
                self.h1 = text
        self.current, self.prefix = [], ""

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "title":
            self.in_title = True
        if tag in SKIPPED:
            self.skip += 1
            return
        if self.skip:
            return
        if re.fullmatch(r"h[1-6]", tag):
            self.flush()
            self.prefix = "#" * int(tag[1]) + " "
        elif tag in BLOCKS:
            self.flush()
            if tag == "li":
                self.prefix = "- "
        elif tag == "br":
            self.current.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        if tag in SKIPPED:
            self.skip = max(self.skip - 1, 0)
            return
        if not self.skip and (re.fullmatch(r"h[1-6]", tag) or tag in BLOCKS):
            self.flush()

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title.append(data)
        elif not self.skip:
            self.current.append(data)


def html_text(markup: str) -> tuple[str, str | None]:
    """An HTML page's text, with its headings as `#` lines, and its title (the <title>, else the first <h1>)."""
    p = _HTMLText()
    p.feed(markup)
    p.close()
    p.flush()
    title = re.sub(r"\s+", " ", "".join(p.title)).strip() or p.h1
    return "\n\n".join(p.blocks) + "\n", title


def html_document(name: str, markup: str) -> Document:
    """An HTML page as a document: its text (html_text), split at its headings like Markdown."""
    text, title = html_text(markup)
    if not text.strip():
        raise ValueError("has no text to index")
    return Document(name, title or Path(name).stem, text, hashlib.sha256(markup.encode()).hexdigest()[:16],
                    file_sha256=hashlib.sha256(markup.encode("utf-8")).hexdigest(), extracted_with="HTML text (html.parser)")


def read_document(path: Path, name: str | None = None) -> Document:
    """One file as a document, named `name` (default: the file's name). Raises ValueError with the reason it cannot be used."""
    name = name or path.name
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            doc = read_pdf(path)
            doc.name = name
            return doc
        if ext in OFFICE_TYPES:
            data = path.read_bytes()
            meta, digest = sidecar(path, data)
            return office_document(name, data, meta, digest=digest)
        data = path.read_bytes()
        text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")  # as read_text's universal newlines
    except (UnicodeDecodeError, OSError) as exc:
        raise ValueError(f"could not be read: {exc}") from None
    doc = html_document(name, text) if ext in HTML_TYPES else text_document(name, text)
    doc.file_sha256 = hashlib.sha256(data).hexdigest()
    return doc


def read_documents(folder: str | Path) -> tuple[list[Document], list[tuple[str, str]]]:
    """Every .md, .txt, .html and .pdf file in the folder. Returns the documents and the ones that failed, with why."""
    docs, failed = [], []
    for path in sorted(Path(folder).glob("*")):
        if path.suffix.lower() not in DOCUMENT_TYPES:
            continue
        try:
            docs.append(read_document(path))
        except ValueError as exc:
            failed.append((path.name, str(exc)))
    return docs, failed


HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)


def split(doc: Document, size_tokens: int = 350, overlap_tokens: int = 40) -> list[Passage]:
    """Split at headings first; a section longer than the size is cut further at paragraph or sentence ends."""
    size, overlap = size_tokens * CHARS_PER_TOKEN, overlap_tokens * CHARS_PER_TOKEN
    # A PDF has no headings to split at: each page is a section, so every passage sits on one page.
    heads = [] if doc.pages else [(m.start(), m.end(), len(m.group(1)), m.group(2)) for m in HEADING.finditer(doc.text, doc.body_start)]
    sections: list[tuple[str, int, int]] = [(f"{doc.title} > Page {n}", start, end) for n, start, end in doc.pages]
    path: list[str] = []
    for i, (h_start, h_end, level, name) in enumerate(heads):
        path = path[: level - 1] + [name]
        body_start = h_end
        body_end = heads[i + 1][0] if i + 1 < len(heads) else len(doc.text)
        if doc.text[body_start:body_end].strip():
            sections.append((" > ".join(path), body_start, body_end))
    if not heads and not doc.pages:
        sections.append((doc.title, doc.body_start, len(doc.text)))
    out: list[Passage] = []
    for section, start, end in sections:
        while start < end and doc.text[start].isspace():
            start += 1
        tables = [(start + m.start(), start + m.end(0) - (1 if m.group(0).endswith("\n") else 0), m.group(1))
                  for m in TABLE.finditer(doc.text[start:end])]

        def table_at(i: int):  # the table that offset i falls strictly inside, if any
            return next((t for t in tables if t[0] < i < t[1]), None)

        pos = start
        while pos < end:
            stop = min(pos + size, end)
            t = table_at(stop) if stop < end else None
            if t is not None:  # never cut a table if it can be kept whole; else cut between its rows
                if t[0] > pos + size // 3:
                    stop = t[0]
                elif t[1] - pos <= size * TABLE_FACTOR:
                    stop = t[1]
                else:
                    row = doc.text.rfind("\n", pos, stop)
                    stop = row + 1 if row > pos else doc.text.find("\n", stop, t[1]) + 1 or t[1]
            elif stop < end:  # end on a paragraph, then a sentence, then a word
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
                inside = table_at(s)
                where = f"{section} (table continued; columns: {inside[2].strip()})" if inside else section
                out.append(Passage(f"{doc.name}:{s}", doc.name, doc.title, where, text, s, s + len(text), doc.meta))
            if stop >= end:
                break
            pos = max(stop - overlap, pos + 1)
            if any(t[0] < pos < t[1] or t[0] < stop < t[1] for t in tables):
                pos = stop  # no overlap into or within a table: the next passage starts on a row
            while pos < stop and not doc.text[pos - 1].isspace():  # start the overlap on a word
                pos += 1
    return out


TABLE = re.compile(r"^\|(.*)\|[ \t]*(?:\n\|.*\|[ \t]*)*(?:\n|$)", re.MULTILINE)  # rows of `| a | b |`, the first kept
TABLE_FACTOR = 3  # a table up to three passages long is kept whole in one


def locate(doc_text: str, quote: str) -> tuple[int, int] | None:
    """Where an exact gold text sits in its document."""
    i = doc_text.find(quote)
    return None if i < 0 else (i, i + len(quote))
