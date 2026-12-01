"""Questionnaire mode: a spreadsheet of questions in, a spreadsheet of checked answers out.

Security questionnaires, RFPs and due-diligence lists are long tables of questions answered from a company's own
documents, and the vendors that sell this preach "no source, no claim". Here every row is answered by the same
pipeline as one question: each sentence quotes its passage, the quote is found in code, its support is checked, and a
question the documents do not cover is a "not covered" row, never a guess.

Input: a CSV or XLSX file (its first sheet). The questions are in the column headed "Question" (or "Questions", "Q",
"Query", "Prompt"); failing that, the first column whose cells are mostly text. Other columns are kept as they are.

Output, beside the input's columns: Answer, Covered (yes / no), Quotes (each “quote” with its document, section and
page), Documents, Pages, Match (how each quote was found), Support, Removed (sentences the checks removed, and why) and
Cost. An XLSX output also has a "Quotes" sheet (one row per sentence, with offsets) and an "About" sheet (who answered,
the documents with their SHA-256, totals). Any cell that would start with =, +, -, @ or a control character is
prefixed with an apostrophe, so a quote from a document can never run as a formula in the reader's spreadsheet.
"""

from __future__ import annotations

import csv
import datetime
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

QUESTION_HEADERS = ("question", "questions", "q", "query", "prompt", "requirement")
NEW_COLUMNS = ["Answer", "Covered", "Quotes", "Documents", "Pages", "Match", "Support", "Removed", "Cost (USD)"]
MAX_QUESTION_CHARS = 2000
MAX_CELL_CHARS = 32_000  # Excel holds up to 32,767 characters in a cell


class QuestionnaireError(ValueError):
    """The file cannot be used as a questionnaire; the message says why, for a person."""


@dataclass
class Questions:
    columns: list[str]
    rows: list[list[str]]
    question_col: int
    kind: str  # csv | xlsx
    skipped_blank: int = 0

    @property
    def questions(self) -> list[str]:
        return [r[self.question_col].strip() for r in self.rows]


def safe_cell(value: Any) -> Any:
    """A value for a spreadsheet cell that cannot be read as a formula (CSV and formula injection)."""
    if not isinstance(value, str):
        return value
    value = value[:MAX_CELL_CHARS]
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r", "\n") else value


def _pick_column(columns: list[str], rows: list[list[str]]) -> int:
    for i, c in enumerate(columns):
        if c.strip().lower().rstrip(":?") in QUESTION_HEADERS:
            return i
    best, best_score = 0, -1.0
    for i in range(len(columns)):
        cells = [r[i] for r in rows if i < len(r) and r[i].strip()]
        texty = sum(1 for c in cells if re.search(r"[A-Za-z].*\s.*[A-Za-z]", c)) / max(len(cells), 1)
        if texty > best_score:
            best, best_score = i, texty
    return best


def _table(columns: list[str], body: list[list[str]], kind: str, max_rows: int) -> Questions:
    width = max([len(columns)] + [len(r) for r in body]) if body or columns else 0
    if width == 0:
        raise QuestionnaireError("the file holds no rows")
    columns = [c.strip() or f"Column {i + 1}" for i, c in enumerate(columns + [""] * (width - len(columns)))]
    body = [r + [""] * (width - len(r)) for r in body]
    col = _pick_column(columns, body)
    kept = [r for r in body if r[col].strip()]
    if not kept:
        raise QuestionnaireError(f"no questions were found in the column “{columns[col]}”")
    if len(kept) > max_rows:
        raise QuestionnaireError(f"it has {len(kept)} questions; up to {max_rows} are answered here")
    too_long = [i for i, r in enumerate(kept, 2) if len(r[col]) > MAX_QUESTION_CHARS]
    if too_long:
        raise QuestionnaireError(f"the question in row {too_long[0]} is longer than {MAX_QUESTION_CHARS} characters")
    return Questions(columns, kept, col, kind, len(body) - len(kept))


def read_csv(data: bytes, max_rows: int) -> Questions:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise QuestionnaireError("the CSV is not UTF-8 text; save it as CSV UTF-8") from None
    if "\x00" in text:
        raise QuestionnaireError("the CSV holds binary data")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        raise QuestionnaireError("the file holds no rows")
    head, body = rows[0], rows[1:]
    if not any(h.strip().lower().rstrip(":?") in QUESTION_HEADERS for h in head) and len(rows) == 1:
        body = rows  # one line, no header: that line is the question
        head = ["Question"]
    elif not any(h.strip().lower().rstrip(":?") in QUESTION_HEADERS for h in head) and _looks_like_question(head):
        head, body = [f"Column {i + 1}" for i in range(len(head))], rows
    return _table(head, body, "csv", max_rows)


def _looks_like_question(row: list[str]) -> bool:
    return any(c.strip().endswith("?") or len(c.split()) > 6 for c in row)


MAX_XLSX_UNZIPPED = 30_000_000


def read_xlsx(data: bytes, max_rows: int) -> Questions:
    """The first sheet of an XLSX file. Its size unpacked is checked before it is read (a zip bomb is refused), and the
    XML is parsed with defusedxml (no entity expansion); formulas are read as their saved values, never run."""
    import zipfile

    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        if sum(i.file_size for i in z.infolist()) > MAX_XLSX_UNZIPPED or len(z.infolist()) > 2000:
            raise QuestionnaireError("it unpacks to more than this server reads (it may be built to exhaust a reader)")
        if "xl/workbook.xml" not in z.namelist():
            raise QuestionnaireError("it is not an Excel workbook (.xlsx)")
    except zipfile.BadZipFile:
        raise QuestionnaireError("it is not an Excel workbook (.xlsx): save it as .xlsx or CSV") from None
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = []
        for r in ws.iter_rows(values_only=True):
            cells = ["" if v is None else str(v).strip() for v in r]
            if any(cells):
                rows.append(cells)
            if len(rows) > max_rows * 4 + 50:
                break
        wb.close()
    except QuestionnaireError:
        raise
    except Exception as exc:  # noqa: BLE001 - openpyxl raises many kinds; a person gets one sentence
        raise QuestionnaireError(f"the workbook could not be read ({type(exc).__name__})") from None
    if not rows:
        raise QuestionnaireError("its first sheet holds no rows")
    head, body = rows[0], rows[1:]
    if not any(h.strip().lower().rstrip(":?") in QUESTION_HEADERS for h in head) and (_looks_like_question(head) or not body):
        head, body = [f"Column {i + 1}" for i in range(len(head))], rows
    return _table(head, body, "xlsx", max_rows)


def read_questions(name: str, data: bytes, max_rows: int = 500) -> Questions:
    ext = Path(name or "").suffix.lower()
    if ext in (".csv", ".tsv", ".txt"):
        return read_csv(data, max_rows)
    if ext == ".xlsx":
        return read_xlsx(data, max_rows)
    raise QuestionnaireError("questions are read from a .csv or .xlsx file")


# ---- answering ----


@dataclass
class Row:
    question: str
    outcome: str
    answer: str = ""
    quotes: list[dict[str, Any]] = field(default_factory=list)  # one per sentence shown
    removed: list[str] = field(default_factory=list)
    cost_usd: float | None = 0.0
    error: str = ""
    heuristic: bool = False  # support was checked by the heuristic stand-in, not a judge model

    def cells(self) -> list[Any]:
        if self.error:
            return [f"Not answered: {self.error}", "", "", "", "", "", "", "", ""]
        covered = self.outcome == "answered"
        quoted = "\n".join(f"“{q['quote']}” — {q['title']} › {q['section_short']}"
                           + (f", page {q['page']}" if q["page"] else "") for q in self.quotes)
        docs = "\n".join(dict.fromkeys(q["document"] for q in self.quotes))
        pages = "\n".join(dict.fromkeys(f"{q['document']}: {q['page']}" for q in self.quotes if q["page"]))
        match = "\n".join(q["match"] for q in self.quotes)
        tag = " (heuristic)" if self.heuristic else ""
        support = "\n".join(("supported" if q["supported"] else "not judged" if q["supported"] is None else "NOT supported") + tag
                            for q in self.quotes)
        answer = self.answer if covered else (
            "Not covered by the documents." + {"refusal": " (the model declined)", "cut_off": " (the answer was cut off)",
                                               "parse_error": " (the answer could not be read)"}.get(self.outcome, ""))
        return [answer, "yes" if covered else "no", quoted, docs, pages, match, support, "\n".join(self.removed),
                round(self.cost_usd, 6) if self.cost_usd is not None else "local"]


def row_of(reply, store, documents: dict, cost_usd: float | None, heuristic: bool = False) -> Row:
    a = reply.answer
    quotes = []
    for s in a.sentences:
        p = store.passage(s.passage_id)
        d = documents.get(p.document)
        start, end = p.start + s.located.start, p.start + s.located.end
        quotes.append({"sentence": s.text, "quote": s.quote, "document": p.document, "title": p.title,
                       "section": p.section, "section_short": p.section.split(" > ", 1)[-1],
                       "page": d.page_at(start) if d else None, "start": start, "end": end, "match": s.located.how,
                       "supported": s.supported, "status": p.meta.label})
    removed = ([f"{s.text} (its quote was not found in the passage it named)" for s in a.dropped]
               + [f"{s.text} (its quote does not say what it claims)" for s in a.unsupported])
    return Row(reply.question, a.outcome, " ".join(s.text for s in a.sentences), quotes, removed, cost_usd, heuristic=heuristic)


def answer_all(questions: list[str], answer_one: Callable[[str], tuple[Any, float | None]], store, documents: dict,
               progress: Callable[[int, int, Row], None] | None = None,
               stop: Callable[[], str | None] | None = None, heuristic: bool = False) -> list[Row]:
    """Answer each question in turn. `answer_one(q)` returns (reply, its cost). `stop()` may return a reason to stop
    before the next question (a cap, a time limit); the rows not reached say so."""
    rows: list[Row] = []
    reason = None
    for i, q in enumerate(questions, 1):
        reason = reason or (stop() if stop else None)
        if reason:
            rows.append(Row(q, "not_answered", error=reason))
            continue
        try:
            reply, cost = answer_one(q[:MAX_QUESTION_CHARS])
            rows.append(row_of(reply, store, documents, cost, heuristic))
        except StopRun as exc:
            reason = str(exc)
            rows.append(Row(q, "not_answered", error=reason))
        if progress:
            progress(i, len(questions), rows[-1])
    return rows


class StopRun(Exception):
    """Raised by an answerer to stop the run here (the cap or the time was reached); the message says which."""


def summary(rows: list[Row]) -> dict[str, Any]:
    costs = [r.cost_usd for r in rows if r.cost_usd is not None and not r.error]
    return {"questions": len(rows), "answered": sum(r.outcome == "answered" for r in rows),
            "not_covered": sum(r.outcome in ("not_covered", "refusal", "cut_off", "parse_error") for r in rows),
            "not_answered": sum(bool(r.error) for r in rows),
            "quotes": sum(len(r.quotes) for r in rows), "removed_sentences": sum(len(r.removed) for r in rows),
            "cost_usd": round(sum(costs), 6) if len(costs) == sum(not r.error for r in rows) else None}


# ---- writing ----


def write_csv(q: Questions, rows: list[Row]) -> bytes:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([safe_cell(c) for c in q.columns + NEW_COLUMNS])
    for src, row in zip(q.rows, rows):
        w.writerow([safe_cell(c) for c in src + row.cells()])
    return ("﻿" + out.getvalue()).encode("utf-8")  # the BOM makes Excel read it as UTF-8


def write_xlsx(q: Questions, rows: list[Row], about: dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Answers"
    ws.append([safe_cell(c) for c in q.columns + NEW_COLUMNS])
    for src, row in zip(q.rows, rows):
        ws.append([safe_cell(c) for c in src + row.cells()])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    wrap = Alignment(wrap_text=True, vertical="top")
    widths = {len(q.columns): 60, len(q.columns) + 2: 70}
    for i, column in enumerate(ws.columns):
        letter = column[0].column_letter
        ws.column_dimensions[letter].width = widths.get(i, 45 if i == q.question_col else 18)
        for cell in column[1:]:
            cell.alignment = wrap
    ws.freeze_panes = "A2"
    qs = wb.create_sheet("Quotes")
    qs.append(["Row", "Question", "Sentence", "Quote", "Document", "Section", "Page", "Start", "End", "Match", "Supported",
               "Document status"])
    for n, row in enumerate(rows, 2):
        for x in row.quotes:
            qs.append([safe_cell(v) for v in (n, row.question, x["sentence"], x["quote"], x["document"], x["section"],
                                              x["page"], x["start"], x["end"], x["match"],
                                              {True: "yes", False: "no", None: "not judged"}[x["supported"]], x["status"])])
    for cell in qs[1]:
        cell.font = Font(bold=True)
    ab = wb.create_sheet("About")
    for k, v in about.items():
        if isinstance(v, list):
            ab.append([safe_cell(k)])
            for item in v:
                ab.append(["", *[safe_cell(str(x)) for x in (item if isinstance(item, (list, tuple)) else [item])]])
        else:
            ab.append([safe_cell(k), safe_cell(v if isinstance(v, (int, float)) or v is None else str(v))])
    ab.column_dimensions["A"].width = 28
    ab.column_dimensions["B"].width = 80
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def about_sheet(answered_by: str, judged_by: str, documents: dict, rows: list[Row], source: str) -> dict[str, Any]:
    s = summary(rows)
    return {"Made by": "cited-answers (https://github.com/gb369rtl/cited-answers)",
            "Made at (UTC)": datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M"),
            "Questions file": source, "Answered by": answered_by, "Support checked by": judged_by,
            "How": ("Every sentence quotes the passage it rests on; each quote was found in that passage in code (exact, "
                    "after normalising quotes, dashes and spaces, or a 95% close match that changes no number, negation or "
                    "modal verb); a sentence whose quote was not found, or that its quote does not support, was removed; a "
                    "question the documents do not cover is a 'no' in Covered."),
            "Questions": s["questions"], "Answered": s["answered"], "Not covered": s["not_covered"],
            "Not answered (stopped)": s["not_answered"], "Cost (USD)": s["cost_usd"] if s["cost_usd"] is not None else "n/a",
            "Documents (SHA-256 of the text indexed)": [(n, d.title, _sha(d)) for n, d in sorted(documents.items())]}


def _sha(d) -> str:
    import hashlib

    return hashlib.sha256(d.text.encode("utf-8")).hexdigest()


def estimate_cost(n: int, typical: float, most: float) -> dict[str, float]:
    return {"typical_usd": round(n * typical, 4), "most_usd": round(n * most, 4)}


class Counted:
    """An LLM whose calls' cost is added up (None once any call's cost is unknown, as for a local model)."""

    def __init__(self, llm):
        self.llm, self.spec, self.model, self.provider = llm, llm.spec, llm.model, llm.provider
        self.cost: float | None = 0.0
        self.local = llm.provider == "local"  # a local model costs nothing: "local model, no API cost"

    def complete(self, **kw):
        r = self.llm.complete(**kw)
        c = r.usage.cost_usd
        self.cost = None if c is None or self.cost is None else self.cost + c
        self.local = self.local or getattr(r.usage, "billing", "api") == "local"
        return r


def question_bound(answerer, judge, passage_chars: float = 1400) -> tuple[float, float] | None:
    """A question's cost before it is asked, from the price table: (typical, at most). None when a model has no price
    (a local model, or one the table does not know). The same arithmetic as the live app's estimate."""
    from .answer import JUDGE_MAX_TOKENS, JUDGE_SYSTEM, SYSTEM
    from .llm.prices import price_for

    def per_token(llm) -> tuple[float, float, float] | None:
        if llm is None or llm.provider in ("scripted", "local"):  # the stand-in, or a model on the user's own server
            return (0.0, 0.0, 0.0)
        p = price_for(llm.provider, llm.model)
        if not p:
            return None
        return p["input"] / 1e6, p["output"] / 1e6, max(p["input"], p.get("cache_write") or 0) / 1e6

    a, j = per_token(answerer), per_token(judge)
    if a is None or j is None:
        return None
    prompt = len(SYSTEM) + 6 * (passage_chars + 60) + 120
    judge_prompt = len(JUDGE_SYSTEM) + 500
    typical = prompt / 4 * a[0] + 350 * a[1] + 2 * (judge_prompt / 4 * j[0] + 250 * j[1])
    most = prompt / 2 * a[2] + 1500 * a[1] + 3 * (judge_prompt / 2 * j[2] + JUDGE_MAX_TOKENS * j[1])
    return typical, most
