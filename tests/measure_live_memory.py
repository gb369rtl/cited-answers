"""Measure the live app's memory in its container: idle after start, and at peak in one realistic session.

Not part of `pytest`. Run it with any Python that has Playwright (it prints the PDFs with Chromium), against the
public-mode container:

    docker run -d --name ca-live -p 127.0.0.1:8062:8060 -e PUBLIC_MODE=1 cited-answers:dev
    python tests/measure_live_memory.py --container ca-live --url http://127.0.0.1:8062 [--questionnaire FILE]

The session: five files at the session's limits (two PDFs full of images and text, Markdown, HTML and plain text;
about 8 MB and 249,000 characters) uploaded with no key and embedded, then a question, a draft check, and, with
--questionnaire, a questionnaire run on the stand-in. `docker stats` is read as it streams (about twice a second), and
the container cgroup's memory.peak is read at the end. Memory is not a timing, so it may be measured while other jobs
share the machine; no timing is reported.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import random
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zlib
from pathlib import Path

CORPUS = Path(__file__).resolve().parents[1] / "corpus"
HEADERS = {"X-Requested-With": "cited-answers"}


def text_of(chars: int, seed: int) -> str:
    """Prose from the sample documents, shuffled by paragraph, to `chars` characters."""
    rng = random.Random(seed)
    paras = [p.strip() for f in sorted(CORPUS.glob("*.md")) for p in f.read_text(encoding="utf-8").split("\n\n")
             if len(p.strip()) > 80 and not p.startswith(("---", "#"))]
    out, n = [], 0
    while n < chars:
        p = rng.choice(paras)
        out.append(p)
        n += len(p) + 2
    return "\n\n".join(out)[:chars]


def noise_png(w: int, h: int, seed: int) -> bytes:
    """A PNG of random pixels: it does not compress, so a PDF holding it is as large as a scanned page."""
    rng = random.Random(seed)
    raw = b"".join(b"\x00" + bytes(rng.getrandbits(8) for _ in range(w * 3)) for _ in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")

    head = w.to_bytes(4, "big") + h.to_bytes(4, "big") + b"\x08\x02\x00\x00\x00"
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b"")


def make_pdf(path: Path, chars: int, images: int, seed: int) -> None:
    from playwright.sync_api import sync_playwright

    body = "".join(f"<p>{p}</p>" for p in text_of(chars, seed).split("\n\n"))
    figs = "".join(f'<p><img src="data:image/png;base64,{base64.b64encode(noise_png(420, 300, seed * 100 + i)).decode()}" '
                   f'width="420" height="300"></p>' for i in range(images))  # each one different, so none is stored once
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page()
        pg.set_content(f"<html><head><title>Report {seed}</title></head><body><h1>Report {seed}</h1>{figs}{body}</body></html>")
        pg.pdf(path=str(path), format="A4")
        b.close()


def office_files(folder: Path) -> tuple[Path, Path]:
    """A Word file (prose and tables) and an Excel workbook (two sheets), each about 42,000 characters of text."""
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def p(t: str) -> str:
        return f"<w:p><w:r><w:t xml:space=\"preserve\">{t.replace('&', 'and').replace('<', '')}</w:t></w:r></w:p>"

    words = text_of(30_000, 6).split("\n\n")
    rows = "".join("<w:tr>" + "".join(f"<w:tc>{p(c)}</w:tc>" for c in (f"R-{i}", f"Item {i}", words[i % len(words)][:60]))
                   + "</w:tr>" for i in range(120))
    body = "".join(p(x) for x in words) + f"<w:tbl>{rows}</w:tbl>"
    docx = folder / "handbook.docx"
    with zipfile_module().ZipFile(docx, "w") as z:
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {w}><w:body>{body}</w:body></w:document>')
    xlsx = folder / "sheet.xlsx"
    sheets = []
    for name, seed in (("Prices", 7), ("Notes", 8)):
        rows = [["Code", "Item", "Note"]] + [[f"{name[0]}-{i}", f"Line {i}", line[:400]]
                                             for i, line in enumerate(text_of(20_000, seed).split("\n\n"))]
        sheets.append((name, rows))
    write_xlsx(xlsx, sheets)
    return docx, xlsx


def write_xlsx(path: Path, sheets: list[tuple[str, list[list[str]]]]) -> None:
    """A minimal workbook, written by hand (inline strings), so this script needs no spreadsheet library."""
    from xml.sax.saxutils import escape

    def col(i: int) -> str:
        return "ABCDEFGHIJKLMNOPQRSTUVWXYZ"[i]

    with zipfile_module().ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships'
                   '+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-'
                             f'officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, len(sheets) + 1)) + "</Types>")
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                   'relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                   'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/'
                   '2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{n}" sheetId="{i}" r:id="r{i}"/>' for i, (n, _) in enumerate(sheets, 1))
                   + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/relationships">' + "".join(
                       f'<Relationship Id="r{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                       f'worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1)) + "</Relationships>")
        for i, (_, rows) in enumerate(sheets, 1):
            data = "".join(f'<row r="{r}">' + "".join(f'<c r="{col(c)}{r}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
                                                      for c, v in enumerate(row)) + "</row>" for r, row in enumerate(rows, 1))
            z.writestr(f"xl/worksheets/sheet{i}.xml", '<?xml version="1.0"?><worksheet xmlns="http://schemas.openxmlformats.org/'
                       f'spreadsheetml/2006/main"><sheetData>{data}</sheetData></worksheet>')


def zipfile_module():
    import zipfile

    return zipfile


def files(folder: Path, office: bool = False) -> list[Path]:
    a, b = folder / "report-a.pdf", folder / "report-b.pdf"
    make_pdf(a, 60_000, 9, 1)
    make_pdf(b, 60_000, 9, 2)
    if office:
        docx, xlsx = office_files(folder)
        html = folder / "page.html"
        html.write_text("<html><head><title>Page</title></head><body><h1>Page</h1>"
                        + "".join(f"<p>{p}</p>" for p in text_of(42_000, 4).split("\n\n")) + "</body></html>", encoding="utf-8")
        return [a, b, docx, html, xlsx]
    md, html, txt = folder / "handbook.md", folder / "page.html", folder / "notes.txt"
    md.write_text("# Handbook\n\n" + text_of(43_000, 3).replace("\n\n", "\n\n## Part\n\n", 20), encoding="utf-8")
    html.write_text("<html><head><title>Page</title></head><body><h1>Page</h1>"
                    + "".join(f"<p>{p}</p>" for p in text_of(42_000, 4).split("\n\n")) + "</body></html>", encoding="utf-8")
    txt.write_text(text_of(42_000, 5), encoding="utf-8")
    return [a, b, md, html, txt]


def post(url: str, body: bytes, content_type: str, cookie: str) -> tuple[str, str]:
    req = urllib.request.Request(url, data=body, method="POST", headers={**HEADERS, "Content-Type": content_type,
                                                                         **({"Cookie": cookie} if cookie else {})})
    with urllib.request.urlopen(req, timeout=600) as r:
        got = r.headers.get("set-cookie", "")
        return r.read().decode(), (got.split(";")[0] if got else cookie)


def multipart(fields: list[tuple[str, str, bytes]]) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out = io.BytesIO()
    for name, filename, data in fields:
        out.write(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\""
                  f"{f'; filename=\"{filename}\"' if filename else ''}\r\n\r\n".encode())
        out.write(data + b"\r\n")
    out.write(f"--{boundary}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={boundary}"


def mib(text: str) -> float:
    m = re.match(r"([\d.]+)\s*([KMG]i?B)", text.strip())
    if not m:
        return 0.0
    return float(m.group(1)) * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024, "kB": 1 / 1024, "MB": 1, "GB": 1024}.get(m.group(2), 1)


def worst_case_changes(url: str) -> None:
    """Two versions whose one section repeats a sentence: the slowest case for matching, at and over the live app's cap."""
    def version(name: str, last: str, n: int) -> tuple[str, str, bytes]:
        head = f"---\nstatus: archived\nsuperseded_by: new.md\n---\n" if name == "old.md" else ""
        return ("files", name, f"{head}# Policy\n\n## Notes\n\n{'Same line. ' * (n - 1)}{last}\n".encode())

    _, cookie = post(f"{url}/api/documents/samples", b"", "application/json", "")
    for n, label in ((2000, "at the cap (2,000 sentences)"), (2001, "one over the cap")):
        body, ctype = multipart([version("old.md", "Same line.", n), version("new.md", "Other line.", n)])
        out, cookie = post(f"{url}/api/documents", body, ctype, cookie)
        req = urllib.request.Request(f"{url}/changes/old.md", headers={"Cookie": cookie})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                code, text = r.status, r.read().decode()
        except urllib.error.HTTPError as exc:
            code, text = exc.code, exc.read().decode()
        print(f"changes {label}: HTTP {code}, {'compared' if '<ins>' in text or 'Changed' in text else 'refused' if code == 413 else text[:80]}")
        post(f"{url}/api/documents/samples", b"", "application/json", cookie)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--container", default="ca-live")
    ap.add_argument("--url", default="http://127.0.0.1:8062")
    ap.add_argument("--questionnaire", type=Path, help="also run this questions file (CSV or XLSX) on the stand-in")
    ap.add_argument("--office", action="store_true", help="upload a Word file and an Excel workbook in place of Markdown and text")
    ap.add_argument("--changes", action="store_true",
                    help="then, in a fresh session, compare two versions whose one section is the same sentence 2,000 times "
                         "(the most the live app compares, and its worst case), and one a sentence over (refused)")
    args = ap.parse_args()
    seen: list[float] = []
    stats = subprocess.Popen(["docker", "stats", "--format", "{{.MemUsage}}", args.container], stdout=subprocess.PIPE, text=True)
    threading.Thread(target=lambda: [seen.append(mib(re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line).split("/")[0]))
                                     for line in stats.stdout], daemon=True).start()
    time.sleep(6)
    idle = min(x for x in seen if x) if seen else 0.0
    with tempfile.TemporaryDirectory() as tmp:
        paths = files(Path(tmp), args.office)
        size = sum(p.stat().st_size for p in paths)
        _, cookie = post(f"{args.url}/api/documents/samples", b"", "application/json", "")
        body, ctype = multipart([("files", p.name, p.read_bytes()) for p in paths])
        out, cookie = post(f"{args.url}/api/documents", body, ctype, cookie)
        done = [json.loads(x[6:]) for x in out.split("\n") if x.startswith("data: ")][-1]
        print(f"uploaded {len(paths)} files, {size / 1e6:.1f} MB: added {done.get('added')}, refused {done.get('refused') or done.get('error')}")
        out, cookie = post(f"{args.url}/api/ask", json.dumps({"question": "How long are order records kept?", "documents": "own"}).encode(),
                           "application/json", cookie)
        print("asked:", "done" if '"done": true' in out else out[-200:])
        draft = text_of(30_000, 9).replace(". ", '. "', 40).replace(", ", '", ', 40)
        body, ctype = multipart([("draft", "", draft.encode())])
        out, cookie = post(f"{args.url}/check", body, ctype, cookie)
        print("draft checked:", "Every quotation, checked" in out)
        if args.questionnaire:
            body, ctype = multipart([("file", args.questionnaire.name, args.questionnaire.read_bytes())])
            out, cookie = post(f"{args.url}/api/questionnaire", body, ctype, cookie)
            print("questionnaire:", out[-160:].replace("\n", " "))
        if args.changes:
            worst_case_changes(args.url)
    time.sleep(3)
    stats.terminate()
    peak_cgroup = subprocess.run(["docker", "exec", args.container, "cat", "/sys/fs/cgroup/memory.peak"],
                                 capture_output=True, text=True, check=False).stdout.strip()
    print(f"idle {idle:.0f} MiB; peak (docker stats) {max(seen):.0f} MiB; "
          f"cgroup memory.peak {int(peak_cgroup) / 1e6:.0f} MB" if peak_cgroup.isdigit() else f"peak {max(seen):.0f} MiB")
    return 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    raise SystemExit(main())
