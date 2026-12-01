"""PDFs: text extracted with pypdf, page by page, so a clipping can say which page it came from."""

from __future__ import annotations

import io
import shutil

import pytest
from fastapi.testclient import TestClient

from cited_answers.cli import Settings, build
from cited_answers.ingest import read_documents, split
from cited_answers.pipeline import CORPUS
from cited_answers.web import app, safe_name

TOKEN = "a-long-upload-token-for-tests-0123"


def make_pdf(pages: list[str], title: str | None = None) -> bytes:
    """A minimal PDF with one Helvetica text line per line of each page (no PDF library needed to write it)."""
    def esc(t: str) -> str:
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objs = {1: "<< /Type /Catalog /Pages 2 0 R >>", 3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"}
    kids, n = [], 4
    for text in pages:
        stream = "BT /F1 11 Tf 14 TL 72 720 Td " + " ".join(f"({esc(line)}) Tj T*" for line in text.split("\n")) + " ET"
        objs[n] = f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {n + 1} 0 R >>"
        objs[n + 1] = f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream"
        kids.append(f"{n} 0 R")
        n += 2
    objs[2] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(pages)} >>"
    info = ""
    if title:
        objs[n] = f"<< /Title ({esc(title)}) >>"
        info, n = f" /Info {n} 0 R", n + 1
    out, offsets = bytearray(b"%PDF-1.4\n"), {}
    for i in sorted(objs):
        offsets[i] = len(out)
        out += f"{i} 0 obj\n{objs[i]}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {n}\n0000000000 65535 f \n".encode() + b"".join(f"{offsets[i]:010d} 00000 n \n".encode() for i in range(1, n))
    out += f"trailer\n<< /Size {n} /Root 1 0 R{info} >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def blank_pdf() -> bytes:
    from pypdf import PdfWriter

    w, b = PdfWriter(), io.BytesIO()
    w.add_blank_page(612, 792)
    w.write(b)
    return b.getvalue()


HANDBOOK = make_pdf(["Fire safety handbook", "Assembly points\nThe assembly point for the Leeds office is the car park on Kirk Street.\n"
                     "Fire wardens wear yellow vests.", "Drills\nA fire drill is held every six months."], title="Fire safety handbook")


@pytest.fixture
def corpus(tmp_path):
    folder = tmp_path / "corpus"
    shutil.copytree(CORPUS, folder)
    return folder


def test_a_pdf_in_the_folder_is_split_by_page_and_keeps_its_offsets(corpus):
    (corpus / "fire-safety.pdf").write_bytes(HANDBOOK)
    docs, failed = read_documents(corpus)
    assert failed == []
    pdf = next(d for d in docs if d.name == "fire-safety.pdf")
    assert pdf.title == "Fire safety handbook" and [n for n, _, _ in pdf.pages] == [1, 2, 3]
    passages = split(pdf)
    assert [p.section for p in passages] == ["Fire safety handbook > Page 1", "Fire safety handbook > Page 2", "Fire safety handbook > Page 3"]
    assert all(pdf.text[p.start:p.end] == p.text for p in passages)
    assert "Kirk Street" in passages[1].text and pdf.page_at(passages[1].start + 5) == 2


def test_a_pdf_with_no_text_or_that_is_not_a_pdf_is_not_indexed_with_a_reason(corpus):
    (corpus / "scan.pdf").write_bytes(blank_pdf())
    (corpus / "fake.pdf").write_bytes(b"this is not a pdf")
    why = dict(read_documents(corpus)[1])
    assert "no text that can be extracted" in why["scan.pdf"] and "OCR" in why["scan.pdf"]
    assert "could not be read as a PDF" in why["fake.pdf"]


def test_a_pdf_can_carry_its_status_and_access_in_a_sidecar_file(corpus):
    (corpus / "fire-safety.pdf").write_bytes(HANDBOOK)
    (corpus / "fire-safety.pdf.yaml").write_text("status: archived\nsuperseded_by: delivery.md\naccess: [facilities]\n", encoding="utf-8")
    pdf = next(d for d in read_documents(corpus)[0] if d.name == "fire-safety.pdf")
    assert pdf.meta.status == "archived" and pdf.meta.access == ("facilities",)


def test_a_clipping_from_a_pdf_names_its_page(corpus, tmp_path):
    (corpus / "fire-safety.pdf").write_bytes(HANDBOOK)
    c = TestClient(app(Settings(), tmp_path, corpus))
    q = "Where is the fire assembly point for the Leeds office?"
    d = c.get("/api/ask", params={"q": q}).json()
    s = d["sentences"][0]
    assert d["outcome"] == "answered" and s["document"] == "fire-safety.pdf" and s["page"] == 2
    page = c.get("/", params={"q": q}).text
    assert "Fire safety handbook › Page 2" in page
    link = page.split('href="/documents/fire-safety.pdf', 1)[1].split('"', 1)[0].replace("&amp;", "&")
    reader = c.get("/documents/fire-safety.pdf" + link).text
    assert "Page 2" in reader and '<mark id="quote">' in reader and "Kirk Street" in reader.split('<mark id="quote">', 1)[1]


def test_a_pdf_upload_is_indexed_and_one_with_no_text_is_refused(corpus, tmp_path):
    c = TestClient(app(Settings(), tmp_path, corpus, uploads=True, upload_token=TOKEN))
    assert 'accept=".md,.txt,.pdf"' in c.get("/documents").text
    files = [("files", ("fire-safety.pdf", HANDBOOK, "application/pdf")), ("files", ("scan.pdf", blank_pdf(), "application/pdf"))]
    r = c.post("/documents", files=files, data={"token": TOKEN}, follow_redirects=False)
    assert "added=fire-safety.pdf" in r.headers["location"] and "no+text+that+can+be+extracted" in r.headers["location"]
    assert (corpus / "fire-safety.pdf").read_bytes() == HANDBOOK and not (corpus / "scan.pdf").exists()
    assert c.get("/api/ask", params={"q": "How often is there a fire drill?"}).json()["sentences"][0]["page"] == 3


def test_safe_name_takes_pdfs():
    assert safe_name("Fire safety.pdf") == "Fire-safety.pdf"
    assert safe_name("notes.pptx") is None and safe_name("../x.pdf") == "x.pdf"


def test_the_stand_in_index_builds_with_a_pdf(corpus):
    (corpus / "fire-safety.pdf").write_bytes(HANDBOOK)
    store, *_ = build(Settings(), corpus)
    assert store.passage_counts()["fire-safety.pdf"] == 3
