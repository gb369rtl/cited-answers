"""A checked quote on its page of the original PDF: PDF.js vendored and served by the app, links that carry what the
browser needs to place the quote, the local app's viewer page and file route, and the live app, which never keeps or
serves a visitor's PDF (the browser draws it from the visitor's own copy). The drawing itself is checked in a real
browser by tests/browser_check.py."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest
from fake_anthropic import Fake
from fastapi.testclient import TestClient
from test_pdf import HANDBOOK, make_pdf

from cited_answers.cli import Settings
from cited_answers.live import live_app
from cited_answers.web import app

STATIC = Path(__file__).resolve().parents[1] / "src" / "cited_answers" / "static"
QUESTION = "Where is the assembly point for the Leeds office?"


@pytest.fixture
def local(tmp_path):
    (tmp_path / "handbook.pdf").write_bytes(HANDBOOK)
    (tmp_path / "secret.pdf").write_bytes(make_pdf(["Board minutes", "The board met in private."]))
    (tmp_path / "secret.pdf.yaml").write_text("access: [directors]\n", encoding="utf-8")
    (tmp_path / "notes.md").write_text("# Notes\n\nThe kitchen closes at four.\n", encoding="utf-8")
    return TestClient(app(Settings(), tmp_path, tmp_path))


def pdf_links(page: str) -> list[dict[str, str]]:
    return [{k: html.unescape(v) for k, v in re.findall(r'(href|data-[a-z]+)="([^"]*)"', m)}
            for m in re.findall(r'<a class="pdflink"([^>]*)>', page)]


def test_pdfjs_is_vendored_with_its_licence_and_served_as_javascript(local):
    for name in ("pdfjs/pdf.min.mjs", "pdfjs/pdf.worker.min.mjs", "pdfquote.js"):
        r = local.get(f"/static/{name}")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript"), name
    assert local.get("/static/pdfjs/standard_fonts/LiberationSans-Regular.ttf").status_code == 200
    assert "Apache License" in (STATIC / "pdfjs" / "LICENSE").read_text(encoding="utf-8")
    assert "6.5.438" in (STATIC / "pdfjs" / "VENDORED.md").read_text(encoding="utf-8")
    js = (STATIC / "pdfquote.js").read_text(encoding="utf-8")
    assert not re.search(r"https?://", js) and "./pdfjs/pdf.min.mjs" in js  # nothing from another site


def test_an_answer_from_a_pdf_links_to_the_quote_on_its_page(local):
    page = local.get("/", params={"q": QUESTION}).text
    links = pdf_links(page)
    assert len(links) == 1
    a = links[0]
    assert a["href"].startswith("/documents/handbook.pdf/pdf?from=") and a["data-first"] == a["data-last"] == "2"
    assert "Leeds office is the car park on Kirk Street" in a["data-text"] and len(a["data-hash"]) == 16
    assert "on the PDF, page 2" in page


def test_the_viewer_page_names_the_file_pages_and_words_and_the_file_is_served_inline(local):
    a = pdf_links(local.get("/", params={"q": QUESTION}).text)[0]
    page = local.get(a["href"]).text
    assert '<script type="module" src="/static/pdfquote.js"></script>' in page
    view = re.search(r'<div id="pdfquote"[^>]*>', page).group(0)
    assert 'data-src="/documents/handbook.pdf/file"' in view and 'data-first="2"' in view
    assert "Kirk Street" in html.unescape(view) and "The same place in the extracted text" in page
    r = local.get("/documents/handbook.pdf/file")
    assert r.status_code == 200 and r.content == HANDBOOK and r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"].startswith("inline")


def test_the_file_route_serves_only_pdfs_the_user_may_read(local):
    assert local.get("/documents/notes.md/file").status_code == 404
    assert local.get("/documents/notes.md/pdf").status_code == 404
    assert local.get("/documents/secret.pdf/file").status_code == 404  # restricted, and no groups header
    assert local.get("/documents/..%2Fetc%2Fpasswd/file").status_code == 404
    assert local.get("/documents/missing.pdf/file").status_code == 404


def test_a_draft_check_on_a_pdf_links_to_the_page_too(local):
    r = local.post("/check", data={"draft": 'The handbook: "Fire wardens wear yellow vests." and "Fire wardens wear red vests."'})
    links = pdf_links(r.text)
    assert {a["data-first"] for a in links} == {"2"} and len(links) == 2  # the found one, and the closest to the other


@pytest.fixture(scope="module")
def fake():
    f = Fake().start()
    yield f
    f.stop()


def test_the_live_app_never_keeps_or_serves_a_visitors_pdf(fake, tmp_path):
    c = TestClient(live_app(Settings(embedder="hashing", rerank="none"), tmp_path, anthropic_url=fake.url, sweep_every=None),
                   client=("203.0.113.20", 50000))
    c.get("/")
    r = c.post("/api/documents", files=[("files", ("handbook.pdf", HANDBOOK, "application/pdf"))],
               headers={"X-Requested-With": "cited-answers"})
    assert [json.loads(x[6:]) for x in r.text.split("\n") if x.startswith("data: ")][-1]["added"] == ["handbook.pdf"]
    r = c.post("/api/ask", json={"question": QUESTION, "documents": "own"}, headers={"X-Requested-With": "cited-answers"})
    done = [json.loads(x[6:]) for x in r.text.split("\n") if x.startswith("data: ")][-1]
    a = pdf_links(done["html"])[0]
    assert a["href"].startswith("/documents/handbook.pdf?from=")  # without the script: the text reader
    assert a["data-first"] == "2" and a["data-hash"]
    assert c.get("/documents/handbook.pdf/file").status_code == 404 and c.get("/documents/handbook.pdf/pdf").status_code == 404
    js = (STATIC / "live.js").read_text(encoding="utf-8")
    assert "livePdfs = new Map()" in js and "indexedDB" not in js and 'import("/static/pdfquote.js")' in js
    assert "crypto.subtle.digest(\"SHA-256\"" in js  # a file chosen again must be the one uploaded
    csp = c.get("/").headers["content-security-policy"]
    assert "script-src 'self'" in csp and "http" not in csp and "wasm-unsafe-eval" not in csp


def test_the_replay_carries_no_pdfjs(tmp_path):
    from cited_answers.replay import DATA, build_site

    build_site(DATA, tmp_path / "site")
    assert not (tmp_path / "site" / "static" / "pdfjs").exists() and not list((tmp_path / "site" / "static").glob("*.js"))
