"""The hosted app (PUBLIC_MODE=1): visitors' own documents and keys, sessions, limits and hardening.

Model calls go to a fake Anthropic API on this machine (fake_anthropic.py), so nothing here costs anything. The
embedder is the hashing stand-in, since CI installs no embedding model; the image runs bge-small (checked there).
"""

from __future__ import annotations

import gc
import html
import json
import os
import re
import socket
import tempfile
import time
import weakref
import zlib
from pathlib import Path

import pytest
from fake_anthropic import Fake
from fastapi.testclient import TestClient
from test_pdf import HANDBOOK

from cited_answers.cli import Settings
from cited_answers.live import (ENDED, KEY_LINE, LIMITS, Limits, Metered, Meter, Refused, blocked_address, live_app,
                                outbound_url_ok, read_upload)
from cited_answers.llm import AssistantMessage, Response, Usage

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = {"X-Requested-With": "cited-answers"}
# A fake key, unique enough to search for. Joined at run time, so the compiled test (its .pyc) does not hold it whole.
FAKE_KEY = "-".join(["sk", "ant", "test", "Kq7xW2" * 9])
SETTINGS = Settings(embedder="hashing", rerank="none")
DOC = b"# Visitor policy\n\n## Lanyards\n\nVisitors wear a vermilion lanyard and are met at reception.\n"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(scope="module")
def fake():
    f = Fake().start()
    yield f
    f.stop()


def make(fake, tmp_path, ip="203.0.113.7", **kw) -> TestClient:
    app = live_app(SETTINGS, tmp_path, anthropic_url=fake.url, sweep_every=None, **kw)
    return TestClient(app, client=(ip, 50000))


def events(r) -> list[dict]:
    assert r.headers["content-type"].startswith("text/event-stream"), (r.status_code, r.text)
    return [json.loads(line[6:]) for line in r.text.split("\n") if line.startswith("data: ")]


def keyed(key: str = FAKE_KEY) -> dict:
    return {**SCRIPT, "X-Anthropic-Key": key}


def ask(c: TestClient, question: str, key: str | None = None, **body) -> list[dict]:
    return events(c.post("/api/ask", json={"question": question, **body}, headers=keyed(key) if key else SCRIPT))


def upload(c: TestClient, files: list[tuple[str, bytes]], key: str = FAKE_KEY):
    return c.post("/api/documents", files=[("files", (n, d, "application/octet-stream")) for n, d in files], headers=keyed(key))


# ---- the page ----


def test_the_page_asks_for_the_key_as_the_brief_says_and_is_labelled_live(fake, tmp_path):
    c = make(fake, tmp_path)
    r = c.get("/")
    page = r.text
    assert "Your Anthropic API key" in page and KEY_LINE in page and 'href="https://console.anthropic.com/"' in page
    assert 'id="key" type="password"' in page and 'autocomplete="off"' in page
    assert '<p class="live"><b>Live.</b>' in page and '<p class="replay">' not in page and "replayed" not in page
    assert "Claude Haiku 5.5 (default)" in page and "Claude Sonnet 5.5" in page and "Claude Opus 5.5" in page
    assert 'id="cap"' in page and 'value="0.50"' in page and "Estimated cost with your key: about $" in page
    assert "Up to 5 files and 10 MB in all" in page and "10 questions or uploads an hour" in page and "30 minutes idle" in page
    assert "No key: the no-model stand-in answers." in page
    assert "set-cookie" not in r.headers  # a plain view holds nothing for the visitor, so it starts no session


def test_pages_carry_a_csp_and_load_no_third_party_script(fake, tmp_path):
    c = make(fake, tmp_path)
    for path in ("/", "/documents", "/scores", "/documents/it-security.md", "/static/live.js", "/healthz"):
        r = c.get(path)
        assert r.status_code == 200, path
        csp = r.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
        assert r.headers["x-content-type-options"] == "nosniff"
        if path.endswith((".js", "healthz")):
            continue
        scripts = re.findall(r"<script[^>]*>", r.text)
        assert scripts == ['<script src="/static/live.js" defer>'], (path, scripts)
        assert not re.search(r'(?:src|href)="(?:https?:)?//(?!console\.anthropic\.com)', r.text.replace(
            'href="https://console.anthropic.com/"', "")), path
        assert " style=" not in r.text and " on" + "click=" not in r.text


def test_the_browser_keeps_the_key_in_session_storage_and_sends_it_in_a_header_only():
    js = (ROOT / "src" / "cited_answers" / "static" / "live.js").read_text(encoding="utf-8")
    assert "sessionStorage" in js and "X-Anthropic-Key" in js
    assert "localStorage" not in js.replace("never in localStorage", "") and "document.cookie" not in js
    assert not re.search(r"fetch\([^)]*\?", js)  # no query strings on the page's requests
    assert "eval(" not in js and "new Function" not in js


def test_health_answers_when_ready(fake, tmp_path):
    h = make(fake, tmp_path).get("/healthz").json()
    assert h["ok"] and h["public"] and h["documents"] == 10 and h["passages"] == 72
    assert h["limits"]["max_files"] == 5 and h["anthropic_host"] == "127.0.0.1"


# ---- the stand-in, with no key ----


def test_a_stand_in_session_end_to_end(fake, tmp_path):
    c = make(fake, tmp_path)
    c.get("/")
    before = len(fake.requests)
    evs = ask(c, "How long must passwords be?")
    stages = [ev["stage"] for ev in evs if "stage" in ev]
    assert stages[0].startswith("No key: the no-model stand-in answers") and any("passages sent" in s for s in stages)
    done = evs[-1]
    assert done["done"] and done["standin"]
    assert '<b class="stamp">Stand-in</b>' in done["html"] and "not a model" in done["html"]
    assert len(fake.requests) == before  # no key, no call to Anthropic
    href = html.unescape(re.search(r'href="(/documents/[^"]+)">in the document', done["html"]).group(1))
    assert '<mark id="quote">Passwords must be at least 14 characters long.</mark>' in c.get(href).text
    # Without JavaScript, the plain link answers the same way, labelled.
    page = c.get("/", params={"q": "How long must passwords be?"}).text
    assert "Stand-in" in page and "14 characters" in page


def test_without_a_key_own_documents_are_read_and_the_stand_in_answers_them_labelled(fake, tmp_path):
    """Checking a draft needs no key, so a visitor may bring documents without one; the stand-in then answers them,
    stamped as the stand-in, and nothing is sent to Anthropic."""
    c = make(fake, tmp_path)
    before = len(fake.requests)
    r = c.post("/api/documents", files=[("files", ("a.md", DOC, "text/markdown"))], headers=SCRIPT)
    done = events(r)[-1]
    assert done["done"] and done["added"] == ["a.md"]
    evs = ask(c, "What colour lanyard do visitors wear?", documents="own")
    assert evs[-1]["standin"] and "vermilion" in evs[-1]["html"] and '<b class="stamp">Stand-in</b>' in evs[-1]["html"]
    assert len(fake.requests) == before
    r = c.post("/api/documents", files=[("files", ("b.md", DOC, "text/markdown"))], headers=keyed("sk-ant-invalid-0123456789"))
    assert "error" in events(r)[-1]  # a key given with an upload must still be one Anthropic accepts


# ---- the visitor's key ----


def test_the_key_is_never_written_anywhere(fake, tmp_path, monkeypatch, caplog, capfd):
    """A whole session with a fake key, against the fake API: the key reaches the fake API's auth header and appears
    nowhere else: not in logs, files, responses, the built site, or any other part of a request."""
    import logging

    caplog.set_level(logging.DEBUG)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    started = time.time()
    c = make(fake, tmp_path / "results")
    seen: list[str] = []

    def keep(r):
        seen.append(r.text)
        seen.append(json.dumps(dict(r.headers)))
        return r

    keep(c.get("/"))
    first = len(fake.requests)
    assert keep(c.post("/api/key", headers=keyed())).json()["ok"] is True
    r = keep(upload(c, [("visitor-policy.md", DOC), ("handbook.pdf", HANDBOOK),
                        ("page.html", b"<html><head><title>Help page</title></head><body><h1>Help</h1><p>Call 0800 123 456 for help.</p></body></html>")]))
    done = events(r)[-1]
    assert done.get("done"), done
    assert sorted(done["added"]) == ["handbook.pdf", "page.html", "visitor-policy.md"]
    evs = events(keep(c.post("/api/ask", json={"question": "What colour lanyard do visitors wear?", "model": "claude-haiku-5-5"},
                             headers=keyed())))
    done = evs[-1]
    assert done.get("done"), evs
    assert "Claude Haiku 5.5" in done["html"] and "vermilion" in done["html"] and done["spend"]["usd"] > 0
    assert any("spend" in ev for ev in evs)  # the spend is shown during the run, not only after
    for path in ("/", "/documents", "/documents/visitor-policy.md", "/documents/page.html", "/healthz", "/scores"):
        keep(c.get(path))
    # The failures carry the key too, and must not echo it.
    keep(c.post("/api/key", headers=keyed(FAKE_KEY + "invalid")))
    events(keep(c.post("/api/ask", json={"question": "What colour lanyard?"}, headers=keyed(FAKE_KEY + "nocredit"))))
    keep(c.post("/api/key", headers=keyed(FAKE_KEY + " with a space")))
    keep(c.post("/api/session/end", headers=keyed()))

    from cited_answers.replay import build_site

    build_site(ROOT / "replay" / "data", work / "_site")

    secret = FAKE_KEY
    assert not any(secret in s for s in seen), "a response carried the key"
    assert secret not in caplog.text
    out, err = capfd.readouterr()
    assert secret not in out and secret not in err
    for folder in (tmp_path, ROOT, Path(tempfile.gettempdir())):
        for f in folder.rglob("*"):
            if any(part in (".git", ".venv", "node_modules") for part in f.parts) or not f.is_file():
                continue
            try:
                if f.stat().st_mtime >= started - 1:
                    assert secret.encode() not in f.read_bytes(), f
            except (PermissionError, OSError):
                continue
    sent = fake.requests[first:]
    assert sent and all(r["path"].split("?")[0] in ("/v1/models", "/v1/messages") for r in sent)
    for r in sent:
        h = {k.lower(): v for k, v in r["headers"].items()}
        assert secret not in r["path"] and secret not in r["body"]
        assert secret not in json.dumps({k: v for k, v in h.items() if k not in ("authorization", "x-api-key")})


@pytest.mark.parametrize("key, where, words", [
    ("sk-ant-test-invalid-000000", "key", "did not accept this key"),
    ("sk-ant-test-ratelimited-000", "key", "rate-limiting this key"),
    ("sk-ant-test-nocredit-000000", "ask", "no credit left"),
    ("sk-ant-test-overloaded-0000", "ask", "overloaded"),
])
def test_anthropics_errors_are_shown_plainly(fake, tmp_path, key, where, words):
    c = make(fake, tmp_path)
    if where == "key":
        r = c.post("/api/key", headers=keyed(key))
        assert r.status_code == 200 and r.json()["ok"] is False and words in r.json()["error"]
    else:
        assert c.post("/api/key", headers=keyed(key)).json()["ok"]
        last = ask(c, "How long must passwords be?", key)[-1]
        assert words in last["error"] and "Traceback" not in last["error"]


def test_a_key_that_is_not_shaped_like_one_is_refused_before_anything_is_sent(fake, tmp_path):
    c = make(fake, tmp_path)
    before = len(fake.requests)
    for bad in ("sk-proj-abcdefghijklmnop", "sk-ant-has a space in it", "sk-ant-\nnewline"):
        r = c.post("/api/key", headers={**SCRIPT, "X-Anthropic-Key": bad.replace("\n", "")} if "\n" in bad else keyed(bad))
        assert r.status_code == 400 and "does not look like an Anthropic API key" in r.json()["error"]
    assert len(fake.requests) == before


def test_the_servers_own_keys_are_never_used(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-server-own-key-not-for-visitors")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "server-token")
    c = make(fake, tmp_path)
    assert not any(k.startswith("ANTHROPIC_") for k in os.environ)
    before = len(fake.requests)
    assert ask(c, "How long must passwords be?")[-1]["standin"]  # no key given: the stand-in, not the server's key
    done = ask(c, "How long must passwords be?", FAKE_KEY)[-1]
    assert done["done"] and "Claude Haiku 5.5" in done["html"]
    for r in fake.requests[before:]:
        h = json.dumps(r["headers"])
        assert "server-own-key" not in h and "server-token" not in h and FAKE_KEY in h


def test_requests_without_the_pages_header_are_refused(fake, tmp_path):
    c = make(fake, tmp_path)
    assert c.post("/api/ask", json={"question": "x"}).status_code == 403
    assert c.post("/api/key", headers={"X-Anthropic-Key": FAKE_KEY}).status_code == 403


# ---- what a run may spend ----


class _Priced:
    """A stand-in model with Claude Haiku 5.5's prices: each call costs `cost`."""

    provider, model, spec = "anthropic", "claude-haiku-5-5", "anthropic:claude-haiku-5-5"

    def __init__(self, cost: float):
        self.cost, self.calls = cost, 0

    def complete(self, **kw):
        self.calls += 1
        return Response(AssistantMessage("{}"), "end", Usage(100, 50, cost_usd=self.cost, cost_source="price_table"),
                        "anthropic", self.model, 1.0)


def test_a_run_stops_before_a_call_that_could_pass_the_cap():
    from cited_answers.llm import UserMessage

    llm = _Priced(0.0015)
    meter = Meter(cap=0.002, deadline=time.monotonic() + 60)
    m = Metered(llm, meter)
    m.complete(system="s", messages=[UserMessage("q")], max_tokens=1500)  # at most ~$0.00075: allowed
    with pytest.raises(Refused, match="past your cap of \\$0.0020"):
        m.complete(system="s", messages=[UserMessage("q")], max_tokens=1500)
    assert llm.calls == 1 and meter.usage.cost_usd == pytest.approx(0.0015)


def test_a_cap_too_low_for_the_model_stops_the_question_before_any_model_call(fake, tmp_path):
    c = make(fake, tmp_path)
    before = len(fake.requests)
    last = ask(c, "How long must passwords be?", FAKE_KEY, model="claude-opus-5-5", cap=0.01)[-1]
    assert last["stopped"] and "past your cap of $0.010" in last["error"]
    assert [r["path"].split("?")[0] for r in fake.requests[before:]] == ["/v1/models"]  # only the free key check


def test_out_of_range_caps_and_unknown_models_are_refused(fake, tmp_path):
    c = make(fake, tmp_path)
    for body, words in (({"cap": 0}, "between $0.01"), ({"cap": 50}, "between $0.01"), ({"model": "gpt-9"}, "Choose Claude")):
        r = c.post("/api/ask", json={"question": "q", **body}, headers=keyed())
        assert r.status_code == 400 and words in r.json()["error"]


# ---- uploads: limits and type checks ----


def bomb_pdf(expanded: int) -> bytes:
    """A small PDF whose one content stream inflates to `expanded` bytes of text operators."""
    c = zlib.compressobj(6)
    chunk = b"BT /F1 11 Tf 72 720 Td " + b"(Hello world) Tj " * 60_000 + b"ET\n"
    body = b"".join(c.compress(chunk) for _ in range(expanded // len(chunk))) + c.flush()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
            b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(body) + body + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def test_a_file_that_is_not_what_its_name_says_is_refused():
    with pytest.raises(ValueError, match="is not a PDF"):
        read_upload("report.pdf", b"Just some text, renamed.\n")
    with pytest.raises(ValueError, match="is a PDF: name it .pdf"):
        read_upload("notes.txt", HANDBOOK)
    with pytest.raises(ValueError, match="zip archive"):
        read_upload("letter.md", b"PK\x03\x04" + b"\x00" * 40)
    with pytest.raises(ValueError, match="binary data"):
        read_upload("program.txt", b"MZ\x90\x00\x03\x00\x00\x00")
    with pytest.raises(ValueError, match="not UTF-8"):
        read_upload("latin.txt", "caf\xe9".encode("latin-1"))


def test_a_zip_bomb_like_pdf_is_refused_quickly_and_the_server_carries_on(fake, tmp_path):
    bomb = bomb_pdf(200_000_000)
    assert len(bomb) < 1_000_000  # under the upload limit, two hundred times that once inflated
    c = make(fake, tmp_path)
    t0 = time.perf_counter()
    evs = events(upload(c, [("bomb.pdf", bomb), ("fine.md", DOC)]))
    assert time.perf_counter() - t0 < 30
    assert any("bomb.pdf" in ev.get("stage", "") and "exhaust a reader" in ev["stage"] for ev in evs), evs
    done = evs[-1]
    assert done["added"] == ["fine.md"] and any(r.startswith("bomb.pdf:") for r in done["refused"])
    assert c.get("/healthz").status_code == 200


def test_a_pdf_too_big_to_read_in_memory_is_stopped_by_the_child_process_limits():
    from cited_answers.pdfwork import PdfLimits, read_isolated

    with pytest.raises(ValueError, match="exhaust a reader"):  # 15 MB passes pypdf's stream limit, not the memory cap
        read_isolated(bomb_pdf(15_000_000), PdfLimits(memory_bytes=200_000_000))


def test_an_over_size_upload_is_refused_before_it_is_read(fake, tmp_path):
    c = make(fake, tmp_path)
    big = b"x" * (LIMITS.max_total_bytes + 600_000)
    r = c.post("/api/documents", files=[("files", ("big.txt", big, "text/plain"))], headers=keyed())
    assert r.status_code == 413 and "up to 5 files and 10 MB in all" in r.json()["error"]


def test_a_body_that_grows_past_the_limit_without_saying_its_size_is_refused(fake, tmp_path):
    c = make(fake, tmp_path)

    def chunks():
        for _ in range(12):
            yield b"x" * 1_000_000

    r = c.post("/api/ask", content=chunks(), headers={**SCRIPT, "Content-Type": "application/json"})
    assert r.status_code == 413 and "Too large" in r.json()["error"]


def test_the_session_totals_count_files_bytes_and_text(fake, tmp_path):
    c = make(fake, tmp_path, limits=Limits(max_total_bytes=1_000_000, max_text_chars=2_000))
    r = upload(c, [("a.md", DOC), ("b.txt", b"y" * 1_100_000)])
    done = events(r)[-1]
    assert done["added"] == ["a.md"] and "up to 1 MB of files in all" in done["refused"][0]
    long = b"# Long\n\n" + b"word " * 1000
    done = events(upload(c, [("long.md", long)]))[-1]
    assert "characters of text" in done["error"]
    six = [(f"f{i}.md", DOC) for i in range(6)]
    assert upload(c, six).status_code == 400
    r = upload(c, [("tool.exe", b"MZ"), ("notes.pptx", b"PK\x03\x04")])
    assert r.status_code == 400 and "only PDF, Word (.docx), Excel (.xlsx), CSV, .txt, .md and .html" in r.json()["error"]


def test_uploads_stay_in_memory_not_in_temporary_files(fake, tmp_path, monkeypatch):
    rolled = []
    monkeypatch.setattr(tempfile.SpooledTemporaryFile, "rollover", lambda self: rolled.append(1))
    c = make(fake, tmp_path)
    text = b"# Notes\n\n" + (b"A line of notes about the office. " * 60_000)[:3_000_000]
    r = upload(c, [("notes.md", text)])
    assert r.status_code == 200 and not rolled


def test_an_html_page_becomes_sections_and_its_scripts_and_links_are_not_kept(fake, tmp_path):
    page = (b"<html><head><title>Help desk</title><script>steal()</script><style>p{}</style></head><body>"
            b"<h1>Help desk</h1><h2>Hours</h2><p>The help desk opens at 08:30 &amp; closes at 17:00.</p>"
            b"<ul><li>Call 0800 123 456</li></ul><img src=\"http://169.254.169.254/latest/meta-data/\" alt=\"x\"></body></html>")
    doc = read_upload("help.html", page)
    assert doc.title == "Help desk" and "steal()" not in doc.text and "p{}" not in doc.text
    assert "## Hours\n\nThe help desk opens at 08:30 & closes at 17:00." in doc.text and "- Call 0800 123 456" in doc.text
    assert "169.254" not in doc.text


# ---- sessions ----


def test_one_visitors_documents_are_never_visible_to_another(fake, tmp_path):
    app = live_app(SETTINGS, tmp_path, anthropic_url=fake.url, sweep_every=None)
    a, b = TestClient(app, client=("203.0.113.10", 1)), TestClient(app, client=("203.0.113.11", 1))
    a.get("/"), b.get("/")
    assert events(upload(a, [("visitor-policy.md", DOC)]))[-1]["added"] == ["visitor-policy.md"]
    assert "vermilion" in ask(a, "What colour lanyard do visitors wear?", FAKE_KEY)[-1]["html"]
    assert b.get("/documents/visitor-policy.md").status_code == 404
    assert "Visitor policy" not in b.get("/documents").text and "Visitor policy" not in b.get("/").text
    for key in (None, FAKE_KEY):
        assert "vermilion" not in json.dumps(ask(b, "What colour lanyard do visitors wear?", key))
    assert a.cookies.get("ca_session") and b.cookies.get("ca_session") != a.cookies.get("ca_session")
    assert "vermilion" not in b.get("/api/ask", params={"q": "What colour lanyard do visitors wear?"}).text
    forged = TestClient(app, client=("203.0.113.12", 1), cookies={"ca_session": "not-a-session-id"})
    assert forged.get("/documents/visitor-policy.md").status_code == 404


def test_session_expiry_deletes_the_documents(fake, tmp_path):
    clock = Clock()
    c = make(fake, tmp_path, clock=clock)
    c.get("/")
    sessions = c.app.state.sessions
    events(upload(c, [("visitor-policy.md", DOC)]))
    sid = c.cookies.get("ca_session")
    own = weakref.ref(sessions.all[sid].own)
    store = weakref.ref(sessions.all[sid].own.store)
    clock.now += 29 * 60
    assert c.get("/documents/visitor-policy.md").status_code == 200  # 29 minutes: still there, and touched
    clock.now += 31 * 60
    assert sessions.sweep() == 1 and sid not in sessions.all
    gc.collect()
    assert own() is None and store() is None  # the documents and their index are gone from memory
    r = c.get("/documents/visitor-policy.md")
    assert r.status_code == 404 and "Your earlier session had ended" in r.text
    assert c.cookies.get("ca_session") != sid  # a fresh session from here on, with the sample documents
    assert "Your earlier session had ended" not in c.get("/").text and "the ten sample documents" in c.get("/").text


def test_ending_the_session_deletes_the_documents_at_once(fake, tmp_path):
    c = make(fake, tmp_path)
    c.get("/")
    events(upload(c, [("visitor-policy.md", DOC)]))
    sid = c.cookies.get("ca_session")
    assert c.post("/api/session/end", headers=SCRIPT).json()["ok"]
    assert sid not in c.app.state.sessions.all


def test_a_restart_tells_the_visitor_their_session_was_lost(fake, tmp_path):
    first = make(fake, tmp_path)
    first.get("/")
    events(upload(first, [("visitor-policy.md", DOC)]))
    cookie = first.cookies.get("ca_session")
    restarted = live_app(SETTINGS, tmp_path, anthropic_url=fake.url, sweep_every=None)
    page = TestClient(restarted, cookies={"ca_session": cookie}).get("/").text
    assert ENDED.split(" (")[0] in page and "the ten sample documents" in page
    # A page loaded before the restart asks about the visitor's own documents: told plainly, nothing is run.
    r = TestClient(restarted, cookies={"ca_session": cookie}).post(
        "/api/ask", json={"question": "What colour lanyard?", "documents": "own"}, headers=keyed())
    assert r.status_code == 410 and r.json()["ended"] and "were deleted" in r.json()["error"]


# ---- sessions are made when there is something to keep, and the cap never locks a visitor out ----

VIEWS = ("/", "/documents", "/documents/it-security.md", "/check", "/questionnaire", "/scores", "/healthz", "/api/ask?q=passwords",
         "/?q=How+long+must+passwords+be%3F", "/documents/not-a-document.md")


def held(c: TestClient) -> int:
    return len(c.app.state.sessions.all)


def test_a_plain_view_creates_no_session(fake, tmp_path):
    c = make(fake, tmp_path)
    for path in VIEWS:
        r = c.get(path)
        assert r.status_code in (200, 404), path
        assert "set-cookie" not in r.headers, path
    assert held(c) == 0 and not c.cookies.get("ca_session")
    assert c.get("/healthz").json()["sessions"] == 0


def test_a_script_that_only_views_pages_fills_nothing(fake, tmp_path):
    """The bug: every GET of / made a session, so about 2,000 requests in 30 minutes filled the cap. Now a view holds nothing."""
    c = make(fake, tmp_path, limits=Limits(max_sessions=5))
    for i in range(300):
        assert c.get("/" if i % 2 else "/documents").status_code == 200
    assert held(c) == 0
    assert ask(c, "How long must passwords be?")[-1]["done"] and held(c) == 1  # a real visitor is still served


def test_the_first_real_action_makes_the_session(fake, tmp_path):
    c = make(fake, tmp_path)
    assert c.get("/").status_code == 200 and held(c) == 0
    r = c.post("/api/ask", json={"question": "How long must passwords be?"}, headers=SCRIPT)
    assert events(r)[-1]["done"] and held(c) == 1
    cookie = r.headers["set-cookie"]
    assert "ca_session=" in cookie and "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
    sid = c.cookies.get("ca_session")
    assert sid in c.app.state.sessions.all
    assert ask(c, "How long must passwords be?")[-1]["done"] and held(c) == 1 and c.cookies.get("ca_session") == sid  # reused


@pytest.mark.parametrize("act", ["upload", "keyed ask", "questionnaire"])
def test_each_kind_of_first_action_makes_the_session(fake, tmp_path, act):
    c = make(fake, tmp_path)
    c.get("/")
    assert held(c) == 0
    if act == "upload":
        assert events(upload(c, [("visitor-policy.md", DOC)]))[-1]["added"] == ["visitor-policy.md"]
    elif act == "keyed ask":
        assert ask(c, "How long must passwords be?", FAKE_KEY)[-1]["done"]
    else:
        sheet = b"Question\nHow long must passwords be?\n"
        r = c.post("/api/questionnaire", files=[("file", ("q.csv", sheet, "text/csv"))], headers=SCRIPT)
        assert events(r)[-1]["done"]
    assert held(c) == 1 and c.cookies.get("ca_session") in c.app.state.sessions.all


def test_a_refused_request_makes_no_session(fake, tmp_path):
    """A request that is turned away before any work (no question, a bad cap, over the hourly limit) holds nothing either."""
    c = make(fake, tmp_path, limits=Limits(runs_per_hour=1))
    assert c.post("/api/ask", json={"question": " "}, headers=SCRIPT).status_code == 400
    assert c.post("/api/ask", json={"question": "How long must passwords be?", "cap": 99}, headers=SCRIPT).status_code == 400
    assert c.post("/api/ask", json={"question": "x"}).status_code == 403  # not from the page
    assert c.post("/api/documents", files=[("files", ("x.exe", b"MZ", "application/octet-stream"))], headers=SCRIPT).status_code == 400
    assert held(c) == 0
    assert ask(c, "How long must passwords be?")[-1]["done"] and held(c) == 1
    assert c.post("/api/ask", json={"question": "How long must passwords be?"}, headers=SCRIPT).status_code == 429
    assert held(c) == 1


def test_a_key_check_stores_nothing_so_it_makes_no_session(fake, tmp_path):
    c = make(fake, tmp_path)
    assert c.post("/api/key", headers=keyed()).json()["ok"] is True
    assert held(c) == 0


def test_the_keyless_journeys_work_with_no_session_at_all(fake, tmp_path):
    """The stand-in question and Check my draft answer from the sample documents: no key, and no session needed."""
    c = make(fake, tmp_path)
    page = c.get("/", params={"q": "How long must passwords be?"}).text
    assert "Stand-in" in page and "14 characters" in page
    draft = c.post("/check", data={"draft": 'The policy says "Passwords must be at least 14 characters long."'})
    assert draft.status_code == 200 and "14 characters" in draft.text and "set-cookie" not in draft.headers
    assert c.get("/api/ask", params={"q": "How long must passwords be?"}).json()["outcome"] == "answered"
    assert c.post("/api/documents/samples", headers=SCRIPT).json()["ok"] and held(c) == 0
    assert held(c) == 0


def test_check_my_draft_checks_against_the_visitors_own_documents_once_they_have_some(fake, tmp_path):
    c = make(fake, tmp_path)
    c.get("/")
    events(upload(c, [("visitor-policy.md", DOC)]))
    r = c.post("/check", data={"draft": 'Visitors wear a "vermilion lanyard and are met at reception".'})
    assert r.status_code == 200 and "visitor-policy.md" in r.text and held(c) == 1


def test_a_stale_cookie_is_told_once_then_cleared(fake, tmp_path):
    c = make(fake, tmp_path, clock=(clock := Clock()))
    c.get("/")
    events(upload(c, [("visitor-policy.md", DOC)]))
    sid = c.cookies.get("ca_session")
    clock.now += 31 * 60
    assert c.app.state.sessions.sweep() == 1
    first = c.get("/")
    assert "Your earlier session had ended" in first.text and "ca_session" in first.headers["set-cookie"]  # told, cookie cleared
    assert c.cookies.get("ca_session") is None and held(c) == 0
    assert "Your earlier session had ended" not in c.get("/").text
    assert sid not in c.app.state.sessions.all


def full(fake, tmp_path, n=3, **kw):
    """A hosted app whose cap is n sessions, and n visitors each holding one, the first the longest idle."""
    clock = Clock()
    app = live_app(SETTINGS, tmp_path, anthropic_url=fake.url, sweep_every=None, clock=clock,
                   limits=Limits(max_sessions=n, **kw))
    visitors = []
    for i in range(n):
        v = TestClient(app, client=(f"198.51.100.{i + 1}", 1))
        assert ask(v, "How long must passwords be?")[-1]["done"]
        visitors.append(v)
        clock.now += 10
    assert len(app.state.sessions.all) == n
    return app, clock, visitors


def test_at_the_cap_a_new_visitor_is_let_in_and_the_longest_idle_session_ends(fake, tmp_path):
    app, clock, (first, second, third) = full(fake, tmp_path)
    sessions = app.state.sessions
    sids = [v.cookies.get("ca_session") for v in (first, second, third)]
    newcomer = TestClient(app, client=("198.51.100.50", 1))
    assert ask(newcomer, "How long must passwords be?")[-1]["done"]  # not locked out
    assert len(sessions.all) == 3  # the memory limit holds: the cap is not passed
    assert sids[0] not in sessions.all and sids[1] in sessions.all and sids[2] in sessions.all and newcomer.cookies.get("ca_session") in sessions.all
    assert "Your earlier session had ended" in first.get("/").text  # the one that ended is told, plainly


def test_a_visitor_who_came_back_lately_is_not_the_one_that_ends(fake, tmp_path):
    app, clock, (first, second, third) = full(fake, tmp_path)
    assert first.get("/documents").status_code == 200  # the first visitor is back: now the most recently used
    sids = [v.cookies.get("ca_session") for v in (first, second, third)]
    assert ask(TestClient(app, client=("198.51.100.50", 1)), "How long must passwords be?")[-1]["done"]
    assert sids[1] not in app.state.sessions.all and sids[0] in app.state.sessions.all and sids[2] in app.state.sessions.all


def test_at_the_cap_documents_are_kept_while_a_session_without_any_can_end(fake, tmp_path):
    app, clock, (first, second, third) = full(fake, tmp_path)
    assert events(upload(first, [("visitor-policy.md", DOC)]))[-1]["added"]  # the first, now with documents and just used
    clock.now -= 1000  # ... and the oldest by the clock, still
    app.state.sessions.all[first.cookies.get("ca_session")].seen = clock.now - 5000
    assert ask(TestClient(app, client=("198.51.100.50", 1)), "How long must passwords be?")[-1]["done"]
    assert first.cookies.get("ca_session") in app.state.sessions.all  # documents outlast a visitor with none
    assert second.cookies.get("ca_session") not in app.state.sessions.all


def test_an_active_session_is_never_ended_to_make_room(fake, tmp_path, monkeypatch):
    """The longest-idle session is the one working: a question is running in it. Newcomers end other sessions instead."""
    import threading

    import cited_answers.pipeline as pipeline

    gate, started, real = threading.Event(), threading.Event(), pipeline.ask

    def slow(*a, **k):
        if not started.is_set():  # only the first question waits
            started.set()
            assert gate.wait(20)
        return real(*a, **k)

    monkeypatch.setattr(pipeline, "ask", slow)  # live_app takes `ask` from here when it is built
    clock = Clock()
    app = live_app(SETTINGS, tmp_path, anthropic_url=fake.url, sweep_every=None, clock=clock, limits=Limits(max_sessions=3))
    sessions = app.state.sessions
    out: dict = {}
    worker = TestClient(app, client=("198.51.100.1", 1))
    t = threading.Thread(target=lambda: out.update(r=worker.post("/api/ask", json={"question": "How long must passwords be?"},
                                                                  headers=SCRIPT)))
    t.start()
    try:
        assert started.wait(20)
        (sid,) = sessions.all  # made when its question began: the oldest from here on, and running
        assert sessions.all[sid].running == 1
        for i in range(5):  # more newcomers than there is room for
            clock.now += 10
            v = TestClient(app, client=(f"198.51.100.{20 + i}", 1))
            r = v.post("/api/ask", json={"question": "How long must passwords be?"}, headers=SCRIPT)
            assert events(r)[-1]["done"], r.text  # none is locked out
            assert sid in sessions.all and len(sessions.all) == min(i + 2, 3)
    finally:
        gate.set()
        t.join(20)
    assert events(out["r"])[-1]["done"]  # the question that was running finished
    assert sid in sessions.all and sessions.all[sid].running == 0  # and its session is still there, idle now


def test_the_sessions_object_honours_the_cap_and_running_work():
    from cited_answers.live import Sessions

    clock = Clock()
    s = Sessions(Limits(max_sessions=3), clock)
    made = []
    for _ in range(3):
        made.append(s.begin(None, create=True)[0])
        clock.now += 1
    assert len(s.all) == 3 and all(m.running == 1 for m in made)
    with pytest.raises(Refused) as e:  # every session is working: no room, and no session is ended to make it
        s.begin(None, create=True)
    assert e.value.status == 503 and "Busy" in e.value.message and len(s.all) == 3
    for m in made:
        assert m.id in s.all
    s.finish(made[1])  # only the middle one is idle now, though not the oldest
    fresh, created = s.begin(None, create=True)
    assert created and len(s.all) == 3 and made[1].id not in s.all and made[0].id in s.all and made[2].id in s.all
    assert s.get(fresh.id) is fresh
    clock.now += 31 * 60
    assert s.sweep() == 0 and len(s.all) == 3  # work that is running is not idle, however long since its last request
    for m in (made[0], made[2], fresh):
        s.finish(m)
    assert s.sweep() == 3 and not s.all


def test_a_session_that_ended_while_its_request_was_arriving_is_made_again(fake, tmp_path):
    from cited_answers.live import Sessions

    s = Sessions(Limits(max_sessions=2), Clock())
    old = s.begin(None, create=True)[0]
    s.finish(old)
    s.end(old.id)
    again, created = s.begin(old, create=True)
    assert created and again is not old and again.id in s.all and old.id not in s.all
    guest, created = s.begin(None, create=False)
    assert guest is None and not created and len(s.all) == 1


# ---- limits on runs ----


def test_each_address_gets_a_number_of_runs_an_hour(fake, tmp_path):
    clock = Clock()
    app = live_app(SETTINGS, tmp_path, anthropic_url=fake.url, sweep_every=None, clock=clock, limits=Limits(runs_per_hour=3))
    c, other = TestClient(app, client=("198.51.100.1", 1)), TestClient(app, client=("198.51.100.2", 1))
    for _ in range(3):
        assert ask(c, "How long must passwords be?")[-1]["done"]
    r = c.post("/api/ask", json={"question": "How long must passwords be?"}, headers=SCRIPT)
    assert r.status_code == 429 and "3 questions and uploads an hour" in r.json()["error"]
    assert ask(other, "How long must passwords be?")[-1]["done"]
    clock.now += 3601
    assert ask(c, "How long must passwords be?")[-1]["done"]


def test_a_busy_server_says_so(fake, tmp_path):
    c = make(fake, tmp_path)
    slots = c.app.state.slots
    assert slots.take() and slots.take()
    r = c.post("/api/ask", json={"question": "How long must passwords be?"}, headers=SCRIPT)
    assert r.status_code == 503 and "Busy" in r.json()["error"] and "try again in a minute" in r.json()["error"].lower()
    slots.give(), slots.give()
    assert ask(c, "How long must passwords be?")[-1]["done"]
    assert slots.busy == 0  # a run gives its slot back when it ends


# ---- hardening ----


def test_access_logs_hold_no_query_string_header_or_document_name(fake, tmp_path, caplog):
    import logging

    caplog.set_level(logging.INFO)
    c = make(fake, tmp_path)
    c.get("/", params={"q": "a private question"}, headers={"X-Anthropic-Key": FAKE_KEY, "Cookie": "ca_session=abc"})
    c.get("/documents/secret-plans.md")
    lines = [r.getMessage() for r in caplog.records if r.name == "cited_answers.access"]
    assert "GET / 200" in lines[0] and "GET /documents/{name} 404" in lines[1]
    assert "private" not in caplog.text and "secret-plans" not in caplog.text and FAKE_KEY not in caplog.text


def test_errors_show_a_sentence_never_a_stack_trace(fake, tmp_path, monkeypatch, caplog):
    import cited_answers.live as live

    def boom(*a, **k):
        raise RuntimeError("boom: words a visitor typed")

    c = make(fake, tmp_path)
    monkeypatch.setattr(live, "documents_table", boom)
    r = c.get("/documents")
    assert r.status_code == 500 and "Something went wrong" in r.text
    assert "Traceback" not in r.text and "boom" not in r.text and "RuntimeError" not in r.text
    assert "RuntimeError" in caplog.text and "boom" not in caplog.text and "Traceback" not in caplog.text


@pytest.mark.parametrize("host", ["169.254.169.254", "127.0.0.1", "10.0.0.8", "192.168.1.1", "100.64.0.1", "::1", "fe80::1",
                                  "::ffff:169.254.169.254", "0.0.0.0", "224.0.0.1"])
def test_ssrf_guard_blocks_private_loopback_link_local_and_metadata_addresses(host):
    assert blocked_address(host)
    assert not outbound_url_ok(f"https://[{host}]/" if ":" in host else f"https://{host}/")


def test_ssrf_guard_resolves_names_and_allows_only_https_to_public_addresses(monkeypatch):
    table = {"api.anthropic.com": "160.79.104.10", "metadata.example": "169.254.169.254"}

    def resolve(host, *a, **k):
        if host not in table:
            raise socket.gaierror("no such name")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (table[host], 0))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    assert outbound_url_ok("https://api.anthropic.com")
    assert not outbound_url_ok("http://api.anthropic.com")  # never in clear text
    assert not outbound_url_ok("https://metadata.example/latest/meta-data/")
    assert not outbound_url_ok("https://nowhere.example/")
    assert outbound_url_ok("http://127.0.0.1:8099/p/x", allow_local=True)  # a test server or the budget gate only


def test_the_anthropic_address_cannot_be_pointed_at_the_metadata_service(tmp_path, monkeypatch):
    monkeypatch.setenv("CITED_ANSWERS_ANTHROPIC_URL", "http://169.254.169.254/latest")
    with pytest.raises(SystemExit, match="must be https to a public address"):
        live_app(SETTINGS, tmp_path, sweep_every=None)


def test_nothing_a_visitor_gives_makes_the_server_fetch_a_url(fake, tmp_path, monkeypatch):
    """No route fetches a URL from a visitor: an HTML upload full of links to the metadata service and this machine,
    and headers that try to redirect the model call, open no connection except to the (fake) Anthropic API."""
    port = int(fake.url.rsplit(":", 1)[1])
    opened = []
    real = socket.socket.connect

    def connect(self, address):
        opened.append(address)
        return real(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    c = make(fake, tmp_path)
    page = (b'<html><body><h1>Links</h1><p>See <a href="http://169.254.169.254/latest/meta-data/iam/">this</a>.</p>'
            b'<img src="http://169.254.169.254/x.png"><link rel="stylesheet" href="http://127.0.0.1:22/">'
            b'<iframe src="http://10.0.0.1/"></iframe><p>The office opens at nine.</p></body></html>')
    done = events(upload(c, [("links.html", page)]))[-1]
    assert done["added"] == ["links.html"]
    hostile = {"X-Anthropic-Base-Url": "http://169.254.169.254/", "X-Forwarded-Host": "169.254.169.254",
               "Forwarded": "host=169.254.169.254"}
    r = c.post("/api/ask", json={"question": "When does the office open?"}, headers={**keyed(), **hostile})
    assert events(r)[-1]["done"]
    reader = c.get("/documents/links.html").text
    body = reader.split("</header>", 1)[1]
    assert "The office opens at nine." in body and "169.254" not in body and "<img" not in body and "<iframe" not in body
    assert opened and all(a[1] == port and a[0] in ("127.0.0.1", "::1") for a in opened), opened
