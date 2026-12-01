"""The product surface: the home page, the document reader, the JSON API, the health check and uploads."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cited_answers.cli import Settings
from cited_answers.pipeline import CORPUS
from cited_answers.web import EXAMPLES, app, safe_name


@pytest.fixture(scope="module")
def client(tmp_path_factory) -> TestClient:
    return TestClient(app(Settings(), tmp_path_factory.mktemp("results")))


@pytest.fixture
def corpus(tmp_path) -> Path:
    folder = tmp_path / "corpus"
    shutil.copytree(CORPUS, folder)
    return folder


def test_first_visit_explains_offers_examples_and_lists_documents(client):
    page = client.get("/").text
    assert "Every sentence quotes the passage it rests on" in page
    assert all(q.replace("'", "&#x27;") in page for q in EXAMPLES)
    assert "Leave policy" in page and "extractive stand-in (no model)" in page


def test_every_example_behaves_as_the_home_page_promises(client):
    """The examples are the stand-in's honest best: five it answers, one the documents do not cover."""
    outcomes = [client.get("/api/ask", params={"q": q}).json()["outcome"] for q in EXAMPLES]
    assert outcomes[:-1] == ["answered"] * (len(EXAMPLES) - 1)
    assert outcomes[-1] == "not_covered"


def test_api_answer_carries_quotes_that_sit_at_their_offsets(client):
    d = client.get("/api/ask", params={"q": "How long must passwords be?"}).json()
    assert d["outcome"] == "answered" and d["sentences"]
    for s in d["sentences"]:
        start, end = s["document_offsets"]
        text = (CORPUS / s["document"]).read_text(encoding="utf-8")
        assert text[start:end] == s["quote"]


def test_a_clipping_links_to_its_document_with_the_quote_marked(client):
    page = client.get("/", params={"q": "How long must passwords be?"}).text
    link = page.split('href="/documents/', 1)[1].split('"', 1)[0].replace("&amp;", "&")
    doc = client.get("/documents/" + link).text
    assert '<mark id="quote">Passwords must be at least 14 characters long.</mark>' in doc


def test_missing_document_is_a_404_and_an_empty_question_is_refused(client):
    assert client.get("/documents/nope.md").status_code == 404
    assert client.get("/api/ask", params={"q": ""}).status_code == 422


def test_the_fonts_are_served_by_the_app_not_fetched_from_a_font_host(client):
    page = client.get("/").text
    assert "googleapis" not in page and "gstatic" not in page
    css = client.get("/static/agate.css").text
    for font in re.findall(r'url\("(fonts/[^"]+)"\)', css):
        r = client.get("/static/" + font)
        assert r.status_code == 200 and r.content[:4] == b"wOF2"
    assert css.count("@font-face") == 3


def test_health_and_documents_report_the_same_index(client):
    h = client.get("/healthz").json()
    assert h["ok"] and h["documents"] == 10 and h["passages"] == 72 and h["uploads"] is False
    page = client.get("/documents").text
    assert "it-security.md" in page and "--uploads" in page and 'type="file"' not in page


def test_uploads_are_refused_unless_switched_on(client):
    r = client.post("/documents", files={"files": ("x.md", b"# X\n\nText.", "text/markdown")})
    assert r.status_code == 403


TOKEN = "a-long-upload-token-for-tests-0123"


def test_an_uploaded_document_is_indexed_and_answers_questions(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, upload_token=TOKEN))
    question = "What colour lanyard do visitors wear?"
    assert c.get("/api/ask", params={"q": question}).json()["outcome"] == "not_covered"
    doc = b"# Visitor policy\n\n## Lanyards\n\nVisitors wear a green lanyard and are met at reception.\n"
    r = c.post("/documents", files={"files": ("visitor-policy.md", doc, "text/markdown")}, data={"token": TOKEN}, follow_redirects=False)
    assert r.status_code == 303 and "added=visitor-policy.md" in r.headers["location"]
    assert (corpus / "visitor-policy.md").read_bytes() == doc
    assert c.get("/healthz").json()["documents"] == 11
    answer = c.get("/api/ask", params={"q": question}).json()
    assert answer["passages_sent"][0]["document"] == "visitor-policy.md"
    assert answer["outcome"] == "answered" and answer["sentences"][0]["document"] == "visitor-policy.md"
    assert "Added and indexed: visitor-policy.md" in c.get(r.headers["location"]).text


def test_unsafe_or_unreadable_uploads_are_refused_and_nothing_is_written(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, upload_token=TOKEN))
    before = sorted(p.name for p in corpus.iterdir())
    files = [("files", ("script.py", b"print(1)", "text/x-python")),
             ("files", (".hidden.md", b"# Hidden\n\nx", "text/markdown")),
             ("files", ("latin.txt", "caf\xe9".encode("latin-1"), "text/plain")),
             ("files", ("blank.md", b"   \n", "text/markdown"))]
    r = c.post("/documents", files=files, data={"token": TOKEN}, follow_redirects=False)
    location = r.headers["location"]
    assert r.status_code == 303 and "refused=" in location and "added=" not in location
    assert sorted(p.name for p in corpus.iterdir()) == before


def test_a_path_in_the_upload_name_is_dropped_so_the_file_stays_in_the_corpus(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, upload_token=TOKEN))
    c.post("/documents", files={"files": ("../escape.md", b"# Escape\n\nStays inside.", "text/markdown")}, data={"token": TOKEN})
    assert (corpus / "escape.md").exists() and not (corpus.parent / "escape.md").exists()


def test_safe_name_keeps_plain_names_only():
    assert safe_name("Leave policy.md") == "Leave-policy.md"
    assert safe_name("../../etc/passwd.md") == "passwd.md"
    assert safe_name(".hidden.md") is None and safe_name("notes.pptx") is None and safe_name("") is None
    assert safe_name("notes.docx") == "notes.docx"  # Word, Excel and CSV are read since the office-tables work


def test_results_never_carry_the_database_password():
    s = Settings(store="postgres", dsn="postgresql://postgres:s3cret@db:5432/answers")
    assert s.public()["dsn"] == "postgresql://postgres:***@db:5432/answers"
    assert Settings().public()["dsn"] == ""


def _with_judge(monkeypatch, verdicts, support=""):
    """The app with a scripted support judge (no key): `verdicts` answers each sentence in turn."""
    import cited_answers.cli as cli
    from cited_answers.llm import ScriptedLLM, Turn

    real = cli.build

    def build(s, corpus=CORPUS):
        from dataclasses import replace

        store, embedder, reranker, llm, _, report = real(replace(s, judge=None), corpus)
        return store, embedder, reranker, llm, ScriptedLLM(lambda r: Turn(f'{{"supported": {verdicts(r)}}}')), report

    monkeypatch.setattr(cli, "build", build)
    return Settings(judge="scripted:judge", support=support)


def test_a_sentence_the_judge_rejects_is_removed_and_listed(monkeypatch, tmp_path):
    c = TestClient(app(_with_judge(monkeypatch, lambda r: "false"), tmp_path))
    page = c.get("/", params={"q": "How long must passwords be?"}).text
    assert "The documents do not cover this." in page and "14 characters" not in page.split("Nearest passages")[0]
    assert "none of its quotes say what its sentences claim" in page
    d = c.get("/api/ask", params={"q": "How long must passwords be?"}).json()
    assert d["outcome"] == "not_covered" and d["sentences"] == [] and d["removed"] == {"quote_not_found": 0, "not_supported": 1}
    assert d["support_mode"] == "drop" and "unsupported sentences removed" in c.get("/healthz").json()["engines"]


def test_flag_mode_shows_a_rejected_sentence_with_its_mark(monkeypatch, tmp_path):
    c = TestClient(app(_with_judge(monkeypatch, lambda r: "false", support="flag"), tmp_path))
    page = c.get("/", params={"q": "How long must passwords be?"}).text
    assert "14 characters" in page and "does not support the sentence" in page
    assert "unsupported sentences flagged" in page


# ---- uploads need a token, or a sign-in group ----

DOC = {"files": ("visitor-policy.md", b"# Visitor policy\n\nVisitors wear a green lanyard.\n", "text/markdown")}


def test_uploads_asked_for_with_no_token_and_no_sign_in_stay_off_and_say_how(corpus, tmp_path, monkeypatch):
    monkeypatch.delenv("CITED_ANSWERS_UPLOAD_TOKEN", raising=False)
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True))
    assert c.get("/healthz").json()["uploads"] is False
    page = c.get("/documents").text
    assert 'type="file"' not in page and "CITED_ANSWERS_UPLOAD_TOKEN" in page and "docker compose up" in page
    assert c.post("/documents", files=DOC).status_code == 403
    assert not (corpus / "visitor-policy.md").exists()


def test_a_short_token_is_not_accepted(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, upload_token="1234"))
    assert c.get("/healthz").json()["uploads"] is False and "at least 16 characters" in c.get("/documents").text


def test_the_form_asks_for_the_token_and_a_missing_or_wrong_one_adds_nothing(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, upload_token=TOKEN))
    page = c.get("/documents").text
    assert 'type="file"' in page and 'name="token"' in page and 'type="password"' in page
    for data in ({}, {"token": "wrong-token-of-the-same-length-xx"}):
        r = c.post("/documents", files=DOC, data=data, follow_redirects=False)
        assert r.status_code == 403 and "upload token" in r.text
    assert not (corpus / "visitor-policy.md").exists()
    r = c.post("/documents", files=DOC, headers={"Authorization": f"Bearer {TOKEN}"}, follow_redirects=False)
    assert r.status_code == 303 and (corpus / "visitor-policy.md").exists()


def test_a_sign_in_group_can_upload_without_a_token(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, groups_header="X-Forwarded-Groups", upload_groups=["editors"]))
    assert c.get("/healthz").json()["uploads"] is True
    editor, staff = {"X-Forwarded-Groups": "staff,editors"}, {"X-Forwarded-Groups": "staff"}
    page = c.get("/documents", headers=editor).text
    assert 'type="file"' in page and 'name="token"' not in page
    assert "editors" in c.get("/documents", headers=staff).text and 'type="file"' not in c.get("/documents", headers=staff).text
    assert c.post("/documents", files=DOC, headers=staff, follow_redirects=False).status_code == 403
    assert c.post("/documents", files=DOC, headers=editor, follow_redirects=False).status_code == 303


def test_compose_passes_the_upload_token_through_from_the_shell():
    import yaml

    env = yaml.safe_load((CORPUS.parent / "compose.yaml").read_text(encoding="utf-8"))["services"]["app"]["environment"]
    assert env["CITED_ANSWERS_UPLOADS"] == "1" and env["CITED_ANSWERS_UPLOAD_TOKEN"] == "${CITED_ANSWERS_UPLOAD_TOKEN:-}"


def test_a_removed_sentence_is_listed_with_its_quote_why_and_place(monkeypatch, tmp_path):
    c = TestClient(app(_with_judge(monkeypatch, lambda r: "false"), tmp_path))
    page = c.get("/", params={"q": "How long must passwords be?"}).text
    removed = page.split('<details class="removed">', 1)[1].split("</details>", 1)[0]
    assert "1 sentence removed: the support check found that its quote does not say what it claims." in removed
    assert "<del>Passwords must be at least 14 characters long.</del>" in removed and "does not support the sentence ✗" in removed
    link = removed.split('href="/documents/', 1)[1].split('"', 1)[0].replace("&amp;", "&")
    assert '<mark id="quote">Passwords must be at least 14 characters long.</mark>' in c.get("/documents/" + link).text
