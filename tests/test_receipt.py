"""Verifiable receipts: an answer or a draft check written with each quote's place and each document's SHA-256, and
`cited-answers verify` re-checking it against a folder: at its place, moved, or not found."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import re
import shutil
from pathlib import Path

import pytest
from fake_anthropic import Fake
from fastapi.testclient import TestClient
from test_pdf import HANDBOOK

from cited_answers.cli import Settings, main
from cited_answers.draft import check_draft
from cited_answers.library import open_library
from cited_answers.live import live_app
from cited_answers.pipeline import CORPUS
from cited_answers.receipt import answer_receipt, draft_receipt, load_receipt, receipt_html, verify_receipt
from cited_answers.web import app

QUESTION = "How long must passwords be?"
PASSWORDS = "Passwords must be at least 14 characters long"


@pytest.fixture
def docs(tmp_path):
    shutil.copytree(CORPUS, tmp_path / "docs")
    return tmp_path / "docs"


def receipt_for(docs: Path, question: str = QUESTION) -> dict:
    lib = open_library(Settings(), docs)
    from cited_answers.extractive import extractive_llm

    reply = lib.answer(question, extractive_llm())
    return answer_receipt(reply, lib.store, lib.documents, "the stand-in", "the heuristic")


def test_a_receipt_names_each_quote_by_place_and_each_document_by_hash(docs):
    r = receipt_for(docs)
    s = r["sentences"][0]
    assert r["format"] == "cited-answers receipt 1" and r["kind"] == "answer" and r["outcome"] == "answered"
    assert s["document"] == "it-security.md" and s["document_text"].startswith(PASSWORDS)
    text = (docs / "it-security.md").read_text(encoding="utf-8")
    assert text[s["start"]:s["end"]] == s["document_text"] and "Passwords" in s["section"]
    d = r["documents"]["it-security.md"]
    assert d["file_sha256"] == hashlib.sha256((docs / "it-security.md").read_bytes()).hexdigest()
    assert d["extracted_with"] == "UTF-8 text" and len(r["receipt_sha256"]) == 64


def test_verify_finds_every_quote_at_its_place(docs):
    out = verify_receipt(receipt_for(docs), docs)
    assert out["verdict"] == "verified" and out["receipt_intact"]
    assert [q["status"] for q in out["quotes"]] == ["at its place"]
    assert all(d["status"] == "same" for d in out["documents"])


def test_a_changed_document_moves_a_quote_or_loses_it(docs):
    r = receipt_for(docs)
    f = docs / "it-security.md"
    original = f.read_text(encoding="utf-8")
    f.write_text(original.replace("## ", "## Note\n\nAn added paragraph.\n\n## ", 1), encoding="utf-8")
    out = verify_receipt(r, docs)
    assert out["verdict"] == "verified, with changes" and out["quotes"][0]["status"] == "moved"
    assert out["documents"][[d["document"] for d in out["documents"]].index("it-security.md")]["status"] == "changed"
    f.write_text(original.replace("14 characters", "12 characters"), encoding="utf-8")
    out = verify_receipt(r, docs)
    assert out["verdict"] == "failed" and out["quotes"][0]["status"] == "not found"
    f.unlink()
    out = verify_receipt(r, docs)
    assert out["verdict"] == "failed" and any(d["status"] == "missing" for d in out["documents"])


def test_a_renamed_file_is_found_by_its_hash_and_an_edited_receipt_is_noticed(docs):
    r = receipt_for(docs)
    (docs / "it-security.md").rename(docs / "IT Security.md")
    out = verify_receipt(r, docs)
    assert out["verdict"] == "verified" and out["quotes"][0]["status"] == "at its place"
    r["sentences"][0]["text"] = "Passwords can be short."
    out = verify_receipt(r, docs)
    assert out["receipt_intact"] is False and out["verdict"] == "verified, with changes"


def test_the_receipt_page_holds_the_json_and_runs_nothing(docs, tmp_path):
    r = receipt_for(docs)
    page = receipt_html(r)
    assert "<script type=\"application/json\" id=\"cited-answers-receipt\">" in page and "default-src 'none'" in page
    assert len(re.findall(r"<script", page)) == 1 and "http" not in page.split("<script", 1)[0].replace(
        "https://github.com/gb369rtl/cited-answers", "").replace("http-equiv", "")
    (tmp_path / "r.html").write_text(page, encoding="utf-8")
    assert load_receipt(tmp_path / "r.html") == r
    (tmp_path / "x.json").write_text('{"format": "something else"}', encoding="utf-8")
    with pytest.raises(ValueError, match="not a receipt"):
        load_receipt(tmp_path / "x.json")


def test_a_pdfs_receipt_records_its_pages_and_extractor(tmp_path):
    folder = tmp_path / "pdfs"
    folder.mkdir()
    (folder / "handbook.pdf").write_bytes(HANDBOOK)
    r = receipt_for(folder, "Where is the assembly point for the Leeds office?")
    assert r["sentences"][0]["page"] == 2 and r["documents"]["handbook.pdf"]["extracted_with"].startswith("pypdf ")
    assert verify_receipt(r, folder)["verdict"] == "verified"


def test_a_draft_checks_receipt_verifies_too(docs):
    lib = open_library(Settings(), docs)
    text = f'The standard says "{PASSWORDS}" and "Passwords never expire at all".'
    report = check_draft(text, lib).as_dict()
    r = draft_receipt(text, report, lib.documents)
    assert r["kind"] == "draft check" and r["summary"]["not_found"] == 1
    assert r["draft_sha256"] == hashlib.sha256(text.encode()).hexdigest()
    out = verify_receipt(r, docs)
    assert out["verdict"] == "verified" and [q["status"] for q in out["quotes"]] == ["at its place"]


def test_the_cli_writes_and_verifies_receipts(docs, tmp_path, capsys):
    assert main(["ask", QUESTION, "--corpus", str(docs), "--receipt", str(tmp_path / "a.json")]) == 0
    assert main(["verify", str(tmp_path / "a.json"), "--docs", str(docs)]) == 0
    assert "VERIFIED" in capsys.readouterr().out
    draft = tmp_path / "d.md"
    draft.write_text(f'"{PASSWORDS}"', encoding="utf-8")
    assert main(["check", str(draft), "--corpus", str(docs), "--receipt", str(tmp_path / "d.html")]) == 0
    capsys.readouterr()
    assert main(["verify", str(tmp_path / "d.html"), "--docs", str(docs), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["verdict"] == "verified"
    (docs / "it-security.md").unlink()
    assert main(["verify", str(tmp_path / "a.json"), "--docs", str(docs)]) == 1
    assert main(["verify", str(draft), "--docs", str(docs)]) == 2


def data_url_json(page: str) -> dict:
    m = re.search(r'href="data:application/json;base64,([^"]+)"', page)
    return json.loads(base64.b64decode(html.unescape(m.group(1))))


def test_the_app_offers_the_receipt_of_an_answer_and_of_a_check():
    c = TestClient(app(Settings(), Path("results")))
    page = c.get("/", params={"q": QUESTION}).text
    assert 'download="answer-receipt.json"' in page and 'download="answer-receipt.html"' in page
    assert verify_receipt(data_url_json(page), CORPUS)["verdict"] == "verified"
    page = c.post("/check", data={"draft": f'"{PASSWORDS}"'}).text
    assert data_url_json(page)["kind"] == "draft check"


def test_the_live_app_hands_the_receipt_to_the_visitor_and_never_puts_the_key_in_it(tmp_path):
    fake = Fake().start()
    try:
        c = TestClient(live_app(Settings(embedder="hashing", rerank="none"), tmp_path, anthropic_url=fake.url, sweep_every=None),
                       client=("203.0.113.40", 50000))
        key = "-".join(["sk", "ant", "test", "Rc7xW2" * 9])
        r = c.post("/api/ask", json={"question": QUESTION}, headers={"X-Requested-With": "cited-answers", "X-Anthropic-Key": key})
        done = [json.loads(x[6:]) for x in r.text.split("\n") if x.startswith("data: ")][-1]
        receipt = data_url_json(done["html"])
        assert receipt["answered_by"] == "Claude Haiku 5.5 (claude-haiku-5-5)" and key not in json.dumps(receipt)
        assert verify_receipt(receipt, CORPUS)["verdict"] == "verified"
        page = c.post("/check", data={"draft": f'"{PASSWORDS}"'}).text
        assert data_url_json(page)["kind"] == "draft check"
    finally:
        fake.stop()


def test_mcp_ask_and_check_draft_can_return_a_receipt():
    from mcp import Client

    from cited_answers.mcp_server import build_server

    async def go():
        async with Client(build_server(CORPUS, settings=Settings())) as c:
            a = await c.call_tool("ask", {"question": QUESTION, "receipt": True})
            d = await c.call_tool("check_draft", {"text": f'"{PASSWORDS}"', "receipt": True})
            n = await c.call_tool("ask", {"question": QUESTION})
            return a.structured_content, d.structured_content, n.structured_content

    a, d, n = asyncio.run(go())
    assert verify_receipt(a["receipt"], CORPUS)["verdict"] == "verified" and d["receipt"]["kind"] == "draft check"
    assert "receipt" not in n
