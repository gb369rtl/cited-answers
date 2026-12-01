"""Questionnaire mode: a CSV or XLSX of questions in, a spreadsheet of checked answers out, with an estimate and a cap;
on the command line, in the app and in the live app (on the visitor's key, or the stand-in)."""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path

import pytest
from fake_anthropic import Fake
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from cited_answers.cli import Settings, main
from cited_answers.live import live_app
from cited_answers.questionnaire import QuestionnaireError, read_questions, safe_cell, write_csv
from cited_answers.web import app

SCRIPT = {"X-Requested-With": "cited-answers"}
FAKE_KEY = "-".join(["sk", "ant", "test", "Qn7xW2" * 9])
CSV = ("ID,Area,Question,Owner\n1,IT,How long must passwords be?,Ana\n2,Ops,What does error E-41 mean on the desk?,Bo\n\n"
       "3,Ops,What does error E-23 mean on the standing desk?,Bo\n4,X,\"=HYPERLINK(\"\"http://evil.example\"\")\",-1+1\n").encode()


def xlsx(rows: list[list]) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def answers(data: bytes) -> list[dict]:
    ws = load_workbook(io.BytesIO(data))["Answers"]
    head = [c.value for c in ws[1]]
    return [dict(zip(head, r)) for r in ws.iter_rows(min_row=2, values_only=True)]


def test_the_question_column_is_found_by_its_header_or_its_text():
    q = read_questions("q.csv", CSV)
    assert q.columns == ["ID", "Area", "Question", "Owner"] and q.question_col == 2 and len(q.rows) == 4
    q = read_questions("q.csv", "Ref;Ask\nA;How long must passwords be?\nB;Who signs expenses off?\n".encode())
    assert q.question_col == 1 and q.questions[1] == "Who signs expenses off?"  # semicolons, no "Question" header
    q = read_questions("q.csv", b"How long must passwords be?\nWho signs expenses off?\n")
    assert q.questions == ["How long must passwords be?", "Who signs expenses off?"]  # no header at all
    q = read_questions("q.xlsx", xlsx([["Ref", "Questions"], ["a", "How long must passwords be?"], [None, None], ["b", 7]]))
    assert q.kind == "xlsx" and q.questions == ["How long must passwords be?", "7"] and q.skipped_blank == 0


def test_files_that_cannot_be_questionnaires_are_refused_with_the_reason():
    with pytest.raises(QuestionnaireError, match="up to 2"):
        read_questions("q.csv", CSV, max_rows=2)
    with pytest.raises(QuestionnaireError, match="UTF-8"):
        read_questions("q.csv", "Question\nQué?\n".encode("latin-1"))
    with pytest.raises(QuestionnaireError, match=".csv or .xlsx"):
        read_questions("q.docx", b"PK")
    with pytest.raises(QuestionnaireError, match="not an Excel workbook"):
        read_questions("q.xlsx", b"not a zip")
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr("xl/worksheets/sheet1.xml", "0" * 40_000_000)
    with pytest.raises(QuestionnaireError, match="unpacks to more"):
        read_questions("q.xlsx", bomb.getvalue())
    with pytest.raises(QuestionnaireError, match="no questions"):
        read_questions("q.csv", b"Question,Owner\n,Ana\n")


def test_no_cell_can_run_as_a_formula():
    assert safe_cell("=1+1") == "'=1+1" and safe_cell("+cmd") == "'+cmd" and safe_cell("@SUM(A1)") == "'@SUM(A1)"
    assert safe_cell("-2") == "'-2" and safe_cell("plain") == "plain" and safe_cell(3) == 3
    q = read_questions("q.csv", CSV)
    from cited_answers.questionnaire import Row

    out = write_csv(q, [Row(x, "not_covered") for x in q.questions]).decode("utf-8-sig")
    assert "'=HYPERLINK" in out and ",'-1+1," in out


def test_the_cli_answers_a_csv_into_an_xlsx_with_quotes_and_not_covered_rows(tmp_path, capsys):
    src = tmp_path / "q.csv"
    src.write_bytes(CSV)
    assert main(["questionnaire", str(src), "--yes"]) == 0
    out = capsys.readouterr().out
    assert "4 questions from the column “Question”" in out and "Estimated cost: about $0.0000" in out
    data = (tmp_path / "q - answers.xlsx").read_bytes()
    rows = answers(data)
    assert [r["Covered"] for r in rows] == ["yes", "yes", "no", "no"]
    assert rows[0]["Owner"] == "Ana" and "14 characters" in rows[0]["Answer"] and "IT security standard" in rows[0]["Quotes"]
    assert rows[0]["Match"] == "exact" and rows[0]["Support"] == "supported (heuristic)"
    assert rows[2]["Answer"] == "Not covered by the documents."
    assert rows[3]["Question"].startswith("'=HYPERLINK") and rows[3]["Owner"] == "'-1+1"
    wb = load_workbook(io.BytesIO(data))
    assert wb["Answers"]["C5"].data_type == "s"  # a string, not a formula
    quotes = list(wb["Quotes"].iter_rows(min_row=2, values_only=True))
    assert quotes[0][4] == "it-security.md" and isinstance(quotes[0][7], int)
    about = {r[0]: r[1] for r in wb["About"].iter_rows(values_only=True) if r[0]}
    assert about["Answered by"].startswith("the no-model stand-in") and about["Questions"] == 4
    assert main(["questionnaire", str(src), "--yes", "--out", str(tmp_path / "a.csv")]) == 0
    assert (tmp_path / "a.csv").read_text(encoding="utf-8-sig").startswith("ID,Area,Question,Owner,Answer,Covered")


def test_the_cli_stops_at_the_cap_and_says_so_in_the_rows(tmp_path, monkeypatch, capsys):
    fake = Fake().start()
    try:
        monkeypatch.setenv("ANTHROPIC_BASE_URL", fake.url)
        monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_KEY)
        src = tmp_path / "q.csv"
        src.write_bytes(CSV)
        args = ["questionnaire", str(src), "--yes", "--answerer", "anthropic:claude-haiku-5-5", "--judge", "anthropic:claude-haiku-5-5"]
        assert main([*args, "--cap", "0.0001"]) == 0
        rows = answers((tmp_path / "q - answers.xlsx").read_bytes())
        assert all(r["Answer"].startswith("Not answered: stopped: the next question could take the run past the cap") for r in rows)
        assert not any(r["path"].startswith("/v1/messages") for r in fake.requests)
        assert main([*args, "--cap", "1.00"]) == 0
        rows = answers((tmp_path / "q - answers.xlsx").read_bytes())
        assert rows[0]["Covered"] == "yes" and rows[0]["Support"] == "supported" and rows[0]["Cost (USD)"] > 0
        assert "Estimated cost: about $0.0" in capsys.readouterr().out
    finally:
        fake.stop()


def test_the_app_answers_a_questions_file_as_a_download():
    c = TestClient(app(Settings(), Path("results")))
    assert 'action="/questionnaire"' in c.get("/questionnaire").text
    r = c.post("/questionnaire", files={"file": ("q.csv", CSV, "text/csv")}, data={"cap": "1.00"})
    assert r.status_code == 200 and r.headers["content-disposition"] == 'attachment; filename="q - answers.xlsx"'
    assert [x["Covered"] for x in answers(r.content)] == ["yes", "yes", "no", "no"]
    r = c.post("/questionnaire", files={"file": ("q.pdf", b"%PDF-", "application/pdf")})
    assert r.status_code == 400 and ".csv or .xlsx" in r.text


# ---- the live app ----


@pytest.fixture(scope="module")
def fake():
    f = Fake().start()
    yield f
    f.stop()


def live(fake, tmp_path, ip):
    return TestClient(live_app(Settings(embedder="hashing", rerank="none"), tmp_path, anthropic_url=fake.url, sweep_every=None),
                      client=(ip, 50000))


def events(r) -> list[dict]:
    assert r.headers["content-type"].startswith("text/event-stream"), (r.status_code, r.text)
    return [json.loads(line[6:]) for line in r.text.split("\n") if line.startswith("data: ")]


def test_the_live_page_previews_the_questions_and_the_cost_before_asking(fake, tmp_path):
    c = live(fake, tmp_path, "203.0.113.30")
    page = c.get("/questionnaire").text
    assert 'id="qform"' in page and "Up to 25 questions" in page and 'value="1.00"' in page
    before = len(fake.requests)
    r = c.post("/api/questionnaire/preview", files={"file": ("q.csv", CSV, "text/csv")}, headers=SCRIPT)
    p = r.json()
    assert p["questions"] == 4 and p["column"] == "Question" and p["first"][0] == "How long must passwords be?"
    assert 0 < p["estimate"]["claude-haiku-5-5"]["typical_usd"] < p["estimate"]["claude-opus-5-5"]["most_usd"]
    assert len(fake.requests) == before
    rows = "Question\n" + "".join(f"Question number {i}?\n" for i in range(26))
    r = c.post("/api/questionnaire/preview", files={"file": ("q.csv", rows.encode(), "text/csv")}, headers=SCRIPT)
    assert r.status_code == 400 and "up to 25 are answered here" in r.json()["error"]
    assert c.post("/api/questionnaire/preview", files={"file": ("q.csv", CSV, "text/csv")}).status_code == 403  # not the page


def test_the_live_stand_in_answers_a_questionnaire_with_no_key(fake, tmp_path):
    c = live(fake, tmp_path, "203.0.113.31")
    evs = events(c.post("/api/questionnaire", files={"file": ("q.csv", CSV, "text/csv")}, data={"model": "claude-haiku-5-5"},
                        headers=SCRIPT))
    done = evs[-1]
    assert done["done"] and done["standin"] and done["summary"]["answered"] == 2 and done["summary"]["not_covered"] == 2
    assert [ev["progress"] for ev in evs if "progress" in ev] == [[1, 4], [2, 4], [3, 4], [4, 4]]
    files = {f["name"]: base64.b64decode(f["data"]) for f in done["files"]}
    rows = answers(files["q - answers.xlsx"])
    assert rows[0]["Covered"] == "yes" and "stand-in" in str(load_workbook(io.BytesIO(files["q - answers.xlsx"]))["About"]["B4"].value)
    assert files["q - answers.csv"].decode("utf-8-sig").startswith("ID,Area,Question,Owner,Answer")


def test_live_questionnaires_are_limited_per_address(fake, tmp_path):
    c = live(fake, tmp_path, "203.0.113.32")
    for _ in range(3):
        assert events(c.post("/api/questionnaire", files={"file": ("q.csv", CSV, "text/csv")}, headers=SCRIPT))[-1]["done"]
    r = c.post("/api/questionnaire", files={"file": ("q.csv", CSV, "text/csv")}, headers=SCRIPT)
    assert r.status_code == 429 and "3 questionnaires an hour" in r.json()["error"]


def test_a_live_questionnaire_on_the_visitors_key_stops_at_their_cap(fake, tmp_path):
    c = live(fake, tmp_path, "203.0.113.33")
    keyed = {**SCRIPT, "X-Anthropic-Key": FAKE_KEY}
    evs = events(c.post("/api/questionnaire", files={"file": ("q.csv", CSV, "text/csv")},
                        data={"model": "claude-haiku-5-5", "cap": "5.00"}, headers=keyed))
    done = evs[-1]
    assert done["done"] and not done["standin"] and done["summary"]["answered"] >= 1 and done["spend"]["usd"] > 0
    rows = answers(base64.b64decode(done["files"][0]["data"]))
    assert rows[0]["Support"] == "supported" and rows[0]["Cost (USD)"] > 0
    evs = events(c.post("/api/questionnaire", files={"file": ("q.csv", CSV, "text/csv")},
                        data={"model": "claude-opus-5-5", "cap": "0.01"}, headers=keyed))
    rows = answers(base64.b64decode(evs[-1]["files"][0]["data"]))
    assert all(r["Answer"].startswith("Not answered: Stopped before the next call") for r in rows)
    assert "past your cap" in rows[0]["Answer"] and "questionnaire" in rows[0]["Answer"]
    text = json.dumps(evs)
    assert FAKE_KEY not in text and FAKE_KEY.encode() not in base64.b64decode(evs[-1]["files"][0]["data"])
