"""The pages: an answer as a short news item with its clippings, and the scores as an agate table.

The pages are built by plain functions that take a `Links`: where a page links to. The server uses its routes
(`Links`); the replay (replay.py) passes relative file paths, so the same code renders the static site.
"""

from __future__ import annotations

import datetime
import hmac
import html
import json
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .access import EVERYONE, Viewer, viewer_from_headers
from .gate import HIGHER_IS_BETTER, limits_for
from .ingest import HTML_TYPES
from .search import SearchSettings

STATIC = Path(__file__).with_name("static")
e = html.escape


class Links:
    """Where the pages link to: the server's routes. Every method returns a URL, not yet escaped for HTML."""

    def static(self, name: str) -> str:
        return f"/static/{name}"

    def home(self) -> str:
        return "/"

    def ask(self, question: str) -> str:
        return f"/?q={quote_plus(question)}"

    def documents(self) -> str:
        return "/documents"

    def document(self, name: str, start: int | None = None, end: int | None = None) -> str:
        """A document in the reader; with `start` and `end`, those characters marked and scrolled to."""
        return f"/documents/{quote(name)}" + (f"?from={start}&to={end}#quote" if start is not None and end is not None else "")

    def scores(self) -> str:
        return "/scores"

    def check(self) -> str:
        return "/check"

    def questionnaire(self) -> str:
        return "/questionnaire"

    def changes(self, name: str) -> str:
        """What changed from this outdated document to the one that replaces it."""
        return f"/changes/{quote(name)}"

    def pdf(self, name: str, start: int, end: int) -> str | None:
        """A quote on its page of the original PDF (PDF.js in the browser); None where there is no such page."""
        return f"/documents/{quote(name)}/pdf?from={start}&to={end}"


LINKS = Links()


def shell(title: str, body: str, engines: str = "", viewer: str = "", links: Links = LINKS, top: str = "", head: str = "") -> str:
    """A whole page: the masthead, with the engines in use, then `body`. `top` goes above the masthead; `head` (HTML)
    into the page's head, such as a script tag or a Content-Security-Policy."""
    line = f'<p class="engines">{e(engines)}</p>' if engines else ""
    line += f'<p class="viewer">{e(viewer)}</p>' if viewer else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title><link rel="icon" href="data:,">{head}
<link rel="stylesheet" href="{e(links.static('agate.css'))}"></head><body>{top}
<header class="mast"><a href="{e(links.home())}">Ask the documents</a><a href="{e(links.check())}">Check a draft</a><a href="{e(links.questionnaire())}">Questionnaire</a><a href="{e(links.documents())}">Documents</a><a href="{e(links.scores())}">Scores</a>{line}</header>{body}</body></html>"""


def nice_date(iso: str | None) -> str:
    try:
        d = datetime.date.fromisoformat(iso or "")
    except ValueError:
        return iso or ""
    return f"{d.day} {d:%B %Y}"


def status_line(meta, documents: dict, links: Links = LINKS) -> str:
    """For an outdated document: its status, when it was in effect, and a link to what replaces it. Empty for a current one."""
    if not meta.outdated:
        return ""
    out = f'<b class="stamp">{e(meta.label.capitalize())}</b>'
    bits = [f"in effect from {e(nice_date(meta.effective))}"] if meta.effective else []
    if meta.superseded_by:
        d = documents.get(meta.superseded_by)
        bits.append("replaced by " + (f'<a href="{e(links.document(meta.superseded_by))}">{e(d.title)}</a>' if d else e(meta.superseded_by)))
    return out + (" " + ", ".join(bits) if bits else "")


def status_json(meta) -> dict[str, Any]:
    return {"status": meta.label, "effective": meta.effective, "superseded_by": meta.superseded_by}


def where(p) -> str:
    """A passage's place, as a clipping names it: "IT security standard › Passwords"."""
    return f'{p.title} › {p.section.split(" > ", 1)[-1]}'


def pdf_link(d, start: int, end: int, links: Links) -> str:
    """For a quote in a PDF: a link to it marked on its page of the original, with what the browser needs to place it
    (its pages, the words the server extracted there, the file's hash). Empty for a text document."""
    if d is None or not getattr(d, "pages", None):
        return ""
    href = links.pdf(d.name, start, end)
    if href is None:
        return ""
    first, last = d.page_at(start), d.page_at(max(end - 1, start))
    if first is None:
        return ""
    words = "page" if first == last or last is None else "pages"
    span = f"{first}" if first == last or last is None else f"{first}-{last}"
    return (f' · <a class="pdflink" href="{e(href)}" data-doc="{e(d.name)}" data-first="{first}" data-last="{last or first}" '
            f'data-hash="{e(d.hash)}" data-text="{e(d.text[start:end])}">on the PDF, {words} {span}</a>')


MATCHES = {"exact": "exact match in passage ✓", "normalised": "match in passage after normalising quotes and spaces ✓"}


def clipping(s, store, documents: dict, links: Links, removed: bool = False) -> str:
    """One sentence and its quote, with where the quote is, how it matched, the support verdict and a link to it in place."""
    p = store.passage(s.passage_id) if s.passage_id else None
    text = f'<b class="stamp">Removed</b> <del>{e(s.text)}</del>' if removed else e(s.text)
    if p is None or not s.located.found:
        src = f'<span class="src">{e(where(p))}</span> · ' if p else ""
        return (f'<p class="sentence">{text}</p><blockquote class="clip"><p>{e(s.quote)}</p><footer>{src}<span class="check">'
                f'quote not found in the passage {e(s.passage_label or "named")} ✗</span></footer></blockquote>')
    check = MATCHES.get(s.located.how, f"close match in passage ({s.located.score:.0f}%) ✓" if s.located.how == "fuzzy" else s.located.how)
    support = (" · the judge gave no verdict on support" if s.supported is None else
               (" · supports the sentence ✓" if s.supported else " · does not support the sentence ✗"))
    stale = status_line(p.meta, documents, links)
    stale = f'<p class="status">{stale}</p>' if stale else ""
    start, end = p.start + s.located.start, p.start + s.located.end
    href = links.document(p.document, start, end)
    on_page = pdf_link(documents.get(p.document), start, end, links)
    return (f'<p class="sentence">{text}</p><blockquote class="clip">{stale}<p>{e(s.quote)}</p>'
            f'<footer><span class="src">{e(where(p))}</span> · <span class="check">{e(check)}{e(support)}</span> · '
            f'<a href="{e(href)}">in the document</a>{on_page}</footer></blockquote>')


def receipt_links(r: dict | None, stem: str) -> str:
    """Download links for a receipt, as JSON and as a page holding the same JSON. Data URLs, so they work without a
    script and the server keeps nothing."""
    if not r:
        return ""
    import base64

    from .receipt import receipt_html

    as_json = base64.b64encode(json.dumps(r, ensure_ascii=False, indent=1).encode("utf-8")).decode()
    as_page = base64.b64encode(receipt_html(r).encode("utf-8")).decode()
    return (f'<p class="receipt"><b>Receipt:</b> <a download="{e(stem)}.json" href="data:application/json;base64,{as_json}">'
            f'JSON</a> · <a download="{e(stem)}.html" href="data:text/html;base64,{as_page}">a page</a>. It records each '
            f'quote\'s place and each document\'s SHA-256, so anyone with the documents can re-check it: '
            f'<code>cited-answers verify {e(stem)}.json --docs FOLDER</code></p>')


def answer_page(question: str, reply, store, documents: dict | None = None, links: Links = LINKS, show_removed: bool = False,
                show_trace: bool = False, receipt: dict | None = None) -> str:
    """The answer: each sentence with its clipping, or a plain "not covered"; the sentences the checks removed, under a
    note that says why (open with `show_removed`); and how the passages were found (open with `show_trace`)."""
    documents = documents or {}
    a = reply.answer
    parts = [f'<article class="item"><h1>{e(question)}</h1>']
    if a.outcome != "answered":
        why = {"not_covered": "", "refusal": " (the model declined to answer)", "cut_off": " (the answer was cut off)",
               "parse_error": " (the answer could not be read)"}.get(a.outcome, "")
        parts.append(f'<p class="refusal">The documents do not cover this.{e(why)}</p>')
        if a.emptied and a.emptied_by == "support":
            parts.append('<p class="note">An answer was written, but the support check found that none of its quotes say what its '
                         'sentences claim, so it was withdrawn.</p>')
        elif a.emptied:
            parts.append('<p class="note">An answer was written, but none of its quotes were found in the passages it named, so it was withdrawn.</p>')
        parts.append('<h2 class="near">Nearest passages, not used</h2><ul class="near">')
        for p in reply.passages[:3]:
            parts.append(f'<li><span class="src">{e(where(p))}</span> {e(p.text[:220])}…</li>')
        parts.append("</ul>")
    for s in a.sentences:
        parts.append(clipping(s, store, documents, links))
    for removed, why in ((a.dropped, ("its quote was", "their quotes were", "not found in the passage named")),
                         (a.unsupported, ("the support check found that its quote does", "the support check found that their quotes do",
                                          None))):
        if not removed:
            continue
        n = len(removed)
        reason = (f'{why[0] if n == 1 else why[1]} {why[2]}' if why[2] else
                  f'{why[0] if n == 1 else why[1]} not say what {"it claims" if n == 1 else "they claim"}')
        parts.append(f'<details class="removed"{" open" if show_removed else ""}><summary class="note">{n} sentence{"s" if n > 1 else ""} '
                     f'removed: {reason}.</summary>{"".join(clipping(s, store, documents, links, removed=True) for s in removed)}</details>')
    parts.append(receipt_links(receipt, "answer-receipt"))
    t = reply.trace
    cited = {s.passage_id for s in a.sentences}
    parts.append(f'<details class="trace"{" open" if show_trace else ""}><summary>How these passages were found</summary>'
                 '<table class="agate"><thead><tr>'
                 '<th>Passage</th><th class="n">By meaning</th><th class="n">By words</th><th class="n">Fused</th><th class="n">Re-ranked</th><th>Used</th></tr></thead><tbody>')
    rank = lambda lst, pid: str(lst.index(pid) + 1) if pid in lst else "–"  # noqa: E731
    for pid in t.sent:
        p = store.passage(pid)
        parts.append(f'<tr id="{e(pid)}"><td>{e(where(p))}</td><td class="n">{rank(t.by_meaning, pid)}</td>'
                     f'<td class="n">{rank(t.by_words, pid)}</td><td class="n">{rank(t.fused, pid)}</td><td class="n">{rank(t.reranked, pid)}</td>'
                     f'<td>{"cited" if pid in cited else "sent, not cited"}'
                     f'{"; moved above an older version of its section" if pid in t.promoted else ""}</td></tr>')
    parts.append("</tbody></table></details></article>")
    return "".join(parts)


COLUMNS = [("setup", [("embedder", "Embedder"), ("mode", "Search"), ("size", "Tokens"), ("rerank", "Re-rank"), ("send", "Sent")]),
           ("retrieval", [("recall_at_6", "Recall@6"), ("recall_at_20_before_rerank", "Recall@20"), ("mrr", "MRR")]),
           ("answer", [("correct_rate", "Correct"), ("correct_not_covered_rate", "Refused right"), ("false_not_covered_rate", "Refused wrongly"),
                       ("quote_validity_before_check", "Quotes valid"), ("citation_support", "Supported")])]


def scores_page(experiments: list[dict[str, Any]], title: str = "Scores on the question set", note: str = "",
                setup: list[tuple[str, str]] | None = None) -> str:
    """Experiments as an agate table, each compared with the first. `setup` picks the settings shown (key, heading)."""
    if not experiments:
        return '<article class="item"><h1>Scores</h1><p>No experiments yet. Run <code>cited-answers experiments</code>.</p></article>'
    columns = [("setup", setup), *COLUMNS[1:]] if setup else COLUMNS
    limits = limits_for(experiments[0])["scores"]
    base = experiments[0]["summary"]
    head1 = "".join(f'<th colspan="{len(cols)}" class="group">{g}</th>' for g, cols in columns)

    def cls(g: str, j: int, *more: str) -> str:
        """A score cell's classes: numbers align right, and the first column of a group carries the group's rule."""
        names = [n for n in ("n" if g != "setup" else "", "g" if j == 0 and g != "setup" else "", *more) if n]
        return f' class="{" ".join(names)}"' if names else ""

    head2 = "".join(f'<th{cls(g, j)}>{e(label)}</th>' for g, cols in columns for j, (_, label) in enumerate(cols))
    rows = []
    for i, x in enumerate(experiments):
        cells = []
        for g, cols in columns:
            for j, (key, _) in enumerate(cols):
                if g == "setup":
                    cells.append(f"<td>{e(str(x['settings'][key]))}</td>")
                    continue
                v, b = x["summary"].get(key), base.get(key)
                if v is None:
                    cells.append(f'<td{cls(g, j)}>–</td>')
                    continue
                rule = limits.get(key, {})
                below = ("min" in rule and v < rule["min"]) or ("max" in rule and v > rule["max"])
                delta = "" if i == 0 or b is None or abs(v - b) < 1e-9 else (
                    f' <span class="{"better" if (v > b) == HIGHER_IS_BETTER.get(key, True) else "worse"}">{"▲" if v > b else "▼"}{abs(v - b) * 100:.1f}</span>')
                cells.append(f'<td{cls(g, j, "below" if below else "")}>{v * 100:.1f}{delta}{"<small> below limit</small>" if below else ""}</td>')
        rows.append(f'<tr class="{"base" if i == 0 else ""}"><th scope="row">{e(x["name"])}</th>{"".join(cells)}</tr>')
    def limit_text(key: str) -> str:
        rule = limits.get(key, {})
        if "min" in rule:
            return f"≥ {rule['min'] * 100:.0f}"
        if "max" in rule:
            return f"≤ {rule['max'] * 100:.0f}"
        return ""

    limit_row = "".join("<td></td>" if g == "setup" else f'<td{cls(g, j)}>{limit_text(k)}</td>'
                        for g, cols in columns for j, (k, _) in enumerate(cols))
    return (f'<article class="wide"><h1>{e(title)}</h1><p class="dek">{e(str(base.get("questions")))} questions; each score in percent. '
            f'Arrows compare with the baseline; a cell past its limit is inverted.{(" " + e(note)) if note else ""}</p>'
            f'<table class="agate scores"><thead><tr><th></th>{head1}</tr><tr><th>Experiment</th>{head2}</tr></thead>'
            f'<tbody>{"".join(rows)}<tr class="limit"><th scope="row">Limit</th>{limit_row}</tr></tbody></table></article>')


# Questions the no-model stand-in answers correctly, and one the documents do not cover, so a first visit shows
# both behaviours. Questions it gets wrong (see RESULTS.md) are left out of the examples, not hidden from the set.
EXAMPLES = ["How long must passwords be?", "What does error E-41 mean on the desk?", "What is part HX-2210?",
            "How do I report a lost laptop?", "How long are order records kept?",
            "How many weeks of paid paternity leave do fathers get?"]


def render_pdf(doc, start: int | None, end: int | None) -> str:
    """A PDF's extracted text, page by page, with the characters from `start` to `end` marked."""
    return "".join(f'<h3 class="page">Page {n}</h3><p class="pdf">{_marked(doc.text[s0:s1], s0, start, end)}</p>'
                   for n, s0, s1 in doc.pages)


def _marked(t: str, offset: int, start: int | None, end: int | None) -> str:
    """`t`, which starts at `offset` in its document, with the part from `start` to `end` marked."""
    if start is None or end is None or end <= offset or start >= offset + len(t):
        return e(t)
    i, j = max(start - offset, 0), min(end - offset, len(t))
    return f'{e(t[:i])}<mark id="quote">{e(t[i:j])}</mark>{e(t[j:])}'


def render_document(text: str, start: int | None, end: int | None, begin: int = 0) -> str:
    """A document from `begin` (after any front matter) as headings and paragraphs, the characters from `start` to `end` marked."""
    out, pos = [], begin
    for block in text[begin:].split("\n\n"):
        b0, b1 = pos, pos + len(block)
        pos = b1 + 2
        body = block.strip()
        if not body:
            continue
        lead = len(block) - len(block.lstrip())
        b0 += lead

        def marked(t: str, offset: int) -> str:
            return _marked(t, offset, start, end)

        level = len(body) - len(body.lstrip("#"))
        if body.startswith("|") and all(line.lstrip().startswith("|") for line in body.split("\n")):
            out.append(_table_html(body, b0, start, end))
            continue
        if level and body[level:level + 1] == " ":
            tag = f"h{min(level + 1, 4)}"
            out.append(f"<{tag}>{marked(body[level + 1:], b0 + level + 1)}</{tag}>")
        else:
            out.append(f"<p>{marked(body, b0)}</p>")
    return "".join(out)


DRAFT_HOW = ("Paste a draft (a brief, a report, an AI's answer) or choose its file. Every quotation in it is looked for in "
             "the documents, in code: in double or single quotation marks, in guillemets, or a block quote (lines that "
             "start with &gt;). Elisions (...) and bracketed changes ([t]he) are allowed. A sentence can name its source "
             "as [document] or [document, p. 3]; its quotations must then be in that document, on that page.")


def draft_form(text: str = "", links: Links = LINKS, off: str = "", file_types: str = ".txt,.md,.html,.htm,.pdf,.docx",
               method: str = "post") -> str:
    """The draft box. With `off` (a sentence of HTML), it is shown disabled, with that sentence under it."""
    dis = " disabled" if off else ""
    return (f'<form class="draftcheck" id="draftform" action="{e(links.check())}#report" method="{method}" '
            f'enctype="multipart/form-data">'
            f'<label for="draft">Your draft</label>'
            f'<textarea id="draft" name="draft" rows="10" spellcheck="false"{dis}>{e(text)}</textarea>'
            f'<label for="draftfile">Or its file</label><input id="draftfile" name="file" type="file" accept="{e(file_types)}"{dis}>'
            f'<button{dis}>Check every quotation</button><p class="hint">{DRAFT_HOW}</p>'
            + (f'<p class="hint off">{off}</p>' if off else "") + "</form>")


STAMPS = {"found": "Found", "close": "Close, not verbatim", "not_found": "Not found", "other_document": "Another document",
          "other_page": "Another page", "unknown_document": "Unknown document", "consistent": "Words match (heuristic)",
          "inconsistent": "Not in the cited document (heuristic)"}


def _place(c: dict) -> str:
    """Title › Section, page N."""
    section = (c.get("section") or "").split(" > ", 1)[-1]
    page = f", page {c['page']}" if c.get("page") and section != f"Page {c['page']}" else ""
    stale = f" ({c['status']})" if c.get("status") and c["status"] != "current" else ""
    return f'{c.get("title") or c.get("document")}{stale}' + (f" › {section}" if section and section != c.get("title") else "") + page


def _context(item: dict) -> str:
    """The draft's sentence, with the quotation in it marked."""
    sentence, text = item["sentence"], item["text"]
    i = sentence.find(text) if item["kind"] == "quotation" else -1
    body = e(sentence) if i < 0 else f'{e(sentence[:i])}<mark>{e(text)}</mark>{e(sentence[i + len(text):])}'
    return f'<p class="ctx"><span class="line">Line {item["line"]}</span>{body}</p>'


def draft_item_html(item: dict, documents: dict, links: Links) -> str:
    from .draft import word_diff

    c = item.get("check") or {}
    status = item["status"]
    stamp = f'<b class="stamp{" flag" if item["flagged"] else ""}">{e(STAMPS.get(status, status))}</b>'
    parts = [_context(item), f'<p class="verdict">{stamp} {e(item["verdict"])}</p>']
    if item["kind"] == "cited sentence":
        if c.get("passage_id"):
            href = links.document(c["document"], c["start"], c["end"])
            parts.append(f'<blockquote class="clip"><p>{e(c.get("text", "")[:600])}</p><footer><span class="src">'
                         f'{e(_place(c))}</span> · the passage nearest the sentence · <a href="{e(href)}">in the document</a>'
                         f'</footer></blockquote>')
    elif c.get("found") or status in ("close", "other_document", "other_page", "unknown_document") and c.get("document"):
        d = documents.get(c.get("document"))
        shown = d.text[c["start"]:c["end"]] if d is not None and c.get("start", -1) >= 0 else c.get("quote", "")
        body = e(shown) if status != "close" else _diff_html(word_diff(item["text"], shown))
        how = {"exact": "found exactly ✓", "normalised": "found after normalising quotes, dashes and spaces ✓",
               "with omissions": "found, with the omissions marked ✓", "fuzzy": f"close match ({c.get('similarity', 0):.0f}%)"
               }.get(c.get("match"), c.get("match", ""))
        href = links.document(c["document"], c["start"], c["end"]) if d is not None else ""
        link = (f' · <a href="{e(href)}">in the document</a>' + pdf_link(d, c["start"], c["end"], links)) if href else ""
        parts.append(f'<blockquote class="clip{" diff" if status == "close" else ""}"><p>{body}</p><footer><span class="src">'
                     f'{e(_place(c))}</span> · <span class="check">{e(how)}</span>{link}</footer></blockquote>')
    elif c.get("closest"):
        cl = c["closest"]
        href = links.document(cl["document"], cl["start"], cl["end"]) if cl.get("document") in documents else ""
        link = (f' · <a href="{e(href)}">in the document</a>'
                + pdf_link(documents.get(cl["document"]), cl["start"], cl["end"], links)) if href else ""
        parts.append(f'<p class="note">The closest text the documents hold ({c.get("similarity", 0):.0f}% similar); struck '
                     f'words are the draft\'s, underlined ones the document\'s:</p>'
                     f'<blockquote class="clip diff"><p>{_diff_html(word_diff(c.get("quote") or item["text"], cl["text"]))}</p><footer>'
                     f'<span class="src">{e(_place(cl))}</span>{link}</footer></blockquote>')
    else:
        parts.append('<p class="note">Nothing in the documents comes close to these words.</p>')
    return f'<li class="check {e(status)}">{"".join(parts)}</li>'


def _diff_html(ops: list[tuple[str, str]]) -> str:
    out = []
    for kind, words in ops:
        out.append(e(words) if kind == "same" else f'<del title="in the draft">{e(words)}</del>' if kind == "draft"
                   else f'<ins title="in the document">{e(words)}</ins>')
    return " ".join(out)


def draft_report_html(report: dict, documents: dict, links: Links = LINKS, title: str = "Every quotation, checked",
                      receipt: dict | None = None) -> str:
    """A draft check (draft.DraftReport.as_dict()): the flagged items first, then the ones found, each in place."""
    sm = report["summary"]
    items = report["items"]
    flagged = [i for i in items if i["flagged"]]
    found = [i for i in items if not i["flagged"]]
    q = sm["quotations"]
    dek = (f'{q} quotation{"s" if q != 1 else ""}: {sm["found"]} found word for word'
           + (f', {sm["close"]} close but not verbatim' if sm.get("close") else "")
           + (f', {sm["not_found"]} not found' if sm["not_found"] else "")
           + (f', {sm["found_elsewhere"]} found in another document or on another page than the one cited' if sm["found_elsewhere"] else "")
           + "." + (f' {sm["cited_sentences"]} cited sentence{"s" if sm["cited_sentences"] != 1 else ""} without a quotation, '
                    f'compared by a heuristic.' if sm["cited_sentences"] else ""))
    if not items:
        dek = "No quotations of three words or more, and no citations of the documents, were found in this draft."
    skipped = report.get("skipped_short") or []
    short = (f' {len(skipped)} quoted phrase{"s" if len(skipped) != 1 else ""} of fewer than three words '
             f'{"were" if len(skipped) != 1 else "was"} not checked'
             f' ({e(", ".join(chr(8220) + x + chr(8221) for x in skipped[:6]))}{", …" if len(skipped) > 6 else ""}).'
             if skipped else "")
    note = (f'<p class="note">Checked against {report["documents_checked"]} document{"s" if report["documents_checked"] != 1 else ""}'
            f' in code; no model was used.{short}'
            + (" The draft was longer than is checked here; only its beginning was." if report.get("truncated") else "")
            + "</p>")
    parts = [f'<article class="item report" id="report"><h1>{e(title)}</h1><p class="dek">{e(dek)}</p>{note}'
             f'{receipt_links(receipt, "draft-check-receipt")}']
    if flagged:
        parts.append(f'<h2 class="near">Flagged ({len(flagged)})</h2><ol class="checks">'
                     + "".join(draft_item_html(i, documents, links) for i in flagged) + "</ol>")
    if found:
        parts.append(f'<h2 class="near">Found ({len(found)})</h2><ol class="checks">'
                     + "".join(draft_item_html(i, documents, links) for i in found) + "</ol>")
    parts.append("</article>")
    return "".join(parts)


SEPARATOR_ROW = re.compile(r"^\|[\s:|-]+\|$")  # a Markdown table's |---|---| line


def _table_html(block: str, offset: int, start: int | None, end: int | None) -> str:
    """Table rows (`| a | b |`, as office.py writes them, or a Markdown table) as a table, with any marked characters
    marked inside their cells; the first row is the header."""
    rows, pos = [], offset
    for line in block.split("\n"):
        line_start = pos
        pos += len(line) + 1
        if SEPARATOR_ROW.match(line.strip()):
            continue
        cells, i = [], line.index("|") + 1
        while True:
            j = line.find("|", i)
            if j < 0:
                break
            raw = line[i:j]
            lead = len(raw) - len(raw.lstrip())
            text = raw.strip()
            cells.append(_marked(text, line_start + i + lead, start, end))
            i = j + 1
        rows.append(cells)
    if not rows:
        return ""
    head = "".join(f"<th>{c}</th>" for c in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows[1:])
    return f'<table class="agate doctable"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def ask_form(q: str = "", links: Links = LINKS, off: str = "") -> str:
    """The question box. With `off` (a sentence of HTML), it is shown disabled, with that sentence under it."""
    dis = " disabled" if off else ""
    return (f'<form class="ask" action="{e(links.home())}"><label for="q">Ask the documents</label>'
            f'<input id="q" name="q" value="{e(q)}" autocomplete="off" required{dis}><button{dis}>Ask</button>'
            + (f'<p class="hint off">{off}</p>' if off else "") + "</form>")


def documents_table(docs_seen: dict, counts: dict, links: Links = LINKS) -> str:
    """The documents a user may read: title, file, status, who can read it and how many passages it was split into."""
    rows = "".join(f'<tr><td><a href="{e(links.document(n))}">{e(d.title)}</a></td><td class="src">{e(n)}</td>'
                   f'<td class="status">{status_line(d.meta, docs_seen, links) or "current"}</td>'
                   f'<td class="src">{e(", ".join(d.meta.access)) if d.meta.access is not None else "everyone"}</td>'
                   f'<td class="n">{counts.get(n, "–")}</td></tr>' for n, d in sorted(docs_seen.items()))
    return (f'<table class="agate"><thead><tr><th>Document</th><th>File</th><th>Status</th><th>Who can read it</th>'
            f'<th class="n">Passages</th></tr></thead><tbody>{rows}</tbody></table>')


def document_body(d, start: int | None, end: int | None, docs_seen: dict, links: Links = LINKS) -> str:
    """One document in the reader, the characters from `start` to `end` marked; an out-of-date one says so at the top,
    with a link to what changed in the version that replaces it."""
    stale = status_line(d.meta, docs_seen, links)
    if stale and d.meta.superseded_by in docs_seen:
        stale += f' (<a href="{e(links.changes(d.name))}">what changed</a>)'
    head = (f'<p class="notice status">{stale}. Answers quote it only when asked about this version, and say so.</p>' if stale else
            f'<p class="hint">In effect from {e(nice_date(d.meta.effective))}.</p>' if d.meta.effective else "")
    if d.meta.access is not None:
        head += f'<p class="hint">Readable by: {e(", ".join(d.meta.access))}.</p>'
    if d.pages:
        head += '<p class="hint">Text extracted from the PDF, page by page; layout, tables and pictures are not kept.</p>'
    elif d.name.lower().endswith(HTML_TYPES):
        head += '<p class="hint">Text taken from the HTML page, its headings kept; layout, links and pictures are not.</p>'
    elif d.name.lower().endswith((".docx", ".xlsx", ".csv")):
        head += ('<p class="hint">Text taken from the file, its headings and tables kept, each table as one block of rows; '
                 'formatting and pictures are not.</p>')
    text = render_pdf(d, start, end) if d.pages else render_document(d.text, start, end, d.body_start)
    return f'<article class="item doc">{head}{text}</article>'


def pdf_view_body(d, start: int, end: int, file_url: str, links: Links = LINKS) -> str:
    """The original PDF's page with a quote marked, drawn by static/pdfquote.js; the extracted text stays one link away."""
    first, last = d.page_at(start) or 1, d.page_at(max(end - 1, start)) or d.page_at(start) or 1
    text = d.text[start:end]
    pages = f"page {first}" if first == last else f"pages {first} to {last}"
    return (f'<article class="item doc pdfview"><h1>{e(d.title)}</h1><p class="hint">The original PDF, {pages}, drawn in your '
            f'browser by PDF.js, with the checked quote marked. <a href="{e(links.document(d.name, start, end))}">The same '
            f'place in the extracted text</a></p><blockquote class="clip"><p>{e(text)}</p></blockquote>'
            f'<div id="pdfquote" class="pdfquote" data-src="{e(file_url)}" data-first="{first}" data-last="{last}" '
            f'data-text="{e(text)}"><noscript><p class="notice">Drawing the PDF needs JavaScript; the extracted text is '
            f'linked above.</p></noscript></div></article>')


MARK_WORDS = 250_000  # the most (words in the old side x words in the new side) that are marked word by word
CHANGE_KINDS = {"changed": "Changed", "added": "Added", "removed": "Removed", "section added": "New section",
                "section removed": "Section removed"}


def changes_body(cmp: dict, old, new, links: Links = LINKS) -> str:
    """What changed from `old` to `new` (versions.compare_json): each change as the two versions' own sentences, the
    words that differ marked, each side linking to its place."""
    import difflib

    def marked(mine: str, theirs: str, which: str) -> str:
        """`mine` word by word, its words that `theirs` lacks struck (old) or underlined (new); case and punctuation
        are ignored in the comparison, and every word shown is this version's own."""
        a, b = mine.split(), theirs.split()
        if len(a) * len(b) > MARK_WORDS:  # word-by-word matching is quadratic: a very large change is shown plain
            return e(mine)

        def key(w: str) -> str:
            return re.sub(r"[^\w]", "", w.lower())

        tag = "del" if which == "old" else "ins"
        out = []
        for op, i1, i2, _, _ in difflib.SequenceMatcher(a=[key(w) for w in a], b=[key(w) for w in b], autojunk=False).get_opcodes():
            words = e(" ".join(a[i1:i2]))
            if words:
                out.append(words if op == "equal" else f"<{tag}>{words}</{tag}>")
        return " ".join(out)

    def side(doc, ps: list[dict], other: list[dict], which: str) -> str:
        if not ps:
            return f'<blockquote class="clip {which} none"><p>(not in this version)</p></blockquote>'
        text = " ".join(p["text"] for p in ps)
        body = marked(text, " ".join(p["text"] for p in other), which) if other else e(text)
        href = links.document(doc.name, ps[0]["start"], ps[-1]["end"])
        label = f'{e(doc.title)}{" (" + e(nice_date(doc.meta.effective)) + ")" if doc.meta.effective else ""}'
        return (f'<blockquote class="clip {which}"><p>{body}</p><footer><span class="src">{label}</span> · '
                f'<a href="{e(href)}">in the document</a></footer></blockquote>')

    changes = cmp["changes"]
    counts = {k: sum(c["kind"] == k for c in changes) for k in CHANGE_KINDS}
    told = ", ".join(f"{n} {CHANGE_KINDS[k].lower()}{'s' if n != 1 and k.startswith('section') else ''}"
                     for k, n in counts.items() if n) or "no change"

    def when(d) -> str:
        return f" ({d.meta.label}{', in effect from ' + nice_date(d.meta.effective) if d.meta.effective else ''})"

    parts = [f'<article class="item changes"><h1>What changed</h1><p class="dek">From <a href="{e(links.document(old.name))}">'
             f'{e(old.title)}</a>{e(when(old))} to <a href="{e(links.document(new.name))}">{e(new.title)}</a>{e(when(new))}: '
             f'{e(told)}; {cmp["unchanged_sentences"]} sentence{"s" if cmp["unchanged_sentences"] != 1 else ""} the same.</p>'
             f'<p class="note">Found in code, with no model: sections are matched by their headings and compared sentence by '
             f'sentence, so every line here is one of the two versions\' own words, struck where the old one differs and '
             f'underlined where the new one does. A sentence moved to another section shows as removed there and added here.'
             f'</p>']
    for c in changes:
        parts.append(f'<section class="change"><h2 class="near"><b class="stamp{" flag" if c["kind"] != "section added" else ""}">'
                     f'{e(CHANGE_KINDS[c["kind"]])}</b> {e(c["section"].capitalize() if c["section"] == "introduction" else c["section"])}'
                     f'</h2><div class="sides">{side(old, c["old"], c["new"], "old")}{side(new, c["new"], c["old"], "new")}</div></section>')
    parts.append("</article>")
    return "".join(parts)


def engines_line(settings) -> str:
    from .mcp_server import described

    answerer = "the extractive stand-in (no model)" if settings.answerer == "extractive" else described(settings.answerer)
    store = "PostgreSQL + pgvector" if settings.store == "postgres" else "in memory"
    judge = described(settings.judge) if settings.judge else "the heuristic stand-in"
    support = "unsupported sentences removed" if settings.support_mode == "drop" else "unsupported sentences flagged"
    return (f"Answers by {answerer} · support checked by {judge}, {support} · search {settings.mode} · "
            f"embeddings {settings.embedder} · re-rank {settings.rerank} · index {store}")


MAX_UPLOAD_BYTES = 2_000_000
MAX_PDF_BYTES = 20_000_000
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.[a-z]{2,4}$")


def safe_name(filename: str, types: tuple[str, ...] = (".md", ".txt", ".pdf", ".docx", ".xlsx", ".csv")) -> str | None:
    """The file's own name if it is a plain name with one of `types` (.md, .txt or .pdf here), else None: no folders, no
    hidden files. The hosted app also takes .html."""
    name = Path(filename or "").name.replace(" ", "-")
    return name if SAFE_NAME.match(name) and Path(name).suffix in types else None


MIN_TOKEN_CHARS = 16
UPLOADS_HOW = ('Start the server with an upload token, for example <code>CITED_ANSWERS_UPLOAD_TOKEN=$(openssl rand -hex 24) '
               'docker compose up</code> (or <code>... uv run cited-answers serve --uploads</code>), and enter the token here; '
               'or, behind single sign-on, set <code>CITED_ANSWERS_UPLOAD_GROUPS</code> to the groups that may add documents.')


def app(settings, results: Path, corpus: Path | None = None, uploads: bool = False, groups_header: str = "",
        user_header: str = "", upload_token: str | None = None, upload_groups: list[str] | None = None) -> FastAPI:
    """The pages and the API. With `groups_header` set, each request's groups are read from that header, which only a
    single-sign-on proxy in front of the server may set (access.py); without it, every request sees the open documents.

    Uploads, when asked for, need a way to tell who is adding a document: an upload token (CITED_ANSWERS_UPLOAD_TOKEN,
    at least 16 characters) given with each upload, or a sign-in group in `upload_groups` (CITED_ANSWERS_UPLOAD_GROUPS).
    With neither, uploads stay off and the Documents page says how to switch them on."""
    import logging

    from .cli import build
    from .ingest import pdf_text, read_documents
    from .office import office_text
    from .pipeline import CORPUS, ask, index
    from .receipt import answer_receipt

    corpus = corpus or CORPUS
    token = (os.environ.get("CITED_ANSWERS_UPLOAD_TOKEN", "") if upload_token is None else upload_token).strip()
    if upload_groups is None:
        upload_groups = [g for g in os.environ.get("CITED_ANSWERS_UPLOAD_GROUPS", "").split(",") if g.strip()]
    editors = frozenset(g.strip() for g in upload_groups if g.strip()) if groups_header else frozenset()
    token_ok = len(token) >= MIN_TOKEN_CHARS
    uploads_asked, uploads = uploads, uploads and (token_ok or bool(editors))
    store, embedder, reranker, llm, judge, report = build(settings, corpus)
    documents = {d.name: d for d in read_documents(corpus)[0]}
    line = engines_line(settings)
    lock = threading.Lock()  # the in-memory index is not safe to read while a new document is being added
    api = FastAPI(title="cited-answers")
    api.mount("/static", StaticFiles(directory=STATIC), name="static")
    log = logging.getLogger("cited_answers")
    for name, why in report.not_indexed:
        log.warning("not indexed: %s %s", name, why)
    if uploads_asked and not uploads:
        log.warning("uploads stay off: set CITED_ANSWERS_UPLOAD_TOKEN (at least %d characters), or a groups header and "
                    "CITED_ANSWERS_UPLOAD_GROUPS", MIN_TOKEN_CHARS)
    restricted = sum(d.meta.access is not None for d in documents.values())
    if restricted and not groups_header:
        log.warning("%d document(s) are restricted to groups and no --groups-header is set, so no one can see them", restricted)

    def viewer_of(request: Request) -> Viewer:
        return viewer_from_headers(request.headers, groups_header, user_header)

    def viewer_text(v: Viewer) -> str:
        if not groups_header:
            return ""
        if not v.groups:
            return "No groups from the sign-in proxy: showing the documents open to everyone"
        return f"{'Signed in as ' + v.user + ' · ' if v.user else ''}groups: {', '.join(sorted(v.groups))}"

    def page(title: str, body: str, v: Viewer) -> str:
        return shell(title, body, line, viewer_text(v), LINKS)

    def visible(v: Viewer) -> dict:
        return {n: d for n, d in documents.items() if v.can_see(d.meta)}

    def may_upload(v: Viewer, given: str) -> bool:
        """An editor by sign-in group, or the right token (compared in constant time)."""
        if v.groups & editors:
            return True
        return token_ok and bool(given) and hmac.compare_digest(given.encode(), token.encode())

    def upload_form(v: Viewer) -> str:
        if not uploads:
            if uploads_asked and token and not token_ok:
                return (f'<p class="hint">Uploads are off: the upload token must be at least {MIN_TOKEN_CHARS} characters. '
                        f'{UPLOADS_HOW}</p>')
            if uploads_asked:
                return f'<p class="hint">Uploads were asked for, but they need an upload token or a sign-in group, so they are off. {UPLOADS_HOW}</p>'
            return ('<p class="hint">To add your own documents, put .md, .txt or .pdf files in a folder and start the server with '
                    '<code>--corpus FOLDER</code>, or add <code>--uploads</code> with an upload token to add them from this page.</p>')
        by_group = bool(v.groups & editors)
        if not by_group and not token_ok:
            return (f'<p class="hint">Your groups cannot add documents here. The groups that can: {e(", ".join(sorted(editors)))}.</p>')
        token_field = ("" if by_group else
                       '<label for="token">Upload token</label><input id="token" name="token" type="password" autocomplete="off" required>'
                       '<p class="hint">The token the server was started with (<code>CITED_ANSWERS_UPLOAD_TOKEN</code>).</p>')
        return ('<form class="upload" action="/documents" method="post" enctype="multipart/form-data">'
                '<label for="files">Add documents</label><input id="files" name="files" type="file" accept=".md,.txt,.pdf" multiple required>'
                f'{token_field}<button>Add and index</button><p class="hint">Markdown or plain text up to 2 MB, or a PDF with a text layer '
                'up to 20 MB. A file with the same name replaces the one already there. Headings (#, ##) become the sections a quote is '
                'filed under, and a PDF\'s pages do; front matter can set a text file\'s status and who can read it.</p></form>')

    def page_of(p, s) -> int | None:
        """The PDF page a quote starts on; None for a text document."""
        d = documents.get(p.document)
        return d.page_at(p.start + s.located.start) if d else None

    def run(q: str, v: Viewer):
        with lock:
            return ask(q, store, embedder, reranker, llm, SearchSettings(mode=settings.mode, send=settings.send), judge=judge,
                       on_unsupported=settings.support_mode, viewer=v)

    def reindex() -> None:
        with lock:
            fresh = index(corpus, store, embedder, settings.size)
            documents.clear()
            documents.update({d.name: d for d in read_documents(corpus)[0]})
            report.not_indexed = fresh.not_indexed
            for name, why in fresh.not_indexed:
                log.warning("not indexed: %s %s", name, why)

    @api.get("/", response_class=HTMLResponse)
    def home(request: Request, q: str = Query("")) -> str:
        v = viewer_of(request)
        docs_seen = visible(v)
        form = ask_form(q)
        if not q.strip():
            examples = "".join(f'<li><a href="{e(LINKS.ask(x))}">{e(x)}</a></li>' for x in EXAMPLES)
            docs = "".join(f'<li><a href="{e(LINKS.document(n))}">{e(d.title)}</a></li>' for n, d in sorted(docs_seen.items()))
            intro = (f'<article class="item intro"><p class="dek">Answers from {len(docs_seen)} company documents. Every sentence quotes the '
                     f'passage it rests on, the quote is checked in code, and a question the documents do not cover gets a plain no.</p>'
                     f'<h2 class="near">Try</h2><ul class="examples">{examples}</ul>'
                     f'<h2 class="near">The documents</h2><ul class="docs">{docs}</ul></article>')
            return page("Ask the documents", form + intro, v)
        reply = run(q, v)
        r = answer_receipt(reply, store, documents, engines_line(settings).split(" · ")[0].removeprefix("Answers by "),
                           settings.judge or "the heuristic stand-in")
        return page(q, form + answer_page(q, reply, store, docs_seen, receipt=r), v)

    @api.get("/documents", response_class=HTMLResponse)
    def document_list(request: Request, added: str = Query(""), refused: str = Query("")) -> str:
        v = viewer_of(request)
        docs_seen = visible(v)
        table = documents_table(docs_seen, store.passage_counts())
        if groups_header:  # the names of documents that failed could belong to restricted ones
            failed = (f'<p class="hint">{len(report.not_indexed)} file{"s" if len(report.not_indexed) > 1 else ""} could not be '
                      f'indexed; the server log says which and why.</p>' if report.not_indexed else "")
        else:
            failed = "".join(f"<li>{e(n)}: {e(why)}</li>" for n, why in report.not_indexed)
            failed = f'<h2 class="near">Not indexed</h2><ul>{failed}</ul>' if failed else ""
        notes = ""
        if added:
            notes += f'<p class="notice">Added and indexed: {e(added)}. Questions now search {"it" if "," not in added else "them"} too.</p>'
        if refused:
            notes += f'<p class="notice refused">Not added: {e(refused)}.</p>'
        form = upload_form(v)
        body = f'<article class="item"><h1>The documents</h1>{notes}{table}{failed}{form}</article>'
        return page("The documents", body, v)

    @api.post("/documents", response_model=None)
    async def upload(request: Request, files: list[UploadFile] = File(...), token_given: str = Form("", alias="token")
                     ) -> RedirectResponse | HTMLResponse:
        v = viewer_of(request)
        if not uploads:
            return HTMLResponse(page("Uploads are off", f'<article class="item"><h1>Uploads are off</h1><p>{UPLOADS_HOW}</p>'
                                     '<p><a href="/documents">Back to the documents</a></p></article>', v), status_code=403)
        bearer = request.headers.get("authorization", "")
        given = token_given or (bearer[7:].strip() if bearer.lower().startswith("bearer ") else "")
        if not may_upload(v, given):
            why = ("Your groups cannot add documents here." if editors and not token_ok else
                   "The upload token was missing or wrong, so nothing was added.")
            return HTMLResponse(page("Not added", f'<article class="item"><h1>Not added</h1><p>{why}</p>'
                                     '<p><a href="/documents">Back to the documents</a></p></article>', v), status_code=403)
        added, refused = [], []
        for f in files:
            name = safe_name(f.filename or "")
            limit = MAX_PDF_BYTES if name and name.endswith((".pdf", ".docx", ".xlsx")) else MAX_UPLOAD_BYTES
            data = await f.read(limit + 1)
            if name is None:
                refused.append(f"{f.filename} (only .md, .txt, .pdf, .docx, .xlsx and .csv files with a plain name)")
            elif (corpus / name).exists() and not (name in documents and v.can_see(documents[name].meta)) and (
                    name in documents or groups_header):  # never replace a document the uploader cannot read
                refused.append(f"{name} (that name is taken)")
            elif len(data) > limit:
                refused.append(f"{name} (larger than {limit // 1_000_000} MB)")
            elif name.endswith((".pdf", ".docx", ".xlsx", ".csv")):
                try:  # refuse a file with no text, or that cannot be read, before writing anything
                    pdf_text(data) if name.endswith(".pdf") else office_text(name, data)
                except ValueError as exc:
                    refused.append(f"{name} ({exc})")
                    continue
                (corpus / name).write_bytes(data)
                added.append(name)
            else:
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    refused.append(f"{name} (not UTF-8 text)")
                    continue
                if not text.strip():
                    refused.append(f"{name} (empty)")
                    continue
                (corpus / name).write_text(text, encoding="utf-8")
                added.append(name)
        if added:
            reindex()
        from urllib.parse import urlencode

        query = urlencode({k: ", ".join(v) for k, v in (("added", added), ("refused", refused)) if v})
        return RedirectResponse(f"/documents?{query}" if query else "/documents", status_code=303)

    def visible_pdf(request: Request, name: str):
        d = documents.get(name)
        if d is None or not d.pages or not viewer_of(request).can_see(d.meta) or not (corpus / name).is_file():
            raise HTTPException(404, "no such PDF")
        return d

    @api.get("/documents/{name}/file")
    def document_file(request: Request, name: str):
        """The original PDF, for PDF.js in the reader; only a PDF the user may read."""
        from fastapi.responses import FileResponse

        visible_pdf(request, name)
        return FileResponse(corpus / name, media_type="application/pdf", content_disposition_type="inline", filename=name)

    @api.get("/documents/{name}/pdf", response_class=HTMLResponse)
    def document_pdf(request: Request, name: str, start: int = Query(0, alias="from", ge=0),
                     end: int = Query(0, alias="to", ge=0)) -> str:
        d = visible_pdf(request, name)
        end = max(min(end, len(d.text)), start)
        body = pdf_view_body(d, start, end, f"/documents/{quote(name)}/file")
        return shell(d.title, body, line, viewer_text(viewer_of(request)), LINKS,
                     head='<script type="module" src="/static/pdfquote.js"></script>')

    @api.get("/changes/{name}", response_class=HTMLResponse)
    def changes(request: Request, name: str, to: str = Query("")) -> str:
        """What changed from an outdated document to the one that replaces it (or `to`)."""
        from .versions import compare_json

        v = viewer_of(request)
        seen = visible(v)
        old = seen.get(name)
        new = seen.get(to or (old.meta.superseded_by if old else "") or "")
        if old is None or new is None:
            raise HTTPException(404, "no such pair of versions")
        return page(f"What changed: {old.title}", changes_body(compare_json(old, new), old, new), v)

    @api.get("/documents/{name}", response_class=HTMLResponse)
    def document(request: Request, name: str, start: int | None = Query(None, alias="from"),
                 end: int | None = Query(None, alias="to")) -> str:
        v = viewer_of(request)
        d = documents.get(name)
        if d is None or not v.can_see(d.meta):  # the same answer either way, so a hidden name is not confirmed
            raise HTTPException(404, "no such document")
        return page(d.title, document_body(d, start, end, visible(v)), v)

    def check_page(v: Viewer, text: str = "", report: str = "", error: str = "") -> str:
        docs_seen = visible(v)
        err = f'<p class="notice refused">{e(error)}</p>' if error else ""
        intro = (f'<article class="item intro"><h1>Check a draft</h1><p class="dek">Every quotation in your draft is looked for in '
                 f'the {len(docs_seen)} documents here, in code, with no model: found word for word, or flagged with the '
                 f'closest text they hold.</p>{err}</article>')
        return page("Check a draft", intro + draft_form(text) + report, v)

    def run_check(text: str, v: Viewer) -> dict[str, Any]:
        from .draft import check_draft
        from .library import Library

        with lock:
            return check_draft(text, Library.over(store, documents, v)).as_dict()

    @api.get("/check", response_class=HTMLResponse)
    def check_get(request: Request) -> str:
        return check_page(viewer_of(request))

    @api.post("/check", response_class=HTMLResponse)
    async def check_post(request: Request, draft: str = Form(""), file: UploadFile | None = File(None)) -> str:
        from .draft import MAX_DRAFT_CHARS, draft_text

        v = viewer_of(request)
        text = draft
        if file is not None and file.filename:
            data = await file.read(MAX_PDF_BYTES + 1)
            try:
                if len(data) > MAX_PDF_BYTES:
                    raise ValueError(f"{file.filename}: larger than {MAX_PDF_BYTES // 1_000_000} MB")
                text = draft_text(file.filename, data)
            except ValueError as exc:
                return check_page(v, draft, error=str(exc))
        if not text.strip():
            return check_page(v, error="Paste a draft or choose its file first.")
        from .receipt import draft_receipt

        report = run_check(text, v)
        receipt = draft_receipt(text[:MAX_DRAFT_CHARS], report, visible(v))
        return check_page(v, text[:MAX_DRAFT_CHARS], draft_report_html(report, visible(v), receipt=receipt))

    @api.post("/api/check")
    async def api_check(request: Request) -> dict[str, Any]:
        """{"draft": "..."} in, the report as JSON out."""
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "send {\"draft\": \"...\"} as JSON") from None
        text = str((body or {}).get("draft") or "")
        if not text.strip():
            raise HTTPException(400, "the draft is empty")
        return run_check(text, viewer_of(request))

    def questionnaire_page(v: Viewer, error: str = "") -> str:
        err = f'<p class="notice refused">{e(error)}</p>' if error else ""
        return page("Questionnaire", f'<article class="item intro"><h1>Questionnaire</h1><p class="dek">A spreadsheet of '
                    f'questions in, a spreadsheet of checked answers out: every answer quotes its passage, each quote is found '
                    f'in code, and a question the documents do not cover is a "not covered" row.</p>{err}'
                    f'<form class="upload" action="/questionnaire" method="post" enctype="multipart/form-data">'
                    f'<label for="qfile">Questions: a .csv or .xlsx file</label>'
                    f'<input id="qfile" name="file" type="file" accept=".csv,.xlsx" required>'
                    f'<label for="qcap">Stop before the run could pass (US$, priced models)</label>'
                    f'<input id="qcap" name="cap" type="number" min="0.01" step="0.01" value="1.00">'
                    f'<button>Answer and download the .xlsx</button>'
                    f'<p class="hint">Answered by {e(line.split(" · ")[0].removeprefix("Answers by "))}. The questions are '
                    f'read from the column headed Question, or the first column of text; the other columns are kept. Up to '
                    f'500 questions. From a terminal: <code>cited-answers questionnaire FILE</code>.</p></form></article>', v)

    @api.get("/questionnaire", response_class=HTMLResponse)
    def questionnaire_get(request: Request) -> str:
        return questionnaire_page(viewer_of(request))

    @api.post("/questionnaire", response_model=None)
    async def questionnaire_post(request: Request, file: UploadFile = File(...), cap: float = Form(1.0)):
        """Answer a questions file with the server's own answerer and judge; the answers come back as an .xlsx download."""
        from fastapi.concurrency import run_in_threadpool
        from fastapi.responses import Response

        from .mcp_server import answer_models
        from .questionnaire import (Counted, QuestionnaireError, about_sheet, answer_all, question_bound, read_questions,
                                    write_xlsx)

        v = viewer_of(request)
        data = await file.read(5_000_001)
        try:
            if len(data) > 5_000_000:
                raise QuestionnaireError("the file is larger than 5 MB")
            q = read_questions(file.filename or "", data)
        except QuestionnaireError as exc:
            return HTMLResponse(questionnaire_page(v, f"{file.filename}: {exc}."), status_code=400)
        counted_llm = Counted(llm)
        counted_judge = Counted(judge) if judge else None
        bound = question_bound(counted_llm, counted_judge)

        def spent() -> float | None:
            costs = [m.cost for m in (counted_llm, counted_judge) if m is not None]
            return None if any(c is None for c in costs) else sum(costs)

        def stop() -> str | None:
            so_far = spent()
            if bound is not None and so_far is not None and so_far + bound[1] > cap:
                return f"stopped: the next question could take the run past the cap of ${cap:.2f}"
            return None

        def answer_one(question: str):
            before = spent()
            with lock:
                reply = ask(question, store, embedder, reranker, counted_llm, SearchSettings(mode=settings.mode, send=settings.send),
                            judge=counted_judge, on_unsupported=settings.support_mode, viewer=v)
            after = spent()
            return reply, (after - before) if before is not None and after is not None else None

        def run() -> bytes:
            rows = answer_all(q.questions, answer_one, store, visible(v), stop=stop, heuristic=judge is None)
            return write_xlsx(q, rows, about_sheet(settings.answerer if settings.answerer != "extractive" else
                                                   "the no-model stand-in", settings.judge or "the heuristic stand-in",
                                                   visible(v), rows, file.filename or "questions"))

        xlsx = await run_in_threadpool(run)
        stem = re.sub(r"[^A-Za-z0-9._ -]+", "", Path(file.filename or "questions").stem)[:60] or "questions"
        return Response(xlsx, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="{stem} - answers.xlsx"'})

    @api.get("/api/ask")
    def api_ask(request: Request, q: str = Query(..., min_length=1)) -> dict[str, Any]:
        v = viewer_of(request)
        reply = run(q, v)
        a = reply.answer
        return {
            "question": q, "outcome": a.outcome, "seconds": round(reply.seconds, 4),
            "asked_as": {"user": v.user, "groups": sorted(v.groups)} if groups_header else None,
            "sentences": [{"text": s.text, "quote": s.quote, "document": store.passage(s.passage_id).document,
                           "section": store.passage(s.passage_id).section, "match": s.located.how, "supported": s.supported,
                           "document_status": status_json(store.passage(s.passage_id).meta),
                           "document_access": list(store.passage(s.passage_id).meta.access or []) or None,
                           "document_offsets": [store.passage(s.passage_id).start + s.located.start, store.passage(s.passage_id).start + s.located.end],
                           "page": page_of(store.passage(s.passage_id), s)}
                          for s in a.sentences],
            "removed_sentences": len(a.dropped) + len(a.unsupported),
            "removed": {"quote_not_found": len(a.dropped), "not_supported": len(a.unsupported)},
            "support_mode": settings.support_mode,
            "passages_sent": [{"id": p.id, "document": p.document, "section": p.section, "status": p.meta.label} for p in reply.passages],
        }

    @api.get("/health")
    @api.get("/healthz")
    def health() -> dict[str, Any]:
        return {"ok": True, "documents": len(documents), "passages": sum(store.passage_counts().values()), "engines": line,
                "support_mode": settings.support_mode, "uploads": uploads,
                "restricted_documents": sum(d.meta.access is not None for d in documents.values()),
                "groups_header": groups_header or None}

    @api.get("/scores", response_class=HTMLResponse)
    def scores(request: Request) -> str:
        def grid(name: str) -> list[dict[str, Any]]:
            path = results / name
            return json.loads(path.read_text(encoding="utf-8"))["experiments"] if path.exists() else []

        body = scores_page(grid("experiments.json"), "Scores on the question set: the no-model path")
        local = grid("experiments-local.json")
        if local:
            body += scores_page(local, "With local embedding and re-ranking models",
                                "The answerer is still the no-model stand-in, so retrieval moves and answers barely do.")
        return page("Scores", body, viewer_of(request))

    return api
