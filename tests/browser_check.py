"""The journeys that need a real browser, in Chromium: a quote drawn on its PDF page by PDF.js in the app and in the live
app (from the visitor's own copy, and again after a reload), and a draft check. Not part of `pytest` (it needs
Playwright and a browser); run it with any Python that has Playwright, from the repository root:

    python tests/browser_check.py [--shots DIR]

It prints PDF.js's placement, the number of marks and every console error, and exits 1 if a journey fails. It starts
the app on ports 8061 and 8063 with `uv run` and stops them after.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEASE = """<html><head><title>Office lease</title><style>body{font-family:Georgia,serif;font-size:12pt;margin:2cm}
.pb{page-break-after:always}</style></head><body><h1>Office lease agreement</h1>
<p>This lease is made between Northwind Furniture Ltd. (the tenant) and Harbour Estates (the landlord).</p>
<h2>1. Rent</h2><p class="pb">The tenant shall pay the rent of £4,200 on the first working day of each month, by bank
transfer to the account the landlord names in writing.</p><h2>2. Repairs</h2><p>The landlord shall keep the roof, the
structure and the shared heating system in good repair, and shall repair any fault in them within thirty days of written
notice from the tenant.</p></body></html>"""
QUESTION = "How quickly must the landlord repair the roof?"


def serve(port: int, env: dict, *args: str) -> subprocess.Popen:
    p = subprocess.Popen(["uv", "run", "--no-sync", "cited-answers", "serve", "--port", str(port), *args], cwd=ROOT,
                         env={**os.environ, **env}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1)
            return p
        except OSError:
            time.sleep(0.5)
    p.terminate()
    raise SystemExit(f"the app did not start on {port}")


def main() -> int:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", type=Path, help="write screenshots here")
    args = ap.parse_args()
    folder = Path(tempfile.mkdtemp(prefix="cited-answers-browser-"))
    pdf = folder / "lease.pdf"
    failures: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(LEASE)
        page.pdf(path=str(pdf), format="A4")
        page.close()
        servers = [serve(8061, {}, "--corpus", str(folder)),
                   serve(8063, {"PUBLIC_MODE": "1", "CITED_ANSWERS_EMBEDDER": "hashing"})]
        try:
            for width in (1280, 390):
                pg = browser.new_page(viewport={"width": width, "height": 1000})
                errors: list[str] = []
                pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                pg.on("pageerror", lambda e: errors.append(str(e)))

                def shot(name: str) -> None:
                    if args.shots:
                        args.shots.mkdir(parents=True, exist_ok=True)
                        pg.screenshot(path=str(args.shots / f"{name}-{width}.png"))

                # The app: the answer's "on the PDF" link opens the viewer page.
                pg.goto(f"http://127.0.0.1:8061/?q={urllib.request.quote(QUESTION)}")
                pg.click("a.pdflink")
                pg.wait_for_selector(".pdfmark", timeout=30000)
                print(f"[{width}] app viewer: {pg.locator('.pdfmark').count()} marks; {pg.text_content('.pdfstatus')}")
                shot("app-pdf")
                # The live app: upload without a key, ask, open the page from this tab's copy; reload, choose it again.
                pg.goto("http://127.0.0.1:8063/")
                pg.set_input_files("#files", str(pdf))
                pg.click("#upload button")
                pg.wait_for_selector("text=Added and indexed", timeout=60000)
                for again in (False, True):
                    if again:
                        pg.click("dialog button.quiet")
                        pg.reload()
                    pg.fill("#q", QUESTION)
                    pg.click("form.ask button")
                    pg.wait_for_selector("#run a.pdflink", timeout=30000)
                    if not again:  # the receipt downloads under the live app's Content-Security-Policy
                        with pg.expect_download() as dl:
                            pg.click('#run p.receipt a[download$=".json"]')
                        receipt = json.loads(Path(dl.value.path()).read_text(encoding="utf-8"))
                        print(f"[{width}] live receipt: {dl.value.suggested_filename}, {receipt['kind']}, "
                              f"{len(receipt['sentences'])} sentence(s)")
                    pg.click("#run a.pdflink")
                    if again:
                        pg.wait_for_selector("#pdfagain", timeout=10000)
                        pg.set_input_files("#pdfagain", str(pdf))
                    pg.wait_for_selector("dialog .pdfmark", timeout=30000)
                    print(f"[{width}] live dialog{' after a reload' if again else ''}: "
                          f"{pg.locator('dialog .pdfmark').count()} marks")
                    shot("live-pdf" + ("-again" if again else ""))
                # A draft check on the live app, against the visitor's PDF.
                pg.goto("http://127.0.0.1:8063/check")
                pg.fill("#draft", 'The lease says "The landlord shall repair any fault within ten days of written notice".')
                pg.click("#draftform button")
                pg.wait_for_selector("#report")
                print(f"[{width}] live check: {pg.locator('ol.checks > li').count()} item(s), "
                      f"{pg.locator('b.stamp.flag').count()} flagged")
                shot("live-check")
                # The live questionnaire: the preview and estimate, then the rows, then the downloads (the stand-in).
                pg.goto("http://127.0.0.1:8063/questionnaire")
                pg.set_input_files("#qfile", str(ROOT / "replay" / "data" / "sample-questionnaire.csv"))
                pg.wait_for_function("() => !document.querySelector('#qrun').disabled", timeout=20000)
                print(f"[{width}] live questionnaire preview: {pg.text_content('#qestimate')[:90]}")
                pg.click("#qrun")
                pg.wait_for_selector("p.downloads a", timeout=60000)
                names = [pg.get_attribute(a, "download") for a in ["p.downloads a:nth-of-type(1)", "p.downloads a:nth-of-type(2)"]]
                print(f"[{width}] live questionnaire: {pg.text_content('#qprogress p.notice')}; downloads {names}")
                shot("live-questionnaire")
                if errors:
                    failures.append(f"[{width}] console errors: {errors}")
                pg.close()
        except Exception as exc:  # noqa: BLE001 - report the journey that failed
            failures.append(f"{type(exc).__name__}: {exc}")
        finally:
            for s in servers:
                s.terminate()
            browser.close()
    for f in failures:
        print("FAILED", f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
