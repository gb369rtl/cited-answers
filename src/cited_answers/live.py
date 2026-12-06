"""The hosted app, `PUBLIC_MODE=1`: a stranger brings their own documents and their own Anthropic API key.

What a visitor can do: ask the ten sample documents, or upload up to five of their own (PDF, text, Markdown or
HTML), and get answers in which every sentence quotes its passage, checked in code, each quote linking to its
marked place in the document. With their key, Claude answers (Haiku 5.5 unless they pick Sonnet 5.5 or Opus 5.5)
and Claude Haiku 5.5 checks support; with none, the no-model stand-in answers the sample documents, labelled so.

The rules it keeps (LIVE_BRIEF):
- The key comes with each request in the `X-Anthropic-Key` header. It is held in memory for that request only,
  sent to the Anthropic API and nowhere else, and never written to a file, a log, an error or a response. The
  server's own keys are removed from its environment at start, so a visitor's request can never use them.
- A visitor's documents and their index live in this process's memory, in their session, and nowhere else; the
  session ends when they end it or after 30 minutes idle, and its documents go with it. A restart ends every session,
  and the page says so. A session is made when a visitor first does something that needs one (asks, uploads, a
  questionnaire), never by looking at a page; at the cap of `max_sessions` the longest-idle session with no run
  working is ended to make room, so a new visitor is never locked out and a working session is never ended.
- Limits (LIMITS, shown on the page): files, bytes and text per session; runs per address per hour; runs at once;
  run time; a spending cap per question that the visitor sets.
- Hardening: uploaded PDFs are read in a child process with its own memory and time limits (pdfwork.py); no URL a
  visitor gives is fetched; pages carry a Content-Security-Policy and load no third-party script; errors show a
  sentence, never a stack trace; the access log has the method, the route and the status, never a header or a
  query string.
"""

from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import queue
import re
import secrets
import socket
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import numpy as np

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .answer import JUDGE_SYSTEM, SYSTEM
from .ingest import HTML_TYPES, Document, html_document, office_document, pdf_document, split, text_document
from .office import READERS as OFFICE_READERS
from .llm import Usage
from .llm.prices import price_for
from .pdfwork import PdfLimits, read_isolated
from .receipt import answer_receipt
from .search import SearchSettings
from .store import MemoryStore
from .web import (EXAMPLES, LINKS, STATIC, Links, answer_page, changes_body, ask_form, document_body, documents_table, draft_form,
                  draft_report_html, e, safe_name, scores_page, shell)

log = logging.getLogger("cited_answers.live")


@dataclass(frozen=True)
class Limits:
    """Every limit of the hosted app, in one place. The pages show them from here."""

    max_files: int = 5
    max_total_bytes: int = 10_000_000  # all of a session's files together
    max_text_chars: int = 250_000  # the text all of a session's files hold, about 80 pages
    max_pdf_pages: int = 300
    max_question_chars: int = 500
    idle_minutes: int = 30
    concurrent_runs: int = 2  # questions and uploads being worked on at once, across all visitors
    runs_per_hour: int = 10  # questions and uploads, per address
    key_checks_per_hour: int = 20  # per address
    run_seconds: int = 90  # a question's model calls stop being made after this
    default_cap_usd: float = 0.50
    max_cap_usd: float = 5.00
    max_sessions: int = 2000
    max_sessions_with_documents: int = 25
    max_draft_chars: int = 100_000  # a draft to check, about 30 pages
    max_draft_bytes: int = 2_000_000  # its file
    max_compare_sentences: int = 2_000  # in one section of one version, when comparing two versions (a quadratic job)
    max_questionnaire_rows: int = 25  # questions in one questionnaire
    max_questionnaire_bytes: int = 1_000_000  # its file
    questionnaire_seconds: int = 300  # a questionnaire's model calls stop being made after this
    questionnaires_per_hour: int = 3  # per address; each also counts as one of the runs an hour
    default_questionnaire_cap_usd: float = 1.00


LIMITS = Limits()

MODELS = {"claude-haiku-5-5": "Claude Haiku 5.5", "claude-sonnet-5-5": "Claude Sonnet 5.5", "claude-opus-5-5": "Claude Opus 5.5"}
DEFAULT_MODEL = "claude-haiku-5-5"
JUDGE_MODEL = "claude-haiku-5-5"
ANTHROPIC_URL = "https://api.anthropic.com"
KEY_HEADER = "x-anthropic-key"
CSRF_HEADER = "x-requested-with"
COOKIE = "ca_session"
KEY_SHAPE = re.compile(r"^sk-ant-[A-Za-z0-9_-]{8,300}$")
UPLOAD_TYPES = (".pdf", ".txt", ".md", ".html", ".htm", ".docx", ".xlsx", ".csv")
# The server's own provider settings: removed at start, so no visitor request can use them.
SERVER_KEYS = ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; "
       "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
KEY_LINE = "Used only for this session, sent only to Anthropic, never stored or logged."
ENDED = ("Your earlier session had ended (it was idle for {idle} minutes, or the server restarted), so any documents you "
         "uploaded were deleted. You are on the sample documents; upload yours again to ask about them.")


# ---- the visitor's key: never logged, never returned, sent to Anthropic only ----

SECRET = re.compile(r"sk-ant-[A-Za-z0-9_-]+")


def redact(text: str) -> str:
    """Anything shaped like an Anthropic key, replaced. Applied to every log line as a last guard."""
    return SECRET.sub("sk-ant-[redacted]", text)


class RedactKeys(logging.Filter):
    """A log filter that removes anything shaped like an Anthropic key from the message and its arguments."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # a record whose arguments do not fit its format: keep the format only
            message = str(record.msg)
        clean = redact(message)
        if clean != message or record.args:
            record.msg, record.args = clean, None
        if record.exc_info:  # no traceback in the log either: its text could hold a visitor's words
            record.exc_text = f"{record.exc_info[0].__name__} (details withheld)" if record.exc_info[0] else None
            record.exc_info = None
        return True


def install_log_redaction() -> None:
    """Every handler of the root logger drops keys and tracebacks. The hosted app logs through the root logger only."""
    root = logging.getLogger()
    if not root.handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for h in root.handlers:
        if not any(isinstance(f, RedactKeys) for f in h.filters):
            h.addFilter(RedactKeys())
    for name in ("httpx", "httpx2", "httpcore", "anthropic", "fastembed"):  # their request lines carry URLs; ours suffice
        logging.getLogger(name).setLevel(logging.WARNING)


def drop_server_keys() -> list[str]:
    """Remove the server's own Anthropic settings and provider keys from the environment. Returns the names removed."""
    names = [n for n in os.environ if n.startswith("ANTHROPIC_") or n in SERVER_KEYS]
    for n in names:
        os.environ.pop(n, None)
    return names


def blocked_address(host: str) -> bool:
    """Not a public address: loopback, private, link-local (169.254.169.254, the cloud metadata service), shared,
    reserved or multicast, or a name that resolves to one, or does not resolve. Any server-side fetch of a URL must
    refuse these (SSRF)."""
    try:
        addrs = {ipaddress.ip_address(host.strip("[]"))}
    except ValueError:
        try:
            addrs = {ipaddress.ip_address(info[4][0].split("%")[0]) for info in socket.getaddrinfo(host, None)}
        except (socket.gaierror, UnicodeError, ValueError):
            return True
    return not addrs or any(not a.is_global or a.is_multicast or (a.version == 6 and a.ipv4_mapped is not None
                                                                  and not a.ipv4_mapped.is_global) for a in addrs)


def outbound_url_ok(url: str, allow_local: bool = False) -> bool:
    """Whether the server may send requests to `url`: https to a public address, or (`allow_local`, for tests and the
    budget gate) http to this machine."""
    parts = urlsplit(url)
    if not parts.hostname:
        return False
    if allow_local and parts.scheme in ("http", "https") and parts.hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    return parts.scheme == "https" and not blocked_address(parts.hostname)


def visitor_key(request: Request) -> str | None:
    """The key from the request's header, if it is shaped like an Anthropic key. Raises Refused if it is not."""
    raw = request.headers.get(KEY_HEADER, "").strip()
    if not raw:
        return None
    if not KEY_SHAPE.match(raw):
        raise Refused("That does not look like an Anthropic API key: they start with sk-ant- and hold no spaces.", 400)
    return raw


def plain_error(exc: BaseException) -> str:
    """Anthropic's answer, as a sentence a visitor can act on. Never includes the key or the raw error body."""
    import anthropic

    body = getattr(exc, "body", None)
    detail = ""
    if isinstance(body, dict):
        detail = str((body.get("error") or {}).get("message") or "") if isinstance(body.get("error"), dict) else ""
    if "credit balance" in detail.lower() or isinstance(exc, anthropic.PaymentRequiredError):
        return ("Your Anthropic account has no credit left for this key. Add credit at console.anthropic.com "
                "(Plans & Billing), then try again.")
    if isinstance(exc, anthropic.AuthenticationError):
        return "Anthropic did not accept this key: it may be mistyped, revoked or expired. Check it at console.anthropic.com."
    if isinstance(exc, anthropic.PermissionDeniedError):
        return "Anthropic says this key may not do this. Check its workspace and permissions at console.anthropic.com."
    if isinstance(exc, anthropic.NotFoundError):
        return "This key cannot use that model. Try Claude Haiku 5.5."
    if isinstance(exc, anthropic.RateLimitError):
        return "Anthropic is rate-limiting this key. Wait a minute and try again."
    if isinstance(exc, anthropic.APIStatusError) and exc.status_code == 529:
        return "Anthropic's API is overloaded right now. Try again in a minute."
    if isinstance(exc, anthropic.APITimeoutError):
        return "Anthropic did not answer in time. Try again in a minute."
    if isinstance(exc, anthropic.APIConnectionError):
        return "This server could not reach Anthropic's API. Try again in a minute."
    if isinstance(exc, anthropic.APIStatusError) and exc.status_code >= 500:
        return "Anthropic's API had an error. Try again in a minute."
    if isinstance(exc, anthropic.APIStatusError):
        return f"Anthropic refused the request (status {exc.status_code}). Try again, or try Claude Haiku 5.5."
    return "Something went wrong while asking Anthropic. Try again in a minute."


def anthropic_client(key: str, base_url: str):
    """A client for one run, with the visitor's key, the Anthropic API as its only destination, and no tracing."""
    import anthropic

    return anthropic.Anthropic(api_key=key, base_url=base_url, max_retries=1, timeout=60.0, open_telemetry=False)


def check_key(key: str, base_url: str) -> None:
    """Ask Anthropic for its model list with the key, which costs nothing. Raises Refused with a plain reason."""
    import anthropic

    client = anthropic_client(key, base_url)
    try:
        client.models.list(limit=1)
    except anthropic.AnthropicError as exc:
        raise Refused(plain_error(exc), 400) from None
    finally:
        client.close()


# ---- what a run may spend ----


class TooLarge(Exception):
    """A request body passed its limit while it was being read."""


class Refused(Exception):
    """A request refused, or a run stopped, on purpose: `message` is a sentence for the visitor."""

    def __init__(self, message: str, status: int = 400, **extra: Any):
        super().__init__(message)
        self.message, self.status, self.extra = message, status, extra


def prices(model: str) -> tuple[float, float, float]:
    """Dollars per token: input, output, and the dearer of input and cache writes (the prompt may be cached)."""
    p = price_for("anthropic", model) or {}
    per = 1_000_000
    return p["input"] / per, p["output"] / per, max(p["input"], p.get("cache_write") or 0) / per


CHARS_PER_TOKEN_AT_LEAST = 2  # English runs at about 4; counting 2 keeps the bound above the real count for most text


def worst_case(model: str, prompt_tokens: float, max_tokens: int) -> float:
    """The most one call can cost: its prompt at the dearer of the input and cache-write prices, and every output token."""
    _, out, inp = prices(model)
    return prompt_tokens * inp + max_tokens * out


def estimate(model: str, passage_chars: float) -> tuple[float, float]:
    """A question's cost on `model`, before it is asked: (typical, at most). Six passages of the documents' average size,
    an answer of about 350 tokens and two support checks; at most, the answer's 1,500 tokens and three checks of 2,000."""
    from .answer import JUDGE_MAX_TOKENS

    inp, out, _ = prices(model)
    jin, jout, _ = prices(JUDGE_MODEL)
    prompt = len(SYSTEM) + 6 * (passage_chars + 60) + 120  # characters
    judge_prompt = len(JUDGE_SYSTEM) + 500
    typical = prompt / 4 * inp + 350 * out + 2 * (judge_prompt / 4 * jin + 250 * jout)
    most = (worst_case(model, prompt / CHARS_PER_TOKEN_AT_LEAST, 1500)
            + 3 * worst_case(JUDGE_MODEL, judge_prompt / CHARS_PER_TOKEN_AT_LEAST, JUDGE_MAX_TOKENS))
    return typical, most


def money(usd: float) -> str:
    return f"${usd:.4f}" if usd < 0.01 else f"${usd:.3f}" if usd < 1 else f"${usd:.2f}"


@dataclass
class Meter:
    """What one run has spent on the visitor's key; it stops the run before a call could pass the cap or the time."""

    cap: float
    deadline: float
    clock: Callable[[], float] = time.monotonic
    usage: Usage = field(default_factory=lambda: Usage(cost_usd=0.0, cost_source="price_table"))
    on_spend: Callable[[Usage], None] = lambda u: None
    what: str = "question"  # what is being paid for, in the messages: "question" or "questionnaire"
    seconds: int = LIMITS.run_seconds  # the time it may take, in the message when it is passed


class Metered:
    """An LLM whose every call is counted by a Meter and refused when it could pass the visitor's cap."""

    def __init__(self, llm, meter: Meter):
        self.llm, self.meter = llm, meter
        self.spec, self.model, self.provider = llm.spec, llm.model, llm.provider

    def complete(self, **kw):
        chars = len(kw.get("system") or "") + sum(len(getattr(m, "text", "")) for m in kw.get("messages") or [])
        most = worst_case(self.model, chars / CHARS_PER_TOKEN_AT_LEAST, kw.get("max_tokens") or 1500)
        spent = self.meter.usage.cost_usd or 0.0
        if spent + most > self.meter.cap:
            raise Refused(f"Stopped before the next call to {MODELS.get(self.model, self.model)}: it could cost up to "
                          f"{money(most)}, which would take this {self.meter.what} past your cap of {money(self.meter.cap)} "
                          f"({money(spent)} spent so far). Raise the cap to let it finish.", 200, stopped=True,
                          spend=spend(self.meter.usage))
        if self.meter.clock() > self.meter.deadline:
            raise Refused(f"Stopped: this {self.meter.what} took longer than {self.meter.seconds} seconds.", 200, stopped=True,
                          spend=spend(self.meter.usage))
        r = self.llm.complete(**kw)
        self.meter.usage = self.meter.usage + r.usage
        self.meter.on_spend(self.meter.usage)
        if self.meter.usage.cost_usd is None or self.meter.usage.cost_usd > self.meter.cap:
            raise Refused(f"Stopped: this {self.meter.what} passed your cap of {money(self.meter.cap)}.", 200, stopped=True,
                          spend=spend(self.meter.usage))
        return r


def spend(u: Usage) -> dict[str, Any]:
    return {"input_tokens": u.input_tokens + u.cache_read_tokens + u.cache_write_tokens, "output_tokens": u.output_tokens,
            "usd": round(u.cost_usd or 0.0, 6), "text": f"{u.input_tokens + u.cache_read_tokens + u.cache_write_tokens:,} tokens in, "
                                                       f"{u.output_tokens:,} out, {money(u.cost_usd or 0.0)}"}


# ---- sessions: a visitor's documents, in memory, for 30 minutes of quiet at most ----


@dataclass
class Own:
    """A visitor's own documents and their index. Nothing of it is written to disk."""

    store: MemoryStore = field(default_factory=MemoryStore)
    documents: dict[str, Document] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)  # bytes uploaded, per document

    @property
    def bytes(self) -> int:
        return sum(self.sizes.values())

    @property
    def chars(self) -> int:
        return sum(len(d.text) for d in self.documents.values())


@dataclass
class Session:
    id: str  # "" for a visitor who has none yet: a stand-in that is never kept, so a page view holds nothing
    seen: float
    own: Own | None = None
    spent: Usage = field(default_factory=lambda: Usage(cost_usd=0.0, cost_source="price_table"))
    lock: threading.Lock = field(default_factory=threading.Lock)
    running: int = 0  # runs (questions, uploads, drafts, questionnaires) working in it now: it is never ended while any is


class Sessions:
    """Every live session, by its cookie. A session exists only once its visitor has done something that needs state
    (`begin`); looking at a page makes none. One idle for `idle_minutes` is ended, and its documents with it. At
    `max_sessions` a new visitor is let in by ending the least recently used session that has no run working, one
    holding documents last; no session with a run working is ever ended."""

    def __init__(self, limits: Limits = LIMITS, clock: Callable[[], float] = time.monotonic):
        self.limits, self.clock = limits, clock
        self.all: dict[str, Session] = {}
        self.lock = threading.Lock()

    def _expired(self, s: Session) -> bool:
        return not s.running and self.clock() - s.seen > self.limits.idle_minutes * 60

    def get(self, sid: str | None) -> Session | None:
        """The live session with this id, touched; None if there is none (never was, ended, or the server restarted)."""
        if not sid:
            return None
        with self.lock:
            s = self.all.get(sid)
            if s is not None and self._expired(s):
                self._end(sid)
                s = None
            if s is not None:
                s.seen = self.clock()
            return s

    def guest(self) -> Session:
        """What a visitor with no session is given to read from: not kept, so nothing is held for them."""
        return Session("", self.clock())

    def _add(self) -> Session:
        if len(self.all) >= self.limits.max_sessions:  # make room: the longest idle that is not working, documents last
            idle = [x for x in self.all.values() if not x.running]
            if not idle:
                raise Refused("Busy: this small server is working for as many visitors as it can hold. Try again in a minute.",
                              503)
            self._end(min(idle, key=lambda x: (x.own is not None, x.seen)).id)
        s = Session(secrets.token_urlsafe(32), self.clock())
        self.all[s.id] = s
        return s

    def begin(self, s: Session | None, create: bool) -> tuple[Session | None, bool]:
        """A run starts in `s`, which then ends no earlier than the run. With `create`, a visitor who has no session (or
        whose session ended since the request arrived) is given one now, the first moment there is state to hold.
        Returns (the session, whether it was just made: a cookie must be set). Raises Refused if there is no room."""
        with self.lock:
            created = False
            if s is None or self.all.get(s.id) is not s:
                if not create:
                    return s, False
                s, created = self._add(), True
            s.running += 1
            return s, created

    def finish(self, s: Session | None) -> None:
        """A run begun in `s` has ended."""
        if s is not None:
            with self.lock:
                s.running = max(s.running - 1, 0)

    def _end(self, sid: str) -> None:
        s = self.all.pop(sid, None)
        if s is not None:
            s.own = None  # the documents and their index go now, not when the session object is collected

    def end(self, sid: str) -> None:
        with self.lock:
            self._end(sid)

    def sweep(self) -> int:
        """End every session idle too long. Returns how many ended."""
        with self.lock:
            gone = [sid for sid, s in self.all.items() if self._expired(s)]
            for sid in gone:
                self._end(sid)
            return len(gone)

    def with_documents(self) -> int:
        with self.lock:
            return sum(s.own is not None for s in self.all.values())


class PerAddress:
    """At most `n` uses an hour from one address."""

    def __init__(self, n: int, clock: Callable[[], float] = time.monotonic):
        self.n, self.clock = n, clock
        self.uses: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def _recent(self, ip: str) -> deque[float]:
        q = self.uses.setdefault(ip, deque())
        while q and self.clock() - q[0] > 3600:
            q.popleft()
        return q

    def take(self, ip: str) -> bool:
        with self.lock:
            q = self._recent(ip)
            if len(q) >= self.n:
                return False
            q.append(self.clock())
            if len(self.uses) > 10_000:  # forget addresses with nothing in the last hour
                for k in [k for k, v in self.uses.items() if not v or self.clock() - v[-1] > 3600]:
                    del self.uses[k]
            return True

    def left(self, ip: str) -> int:
        with self.lock:
            return self.n - len(self._recent(ip))


class Slots:
    """At most `n` runs at once on this server."""

    def __init__(self, n: int):
        self.n, self.busy = n, 0
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            if self.busy >= self.n:
                return False
            self.busy += 1
            return True

    def give(self) -> None:
        with self.lock:
            self.busy = max(self.busy - 1, 0)


# ---- uploads ----


def read_upload(name: str, data: bytes, limits: Limits = LIMITS, chars_left: int | None = None) -> Document:
    """One uploaded file as a document, after checking that it is what its name says. Raises ValueError with why not.
    Nothing is written to disk: a PDF is read by a child process from its standard input."""
    ext = Path(name).suffix.lower()
    chars_left = limits.max_text_chars if chars_left is None else chars_left
    head = data[:1024].lstrip()
    if ext == ".pdf":
        if b"%PDF-" not in data[:1024]:
            raise ValueError("is not a PDF: its contents do not begin like one")
        text, pages, title = read_isolated(data, PdfLimits(max_pages=limits.max_pdf_pages, max_chars=chars_left))
        doc = pdf_document(name, data, text, pages, title)
    elif ext in (".docx", ".xlsx"):
        if not data.startswith(b"PK\x03\x04"):
            raise ValueError(f"is not a {'Word' if ext == '.docx' else 'Excel'} file: its contents do not begin like one")
        text, _, title = read_isolated(data, PdfLimits(max_chars=chars_left), kind=ext)
        doc = office_document(name, data, extracted=(text, title, OFFICE_READERS[ext][0]))
    elif ext == ".csv":
        if b"\x00" in data:
            raise ValueError("is not a text file: it holds binary data")
        text, _, title = read_isolated(data, PdfLimits(max_chars=chars_left), kind=ext)
        doc = office_document(name, data, extracted=(text, title, OFFICE_READERS[ext][0]))
    else:
        if head.startswith(b"%PDF-"):
            raise ValueError("is a PDF: name it .pdf")
        if head.startswith(b"PK\x03\x04"):
            raise ValueError("is a zip archive: Word and Excel files are read when they are named .docx or .xlsx")
        if b"\x00" in data:
            raise ValueError("is not a text file: it holds binary data")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ValueError("is not UTF-8 text") from None
        doc = html_document(name, text) if ext in HTML_TYPES else text_document(name, text)
        doc.file_sha256 = hashlib.sha256(data).hexdigest()
    if len(doc.text) > chars_left:
        raise ValueError(f"holds {len(doc.text):,} characters of text; {chars_left:,} more fit in this session")
    if doc.meta.access is not None:  # a session's documents are its visitor's alone, so an access list does not apply
        doc.meta = replace(doc.meta, access=None)
    return doc


def check_batch(files: list[tuple[str, bytes]], own: Own | None, limits: Limits = LIMITS) -> tuple[list[tuple[str, bytes]], list[str]]:
    """The files that may be read, by name and size, and the refusals (one sentence each). Counts the session's own
    documents already there; a file with a name already there replaces it."""
    kept, refused = [], []
    have = dict(own.sizes) if own else {}
    for raw_name, data in files:
        name = safe_name(raw_name or "", UPLOAD_TYPES)
        if name is None:
            refused.append(f"{raw_name or 'A file'}: only PDF, Word (.docx), Excel (.xlsx), CSV, .txt, .md and .html files "
                           f"with a plain name")
            continue
        if not data:
            refused.append(f"{name}: empty")
            continue
        after = {**have, name: len(data)}
        if len(after) > limits.max_files:
            refused.append(f"{name}: a session holds up to {limits.max_files} files")
            continue
        if sum(after.values()) > limits.max_total_bytes:
            refused.append(f"{name}: a session holds up to {limits.max_total_bytes // 1_000_000} MB of files in all")
            continue
        have = after
        kept.append((name, data))
    return kept, refused


def embed_batches(passages: list, most_chars: int = 8 * 1_500, most: int = 8) -> Iterator[list]:
    """Passages in batches of at most `most`, holding at most `most_chars` characters: a table kept whole makes a passage
    up to three times as long, and the embedder's memory grows with the text in a batch, not the number of passages."""
    batch: list = []
    chars = 0
    for p in passages:
        n = len(p.indexed_text)
        if batch and (len(batch) >= most or chars + n > most_chars):
            yield batch
            batch, chars = [], 0
        batch.append(p)
        chars += n
    if batch:
        yield batch


# ---- the pages ----


class LiveLinks(Links):
    """The live app's links. A PDF quote's link opens the text reader; the page's script (live.js) turns it into the PDF
    page drawn in the browser from the visitor's own copy of the file, which never leaves their tab again: the server
    keeps only the text it extracted, so showing the original costs it no memory."""

    def pdf(self, name: str, start: int, end: int) -> str | None:
        return self.document(name, start, end)


LIVE_LINKS = LiveLinks()

ENGINES = ("Answers by Claude on your key, or the no-model stand-in · support checked by Claude Haiku 5.5, or the heuristic "
           "stand-in · search hybrid · embeddings {embedder}, run on this server · re-rank {rerank} · index in memory, per session")


def limits_text(lim: Limits) -> str:
    return (f"Up to {lim.max_files} files and {lim.max_total_bytes // 1_000_000} MB in all, holding up to "
            f"{lim.max_text_chars:,} characters of text (about {lim.max_text_chars // 3000} pages); PDFs up to "
            f"{lim.max_pdf_pages} pages. {lim.runs_per_hour} questions or uploads an hour from one address, "
            f"{lim.concurrent_runs} at a time on this server. A session ends after {lim.idle_minutes} minutes idle, and its "
            f"documents are deleted then.")


def live_band(lim: Limits) -> str:
    return (f'<p class="live"><b>Live.</b> Your documents and questions stay in this session only, in this server\'s memory, '
            f'and are deleted when you end it or after {lim.idle_minutes} minutes idle. Your key stays in this browser tab.</p>')


def model_options(passage_chars: float) -> str:
    out = []
    for m, label in MODELS.items():
        typical, most = estimate(m, passage_chars)
        out.append(f'<option value="{m}" data-typical="{money(typical)}" data-most="{money(most)}"'
                   f'{" selected" if m == DEFAULT_MODEL else ""}>{e(label)}{" (default)" if m == DEFAULT_MODEL else ""}</option>')
    return "".join(out)


def key_panel(lim: Limits, passage_chars: float) -> str:
    typical, most = estimate(DEFAULT_MODEL, passage_chars)
    return (f'<section class="panel" aria-labelledby="who-h"><h2 class="near" id="who-h">Who answers</h2>'
            f'<form id="keyform" class="key" autocomplete="off">'
            f'<label for="key">Your Anthropic API key</label>'
            f'<div class="row"><input id="key" type="password" autocomplete="off" spellcheck="false" placeholder="sk-ant-..." '
            f'aria-describedby="key-line"><button>Use this key</button></div>'
            f'<p class="hint" id="key-line">{e(KEY_LINE)} <a href="https://console.anthropic.com/">Get a key at console.anthropic.com</a>.</p>'
            f'<p class="status" id="keystatus" role="status">No key: the no-model stand-in answers. '
            f'It copies the passage sentence that best covers the question; it is not a model.</p>'
            f'<div class="pair"><label for="model">Model</label><select id="model">{model_options(passage_chars)}</select></div>'
            f'<div class="pair"><label for="cap">Stop a question that could pass (US$)</label>'
            f'<input id="cap" type="number" min="0.01" max="{lim.max_cap_usd:.2f}" step="0.01" value="{lim.default_cap_usd:.2f}" '
            f'inputmode="decimal"></div>'
            f'<p class="hint" id="estimate">Estimated cost with your key: about {money(typical)} a question, at most {money(most)}, '
            f'including Claude Haiku 5.5 checking each sentence.</p>'
            f'<button type="button" id="forget" class="quiet" hidden>Forget my key</button></form></section>')


def docs_panel(own: Own | None, lim: Limits) -> str:
    if own:
        rows = "".join(f'<li><a href="{e(LINKS.document(n))}">{e(d.title)}</a> <span class="src">{e(n)}</span></li>'
                       for n, d in sorted(own.documents.items()))
        now = (f'<p>Answering from <b>your {len(own.documents)} document{"s" if len(own.documents) != 1 else ""}</b> '
               f'({own.chars:,} characters of {lim.max_text_chars:,}; {own.bytes / 1_000_000:.1f} MB of '
               f'{lim.max_total_bytes // 1_000_000} MB):</p><ul class="docs">{rows}</ul>'
               f'<button type="button" id="samples" class="quiet">Delete my documents and use the samples</button>')
    else:
        now = '<p>Answering from <b>the ten sample documents</b> of an invented furniture company.</p>'
    return (f'<section class="panel" id="docspanel" data-mode="{"own" if own else "samples"}" aria-labelledby="docs-h">'
            f'<h2 class="near" id="docs-h">Which documents</h2>{now}'
            f'<form id="upload" class="upload" enctype="multipart/form-data">'
            f'<label for="files">Upload your own documents</label>'
            f'<input id="files" name="files" type="file" accept=".pdf,.docx,.xlsx,.csv,.txt,.md,.html,.htm" multiple>'
            f'<button>Upload and index</button>'
            f'<p class="hint">PDF (with a text layer), Word, Excel, CSV, plain text, Markdown or HTML (tables are kept whole): up to {lim.max_files} files and '
            f'{lim.max_total_bytes // 1_000_000} MB in all, {lim.max_text_chars:,} characters of text. No key needed. Kept in '
            f'this server\'s memory for this session only; nothing is written to disk.</p></form></section>')


def home_body(own: Own | None, lim: Limits, ended: bool, passage_chars: float, left: int, sample_docs: dict, q: str = "",
              answer: str = "") -> str:
    notice = f'<p class="notice" role="status">{e(ENDED.format(idle=lim.idle_minutes))}</p>' if ended else ""
    examples = ("" if own else
                '<div class="samples-only"><h2 class="near">Try</h2><ul class="examples">'
                + "".join(f'<li><a href="{e(LINKS.ask(x))}" data-q="{e(x)}">{e(x)}</a></li>' for x in EXAMPLES) + "</ul></div>")
    docs = "" if own else ('<div class="samples-only"><h2 class="near">The sample documents</h2><ul class="docs">'
                           + "".join(f'<li><a href="{e(LINKS.document(n))}">{e(d.title)}</a></li>' for n, d in sorted(sample_docs.items()))
                           + "</ul></div>")
    return (f'<div class="wrap">{notice}<noscript><p class="notice">Without JavaScript only the stand-in answers, on the sample '
            f'documents: your key and uploads need it, because the key is sent in a request header, never in a link.</p></noscript>'
            f'{ask_form(q)}</div>'
            f'<section class="run" id="run" aria-live="polite">{answer}</section>'
            f'<article class="item intro live-intro"><p class="dek">Ask the documents a question. Every sentence of the answer '
            f'quotes the passage it rests on, the quote is checked in code, and each quote opens its marked place in the '
            f'document. A question the documents do not cover gets a plain no.</p>{examples}'
            f'{key_panel(lim, passage_chars)}{docs_panel(own, lim)}{docs}'
            f'<h2 class="near">Limits</h2><p class="hint" id="limits">{e(limits_text(lim))} '
            f'<span id="left" data-max="{lim.runs_per_hour}">{left} of {lim.runs_per_hour} left this hour from your address.</span></p>'
            f'<form id="end" class="end"><button class="quiet">End my session now</button>'
            f'<span class="hint">Deletes your documents at once and forgets your key in this tab.</span></form></article>')


def labelled(answer_html: str, label: str) -> str:
    """The answer page with who answered written under its question."""
    return answer_html.replace("</h1>", "</h1>" + label, 1)


STANDIN_BY = "the no-model stand-in (it copies the passage sentence that best covers the question)"
HEURISTIC_BY = "the heuristic stand-in (numbers must match and most words overlap); it flags, never removes"


def standin_label() -> str:
    return ('<p class="who"><b class="stamp">Stand-in</b> Answered by the no-model stand-in, not a model: it copies the passage '
            'sentence that best covers the question, and a heuristic checks support. Add your key for Claude.</p>')


def questionnaire_body(own: Own | None, lim: Limits, passage_chars: float) -> str:
    """The questionnaire page: what it does, the file, the model and the cap, then (from live.js) the estimate, the
    progress and the download."""
    whose = (f"your {len(own.documents)} document{'s' if len(own.documents) != 1 else ''}" if own else
             "the ten sample documents")
    return (f'<article class="item intro" id="questionnaire"><h1>Questionnaire</h1><p class="dek">A spreadsheet of questions '
            f'in, a spreadsheet of checked answers out: every answer quotes its passage, each quote is found in code, and a '
            f'question the documents do not cover is a "not covered" row, never a guess.</p>'
            f'<p>Answering from <b>{whose}</b>. <a href="/#docspanel">Change the documents</a></p>'
            f'<form id="qform" class="upload qform" enctype="multipart/form-data" data-documents="{"own" if own else "samples"}">'
            f'<label for="qfile">Questions: a .csv or .xlsx file</label>'
            f'<input id="qfile" name="file" type="file" accept=".csv,.xlsx" required>'
            f'<p class="hint">The questions are read from the column headed Question (or the first column of text); the '
            f'other columns are kept. Up to {lim.max_questionnaire_rows} questions and {lim.max_questionnaire_bytes // 1_000_000} '
            f'MB here.</p>'
            f'<div class="pair"><label for="qmodel">Model</label><select id="qmodel">{model_options(passage_chars)}</select></div>'
            f'<div class="pair"><label for="qcap">Stop before the run could pass (US$)</label>'
            f'<input id="qcap" type="number" min="0.01" max="{lim.max_cap_usd:.2f}" step="0.01" '
            f'value="{lim.default_questionnaire_cap_usd:.2f}" inputmode="decimal"></div>'
            f'<p class="status" id="qestimate" role="status">Choose a file to see how many questions it holds and what they '
            f'would cost on your key. Without a key, the no-model stand-in answers them, for nothing, labelled as such.</p>'
            f'<button id="qrun" disabled>Answer the questions</button></form>'
            f'<div id="qprogress" class="qprogress" aria-live="polite"></div>'
            f'<noscript><p class="notice">The questionnaire needs JavaScript: your key travels in a request header.</p></noscript>'
            f'<p class="hint">Out comes an .xlsx (the answers beside your columns, a sheet with every quote and its place, and '
            f'one saying who answered and the documents\' SHA-256) and the same answers as .csv. They are made in this '
            f'server\'s memory and handed to your browser; nothing is kept. {lim.questionnaires_per_hour} questionnaires an '
            f'hour from one address, each also one of your {lim.runs_per_hour} runs; its model calls stop after '
            f'{lim.questionnaire_seconds // 60} minutes.</p></article>')


def check_intro(own: Own | None, lim: Limits, error: str = "") -> str:
    """The check page's head: what it does, which documents it checks against, and that no key is needed."""
    whose = (f"your {len(own.documents)} document{'s' if len(own.documents) != 1 else ''}" if own else
             "the ten sample documents (upload your own on the home page; no key needed)")
    err = f'<p class="notice refused" role="alert">{e(error)}</p>' if error else ""
    return (f'<article class="item intro"><h1>Check my draft</h1><p class="dek">Every quotation in your draft is looked for in '
            f'the documents, in code, with no model and no key: found word for word, or flagged with the closest text they '
            f'hold and the words that differ.</p><p>Checking against <b>{whose}</b>. <a href="/#docspanel">Change the '
            f'documents</a></p><p class="hint">Drafts up to {lim.max_draft_chars:,} characters, or a .txt, .md, .html or '
            f'.pdf or .docx file up to {lim.max_draft_bytes // 1_000_000} MB. It counts as one of your {lim.runs_per_hour} runs an '
            f'hour. Nothing is kept: the draft is checked and forgotten.</p>{err}</article>')


def model_label(model: str, u: Usage) -> str:
    return (f'<p class="who"><b class="stamp">{e(MODELS.get(model, model))}</b> on your key; Claude Haiku 5.5 checked each '
            f'sentence against its quote. This question: {e(spend(u)["text"])}.</p>')


# ---- the app ----


def live_app(settings, results: Path, corpus: Path | None = None, limits: Limits = LIMITS, anthropic_url: str | None = None,
             clock: Callable[[], float] = time.monotonic, sweep_every: float | None = 60.0) -> FastAPI:
    """The hosted app. `settings` gives the search (embedder, re-ranker, mode); answering is the stand-in's, or Claude on
    the visitor's key. `anthropic_url` is the API's address: https://api.anthropic.com unless CITED_ANSWERS_ANTHROPIC_URL
    points elsewhere (a fake server in tests, or the budget gate for one smoke run), which must be https to a public
    address or http to this machine."""
    from .cli import build_search
    from .extractive import extractive_llm
    from .ingest import read_documents
    from .llm.anthropic_llm import AnthropicLLM
    from .pipeline import CORPUS, ask
    from starlette.formparsers import MultiPartParser
    from starlette.datastructures import UploadFile

    corpus = corpus or CORPUS
    drop_server_keys()
    install_log_redaction()
    url = (anthropic_url or os.environ.get("CITED_ANSWERS_ANTHROPIC_URL") or ANTHROPIC_URL).rstrip("/")
    if url != ANTHROPIC_URL and not outbound_url_ok(url, allow_local=True):
        raise SystemExit(f"CITED_ANSWERS_ANTHROPIC_URL must be https to a public address, or http to this machine: {url}")
    # Uploaded files stay in memory while the request is read, never in a temporary file on disk.
    MultiPartParser.spool_max_size = limits.max_total_bytes + 1_000_000

    store, embedder, reranker, report = build_search(settings, corpus, offline=True)
    samples = {d.name: d for d in read_documents(corpus)[0]}
    for name, why in report.not_indexed:
        log.warning("sample not indexed: %s %s", name, why)
    sample_chars = sum(len(p.text) for p in store.passages.values()) / max(len(store.passages), 1)
    search_settings = SearchSettings(mode=settings.mode, send=settings.send)
    sessions = Sessions(limits, clock)
    runs, checks, slots = PerAddress(limits.runs_per_hour, clock), PerAddress(limits.key_checks_per_hour, clock), Slots(limits.concurrent_runs)
    embed_lock = threading.Lock()
    engines = ENGINES.format(embedder=settings.embedder.removeprefix("local:"), rerank=settings.rerank)
    api = FastAPI(title="cited-answers (live)", docs_url=None, redoc_url=None, openapi_url=None)
    api.state.sessions, api.state.runs, api.state.slots, api.state.anthropic_url = sessions, runs, slots, url
    api.mount("/static", StaticFiles(directory=STATIC), name="static")
    head = '<script src="/static/live.js" defer></script>'
    log.info("live: visitor keys are sent to %s only", urlsplit(url).hostname)

    if sweep_every:
        def sweeper() -> None:
            while True:
                time.sleep(sweep_every)
                n = sessions.sweep()
                if n:
                    log.info("live: %d idle session(s) ended, their documents deleted", n)

        threading.Thread(target=sweeper, name="session-sweeper", daemon=True).start()

    # -- helpers --

    def address(request: Request) -> str:
        return request.client.host if request.client else "unknown"

    def session_of(request: Request) -> tuple[Session, bool]:
        """(the visitor's live session, or a guest to read from if they have none, and ended: the cookie named a session
        that is gone). Looking makes no session: `start_run(..., create=True)` does, when there is a run to keep state for."""
        sid = request.cookies.get(COOKIE)
        s = sessions.get(sid)
        if s is not None:
            return s, False
        return sessions.guest(), bool(sid)

    def set_cookie(response: Response, s: Session, request: Request) -> None:
        response.set_cookie(COOKIE, s.id, httponly=True, samesite="strict", secure=request.url.scheme == "https", path="/")

    def current(s: Session) -> tuple[Any, dict[str, Document], bool]:
        """The store and documents a session answers from, and whether they are the visitor's own."""
        own = s.own
        return (own.store, own.documents, True) if own else (store, samples, False)

    def page(title: str, body: str, request: Request, s: Session) -> HTMLResponse:
        r = HTMLResponse(shell(title, body, engines, "", LINKS, live_band(limits), head))
        if not s.id and request.cookies.get(COOKIE):  # the cookie names a session that ended: told once, then cleared
            r.delete_cookie(COOKIE, path="/")
        return r

    def require_script(request: Request) -> None:
        if request.headers.get(CSRF_HEADER) != "cited-answers":
            raise Refused("This request must come from the page itself.", 403)

    def refused(exc: Refused) -> JSONResponse:
        return JSONResponse({"error": exc.message, **exc.extra}, status_code=exc.status)

    def events(job: Callable[[Callable[[dict], None]], dict], s: Session) -> Iterator[str]:
        """Start `job(emit)` in a thread now, and stream what it emits as server-sent events, ending with its result or a
        plain error. The run's slot, and its hold on the session, are given back when the job ends, whether or not
        anyone is still listening."""
        q: queue.Queue = queue.Queue()

        def work() -> None:
            try:
                q.put({"done": True, **job(q.put)})
            except Refused as exc:
                q.put({"error": exc.message, **exc.extra})
            except Exception as exc:  # noqa: BLE001 - a visitor gets a sentence; the log gets the kind of error only
                import anthropic

                if isinstance(exc, anthropic.AnthropicError):
                    q.put({"error": plain_error(exc)})
                else:
                    log.error("live: run failed with %s", type(exc).__name__)
                    q.put({"error": "Something went wrong on this server while working on that. Nothing was kept; try again."})
            finally:
                end_run(s)
                q.put(None)

        threading.Thread(target=work, name="live-run", daemon=True).start()

        def drain() -> Iterator[str]:
            while True:
                try:
                    ev = q.get(timeout=limits.run_seconds + 60)
                except queue.Empty:
                    yield f"data: {json.dumps({'error': 'This took too long and was stopped. Try again.'})}\n\n"
                    return
                if ev is None:
                    return
                yield f"data: {json.dumps(ev)}\n\n"

        return drain()

    def stream(job, s: Session, request: Request, new: bool) -> StreamingResponse:
        r = StreamingResponse(events(job, s), media_type="text/event-stream",
                              headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
        if new:
            set_cookie(r, s, request)
        return r

    def start_run(request: Request, s: Session | None = None, create: bool = False) -> tuple[Session | None, bool]:
        """Count a run for the visitor's address and take a slot, or refuse plainly. A run in a session holds it (it is not
        ended to make room) until `end_run`. With `create`, a visitor with no session gets one here, after every check
        that could turn the request away: returns (the session, whether it is new and so needs a cookie)."""
        ip = address(request)
        if not runs.take(ip):
            raise Refused(f"You have used the {limits.runs_per_hour} questions and uploads an hour this server allows one "
                          f"address. Try again later, or run it yourself (the README's Quick start).", 429)
        if not slots.take():
            raise Refused("Busy: this small server is already answering for other visitors. Try again in a minute.", 503)
        try:
            return sessions.begin(s, create)
        except Refused:  # every session is working and the cap is full
            slots.give()
            raise

    def end_run(s: Session | None = None) -> None:
        slots.give()
        sessions.finish(s)

    def answer_with_standin(q: str, st, docs: dict):
        reply = ask(q, st, embedder, reranker, extractive_llm(), search_settings, judge=None, on_unsupported="flag")
        return labelled(answer_page(q, reply, st, docs, LIVE_LINKS, receipt=answer_receipt(reply, st, docs, STANDIN_BY, HEURISTIC_BY)),
                        standin_label())

    # -- pages --

    @api.get("/", response_class=HTMLResponse)
    def home(request: Request, q: str = Query("", max_length=2000)) -> HTMLResponse:
        s, ended = session_of(request)
        st, docs, own = current(s)
        chars = (sum(len(p.text) for p in st.passages.values()) / max(len(st.passages), 1)) if own else sample_chars
        answer = ""
        if q.strip():  # without JavaScript: the stand-in answers the sample documents
            try:
                start_run(request, s)
            except Refused as exc:
                answer = f'<p class="notice refused">{e(exc.message)}</p>'
            else:
                try:
                    with s.lock:
                        answer = answer_with_standin(q.strip()[: limits.max_question_chars], st, docs)
                finally:
                    end_run(s)
        body = home_body(s.own, limits, ended, chars, runs.left(address(request)), samples, q.strip(), answer)
        return page(q.strip() or "Ask the documents (live)", body, request, s)

    @api.get("/documents", response_class=HTMLResponse)
    def document_list(request: Request) -> HTMLResponse:
        s, ended = session_of(request)
        st, docs, own = current(s)
        whose = "Your documents" if own else "The sample documents"
        note = (f'<p class="hint">Kept in this server\'s memory for this session only, and deleted when you end it or after '
                f'{limits.idle_minutes} minutes idle. <a href="/">Ask them a question</a>.</p>' if own else
                '<p class="hint">Ten documents of an invented furniture company, written for this project; two carry planted '
                'instructions, to test that answers ignore them. <a href="/#docspanel">Upload your own</a> on the home page.</p>')
        notice = f'<p class="notice" role="status">{e(ENDED.format(idle=limits.idle_minutes))}</p>' if ended else ""
        body = f'<article class="item">{notice}<h1>{whose}</h1>{documents_table(docs, st.passage_counts())}{note}</article>'
        return page(whose, body, request, s)

    @api.get("/documents/{name}", response_class=HTMLResponse)
    def document(request: Request, name: str, start: int | None = Query(None, alias="from"),
                 end: int | None = Query(None, alias="to")) -> HTMLResponse:
        s, ended = session_of(request)
        _, docs, _ = current(s)
        d = docs.get(name)
        if d is None:
            why = ENDED.format(idle=limits.idle_minutes) if ended else "There is no such document in this session."
            r = page("Not found", f'<article class="item"><h1>Not found</h1><p>{e(why)}</p><p><a href="/">Back to the '
                                  f'question box</a></p></article>', request, s)
            r.status_code = 404
            return r
        return page(d.title, document_body(d, start, end, docs), request, s)

    @api.get("/check", response_class=HTMLResponse)
    def check_get(request: Request) -> HTMLResponse:
        s, ended = session_of(request)
        notice = f'<p class="notice" role="status">{e(ENDED.format(idle=limits.idle_minutes))}</p>' if ended else ""
        body = f'<div class="wrap">{notice}</div>{check_intro(s.own, limits)}{draft_form()}'
        return page("Check my draft (live)", body, request, s)

    @api.post("/check", response_class=HTMLResponse)
    async def check_post(request: Request) -> HTMLResponse:
        """A draft from the form (pasted, or its file), checked against the session's documents; works without JavaScript."""
        from fastapi.concurrency import run_in_threadpool

        from .draft import check_draft, draft_text
        from .library import Library
        from .receipt import draft_receipt

        s, ended = session_of(request)
        text, error = "", ""
        try:
            try:
                form = await request.form(max_files=1, max_fields=4)
            except TooLarge:
                raise
            except Exception:  # noqa: BLE001 - more than one file, or a body that is not a form
                raise Refused("Send one draft at a time, from this page.", 400) from None
            text = str(form.get("draft") or "")
            item = form.get("file")
            if isinstance(item, UploadFile) and item.filename:
                data = await item.read()
                if len(data) > limits.max_draft_bytes:
                    raise Refused(f"The draft's file is larger than {limits.max_draft_bytes // 1_000_000} MB.", 413)
                def reader(d: bytes, ext: str) -> str:  # a PDF or Word draft, read in the limited child process
                    return read_isolated(d, PdfLimits(max_pages=limits.max_pdf_pages, max_chars=limits.max_draft_chars), kind=ext)[0]

                try:
                    text = await run_in_threadpool(draft_text, item.filename, data, reader)
                except ValueError as exc:
                    raise Refused(str(exc), 400) from None
            await form.close()
            if not text.strip():
                raise Refused("Paste a draft or choose its file first.", 400)
            if len(text) > limits.max_draft_chars:
                raise Refused(f"Drafts are checked up to {limits.max_draft_chars:,} characters here; this one has "
                              f"{len(text):,}. Check it in parts, or run it yourself (no limit).", 400)
            start_run(request, s)
        except Refused as exc:
            body = f'{check_intro(s.own, limits, exc.message)}{draft_form(text[: limits.max_draft_chars])}'
            r = page("Check my draft (live)", body, request, s)
            r.status_code = exc.status
            return r

        def run() -> tuple[str, dict]:
            with s.lock:
                st, docs, _ = current(s)
                report = check_draft(text, Library.over(st, docs)).as_dict()
                return draft_report_html(report, docs, LIVE_LINKS, receipt=draft_receipt(text, report, docs)), report

        try:
            html_report, _ = await run_in_threadpool(run)
        finally:
            end_run(s)
        body = f'{check_intro(s.own, limits)}{draft_form(text)}{html_report}'
        return page("Check my draft (live)", body, request, s)

    questionnaires = PerAddress(limits.questionnaires_per_hour, clock)

    @api.get("/questionnaire", response_class=HTMLResponse)
    def questionnaire_page(request: Request) -> HTMLResponse:
        s, ended = session_of(request)
        st, _, own = current(s)
        chars = (sum(len(p.text) for p in st.passages.values()) / max(len(st.passages), 1)) if own else sample_chars
        notice = f'<p class="notice" role="status">{e(ENDED.format(idle=limits.idle_minutes))}</p>' if ended else ""
        return page("Questionnaire (live)", f'<div class="wrap">{notice}</div>{questionnaire_body(s.own, limits, chars)}',
                    request, s)

    async def questions_from(request: Request):
        """The questions file from a form, read (a few hundred rows at most), or Refused with the reason."""
        from fastapi.concurrency import run_in_threadpool

        from .questionnaire import QuestionnaireError, read_questions

        try:
            form = await request.form(max_files=1, max_fields=6)
        except TooLarge:
            raise
        except Exception:  # noqa: BLE001
            raise Refused("Send one questions file at a time, from this page.", 400) from None
        item = form.get("file")
        fields = {k: str(v) for k, v in form.items() if not isinstance(v, UploadFile)}
        if not isinstance(item, UploadFile) or not item.filename:
            raise Refused("Choose a .csv or .xlsx file of questions first.", 400)
        data = await item.read()
        await form.close()
        if len(data) > limits.max_questionnaire_bytes:
            raise Refused(f"The questions file is larger than {limits.max_questionnaire_bytes // 1_000_000} MB.", 413)
        try:
            q = await run_in_threadpool(read_questions, item.filename, data, limits.max_questionnaire_rows)
        except QuestionnaireError as exc:
            raise Refused(f"{item.filename}: {exc}.", 400) from None
        return q, item.filename, fields

    @api.post("/api/questionnaire/preview")
    async def questionnaire_preview(request: Request) -> JSONResponse:
        """How many questions, from which column, and the estimate per model: before anything is asked."""
        s, _ = session_of(request)
        try:
            require_script(request)
            if not checks.take(address(request)):
                raise Refused(f"Too many checks from your address: up to {limits.key_checks_per_hour} an hour.", 429)
            q, name, _ = await questions_from(request)
        except Refused as exc:
            return refused(exc)
        st, _, own = current(s)
        chars = (sum(len(p.text) for p in st.passages.values()) / max(len(st.passages), 1)) if own else sample_chars
        per = {m: {"typical_usd": round(len(q.rows) * estimate(m, chars)[0], 4), "most_usd": round(len(q.rows) * estimate(m, chars)[1], 4)}
               for m in MODELS}
        return JSONResponse({"file": name, "questions": len(q.rows), "column": q.columns[q.question_col],
                             "skipped_blank": q.skipped_blank, "first": q.questions[:3], "estimate": per})

    @api.post("/api/questionnaire")
    async def questionnaire_run(request: Request) -> Response:
        """Answer every question, streaming each row, under the visitor's cap; the spreadsheet comes back in the last event."""
        import base64

        from .questionnaire import StopRun, about_sheet, answer_all, summary, write_csv, write_xlsx

        s, ended = session_of(request)
        try:
            require_script(request)
            key = visitor_key(request)
            q, name, fields = await questions_from(request)
            model = fields.get("model") or DEFAULT_MODEL
            if model not in MODELS:
                raise Refused("Choose Claude Haiku 5.5, Sonnet 5.5 or Opus 5.5.", 400)
            try:
                cap = float(fields.get("cap") or limits.default_questionnaire_cap_usd)
            except ValueError:
                raise Refused("The cap must be a number of dollars.", 400) from None
            if not 0.01 <= cap <= limits.max_cap_usd:
                raise Refused(f"The cap must be between $0.01 and ${limits.max_cap_usd:.2f}.", 400)
            if ended and fields.get("documents") == "own":
                raise Refused(ENDED.format(idle=limits.idle_minutes), 410, ended=True)
            if not questionnaires.take(address(request)):
                raise Refused(f"You have run the {limits.questionnaires_per_hour} questionnaires an hour this server allows "
                              f"one address. Try again later, or run it yourself (cited-answers questionnaire).", 429)
            s, new = start_run(request, s, create=True)
        except Refused as exc:
            return refused(exc)
        left = runs.left(address(request))

        def job(emit: Callable[[dict], None]) -> dict:
            with s.lock:
                st, docs, _ = current(s)
                client = None
                if key is None:
                    emit({"stage": f"No key: the no-model stand-in answers the {len(q.rows)} questions, for nothing."})
                    llm, judge, meter = extractive_llm(), None, None
                    answered_by = "the no-model stand-in (it copies the passage sentence that best covers the question)"
                    judged_by = "the heuristic stand-in (numbers must match and most words overlap); it flags, never removes"
                else:
                    emit({"stage": "Checking your key with Anthropic (this costs nothing)…"})
                    client = anthropic_client(key, url)
                    try:
                        client.models.list(limit=1)
                    except Exception as exc:  # noqa: BLE001
                        client.close()
                        raise Refused(plain_error(exc), 200) from None
                    meter = Meter(cap, clock() + limits.questionnaire_seconds, clock, on_spend=lambda u: emit({"spend": spend(u)}),
                                  what="questionnaire", seconds=limits.questionnaire_seconds)
                    llm = Metered(AnthropicLLM(model, client=client), meter)
                    judge = Metered(AnthropicLLM(JUDGE_MODEL, client=client), meter)
                    answered_by, judged_by = f"{MODELS[model]} ({model}), on the visitor's key", f"{MODELS[JUDGE_MODEL]} ({JUDGE_MODEL})"

                def answer_one(question: str):
                    before = meter.usage.cost_usd if meter else 0.0
                    try:
                        reply = ask(question, st, embedder, reranker, llm, search_settings, judge=judge,
                                    on_unsupported="drop" if judge else "flag")
                    except Refused as exc:
                        raise StopRun(exc.message) from None
                    except Exception as exc:  # noqa: BLE001 - Anthropic's refusal stops the run, plainly; the rest say so
                        import anthropic

                        if isinstance(exc, anthropic.AnthropicError):
                            raise StopRun(plain_error(exc)) from None
                        raise
                    return reply, ((meter.usage.cost_usd or 0.0) - (before or 0.0)) if meter else 0.0

                def progress(i: int, of: int, row) -> None:
                    emit({"stage": f"{i} of {of}: " + ("answered" if row.outcome == "answered" else
                                                       f"not answered ({row.error})" if row.error else "not covered")
                          + f" \u2014 {row.question[:90]}", "progress": [i, of]})

                try:
                    rows = answer_all(q.questions, answer_one, st, docs, progress, heuristic=judge is None)
                finally:
                    if meter is not None:
                        s.spent = s.spent + meter.usage
                    if client is not None:
                        client.close()
                stem = Path(name).stem[:60] or "questions"
                xlsx = write_xlsx(q, rows, about_sheet(answered_by, judged_by, docs, rows, name))
                return {"summary": summary(rows), "standin": key is None, "left": left,
                        "spend": spend(meter.usage) if meter else None,
                        "files": [{"name": f"{stem} - answers.xlsx", "data": base64.b64encode(xlsx).decode(),
                                   "type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"},
                                  {"name": f"{stem} - answers.csv", "data": base64.b64encode(write_csv(q, rows)).decode(),
                                   "type": "text/csv"}]}

        return stream(job, s, request, new)

    @api.get("/changes/{name}", response_class=HTMLResponse)
    def changes(request: Request, name: str, to: str = Query("", max_length=200)) -> HTMLResponse:
        """What changed from an outdated document to the one that replaces it, among the session's documents."""
        from .versions import TooLarge as TooLargeToCompare
        from .versions import compare_json

        s, ended = session_of(request)
        _, docs, _ = current(s)
        old = docs.get(name)
        newer = docs.get(to or (old.meta.superseded_by if old else "") or "")
        if old is None or newer is None:
            why = ENDED.format(idle=limits.idle_minutes) if ended else "There is no such pair of versions in this session."
            r = page("Not found", f'<article class="item"><h1>Not found</h1><p>{e(why)}</p></article>', request, s)
            r.status_code = 404
            return r
        try:
            cmp = compare_json(old, newer, limits.max_compare_sentences)
        except TooLargeToCompare as exc:
            r = page("Too large to compare", f'<article class="item"><h1>Too large to compare</h1><p>{e(str(exc))}</p></article>',
                     request, s)
            r.status_code = 413
            return r
        return page(f"What changed: {old.title}", changes_body(cmp, old, newer, LIVE_LINKS), request, s)

    @api.get("/scores", response_class=HTMLResponse)
    def scores(request: Request) -> HTMLResponse:
        s, _ = session_of(request)
        path = results / "experiments.json"
        grid = json.loads(path.read_text(encoding="utf-8"))["experiments"] if path.exists() else []
        return page("Scores", scores_page(grid, "Scores on the question set: the no-model path"), request, s)

    @api.get("/health")
    @api.get("/healthz")
    def health() -> dict[str, Any]:
        return {"ok": True, "public": True, "documents": len(samples), "passages": len(store.passages), "engines": engines,
                "sessions": len(sessions.all), "sessions_with_documents": sessions.with_documents(), "runs_now": slots.busy,
                "anthropic_host": urlsplit(url).hostname, "limits": limits.__dict__}

    # -- the API the page uses --

    @api.post("/api/key")
    def key_check(request: Request) -> JSONResponse:
        """Checks the visitor's key with Anthropic. The key is not kept, so this needs no session and makes none."""
        try:
            require_script(request)
            key = visitor_key(request)
            if key is None:
                raise Refused("Paste your Anthropic API key first.", 400)
            if not checks.take(address(request)):
                raise Refused(f"Too many key checks from your address: up to {limits.key_checks_per_hour} an hour.", 429)
        except Refused as exc:
            return refused(exc)
        try:
            check_key(key, url)
            return JSONResponse({"ok": True, "message": "Anthropic accepted this key."})
        except Refused as exc:  # the check ran and Anthropic said no: an answer, not a failed request
            return JSONResponse({"ok": False, "error": exc.message})

    @api.post("/api/ask")
    async def ask_live(request: Request) -> Response:
        s, ended = session_of(request)
        try:
            require_script(request)
            key = visitor_key(request)
            try:
                body = await request.json()
            except ValueError:
                raise Refused("The question did not arrive as JSON.", 400) from None
            q = str(body.get("question") or "").strip()
            model = str(body.get("model") or DEFAULT_MODEL)
            if not q:
                raise Refused("Type a question first.", 400)
            if len(q) > limits.max_question_chars:
                raise Refused(f"Questions are up to {limits.max_question_chars} characters here.", 400)
            if model not in MODELS:
                raise Refused("Choose Claude Haiku 5.5, Sonnet 5.5 or Opus 5.5.", 400)
            try:
                cap = float(body.get("cap", limits.default_cap_usd))
            except (TypeError, ValueError):
                raise Refused("The cap must be a number of dollars.", 400) from None
            if not 0.01 <= cap <= limits.max_cap_usd:
                raise Refused(f"The cap must be between $0.01 and ${limits.max_cap_usd:.2f}.", 400)
            if ended and body.get("documents") == "own":
                raise Refused(ENDED.format(idle=limits.idle_minutes), 410, ended=True)
            s, new = start_run(request, s, create=True)
        except Refused as exc:
            return refused(exc)
        left = runs.left(address(request))

        def job(emit: Callable[[dict], None]) -> dict:
            with s.lock:
                st, docs, _ = current(s)
                stages = {"searched": lambda d: f"Searched the documents by meaning and by words: {d['passages']} passages sent.",
                          "answering": lambda d: (f"Asking {MODELS[model]}…" if key else "The stand-in is picking a sentence…"),
                          "quotes checked": lambda d: (f"Checked each quote in code: {d['kept']} found in its passage"
                                                       + (f", {d['dropped']} not found and removed." if d["dropped"] else ".")),
                          "judging": lambda d: f"Claude Haiku 5.5 is checking support: sentence {d['n']} of {d['of']}…"}

                def progress(stage: str, **d: Any) -> None:
                    emit({"stage": stages[stage](d)})

                if key is None:
                    emit({"stage": "No key: the no-model stand-in answers."})
                    reply = ask(q, st, embedder, reranker, extractive_llm(), search_settings, judge=None, on_unsupported="flag",
                                progress=progress)
                    r = answer_receipt(reply, st, docs, STANDIN_BY, HEURISTIC_BY)
                    return {"html": labelled(answer_page(q, reply, st, docs, LIVE_LINKS, receipt=r), standin_label()),
                            "standin": True, "left": left}
                emit({"stage": "Checking your key with Anthropic (this costs nothing)…"})
                client = anthropic_client(key, url)
                try:
                    try:
                        client.models.list(limit=1)
                    except Exception as exc:  # noqa: BLE001
                        raise Refused(plain_error(exc), 200) from None
                    meter = Meter(cap, clock() + limits.run_seconds, clock,
                                  on_spend=lambda u: emit({"spend": spend(u)}))
                    llm = Metered(AnthropicLLM(model, client=client), meter)
                    judge = Metered(AnthropicLLM(JUDGE_MODEL, client=client), meter)
                    try:
                        reply = ask(q, st, embedder, reranker, llm, search_settings, judge=judge, on_unsupported="drop",
                                    progress=progress)
                    finally:
                        s.spent = s.spent + meter.usage
                finally:
                    client.close()
                    del client
                r = answer_receipt(reply, st, docs, f"{MODELS[model]} ({model})", f"{MODELS[JUDGE_MODEL]} ({JUDGE_MODEL})")
                return {"html": labelled(answer_page(q, reply, st, docs, LIVE_LINKS, receipt=r), model_label(model, meter.usage)),
                        "spend": spend(meter.usage),
                        "session_spend": spend(s.spent), "left": left}

        return stream(job, s, request, new)

    @api.post("/api/documents")
    async def upload(request: Request) -> Response:
        s, ended = session_of(request)
        try:
            require_script(request)
            key = visitor_key(request)
            if s.own is None and sessions.with_documents() >= limits.max_sessions_with_documents:
                raise Refused("Busy: this small server is holding as many visitors' documents as it can. Try again in a few "
                              "minutes, or use the sample documents.", 503)
            try:
                form = await request.form(max_files=limits.max_files, max_fields=4)
            except TooLarge:
                raise
            except Exception:  # noqa: BLE001 - too many files, or a body that is not a form
                raise Refused(f"Upload up to {limits.max_files} files at a time, as the page does.", 400) from None
            files = []
            for item in form.getlist("files"):
                if isinstance(item, UploadFile):
                    files.append((item.filename or "", await item.read()))
            await form.close()
            if not files:
                raise Refused("Choose one or more files first.", 400)
            kept, refusals = check_batch(files, s.own, limits)
            if not kept:
                raise Refused("Nothing was added: " + "; ".join(refusals) + ".", 400, refused=refusals)
            s, new = start_run(request, s, create=True)
        except Refused as exc:
            return refused(exc)
        left = runs.left(address(request))

        def job(emit: Callable[[dict], None]) -> dict:
            if key is not None:  # a key given with the upload must work; without one the stand-in answers
                emit({"stage": "Checking your key with Anthropic (this costs nothing)…"})
                check_key(key, url)
            with s.lock:
                own = s.own or Own()
                skipped = list(refusals)
                read: list[tuple[Document, int]] = []
                for name, data in kept:
                    emit({"stage": f"Reading {name}…"})
                    left_chars = limits.max_text_chars - own.chars - sum(len(d.text) for d, _ in read) + (
                        len(own.documents[name].text) if name in own.documents else 0)
                    try:
                        read.append((read_upload(name, data, limits, max(left_chars, 0)), len(data)))
                    except ValueError as exc:
                        skipped.append(f"{name}: {exc}")
                        emit({"stage": f"Not added: {name} {exc}."})
                    except Exception as exc:  # noqa: BLE001 - one unreadable file does not stop the others
                        log.error("live: reading an upload failed with %s", type(exc).__name__)
                        skipped.append(f"{name}: could not be read")
                        emit({"stage": f"Not added: {name} could not be read."})
                if not read:
                    raise Refused("Nothing was added: " + "; ".join(skipped) + ".", 200, refused=skipped)
                total = sum(len(split(d, settings.size)) for d, _ in read)
                done = 0
                for doc, size in read:
                    passages = split(doc, settings.size)
                    vectors = []
                    for batch in embed_batches(passages):
                        with embed_lock:
                            vectors.extend(embedder.embed([p.indexed_text for p in batch], kind="passage"))
                        done += len(batch)
                        emit({"stage": f"Embedding passages on this server: {done} of {total}…", "progress": [done, total]})
                    own.store.replace_document(doc, passages, np.asarray(vectors, dtype=np.float32), embedder.id)
                    own.documents[doc.name] = doc
                    own.sizes[doc.name] = size
                s.own = own
                chars = sum(len(p.text) for p in own.store.passages.values()) / max(len(own.store.passages), 1)
                return {"panel": docs_panel(own, limits), "models": model_options(chars), "added": [d.name for d, _ in read],
                        "refused": skipped, "left": left,
                        "notice": ENDED.format(idle=limits.idle_minutes) if ended else ""}

        return stream(job, s, request, new)

    @api.post("/api/documents/samples")
    def use_samples(request: Request) -> JSONResponse:
        s, _ = session_of(request)
        try:
            require_script(request)
        except Refused as exc:
            return refused(exc)
        with s.lock:
            s.own = None
        return JSONResponse({"ok": True})

    @api.post("/api/session/end")
    def end_session(request: Request) -> JSONResponse:
        try:
            require_script(request)
        except Refused as exc:
            return refused(exc)
        sid = request.cookies.get(COOKIE)
        if sid:
            sessions.end(sid)
        r = JSONResponse({"ok": True, "message": "Session ended: your documents are deleted."})
        r.delete_cookie(COOKIE, path="/")
        return r

    @api.get("/api/ask")
    def api_ask(request: Request, q: str = Query(..., min_length=1, max_length=2000)) -> JSONResponse:
        """The JSON API: the stand-in, on the sample documents (a model answer needs the page, which sends the key)."""
        try:
            start_run(request)
        except Refused as exc:
            return refused(exc)
        try:
            reply = ask(q[: limits.max_question_chars], store, embedder, reranker, extractive_llm(), search_settings,
                        judge=None, on_unsupported="flag")
        finally:
            end_run()
        a = reply.answer
        return JSONResponse({
            "question": q, "outcome": a.outcome, "answered_by": "the no-model stand-in", "documents": "the sample documents",
            "sentences": [{"text": x.text, "quote": x.quote, "document": store.passage(x.passage_id).document,
                           "section": store.passage(x.passage_id).section, "match": x.located.how, "supported": x.supported,
                           "document_offsets": [store.passage(x.passage_id).start + x.located.start,
                                                store.passage(x.passage_id).start + x.located.end]} for x in a.sentences]})

    @api.exception_handler(Refused)
    async def on_refused(request: Request, exc: Refused) -> JSONResponse:
        return refused(exc)

    @api.exception_handler(TooLarge)
    async def on_too_large(request: Request, exc: TooLarge) -> JSONResponse:
        return JSONResponse({"error": too_large(limits)}, status_code=413)

    @api.exception_handler(Exception)
    async def on_error(request: Request, exc: Exception) -> Response:  # the Guard logs the kind of error
        return HTMLResponse('<!doctype html><title>Error</title><p>Something went wrong on this server. Nothing was kept; '
                            'go back and try again.</p>', status_code=500)

    return Guard(api, limits)


def too_large(lim: Limits) -> str:
    return f"Too large: a session holds up to {lim.max_files} files and {lim.max_total_bytes // 1_000_000} MB in all."


ROUTES = [(re.compile(r"^/documents/.+"), "/documents/{name}"), (re.compile(r"^/changes/.+"), "/changes/{name}"),
          (re.compile(r"^/static/.+"), "/static/{file}")]


def route_of(path: str) -> str:
    """The path as a route, without the names a visitor gave (their document names), for the access log."""
    for pattern, name in ROUTES:
        if pattern.match(path):
            return name
    return path if len(path) < 80 else path[:80] + "…"


class Guard:
    """The outermost layer: security headers on every response, a cap on request bodies, an access log line without
    headers or query strings, and no stack trace or exception text in the log or the response."""

    def __init__(self, app: FastAPI, limits: Limits):
        self.app, self.limits = app, limits
        self.state = app.state
        self.access = logging.getLogger("cited_answers.access")

    def __getattr__(self, name: str):  # TestClient and uvicorn see the FastAPI app's attributes
        return getattr(self.app, name)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        t0 = time.perf_counter()
        path = scope.get("path", "")
        limit = (self.limits.max_total_bytes + 512_000 if path == "/api/documents" else
                 self.limits.max_draft_bytes + max(self.limits.max_draft_chars * 4, 64_000) if path == "/check" else
                 self.limits.max_questionnaire_bytes + 64_000 if path.startswith("/api/questionnaire") else 64_000)
        headers = dict(scope.get("headers") or [])
        status = {"code": 500}
        try:
            declared = int(headers.get(b"content-length", b"0") or 0)
        except ValueError:
            declared = 0
        if declared > limit:
            await self._too_large(send)
            self._log(scope, 413, t0)
            return
        seen = {"bytes": 0}

        async def counted():
            message = await receive()
            if message["type"] == "http.request":
                seen["bytes"] += len(message.get("body", b""))
                if seen["bytes"] > limit:
                    raise TooLarge()
            return message

        async def secured(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                extra = [(b"content-security-policy", CSP.encode()), (b"x-content-type-options", b"nosniff"),
                         (b"referrer-policy", b"no-referrer"), (b"x-frame-options", b"DENY"),
                         (b"cross-origin-opener-policy", b"same-origin")]
                if not path.startswith("/static/"):
                    extra.append((b"cache-control", b"no-store"))
                names = {k.lower() for k, _ in message.get("headers", [])}
                message = {**message, "headers": [*message.get("headers", []), *[(k, v) for k, v in extra if k not in names]]}
                status["started"] = True
            await send(message)

        try:
            await self.app(scope, counted, secured)
        except TooLarge:
            if not status.get("started"):
                await self._too_large(send)
            status["code"] = 413
        except Exception as exc:  # noqa: BLE001 - already answered with a plain page; log the kind of error only
            logging.getLogger("cited_answers.live").error("live: %s on %s", type(exc).__name__, route_of(path))
        self._log(scope, status["code"], t0)

    async def _too_large(self, send) -> None:
        body = json.dumps({"error": too_large(self.limits)}).encode()
        await send({"type": "http.response.start", "status": 413,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                                (b"content-security-policy", CSP.encode()), (b"x-content-type-options", b"nosniff")]})
        await send({"type": "http.response.body", "body": body})

    def _log(self, scope, status: int, t0: float) -> None:
        self.access.info("%s %s %d %.0fms", scope.get("method", "?"), route_of(scope.get("path", "")), status,
                         (time.perf_counter() - t0) * 1000)


def public_settings(base):
    """The hosted app's search: a real embedding model in the container (bge-small, downloaded when the image is built),
    hybrid search, no re-ranker (it lowered MRR, RESULTS.md), the in-memory store. Overridable through the usual variables."""
    env = os.environ
    return replace(base, embedder=env.get("CITED_ANSWERS_EMBEDDER") or "local:BAAI/bge-small-en-v1.5",
                   rerank=env.get("CITED_ANSWERS_RERANK") or "none", answerer="extractive", judge=None, support="",
                   store="memory", dsn="")
