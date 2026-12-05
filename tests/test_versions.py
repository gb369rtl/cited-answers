"""What changed between two versions of a document: sections matched by heading, sentences compared in code, every change
the two versions' own words with their offsets; in the app, the live app, the command line and over MCP."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp import Client  # imported here, not under capsys: the stdio client binds sys.stderr when first imported

from cited_answers.cli import Settings, main
from cited_answers.ingest import Document, read_documents, text_document
from cited_answers.live import Limits, live_app
from cited_answers.mcp_server import build_server
from cited_answers.pipeline import CORPUS
from cited_answers.versions import TooLarge, compare, compare_json, sections
from cited_answers.web import app, changes_body


@pytest.fixture(scope="module")
def pair():
    docs = {d.name: d for d in read_documents(CORPUS)[0]}
    return docs["leave-policy-2024.md"], docs["leave-policy.md"]


def test_sections_are_matched_by_heading_without_the_title(pair):
    old, new = pair
    assert "annual leave > carrying over" in sections(old) and "annual leave > carrying over" in sections(new)
    assert "" in sections(old)  # the introduction, under the title


def test_each_change_is_both_versions_own_words_at_their_offsets(pair):
    old, new = pair
    changes, same = compare(old, new)
    carry = next(c for c in changes if c.section == "Annual leave > Carrying over")
    assert carry.kind == "changed" and carry.old[0].text.startswith("Up to three unused days")
    assert carry.new[0].text.startswith("Up to five unused days")
    for c in changes:
        assert all(old.text[p.start:p.end] == p.text for p in c.old) and all(new.text[p.start:p.end] == p.text for p in c.new)
    kinds = {c.section: c.kind for c in changes}
    assert kinds["Annual leave > Booking leave"] == "section added" and "Family leave" not in kinds  # a heading with no text
    assert same == 1


def test_a_removed_section_and_an_unchanged_document():
    a = text_document("a.md", "# Policy\n\n## Keys\n\nKeys are kept at reception.\n\n## Parking\n\nParking is free.\n")
    b = text_document("b.md", "# Policy v2\n\n## Keys\n\nKeys are kept at reception.\n")
    changes, same = compare(a, b)
    assert [(c.kind, c.section) for c in changes] == [("section removed", "Parking")] and same == 1
    assert compare(a, a) == ([], 2)


def test_the_cli_and_mcp_compare_the_declared_versions(capsys):
    assert main(["changes", "leave-policy-2024.md", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["new"]["document"] == "leave-policy.md" and "no model" in data["method"]
    assert main(["changes", "leave-policy.md"]) == 2  # it names no replacement

    async def go():
        async with Client(build_server(CORPUS, settings=Settings())) as c:
            ok = await c.call_tool("compare_versions", {"document": "leave-policy-2024.md"})
            bad = await c.call_tool("compare_versions", {"document": "nope.md"})
            return ok, bad

    ok, bad = asyncio.run(go())
    assert ok.structured_content["changes"] and bad.is_error and "superseded_by" in bad.content[0].text


def test_the_reader_links_an_archived_version_to_what_changed():
    c = TestClient(app(Settings(), Path("results")))
    assert '<a href="/changes/leave-policy-2024.md">what changed</a>' in c.get("/documents/leave-policy-2024.md").text
    page = c.get("/changes/leave-policy-2024.md").text
    assert "<del>25</del>" in page and "<ins>27</ins>" in page and "/documents/leave-policy.md?from=" in page
    assert c.get("/changes/leave-policy.md").status_code == 404
    assert c.get("/changes/it-security.md", params={"to": "leave-policy.md"}).status_code == 200  # any two, with ?to=


def test_the_live_app_compares_the_sessions_documents(tmp_path):
    c = TestClient(live_app(Settings(embedder="hashing", rerank="none"), tmp_path, sweep_every=None,
                            anthropic_url="http://127.0.0.1:9"), client=("203.0.113.60", 50000))
    r = c.get("/changes/leave-policy-2024.md")
    assert r.status_code == 200 and "<ins>27</ins>" in r.text and r.headers["content-security-policy"].startswith("default-src")
    assert c.get("/changes/nope.md").status_code == 404


def test_a_section_with_too_many_sentences_is_refused_not_worked_on_forever():
    """Comparing is quadratic in the worst case (a section of the same sentence repeated), so a caller that holds a
    stranger's documents can cap a section's sentences; the cap names the section and what to do."""
    a = text_document("a.md", "# Policy\n\n## Notes\n\n" + "Same line. " * 40)
    b = text_document("b.md", "# Policy\n\n## Notes\n\n" + "Same line. " * 39 + "Other line.")
    with pytest.raises(TooLarge, match="Notes.*more than 30 sentences"):
        compare(a, b, max_sentences=30)
    assert compare(a, b, max_sentences=40)[0]  # at the cap it still compares
    assert compare(a, b)[0]  # no cap on your own machine


def test_the_live_app_refuses_a_section_over_its_cap_and_says_how_to_compare_it_anyway(tmp_path):
    c = TestClient(live_app(Settings(embedder="hashing", rerank="none"), tmp_path, sweep_every=None,
                            limits=Limits(max_compare_sentences=1), anthropic_url="http://127.0.0.1:9"),
                   client=("203.0.113.61", 50000))
    r = c.get("/changes/leave-policy-2024.md")
    assert r.status_code == 413 and "more than 1 sentence" in r.text and "cited-answers changes" in r.text


def test_a_huge_change_is_shown_plain_rather_than_word_diffed():
    """The word-by-word marking is quadratic too: past a size it is skipped, and the words are still the version's own."""
    old = text_document("o.md", "# P\n\n## S\n\n" + "word " * 3000 + "end.")
    new = text_document("n.md", "# P\n\n## S\n\n" + "word " * 2999 + "other.")
    html = changes_body(compare_json(old, new), old, new)
    assert "<del>" not in html and "<ins>" not in html and "end." in html and "other." in html
    small_old, small_new = text_document("o.md", "# P\n\n## S\n\nUp to 3 days."), text_document("n.md", "# P\n\n## S\n\nUp to 5 days.")
    assert "<del>3</del>" in changes_body(compare_json(small_old, small_new), small_old, small_new)
