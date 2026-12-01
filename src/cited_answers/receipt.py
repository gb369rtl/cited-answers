"""A verifiable receipt for an answer or a draft check: anyone with the documents can re-check every quote.

A receipt holds what was shown (the question or draft, each sentence with its quote, who answered and who checked
support) and, for every quote, where it is: the document, its section and page, and the character offsets in the
document's text, with the words found there. Each document is named with the SHA-256 of its file and of the text
extracted from it, and how that text was extracted.

    cited-answers ask "..." --receipt answer.json           (or answer.html: the same JSON inside a readable page)
    cited-answers check draft.md --receipt check.json
    cited-answers verify answer.json --docs FOLDER

`verify` reads the folder, finds each document by name, compares its file's SHA-256, extracts its text again and
looks for every quote at its recorded offsets: "at its place" (the same file, the same words at the same offsets),
"moved" (the document changed, but the quote is still in it, found by the same rule as the check), or "not found". It
cannot re-check a support verdict, which was a model's judgement; it says which model made it. A receipt carries the
SHA-256 of its own content, which shows an accidental edit but is not a signature: anyone can recompute it.

The hosted app's sessions are deleted after 30 minutes idle, so a downloaded receipt is how an answer is shared.
"""

from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
from pathlib import Path
from typing import Any

FORMAT = "cited-answers receipt 1"


def _place(doc, start: int, end: int, store=None) -> dict[str, Any]:
    section = None
    if store is not None:
        from .access import Viewer

        viewer = Viewer(frozenset(doc.meta.access or ()))
        p = next((p for p in store.document_passages(doc.name, viewer) if p.start <= start < p.end), None)
        section = p.section if p else None
    return {"document": doc.name, "section": section, "page": doc.page_at(start), "start": start, "end": end,
            "document_text": doc.text[start:end]}


def _documents(docs: list) -> dict[str, Any]:
    return {d.name: {"title": d.title, "file_sha256": d.file_sha256, "text_sha256": d.text_sha256,
                     "extracted_with": d.extracted_with, "characters": len(d.text), "pages": len(d.pages) or None,
                     "status": d.meta.label} for d in docs}


def _seal(r: dict[str, Any]) -> dict[str, Any]:
    body = {k: v for k, v in r.items() if k != "receipt_sha256"}
    r["receipt_sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return r


def _head(kind: str) -> dict[str, Any]:
    from . import __version__

    return {"format": FORMAT, "kind": kind, "made_at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "made_by": f"cited-answers {__version__} (https://github.com/gb369rtl/cited-answers)",
            "verify_with": "cited-answers verify RECEIPT --docs FOLDER"}


def answer_receipt(reply, store, documents: dict, answered_by: str, judged_by: str) -> dict[str, Any]:
    """The receipt of one answer (pipeline.Reply), for the documents it quotes."""
    a = reply.answer
    sentences, used = [], {}
    for s in a.sentences:
        p = store.passage(s.passage_id)
        d = documents[p.document]
        used[d.name] = d
        start, end = p.start + s.located.start, p.start + s.located.end
        sentences.append({"text": s.text, "quote": s.quote, "match": s.located.how, "supported": s.supported,
                          **_place(d, start, end, store)})
    removed = ([{"text": s.text, "quote": s.quote, "why": "its quote was not found in the passage it named"} for s in a.dropped]
               + [{"text": s.text, "quote": s.quote, "why": "the support check found that its quote does not say what it claims"}
                  for s in a.unsupported])
    for p in reply.passages:  # the documents the answer was drawn from, even when it was "not covered"
        used.setdefault(p.document, documents[p.document])
    return _seal({**_head("answer"), "question": reply.question, "outcome": a.outcome,
                  "answered_by": answered_by, "support_checked_by": judged_by, "sentences": sentences, "removed": removed,
                  "documents": _documents(sorted(used.values(), key=lambda d: d.name))})


def draft_receipt(text: str, report: dict[str, Any], documents: dict) -> dict[str, Any]:
    """The receipt of a draft check (draft.DraftReport.as_dict())."""
    items, used = [], {}
    for i in report["items"]:
        c = i.get("check") or {}
        item = {k: i[k] for k in ("kind", "text", "line", "status", "verdict")}
        if c.get("found") and c.get("document") in documents and c.get("start", -1) >= 0:
            d = documents[c["document"]]
            used[d.name] = d
            item |= {"match": c.get("match"), **_place(d, c["start"], c["end"])}
            item["section"] = c.get("section")
        if i.get("cited"):
            item["cited"] = i["cited"]
        items.append(item)
    return _seal({**_head("draft check"), "draft_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                  "draft_characters": len(text), "summary": report["summary"], "method": report["method"], "items": items,
                  "documents": _documents(sorted(used.values(), key=lambda d: d.name))})


# ---- as a readable page ----

STYLE = """body{font:16px/24px system-ui,sans-serif;max-width:46rem;margin:24px auto;padding:0 16px;color:#121212}
h1{font-size:24px;line-height:30px}blockquote{margin:6px 0 4px 16px;padding:6px 12px;background:#F1F1EF;font-style:italic}
.src,.meta{font-size:13px;color:#4A4A48}table{border-collapse:collapse;font-size:13px}td,th{border-bottom:1px solid #8C8C87;
padding:2px 8px;text-align:left}code{font-size:12px;word-break:break-all}.flag{color:#A8124F;font-weight:600}"""


def receipt_html(r: dict[str, Any]) -> str:
    """The receipt as one self-contained page (no script runs, nothing loads from anywhere), with the JSON inside it, so
    the same file can be read by a person and verified by `cited-answers verify`."""
    e = html.escape
    parts = [f"<h1>{e(r.get('question') or 'A draft, checked')}</h1>",
             f'<p class="meta">Receipt made {e(r["made_at"])} by {e(r["made_by"])}.']
    if r["kind"] == "answer":
        parts[-1] += f' Answered by {e(r["answered_by"])}; support checked by {e(r["support_checked_by"])}.</p>'
        if r["outcome"] != "answered":
            parts.append("<p><b>The documents do not cover this.</b></p>")
        for s in r["sentences"]:
            page = f", page {s['page']}" if s.get("page") else ""
            parts.append(f"<p>{e(s['text'])}</p><blockquote>{e(s['quote'])}</blockquote><p class=\"src\">{e(s['document'])}"
                         f"{' › ' + e(s['section'].split(' > ', 1)[-1]) if s.get('section') else ''}{page}, characters "
                         f"{s['start']}-{s['end']}; {e(s['match'])} match"
                         + ("" if s["supported"] is None else "; supports the sentence" if s["supported"] else
                            '; <span class="flag">does not support the sentence</span>') + "</p>")
        for s in r["removed"]:
            parts.append(f'<p class="meta">Removed: {e(s["text"])} ({e(s["why"])})</p>')
    else:
        sm = r["summary"]
        parts[-1] += (f' {sm["quotations"]} quotations: {sm["found"]} found word for word, {sm["flagged"]} items flagged. '
                      f'No model was used.</p>')
        for i in r["items"]:
            flag = i["status"] not in ("found", "consistent")
            where = f' — {e(i["document"])}' + (f", page {i['page']}" if i.get("page") else "") + \
                    f", characters {i['start']}-{i['end']}" if i.get("document") else ""
            parts.append(f'<p>Line {i["line"]}: <q>{e(i["text"])}</q><br><span class="{"flag" if flag else "src"}">'
                         f'{e(i["verdict"])}</span><span class="src">{where}</span></p>')
    rows = "".join(f"<tr><td>{e(n)}</td><td>{e(d['title'])}</td><td><code>{e(d['file_sha256'])}</code></td>"
                   f"<td>{e(d['extracted_with'])}</td></tr>" for n, d in r["documents"].items())
    parts.append(f"<h2>The documents</h2><table><tr><th>File</th><th>Title</th><th>SHA-256 of the file</th><th>Text taken "
                 f"with</th></tr>{rows}</table><p class=\"meta\">To re-check every quote against your copies: "
                 f"<code>cited-answers verify THIS-FILE --docs FOLDER</code>. A support verdict was a model's judgement and "
                 f"is not re-checked. Receipt SHA-256 <code>{e(r['receipt_sha256'])}</code> (shows an edit; not a "
                 f"signature).</p>")
    data = json.dumps(r, ensure_ascii=False, indent=1).replace("</", "<\\/")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
            f'initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src '
            f'\'unsafe-inline\'"><title>Receipt: {e(r.get("question") or "draft check")}</title><style>{STYLE}</style></head>'
            f'<body>{"".join(parts)}<script type="application/json" id="cited-answers-receipt">{data}</script></body></html>')


def load_receipt(path: Path) -> dict[str, Any]:
    """A receipt from its .json, or from the .html page that holds it. Raises ValueError with the reason."""
    raw = Path(path).read_text(encoding="utf-8")
    if path.suffix.lower() in (".html", ".htm"):
        m = re.search(r'<script type="application/json" id="cited-answers-receipt">(.*?)</script>', raw, re.DOTALL)
        if not m:
            raise ValueError("this page holds no cited-answers receipt")
        raw = m.group(1).replace("<\\/", "</")
    try:
        r = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"the receipt is not valid JSON ({exc.msg})") from None
    if not isinstance(r, dict) or r.get("format") != FORMAT:
        raise ValueError(f"this is not a receipt in the format {FORMAT!r}")
    return r


# ---- verifying ----


def _find_files(folder: Path) -> dict[str, Path]:
    """Every document file in the folder (recursively), by its path from the folder and by its file name."""
    from .ingest import DOCUMENT_TYPES

    by_path: dict[str, Path] = {}
    names: dict[str, list[Path]] = {}
    for f in sorted(Path(folder).rglob("*")):
        if f.is_file() and f.suffix.lower() in DOCUMENT_TYPES and not any(p.startswith(".") for p in f.relative_to(folder).parts):
            by_path[f.relative_to(folder).as_posix()] = f
            names.setdefault(f.name, []).append(f)
    for n, fs in names.items():
        if len(fs) == 1:
            by_path.setdefault(n, fs[0])
    return by_path


def verify_receipt(r: dict[str, Any], folder: Path) -> dict[str, Any]:
    """Re-check a receipt against a folder of documents. See the module's docstring for the verdicts."""
    from .ingest import read_document
    from .quotes import locate

    files = _find_files(folder)
    by_hash: dict[str, Path] | None = None
    docs: dict[str, Any] = {}
    doc_results = []
    for name, info in r["documents"].items():
        f = files.get(name)
        if f is None:  # renamed (the live app writes spaces as hyphens): the same bytes under another name
            if by_hash is None:
                by_hash = {hashlib.sha256(p.read_bytes()).hexdigest(): p for p in set(files.values())}
            f = by_hash.get(info["file_sha256"])
        if f is None:
            doc_results.append({"document": name, "status": "missing", "verdict": f"not in {folder}"})
            continue
        try:
            d = read_document(f, name)
        except ValueError as exc:
            doc_results.append({"document": name, "status": "unreadable", "verdict": str(exc)})
            continue
        docs[name] = d
        same_file = d.file_sha256 == info["file_sha256"]
        same_text = d.text_sha256 == info["text_sha256"]
        how = (f" (taken then with {info['extracted_with']}, now with {d.extracted_with})"
               if info["extracted_with"] != d.extracted_with else "")
        verdict = ("the same file" if same_file else "a different file from the one in the receipt") + (
            "" if same_text else f"; its text differs from the receipt's{how}")
        doc_results.append({"document": name, "status": "same" if same_file and same_text else "changed",
                            "verdict": verdict, "file_sha256": d.file_sha256})
    quotes = []
    for item in r.get("sentences") or r.get("items") or []:
        if not item.get("document"):
            continue
        q = item.get("quote") or item.get("text")
        d = docs.get(item["document"])
        if d is None:
            quotes.append({"quote": q, "status": "not checked", "verdict": f"{item['document']} is missing or unreadable"})
            continue
        at = d.text[item["start"]:item["end"]] if 0 <= item["start"] <= item["end"] <= len(d.text) else None
        if at is not None and at == item["document_text"]:
            quotes.append({"quote": q, "status": "at its place", "document": d.name, "start": item["start"], "end": item["end"],
                           "verdict": "at its recorded place, word for word"})
            continue
        loc = locate(item["document_text"], d.text[d.body_start:])
        if loc.found:
            start = d.body_start + loc.start
            quotes.append({"quote": q, "status": "moved", "document": d.name, "start": start, "end": d.body_start + loc.end,
                           "verdict": f"still in the document, now at characters {start}-{d.body_start + loc.end} "
                                      f"({loc.how} match)"})
        else:
            quotes.append({"quote": q, "status": "not found", "document": d.name,
                           "verdict": "no longer in the document: the words recorded at that place are not there"})
    body = {k: v for k, v in r.items() if k != "receipt_sha256"}
    intact = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest() == r.get("receipt_sha256")
    failed = [x for x in quotes if x["status"] in ("not found", "not checked")]
    changed = [x for x in quotes if x["status"] == "moved"] or [d for d in doc_results if d["status"] != "same"]
    verdict = ("failed" if failed or any(d["status"] in ("missing", "unreadable") for d in doc_results) else
               "verified, with changes" if changed or not intact else "verified")
    return {"verdict": verdict, "receipt_intact": intact, "kind": r["kind"], "documents": doc_results, "quotes": quotes,
            "not_rechecked": f"Whether each quote supports its sentence (judged by {r.get('support_checked_by')})."
                             if r["kind"] == "answer" else "Nothing: a draft check uses no model."}
