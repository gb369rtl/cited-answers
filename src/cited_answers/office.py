"""Word (.docx), Excel (.xlsx) and CSV files as text that keeps their structure: headings as `#` lines, paragraphs, list
items as `- ` lines, and every table as one block of rows, `| cell | cell |`, one row per line.

That text is what is indexed, quoted and shown, so offsets are offsets in it. Splitting keeps a table whole in one
passage when it fits (ingest.split), so a row is never cut from its header; a table too long for one passage is cut
between rows, and each later piece names the columns in its section.

A .docx is read with the standard library's zip reader and defusedxml (no entity expansion), after checking how much it
unpacks to: Word's body in order, paragraphs and tables, with headings from their styles (Heading 1-6, Title) and the
title from the file's properties. Tracked deletions, comments, headers and footers are left out. An .xlsx is read with
openpyxl (read-only, formulas as their saved values, never run), one `#` heading per sheet. A CSV's delimiter is
detected (comma, semicolon or tab).
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_UNZIPPED = 60_000_000
MAX_ENTRIES = 5000


class TooMuchText(ValueError):
    pass


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("|", "/")).strip()


def table_lines(rows: list[list[str]]) -> list[str]:
    """Rows as `| a | b |` lines, padded to the widest row; empty rows dropped."""
    rows = [[_cell(c) for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    while width > 1 and all(len(r) < width or not r[width - 1] for r in rows):  # trailing empty columns
        width -= 1
    return ["| " + " | ".join((r + [""] * width)[:width]) + " |" for r in rows]


class _Text:
    """Text built block by block, refusing more than `max_chars`."""

    def __init__(self, max_chars: int | None):
        self.blocks: list[str] = []
        self.n = 0
        self.max = max_chars

    def add(self, block: str) -> None:
        if not block.strip():
            return
        self.n += len(block) + 2
        if self.max is not None and self.n > self.max:
            raise TooMuchText(f"holds more than {self.max:,} characters of text, more than is indexed here")
        self.blocks.append(block)

    def text(self) -> str:
        return "\n\n".join(self.blocks) + "\n"


def _zip(data: bytes, required: str, what: str) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError(f"is not a {what} file (it is not a zip archive)") from None
    infos = z.infolist()
    if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_UNZIPPED:
        raise ValueError("unpacks to more than this server reads (it may be built to exhaust a reader)")
    if required not in z.namelist():
        raise ValueError(f"is not a {what} file (it has no {required})")
    return z


def _xml(z: zipfile.ZipFile, name: str):
    from defusedxml import ElementTree

    try:
        return ElementTree.fromstring(z.read(name))
    except Exception as exc:  # noqa: BLE001 - defusedxml refuses entities; a malformed part is a reason, not a crash
        raise ValueError(f"could not be read ({name}: {type(exc).__name__})") from None


def _para_text(p) -> str:
    out = []
    for node in p.iter():
        tag = node.tag
        if tag == W + "t" and node.text:
            out.append(node.text)
        elif tag in (W + "tab", W + "br", W + "cr"):
            out.append(" ")
        elif tag == W + "noBreakHyphen":
            out.append("-")
    return re.sub(r"[ \t]+", " ", "".join(out)).strip()


def _heading_level(p) -> int:
    ppr = p.find(W + "pPr")
    if ppr is None:
        return 0
    style = ppr.find(W + "pStyle")
    name = (style.get(W + "val") or "") if style is not None else ""
    if name.lower() == "title":
        return 1
    m = re.fullmatch(r"(?i)heading\s*([1-6])", name)
    if m:
        return int(m.group(1))
    outline = ppr.find(W + "outlineLvl")
    if outline is not None and (outline.get(W + "val") or "").isdigit() and int(outline.get(W + "val")) < 6:
        return int(outline.get(W + "val")) + 1
    return 0


def _is_list(p) -> bool:
    ppr = p.find(W + "pPr")
    return ppr is not None and (ppr.find(W + "numPr") is not None or
                                (ppr.find(W + "pStyle") is not None and "list" in (ppr.find(W + "pStyle").get(W + "val") or "").lower()))


def docx_text(data: bytes, max_chars: int | None = None) -> tuple[str, str | None]:
    """A Word document's text (see the module's docstring) and its title."""
    z = _zip(data, "word/document.xml", "Word (.docx)")
    root = _xml(z, "word/document.xml")
    body = root.find(W + "body")
    if body is None:
        raise ValueError("has no body text")
    out = _Text(max_chars)
    first_heading = None

    def walk(container) -> None:
        nonlocal first_heading
        for child in container:
            if child.tag == W + "p":
                text = _para_text(child)
                if not text:
                    continue
                level = _heading_level(child)
                if level:
                    first_heading = first_heading or text
                    out.add("#" * level + " " + text)
                else:
                    out.add(("- " if _is_list(child) else "") + text)
            elif child.tag == W + "tbl":
                rows = [[" ".join(_para_text(p) for p in tc.iter(W + "p")) for tc in tr.findall(W + "tc")]
                        for tr in child.findall(W + "tr")]
                out.add("\n".join(table_lines(rows)))
            elif child.tag == W + "sdt":
                content = child.find(W + "sdtContent")
                if content is not None:
                    walk(content)

    walk(body)
    title = None
    if "docProps/core.xml" in z.namelist():
        core = _xml(z, "docProps/core.xml")
        t = core.find("{http://purl.org/dc/elements/1.1/}title")
        title = (t.text or "").strip() if t is not None else None
    if not out.blocks:
        raise ValueError("has no text to index")
    return out.text(), title or first_heading


def _value(v) -> str:
    import datetime

    if v is None:
        return ""
    if isinstance(v, datetime.datetime):
        return v.date().isoformat() if v.time() == datetime.time() else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def xlsx_text(data: bytes, max_chars: int | None = None) -> tuple[str, str | None]:
    """An Excel workbook's text: each sheet with rows, as a `#` heading and one table. Formulas give their saved values."""
    z = _zip(data, "xl/workbook.xml", "Excel (.xlsx)")
    z.close()
    from openpyxl import load_workbook

    out = _Text(max_chars)
    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"could not be read as a workbook ({type(exc).__name__})") from None
    try:
        title = (wb.properties.title or "").strip() or None
        for ws in wb.worksheets:
            rows, n = [], 0
            for r in ws.iter_rows(values_only=True):
                cells = [_value(v) for v in r]
                if any(c.strip() for c in cells):
                    rows.append(cells)
                    n += sum(len(c) + 3 for c in cells)
                    if max_chars is not None and out.n + n > max_chars:
                        raise TooMuchText(f"holds more than {max_chars:,} characters of text, more than is indexed here")
            lines = table_lines(rows)
            if lines:
                out.add(f"# {ws.title}")
                out.add("\n".join(lines))
    finally:
        wb.close()
    if not out.blocks:
        raise ValueError("has no cells with text")
    return out.text(), title


def csv_text(data: bytes, max_chars: int | None = None, name: str = "") -> tuple[str, str | None]:
    """A CSV file as one table."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("is not UTF-8 text; save it as CSV UTF-8") from None
    if "\x00" in text:
        raise ValueError("is not a text file: it holds binary data")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    lines = table_lines(list(csv.reader(io.StringIO(text), dialect)))
    if not lines:
        raise ValueError("has no rows")
    title = Path(name).stem.replace("-", " ").replace("_", " ").strip() or None
    out = _Text(max_chars)
    out.add(f"# {title}" if title else "")
    out.add("\n".join(lines))
    return out.text(), title


READERS = {".docx": ("Word text (cited-answers office.py, defusedxml)", docx_text),
           ".xlsx": ("Excel cells (openpyxl, saved values)", xlsx_text),
           ".csv": ("CSV rows (csv)", csv_text)}


def office_text(name: str, data: bytes, max_chars: int | None = None) -> tuple[str, str | None, str]:
    """(text, title, how it was extracted) for a .docx, .xlsx or .csv file. Raises ValueError with a reason."""
    ext = Path(name).suffix.lower()
    how, reader = READERS[ext]
    text, title = reader(data, max_chars, name) if ext == ".csv" else reader(data, max_chars)
    return text, title, how
