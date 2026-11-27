"""Who may read a document: an `access` list in its front matter, and the asking user's groups from a trusted SSO header."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cited_answers.access import EVERYONE, Viewer, viewer_from_headers
from cited_answers.cli import Settings, build
from cited_answers.ingest import read_documents
from cited_answers.pipeline import CORPUS
from cited_answers.web import app

SECRET = "52,000 to 61,000 pounds"
QUESTION = "What is the salary band for a senior designer?"
HEADER = "X-Forwarded-Groups"
SALARIES = f"""---
access: [hr, directors]
---
# Salary bands

## Design

### Senior designer

The salary band for a senior designer is {SECRET}, reviewed every April.
"""


@pytest.fixture
def corpus(tmp_path) -> Path:
    folder = tmp_path / "corpus"
    shutil.copytree(CORPUS, folder)
    (folder / "salary-bands.md").write_text(SALARIES, encoding="utf-8")
    return folder


@pytest.fixture
def seen(monkeypatch):
    """Every prompt the answerer is sent, so a test can check what reached the model."""
    import cited_answers.cli as cli
    from cited_answers.extractive import respond
    from cited_answers.llm import ScriptedLLM

    sent: list[str] = []
    real = cli.build

    def recording(s, corpus=CORPUS):
        store, embedder, reranker, _, judge, report = real(s, corpus)

        def answer(request):
            sent.append(request.messages[-1].text)
            return respond(request)

        return store, embedder, reranker, ScriptedLLM(answer), judge, report

    monkeypatch.setattr(cli, "build", recording)
    return sent


def test_access_is_read_from_front_matter_and_bad_values_are_refused(corpus):
    (corpus / "bad.md").write_text("---\naccess: 5\n---\n# Bad\n\nText.\n", encoding="utf-8")
    docs, failed = read_documents(corpus)
    salaries = next(d for d in docs if d.name == "salary-bands.md")
    assert salaries.meta.access == ("hr", "directors")
    assert all(d.meta.access is None for d in docs if d.name != "salary-bands.md")
    assert "access" in dict(failed)["bad.md"]


def test_a_viewer_comes_only_from_the_configured_header():
    headers = {"x-forwarded-groups": "staff, hr", "x-forwarded-user": "ana"}
    assert viewer_from_headers(headers, "", "") == EVERYONE  # no header configured: nothing is trusted
    v = viewer_from_headers(headers, HEADER, "X-Forwarded-User")
    assert v.groups == frozenset({"staff", "hr"}) and v.user == "ana"
    assert viewer_from_headers({}, HEADER, "") == EVERYONE
    assert Viewer(frozenset({"hr"})).can_see_access(("hr", "directors")) and not EVERYONE.can_see_access(("hr",))
    assert EVERYONE.can_see_access(None)


def test_restricted_passages_are_filtered_before_either_search(corpus):
    store, embedder, *_ = build(Settings(), corpus)
    words = [store.passage(pid).document for pid, _ in store.search_words("salary band senior designer", 30)]
    meaning = [store.passage(pid).document for pid, _ in store.search_vector(embedder.embed([QUESTION], "query")[0], 100, embedder.id)]
    assert "salary-bands.md" not in words + meaning
    hr = Viewer(frozenset({"hr"}))
    assert store.search_words("salary band senior designer", 3, hr)[0][0].startswith("salary-bands.md")


@pytest.mark.parametrize("groups", [None, "staff", "staff,finance"])
def test_a_user_without_the_group_never_gets_the_restricted_text(corpus, tmp_path, seen, groups):
    c = TestClient(app(Settings(), tmp_path, corpus, groups_header=HEADER))
    headers = {HEADER: groups} if groups else {}
    page = c.get("/", params={"q": QUESTION}, headers=headers).text
    assert SECRET not in page and "The documents do not cover this." in page
    d = c.get("/api/ask", params={"q": QUESTION}, headers=headers).json()
    assert d["outcome"] == "not_covered" and SECRET not in json.dumps(d)
    assert all(p["document"] != "salary-bands.md" for p in d["passages_sent"])
    assert seen and not any(SECRET in text or "Salary bands" in text for text in seen)  # nothing reached the model
    assert c.get("/documents/salary-bands.md", headers=headers).status_code == 404
    assert c.get("/documents/salary-bands.md", params={"from": 0, "to": 200}, headers=headers).status_code == 404
    assert "salary-bands.md" not in c.get("/documents", headers=headers).text
    assert "Salary bands" not in c.get("/", headers=headers).text


def test_a_user_in_the_group_gets_it(corpus, tmp_path, seen):
    c = TestClient(app(Settings(), tmp_path, corpus, groups_header=HEADER, user_header="X-Forwarded-User"))
    headers = {HEADER: "staff,hr", "X-Forwarded-User": "ana@example.com"}
    d = c.get("/api/ask", params={"q": QUESTION}, headers=headers).json()
    assert d["outcome"] == "answered" and SECRET in d["sentences"][0]["text"]
    assert d["sentences"][0]["document_access"] == ["hr", "directors"]
    assert c.get("/documents/salary-bands.md", headers=headers).status_code == 200
    listing = c.get("/documents", headers=headers).text
    assert "salary-bands.md" in listing and "hr, directors" in listing
    assert "ana@example.com" in listing and "hr" in listing.split('class="viewer"', 1)[1].split("</p>", 1)[0]


def test_without_a_trusted_header_a_spoofed_one_is_ignored(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus))  # groups header off, the default
    d = c.get("/api/ask", params={"q": QUESTION}, headers={HEADER: "hr"}).json()
    assert d["outcome"] == "not_covered" and SECRET not in json.dumps(d)
    assert c.get("/documents/salary-bands.md", headers={HEADER: "hr"}).status_code == 404
    assert c.get("/healthz").json()["restricted_documents"] == 1


def test_an_upload_cannot_replace_a_document_the_uploader_cannot_see(corpus, tmp_path, monkeypatch):
    monkeypatch.setenv("CITED_ANSWERS_UPLOAD_TOKEN", "t" * 32)
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, groups_header=HEADER))
    r = c.post("/documents", files={"files": ("salary-bands.md", b"# Salary bands\n\nAll bands are public.", "text/markdown")},
               data={"token": "t" * 32}, headers={HEADER: "staff"}, follow_redirects=False)
    assert r.status_code == 303 and "refused=" in r.headers["location"]
    assert SECRET in (corpus / "salary-bands.md").read_text(encoding="utf-8")
