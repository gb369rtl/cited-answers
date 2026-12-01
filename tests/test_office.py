"""Word, Excel and CSV documents: their headings and tables kept, each table one block of rows that splitting keeps
whole (or cuts between rows, naming the columns), quotes found in them, shown in the reader as tables, uploaded to the
live app with no key and read in its limited child process."""

from __future__ import annotations

import datetime
import io
import json
import zipfile
from pathlib import Path

import pytest
from fake_anthropic import Fake
from fastapi.testclient import TestClient
from openpyxl import Workbook

from cited_answers.cli import Settings, main
from cited_answers.ingest import Document, read_documents, split
from cited_answers.library import open_library
from cited_answers.live import live_app
from cited_answers.office import csv_text, docx_text, xlsx_text
from cited_answers.web import app

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def para(text: str, style: str = "", numbered: bool = False) -> str:
    ppr = (f'<w:pPr>{f"<w:pStyle w:val=\"{style}\"/>" if style else ""}'
           f'{"<w:numPr><w:ilvl w:val=\"0\"/><w:numId w:val=\"1\"/></w:numPr>" if numbered else ""}</w:pPr>')
    return f"<w:p>{ppr}<w:r><w:t xml:space=\"preserve\">{text}</w:t></w:r></w:p>"


def table(rows: list[list[str]]) -> str:
    return "<w:tbl>" + "".join("<w:tr>" + "".join(f"<w:tc>{para(c)}</w:tc>" for c in r) + "</w:tr>" for r in rows) + "</w:tbl>"


def make_docx(body: str, title: str | None = "Office lease", document_xml: str | None = None) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", document_xml or f'<?xml version="1.0"?><w:document {W}><w:body>{body}</w:body></w:document>')
        if title:
            z.writestr("docProps/core.xml", '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
                                            f'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}'
                                            '</dc:title></cp:coreProperties>')
    return out.getvalue()


REPAIRS = [["Item", "Who repairs", "Within"], ["Roof", "Landlord", "30 days"], ["Carpets", "Tenant", "90 days"]]
LEASE = make_docx(para("Office lease", "Title") + para("Repairs", "Heading1")
                  + para("The landlord shall keep the roof in good repair.") + table(REPAIRS)
                  + para("Either party may ask for a surveyor.", numbered=True)
                  + '<w:p><w:del><w:r><w:delText>Deleted words never count.</w:delText></w:r></w:del></w:p>'
                  + '<w:sdt><w:sdtContent>' + para("Signed by both parties.") + "</w:sdtContent></w:sdt>")


def make_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Prices"
    for r in (["Item", "Price", "Since"], ["Desk frame", 249, datetime.date(2026, 1, 5)], ["Desk top", 89.0, None],
              ["Total", "=SUM(B2:B3)", None]):
        ws.append(r)
    wb.create_sheet("Empty")
    wb.create_sheet("Stock").append(["Part", "In stock"])
    wb["Stock"].append(["HX-2210", "yes"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def test_a_word_file_keeps_its_headings_lists_and_tables():
    text, title = docx_text(LEASE)
    assert title == "Office lease"
    assert text.startswith("# Office lease\n\n# Repairs\n\nThe landlord shall keep the roof in good repair.")
    assert "| Item | Who repairs | Within |\n| Roof | Landlord | 30 days |\n| Carpets | Tenant | 90 days |" in text
    assert "- Either party may ask for a surveyor." in text and "Signed by both parties." in text
    assert "Deleted words" not in text


def test_hostile_word_files_are_refused_with_a_reason():
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<a>" + "x" * 70_000_000 + "</a>")
    with pytest.raises(ValueError, match="unpacks to more"):
        docx_text(bomb.getvalue())
    laughs = ('<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;">]>'
              f'<w:document {W}><w:body><w:p><w:r><w:t>&lol2;</w:t></w:r></w:p></w:body></w:document>')
    with pytest.raises(ValueError, match="could not be read"):
        docx_text(make_docx("", document_xml=laughs))
    with pytest.raises(ValueError, match="not a zip archive"):
        docx_text(b"not a zip")
    with pytest.raises(ValueError, match="more than 100 characters"):
        docx_text(LEASE, max_chars=100)


def test_an_excel_file_is_a_table_per_sheet_with_saved_values():
    text, title = xlsx_text(make_xlsx())
    assert "# Prices\n\n| Item | Price | Since |\n| Desk frame | 249 | 2026-01-05 |\n| Desk top | 89 |  |" in text
    assert "# Stock\n\n| Part | In stock |\n| HX-2210 | yes |" in text and "Empty" not in text
    assert "SUM" not in text  # a formula is never shown or run: its saved value (none here) is


def test_a_csv_is_one_table_whatever_its_delimiter():
    text, title = csv_text("Code;Meaning\nE-41;Motor | overload\n\nE-42;Hot\n".encode(), name="desk-errors.csv")
    assert title == "desk errors" and "| Code | Meaning |\n| E-41 | Motor / overload |\n| E-42 | Hot |" in text
    with pytest.raises(ValueError, match="UTF-8"):
        csv_text("a;b\n\xe9;x\n".encode("latin-1"))


def table_doc(rows: int) -> Document:
    lines = ["| Code | Meaning |"] + [f"| E-{i:03d} | The desk reports fault number {i} and stops moving. |" for i in range(rows)]
    text = "# Faults\n\nIntro text that goes before the table, a sentence or two long, to push it over a boundary.\n\n" + \
           "\n".join(lines) + "\n\nAfter the table, a closing paragraph.\n"
    return Document("faults.md", "Faults", text, "h")


def test_a_table_is_kept_whole_in_one_passage_when_it_fits():
    doc = table_doc(12)  # about 700 characters: crosses a 100-token (400-character) boundary, under three passages
    passages = split(doc, 100, 10)
    holding = [p for p in passages if "| E-000 |" in p.text]
    assert len(holding) == 1 and "| E-011 |" in holding[0].text and holding[0].text.count("| Code | Meaning |") == 1
    assert all(doc.text[p.start:p.end] == p.text for p in passages)


def test_a_long_table_is_cut_between_rows_and_each_piece_names_its_columns():
    doc = table_doc(80)
    passages = split(doc, 100, 10)
    rows = [p for p in passages if "| E-0" in p.text]
    assert len(rows) > 3
    for p in rows:
        assert all(line.startswith("|") and line.endswith("|") for line in p.text.split("\n") if line.startswith("|"))
    assert all("(table continued; columns: Code | Meaning)" in p.section for p in rows[1:])
    seen = [line for p in rows for line in p.text.split("\n") if line.startswith("| E-")]
    assert len(seen) == len(set(seen)) == 80  # every row once: no overlap inside a table
    assert all(doc.text[p.start:p.end] == p.text for p in passages)


def test_documents_without_tables_split_as_before():
    from cited_answers.pipeline import CORPUS

    counts = {d.name: len(split(d, 350)) for d in read_documents(CORPUS)[0]}
    assert sum(counts.values()) == 72


@pytest.fixture
def folder(tmp_path):
    f = tmp_path / "docs"
    f.mkdir()
    (f / "lease.docx").write_bytes(LEASE)
    (f / "prices.xlsx").write_bytes(make_xlsx())
    (f / "desk-errors.csv").write_text("Code,Meaning\nE-41,Motor overload\nE-42,Overheated control box\n", encoding="utf-8")
    (f / "old.docx").write_bytes(make_docx(para("The old lease said 60 days."), title="Old lease"))
    (f / "old.docx.yaml").write_text("status: archived\nsuperseded_by: lease.docx\n", encoding="utf-8")
    return f


def test_office_files_are_read_searched_and_quoted(folder, monkeypatch):
    monkeypatch.chdir(folder.parent)
    lib = open_library(Settings(), folder)
    assert set(lib.documents) == {"lease.docx", "prices.xlsx", "desk-errors.csv", "old.docx"} and lib.not_indexed == []
    assert lib.documents["old.docx"].meta.status == "archived"
    assert lib.documents["lease.docx"].extracted_with.startswith("Word text")
    top = lib.search("Who repairs the roof and within how many days?", 3)
    assert any("| Roof | Landlord | 30 days |" in p["text"] for p in top)
    c = lib.check("Roof | Landlord | 30 days")
    assert c["found"] and c["document"] == "lease.docx"
    c = lib.check("| HX-2210 | yes |")
    assert c["found"] and c["document"] == "prices.xlsx" and "Stock" in c["section"]


def test_the_reader_shows_a_table_with_the_quote_marked_in_its_cells(folder):
    c = TestClient(app(Settings(), folder, folder))
    text = docx_text(LEASE)[0]
    i = text.index("Roof | Landlord")
    page = c.get("/documents/lease.docx", params={"from": i, "to": i + len("Roof | Landlord")}).text
    assert '<table class="agate doctable"><thead><tr><th>Item</th><th>Who repairs</th><th>Within</th></tr></thead>' in page
    assert '<td><mark id="quote">Roof</mark></td><td><mark id="quote">Landlord</mark></td><td>30 days</td>' in page
    assert "its headings and tables kept" in page


def test_the_app_takes_word_excel_and_csv_uploads(tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    c = TestClient(app(Settings(), folder, folder, uploads=True, upload_token="a-long-upload-token-for-tests-0123"))
    r = c.post("/documents", data={"token": "a-long-upload-token-for-tests-0123"}, follow_redirects=False,
               files=[("files", ("lease.docx", LEASE, "application/octet-stream")),
                      ("files", ("prices.xlsx", make_xlsx(), "application/octet-stream")),
                      ("files", ("broken.docx", b"PK\x03\x04 not really", "application/octet-stream"))])
    assert r.status_code == 303 and "added=lease.docx%2C+prices.xlsx" in r.headers["location"]
    assert "broken.docx" in r.headers["location"] and not (folder / "broken.docx").exists()


def test_a_word_draft_is_checked(folder, tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(folder.parent)
    draft = tmp_path / "memo.docx"
    draft.write_bytes(make_docx(para('The lease says "The landlord shall keep the roof in good repair."')
                                + para('It also says "The tenant shall repaint every year."'), title="Memo"))
    assert main(["check", str(draft), "--corpus", str(folder), "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["found"] == 1 and data["summary"]["not_found"] == 1


@pytest.fixture(scope="module")
def fake():
    f = Fake().start()
    yield f
    f.stop()


def test_the_live_app_reads_office_uploads_in_its_child_process_with_no_key(fake, tmp_path):
    c = TestClient(live_app(Settings(embedder="hashing", rerank="none"), tmp_path, anthropic_url=fake.url, sweep_every=None),
                   client=("203.0.113.50", 50000))
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", "<a>" + "x" * 70_000_000 + "</a>")
    r = c.post("/api/documents", headers={"X-Requested-With": "cited-answers"},
               files=[("files", ("lease.docx", LEASE, "application/octet-stream")),
                      ("files", ("prices.xlsx", make_xlsx(), "application/octet-stream")),
                      ("files", ("errors.csv", b"Code,Meaning\nE-41,Motor overload\n", "text/csv")),
                      ("files", ("bomb.docx", bomb.getvalue(), "application/octet-stream"))])
    done = [json.loads(x[6:]) for x in r.text.split("\n") if x.startswith("data: ")][-1]
    assert done["added"] == ["lease.docx", "prices.xlsx", "errors.csv"]
    assert any("bomb.docx" in x and "unpacks to more" in x for x in done["refused"])
    r = c.post("/api/ask", json={"question": "Who repairs the roof?", "documents": "own"},
               headers={"X-Requested-With": "cited-answers"})
    ans = [json.loads(x[6:]) for x in r.text.split("\n") if x.startswith("data: ")][-1]
    assert ans["standin"] and "Landlord" in ans["html"]
