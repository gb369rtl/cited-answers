"""Check a draft: every quotation found in the documents or flagged with the closest text, in code, with no model;
on the command line, over MCP, in the local app and in the hosted app (no key needed)."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from fake_anthropic import Fake
from fastapi.testclient import TestClient
from test_pdf import make_pdf

from cited_answers.answer import answer
from cited_answers.cli import Settings, main
from cited_answers.draft import check_draft, pieces_of, word_diff
from cited_answers.library import open_library
from cited_answers.live import live_app
from cited_answers.llm import ScriptedLLM, Turn
from cited_answers.mcp_server import build_server
from cited_answers.pipeline import CORPUS
from cited_answers.quotes import locate, same_facts
from cited_answers.web import app

ENTITLEMENT = "Full-time employees receive 27 days of paid annual leave per leave year"
CARRY = "Up to five unused days may be carried into the next leave year."
MEMO = f"""# Memo

Under the policy, “{ENTITLEMENT}” [leave-policy.md].
The policy also says that "{CARRY.replace('five', 'ten')}" [Leave policy]
A manager "must answer within five working days" and staff call the policy "fair".
The policy provides that "[a] manager may refuse a request ... for a documented business reason".

> An employee who is unwell must tell their line manager by phone before 10:00 on the first day of absence.

The standard says “Passwords must be at least 14 characters long” [leave-policy.md].
See also [handbook.pdf, p. 4].
"""


@pytest.fixture(scope="module")
def lib():
    return open_library(Settings(), CORPUS)


def by_text(report, start: str):
    return next(i for i in report.items if i.text.startswith(start))


def test_every_kind_of_quotation_is_taken_from_the_draft(lib):
    draft = ("Curly “Full-time employees receive 27 days of paid annual leave” here. Straight \"Carried days must be taken "
             "by 31 March\" there. Guillemets « Visitors sign in at the front desk please » too. Single ‘A message to a "
             "colleague does not count as notice’ and an apostrophe in don’t or it’s, which is not a quotation.\n\n"
             "> For absences of up to seven calendar days\n> a self-certification form is enough.\n\n"
             "Nested “the manager said ‘must answer within five working days’ to me” is one quotation.")
    r = check_draft(draft, lib)
    texts = [i.text for i in r.items]
    assert texts[0].startswith("Full-time") and texts[1].startswith("Carried days") and texts[2].startswith("Visitors")
    assert texts[3].startswith("A message to a colleague")
    assert texts[4] == "For absences of up to seven calendar days\na self-certification form is enough."
    assert texts[5].startswith("the manager said") and len(texts) == 6
    assert by_text(r, "For absences").status == "found"  # a block quote across two lines
    assert by_text(r, "A message to").status == "found"
    assert by_text(r, "Visitors sign in").status == "not_found"


def test_a_changed_number_negation_or_modal_is_not_found_and_the_diff_shows_it(lib):
    r = check_draft(f'"{CARRY.replace("five", "ten")}" and "A manager must refuse a request only for a documented '
                    f'business reason" and "Leave is not requested through the HR portal"', lib)
    ten, must, neg = r.items
    assert ten.status == must.status == neg.status == "not_found"
    assert ten.check["closest"]["text"] == CARRY
    assert ("draft", "ten") in word_diff(ten.text, ten.check["closest"]["text"])
    assert ("document", "five") in word_diff(ten.text, ten.check["closest"]["text"])
    assert ("document", "may") in word_diff(must.text, must.check["closest"]["text"])


def test_a_misspelt_quotation_is_close_not_verbatim_and_flagged(lib):
    r = check_draft('"A manager may refuse a request only for a documented busines reason"', lib)
    item = r.items[0]
    assert item.status == "close" and item.flagged and item.check["similarity"] >= 95
    assert "verbatim" in item.verdict


def test_elisions_and_bracketed_changes_are_allowed_in_order(lib):
    assert pieces_of("[T]he tenant shall ... pay rent [sic] on time") == ["he tenant shall", "pay rent", "on time"]
    r = check_draft('"[a] manager may refuse a request ... for a documented business reason" and '
                    '"for a documented business reason ... a manager may refuse a request"', lib)
    assert r.items[0].status == "found" and r.items[0].check["match"] == "with omissions"
    assert r.items[1].status == "not_found"  # the pieces exist, but not in this order


def test_short_quoted_phrases_are_skipped_not_checked(lib):
    r = check_draft('Staff call it "fair" and "not covered", but "Carried days must be taken" stands.', lib)
    assert r.skipped_short == ["fair", "not covered"] and len(r.items) == 1


def test_citations_name_a_document_and_a_quotation_must_be_in_it(lib):
    r = check_draft(MEMO, lib)
    assert by_text(r, "Full-time").status == "found" and by_text(r, "Full-time").cited.document == "leave-policy.md"
    assert by_text(r, "Up to ten").cited.document == "leave-policy.md"  # named by its title
    pw = by_text(r, "Passwords")
    assert pw.status == "other_document" and pw.check["document"] == "it-security.md"
    unknown = next(i for i in r.items if i.status == "unknown_document")
    assert unknown.cited.label == "handbook.pdf, p. 4" and unknown.cited.first_page == 4
    sm = r.summary()
    assert sm == {"quotations": 6, "found": 4, "close": 0, "not_found": 1, "found_elsewhere": 1, "cited_sentences": 1,
                  "flagged": 3, "skipped_short": 1}


def test_each_quotation_keeps_its_own_sentence_and_line(lib):
    r = check_draft(MEMO, lib)
    assert by_text(r, "Up to ten").sentence.endswith('leave year." [Leave policy]')
    assert by_text(r, "must answer").sentence.startswith('A manager "must answer') and by_text(r, "must answer").line == 5
    assert by_text(r, "Full-time").sentence.startswith("Under the policy")  # not the heading above it
    block = by_text(r, "An employee who is unwell")
    assert block.sentence.startswith(">") and "Passwords" not in block.sentence


def test_cited_sentences_without_a_quotation_get_the_labelled_heuristic(lib):
    r = check_draft("Fit notes are needed after seven calendar days [leave-policy.md]. "
                    "Sick employees get paid from day one [leave-policy.md].", lib)
    ok, bad = r.items
    assert ok.status == "consistent" and "heuristic" in ok.verdict and not ok.flagged
    assert bad.status == "inconsistent" and bad.flagged and "heuristic" in bad.verdict


def test_a_page_citation_must_match_the_quotations_page(tmp_path, monkeypatch):
    pdf = make_pdf(["Contract", "Rent\nThe tenant shall pay the rent on the first day of each month.",
                    "Repairs\nThe landlord shall repair the roof within thirty days of notice."], title="Lease")
    (tmp_path / "lease.pdf").write_bytes(pdf)
    monkeypatch.chdir(tmp_path)
    lib = open_library(Settings(), tmp_path)
    r = check_draft('The lease says "The landlord shall repair the roof within thirty days" [lease.pdf, p. 3]. '
                    'It also says "The tenant shall pay the rent on the first day" [Lease, p. 3].', lib)
    repair, rent = r.items
    assert repair.status == "found" and repair.check["page"] == 3
    assert rent.status == "other_page" and rent.check["page"] == 2 and "page 2" in rent.verdict


def test_the_answer_check_also_refuses_a_changed_number():
    assert not same_facts("up to ten unused days", "up to five unused days") and same_facts("the cat sat", "the cats sat")
    text = f"Leave. {CARRY} More text follows here."
    assert not locate(CARRY.replace("five", "ten"), text).found
    assert locate(CARRY.replace("unused", "unusd"), text).how == "fuzzy"
    from cited_answers.ingest import Passage

    p = Passage("x:0", "x.md", "X", "X > Y", text, 0, len(text))
    llm = ScriptedLLM([Turn(json.dumps({"answerable": True, "sentences": [
        {"text": "Ten days carry over.", "quote": CARRY.replace("five", "ten"), "passage": "P1"}]}))])
    a = answer("How many days carry over?", [p], llm)
    assert a.outcome == "not_covered" and a.emptied and a.dropped[0].quote.startswith("Up to ten")


# ---- the command line and MCP ----


def test_the_cli_checks_a_draft_file_and_exits_1_when_anything_is_flagged(tmp_path, capsys):
    clean = tmp_path / "clean.md"
    clean.write_text(f"The policy: “{ENTITLEMENT}”.", encoding="utf-8")
    assert main(["check", str(clean)]) == 0
    assert "1 found word for word, 0 flagged" in capsys.readouterr().out
    memo = tmp_path / "memo.md"
    memo.write_text(MEMO, encoding="utf-8")
    assert main(["check", str(memo)]) == 1
    out = capsys.readouterr().out
    assert "FLAGGED" in out and "[-ten-] {+five+}" in out
    assert main(["check", str(memo), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["flagged"] == 3 and "no model" in data["method"]
    bad = tmp_path / "x.docm"
    bad.write_bytes(b"x")
    assert main(["check", str(bad)]) == 2


def test_check_draft_over_mcp():
    from mcp import Client

    async def go():
        async with Client(build_server(CORPUS, settings=Settings())) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            r = await c.call_tool("check_draft", {"text": MEMO})
            return tools["check_draft"], r

    tool, r = asyncio.run(go())
    assert tool.annotations.read_only_hint and not tool.annotations.open_world_hint
    assert not r.is_error and r.structured_content["summary"]["not_found"] == 1


# ---- the local app ----


def test_the_local_app_checks_a_pasted_draft_and_a_file():
    c = TestClient(app(Settings(), Path("results")))
    page = c.get("/check").text
    assert 'id="draftform"' in page and 'href="/check">Check a draft</a>' in page
    r = c.post("/check", data={"draft": MEMO})
    assert r.status_code == 200 and "Flagged (3)" in r.text and "Found (" in r.text
    assert '<del title="in the draft">ten</del>' in r.text and '<ins title="in the document">five</ins>' in r.text
    href = re.search(r'href="(/documents/leave-policy\.md\?from=\d+&amp;to=\d+#quote)"', r.text).group(1)
    assert "<mark" in c.get(href.replace("&amp;", "&")).text
    r = c.post("/check", data={"draft": ""}, files={"file": ("memo.md", MEMO.encode(), "text/markdown")})
    assert "Flagged (3)" in r.text
    r = c.post("/check", data={"draft": ""}, files={"file": ("memo.exe", b"MZ", "application/octet-stream")})
    assert "a draft is read from a .txt, .md, .html, .pdf or .docx file" in r.text
    assert c.post("/api/check", json={"draft": MEMO}).json()["summary"]["flagged"] == 3


# ---- the hosted app: no key needed ----


@pytest.fixture(scope="module")
def fake():
    f = Fake().start()
    yield f
    f.stop()


def hosted(fake, tmp_path, ip="203.0.113.9"):
    return TestClient(live_app(Settings(embedder="hashing", rerank="none"), tmp_path, anthropic_url=fake.url, sweep_every=None),
                      client=(ip, 50000))


def test_the_hosted_app_checks_a_draft_with_no_key(fake, tmp_path):
    c = hosted(fake, tmp_path)
    page = c.get("/check")
    assert page.status_code == 200 and "the ten sample documents" in page.text and "no key" in page.text
    assert '<p class="live"><b>Live.</b>' in page.text and page.headers["content-security-policy"].startswith("default-src 'none'")
    before = len(fake.requests)
    r = c.post("/check", data={"draft": MEMO})
    assert r.status_code == 200 and "Flagged (3)" in r.text
    assert len(fake.requests) == before  # no call to Anthropic
    r = c.post("/check", files={"file": ("memo.pdf", make_pdf([MEMO.replace("“", '"').replace("”", '"').replace("‘", "'")
                                                                .replace("’", "'")]), "application/pdf")}, data={"draft": ""})
    assert r.status_code == 200 and "Flagged (" in r.text
    left = c.get("/").text
    assert "8 of 10 left this hour" in left  # each check counted as a run


def test_hosted_drafts_are_capped_and_count_as_runs(fake, tmp_path):
    c = hosted(fake, tmp_path, ip="203.0.113.10")
    r = c.post("/check", data={"draft": "word " * 30_000})
    assert r.status_code == 400 and "up to 100,000 characters" in r.text
    r = c.post("/check", data={"draft": "   "})
    assert r.status_code == 400 and "Paste a draft" in r.text
    for _ in range(10):
        assert c.post("/check", data={"draft": f"“{ENTITLEMENT}”"}).status_code == 200
    r = c.post("/check", data={"draft": f"“{ENTITLEMENT}”"})
    assert r.status_code == 429 and "an hour" in r.text


def test_hosted_drafts_are_checked_against_the_visitors_own_documents_uploaded_without_a_key(fake, tmp_path):
    c = hosted(fake, tmp_path, ip="203.0.113.11")
    c.get("/")
    doc = b"# Lease\n\n## Rent\n\nThe tenant shall pay the rent on the first day of each month.\n"
    r = c.post("/api/documents", files=[("files", ("lease.md", doc, "text/markdown"))], headers={"X-Requested-With": "cited-answers"})
    evs = [json.loads(x[6:]) for x in r.text.split("\n") if x.startswith("data: ")]
    assert evs[-1]["done"] and evs[-1]["added"] == ["lease.md"]
    assert not any("Checking your key" in ev.get("stage", "") for ev in evs)
    r = c.post("/check", data={"draft": 'It says "The tenant shall pay the rent on the first day of each month" [lease.md].'})
    assert "your 1 document" in r.text and "Found (1)" in r.text and "Flagged" not in r.text
