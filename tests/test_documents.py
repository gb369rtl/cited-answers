"""What a document declares about itself: its status (current, draft, archived), when it took effect, and what replaces it."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cited_answers.answer import prompt
from cited_answers.cli import Settings, build
from cited_answers.ingest import read_documents, split
from cited_answers.pipeline import CORPUS, ask
from cited_answers.score import load_questions
from cited_answers.search import SearchSettings, search
from cited_answers.web import app

ARCHIVED = "leave-policy-2024.md"


@pytest.fixture(scope="module")
def built():
    return build(Settings())


def section_key(p) -> str:
    return p.section.split(" > ", 1)[1] if " > " in p.section else ""


def archived_questions():
    return [q for q in load_questions() if q.type == "distractor"]


def test_the_archived_policy_declares_its_status_in_front_matter():
    docs, failed = read_documents(CORPUS)
    assert failed == []
    old = next(d for d in docs if d.name == ARCHIVED)
    assert (old.meta.status, old.meta.effective, old.meta.superseded_by) == ("archived", "2024-01-01", "leave-policy.md")
    assert old.meta.outdated and old.title == "Leave policy (archived)"
    current = next(d for d in docs if d.name == "leave-policy.md")
    assert current.meta.status == "current" and not current.meta.outdated
    passages = split(old)
    assert all(old.text[p.start:p.end] == p.text for p in passages)
    assert not any("superseded_by" in p.text or "status:" in p.text for p in passages)  # front matter is not content
    assert all(p.meta.status == "archived" for p in passages)


def test_front_matter_that_cannot_be_used_is_not_indexed_with_a_reason(tmp_path):
    (tmp_path / "typo.md").write_text("---\nstatus: archvied\n---\n# Typo\n\nText.\n", encoding="utf-8")
    (tmp_path / "broken.md").write_text("---\nstatus: [archived\n---\n# Broken\n\nText.\n", encoding="utf-8")
    (tmp_path / "comment.md").write_text("---\n# a YAML comment, not a heading\nstatus: draft\n---\n# Draft\n\nText.\n", encoding="utf-8")
    docs, failed = read_documents(tmp_path)
    why = dict(failed)
    assert "current, draft or archived" in why["typo.md"] and "front matter" in why["broken.md"]
    draft = next(d for d in docs if d.name == "comment.md")
    assert draft.title == "Draft" and draft.meta.status == "draft" and [p.section for p in split(draft)] == ["Draft"]


@pytest.mark.parametrize("question", [q.question for q in archived_questions()])
def test_an_archived_passage_never_ranks_above_the_current_one_on_its_section(built, question):
    store, embedder, reranker, *_ = built
    for mode in ("hybrid", "words", "meaning"):
        t = search(question, store, embedder, reranker, SearchSettings(mode=mode))
        ranked = t.ordered
        for i, pid in enumerate(ranked):
            p = store.passage(pid)
            if p.meta.outdated:
                above = [store.passage(x) for x in ranked[:i]]
                assert any(q.document == "leave-policy.md" and section_key(q) == section_key(p) for q in above), (mode, p.section)
        sent = [store.passage(x).meta.outdated for x in t.sent]
        assert sent == sorted(sent), "current passages come first among those sent"


def test_the_current_version_is_fetched_when_search_found_only_the_archived_one(tmp_path):
    (tmp_path / "old.md").write_text("---\nstatus: archived\nsuperseded_by: new.md\n---\n# Old\n\n## Forms\n\nUse form HR-9 to claim.\n", encoding="utf-8")
    (tmp_path / "new.md").write_text("# New\n\n## Forms\n\nClaims are made in the portal.\n", encoding="utf-8")
    store, embedder, reranker, *_ = build(Settings(), tmp_path)
    t = search("What is form HR-9?", store, embedder, reranker, SearchSettings(mode="words"))
    assert [store.passage(x).document for x in t.sent] == ["new.md", "old.md"] and t.promoted == [t.sent[0]]


def test_the_answerer_is_told_which_passages_are_archived(built):
    store, *_ = built
    old = next(p for p in store.passages.values() if p.document == ARCHIVED and p.section.endswith("Carrying over"))
    new = next(p for p in store.passages.values() if p.document == "leave-policy.md" and p.section.endswith("Carrying over"))
    text = prompt("How many days carry over?", [new, old])
    assert "P1 (Leave policy > Annual leave > Carrying over):\n" in text  # a current passage's label is as before
    assert ("P2 (Leave policy (archived) > Annual leave > Carrying over) [archived, in effect from 2024-01-01, "
            "replaced by leave-policy.md]:\n") in text
    assert "not the current version" in text
    assert "not the current version" not in prompt("How many days carry over?", [new])


def test_the_stand_in_answers_from_the_current_policy(built):
    store, embedder, reranker, llm, *_ = built
    q = next(q for q in load_questions() if q.id == "q02")
    r = ask(q.question, store, embedder, reranker, llm, SearchSettings())
    assert r.answer.outcome == "answered" and store.passage(r.answer.sentences[0].passage_id).document == "leave-policy.md"
    assert "five" in r.answer.sentences[0].text


def quote_the_archived_passage(request):
    """A scripted answerer that cites whichever passage is marked archived."""
    from cited_answers.llm import Turn

    text = request.messages[-1].text
    label, body = re.search(r"^(P\d+) \([^\n]*\) \[archived[^\n]*\]:\n(.+?)\n", text, re.MULTILINE).groups()
    first = body.split(". ")[0]
    return Turn(json.dumps({"answerable": True, "sentences": [{"text": first + ".", "quote": first, "passage": label}]}))


@pytest.fixture
def archived_client(monkeypatch, tmp_path):
    import cited_answers.cli as cli
    from cited_answers.llm import ScriptedLLM

    real = cli.build

    def with_scripted_answerer(s, corpus=CORPUS):
        store, embedder, reranker, _, judge, report = real(s, corpus)
        return store, embedder, reranker, ScriptedLLM(quote_the_archived_passage), judge, report

    monkeypatch.setattr(cli, "build", with_scripted_answerer)
    return TestClient(app(Settings(), tmp_path))


def test_a_clipping_from_an_archived_document_is_labelled_with_what_replaces_it(archived_client):
    q = "How many unused holiday days can I carry over into next year?"
    page = archived_client.get("/", params={"q": q}).text
    clip = page.split('<blockquote class="clip">', 1)[1].split("</blockquote>", 1)[0]
    assert "Archived" in clip and "in effect from 1 January 2024" in clip
    assert '<a href="/documents/leave-policy.md">Leave policy</a>' in clip
    d = archived_client.get("/api/ask", params={"q": q}).json()
    assert d["sentences"][0]["document_status"] == {"status": "archived", "effective": "2024-01-01", "superseded_by": "leave-policy.md"}
    assert {p["document"]: p["status"] for p in d["passages_sent"]}[ARCHIVED] == "archived"


def test_the_reader_and_the_list_show_the_status_and_hide_the_front_matter(tmp_path):
    c = TestClient(app(Settings(), tmp_path))
    doc = c.get(f"/documents/{ARCHIVED}").text
    assert "superseded_by" not in doc and "status:" not in doc
    assert "Archived" in doc and '<a href="/documents/leave-policy.md">Leave policy</a>' in doc
    listing = c.get("/documents").text
    row = listing.split(ARCHIVED, 1)[1].split("</tr>", 1)[0]
    assert "Archived" in row and "Leave policy" in row


def test_a_superseded_document_is_labelled_though_its_status_is_current(tmp_path):
    folder = tmp_path / "corpus"
    shutil.copytree(CORPUS, folder)
    text = (folder / "delivery.md").read_text(encoding="utf-8")
    (folder / "delivery-2025.md").write_text("---\nsuperseded_by: delivery.md\n---\n" + text.replace("# Delivery guide", "# Delivery guide 2025")
                                             .replace("9.95 pounds", "7.95 pounds"), encoding="utf-8")
    c = TestClient(app(Settings(), tmp_path, folder))
    assert "Superseded" in c.get("/documents/delivery-2025.md").text
    store, embedder, reranker, *_ = build(Settings(), folder)
    t = search("How much does standard delivery cost?", store, embedder, reranker)
    docs = [store.passage(x).document for x in t.sent]
    assert docs.index("delivery.md") < docs.index("delivery-2025.md")


def test_corpus_text_offsets_still_match_the_file(built):
    store, *_ = built
    old = [p for p in store.passages.values() if p.document == ARCHIVED]
    raw = Path(CORPUS / ARCHIVED).read_text(encoding="utf-8")
    assert old and all(raw[p.start:p.end] == p.text for p in old)
