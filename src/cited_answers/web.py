"""The pages: an answer as a short news item with its clippings, and the scores as an agate table."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .gate import HIGHER_IS_BETTER, limits_for
from .search import SearchSettings

STATIC = Path(__file__).with_name("static")
e = html.escape


def shell(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title><link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Libre+Franklin:ital,wght@0,400;0,500;0,700;1,400&family=Sofia+Sans+Condensed:wght@400;600&display=swap">
<link rel="stylesheet" href="/static/agate.css"></head><body>
<header class="mast"><a href="/">Ask the documents</a><a href="/scores">Scores</a></header>{body}</body></html>"""


def answer_page(question: str, reply, store) -> str:
    a = reply.answer
    parts = [f'<article class="item"><h1>{e(question)}</h1>']
    if a.outcome != "answered":
        why = {"not_covered": "", "refusal": " (the model declined to answer)", "cut_off": " (the answer was cut off)",
               "parse_error": " (the answer could not be read)"}.get(a.outcome, "")
        parts.append(f'<p class="refusal">The documents do not cover this.{e(why)}</p>')
        if a.emptied:
            parts.append(f'<p class="note">An answer was written, but none of its quotes were found in the passages it named, so it was withdrawn.</p>')
        parts.append('<h2 class="near">Nearest passages, not used</h2><ul class="near">')
        for p in reply.passages[:3]:
            parts.append(f'<li><span class="src">{e(p.title)} › {e(p.section.split(" > ", 1)[-1])}</span> {e(p.text[:220])}…</li>')
        parts.append("</ul>")
    for s in a.sentences:
        p = store.passage(s.passage_id)
        check = {"exact": "exact match in passage ✓", "normalised": "match in passage after normalising quotes and spaces ✓",
                 "fuzzy": f"close match in passage ({s.located.score:.0f}%) ✓"}.get(s.located.how, s.located.how)
        support = "" if s.supported is None else (" · supports the sentence ✓" if s.supported else " · does not support the sentence ✗")
        parts.append(f'<p class="sentence">{e(s.text)}</p><blockquote class="clip"><p>{e(s.quote)}</p>'
                     f'<footer><span class="src">{e(p.title)} › {e(p.section.split(" > ", 1)[-1])}</span> · '
                     f'<span class="check">{e(check)}{e(support)}</span> · <a href="#{e(p.id)}">passage</a></footer></blockquote>')
    if a.dropped:
        parts.append(f'<p class="note">{len(a.dropped)} sentence{"s" if len(a.dropped) > 1 else ""} removed: '
                     f'{"its quote was" if len(a.dropped) == 1 else "their quotes were"} not found in the passage named.</p>')
    t = reply.trace
    cited = {s.passage_id for s in a.sentences}
    parts.append('<details class="trace"><summary>How these passages were found</summary><table class="agate"><thead><tr>'
                 '<th>Passage</th><th class="n">By meaning</th><th class="n">By words</th><th class="n">Fused</th><th class="n">Re-ranked</th><th>Used</th></tr></thead><tbody>')
    rank = lambda lst, pid: str(lst.index(pid) + 1) if pid in lst else "–"  # noqa: E731
    for pid in t.sent:
        p = store.passage(pid)
        parts.append(f'<tr id="{e(pid)}"><td>{e(p.title)} › {e(p.section.split(" > ", 1)[-1])}</td><td class="n">{rank(t.by_meaning, pid)}</td>'
                     f'<td class="n">{rank(t.by_words, pid)}</td><td class="n">{rank(t.fused, pid)}</td><td class="n">{rank(t.reranked, pid)}</td>'
                     f'<td>{"cited" if pid in cited else "sent, not cited"}</td></tr>')
    parts.append("</tbody></table></details></article>")
    return "".join(parts)


COLUMNS = [("setup", [("mode", "Search"), ("size", "Tokens"), ("rerank", "Re-rank"), ("send", "Sent")]),
           ("retrieval", [("recall_at_6", "Recall@6"), ("recall_at_20_before_rerank", "Recall@20"), ("mrr", "MRR")]),
           ("answer", [("correct_rate", "Correct"), ("correct_not_covered_rate", "Refused right"), ("false_not_covered_rate", "Refused wrongly"),
                       ("quote_validity_before_check", "Quotes valid"), ("citation_support", "Supported")])]


def scores_page(experiments: list[dict[str, Any]]) -> str:
    if not experiments:
        return '<article class="item"><h1>Scores</h1><p>No experiments yet. Run <code>cited-answers experiments</code>.</p></article>'
    limits = limits_for(experiments[0])["scores"]
    base = experiments[0]["summary"]
    head1 = "".join(f'<th colspan="{len(cols)}" class="group">{g}</th>' for g, cols in COLUMNS)
    head2 = "".join(f'<th class="{"n" if g != "setup" else ""}">{e(label)}</th>' for g, cols in COLUMNS for _, label in cols)
    rows = []
    for i, x in enumerate(experiments):
        cells = []
        for g, cols in COLUMNS:
            for key, _ in cols:
                if g == "setup":
                    cells.append(f"<td>{e(str(x['settings'][key]))}</td>")
                    continue
                v, b = x["summary"].get(key), base.get(key)
                if v is None:
                    cells.append('<td class="n">–</td>')
                    continue
                rule = limits.get(key, {})
                below = ("min" in rule and v < rule["min"]) or ("max" in rule and v > rule["max"])
                delta = "" if i == 0 or b is None or abs(v - b) < 1e-9 else (
                    f' <span class="{"better" if (v > b) == HIGHER_IS_BETTER.get(key, True) else "worse"}">{"▲" if v > b else "▼"}{abs(v - b) * 100:.1f}</span>')
                cells.append(f'<td class="n{" below" if below else ""}">{v * 100:.1f}{delta}{"<small> below limit</small>" if below else ""}</td>')
        rows.append(f'<tr class="{"base" if i == 0 else ""}"><th scope="row">{e(x["name"])}</th>{"".join(cells)}</tr>')
    def limit_text(key: str) -> str:
        rule = limits.get(key, {})
        if "min" in rule:
            return f"≥ {rule['min'] * 100:.0f}"
        if "max" in rule:
            return f"≤ {rule['max'] * 100:.0f}"
        return ""

    limit_row = "".join("<td></td>" if g == "setup" else f'<td class="n">{limit_text(k)}</td>' for g, cols in COLUMNS for k, _ in cols)
    return (f'<article class="wide"><h1>Scores on the question set</h1><p class="dek">{e(str(base.get("questions")))} questions; each score in percent. '
            f'Arrows compare with the baseline; a cell past its limit is inverted.</p>'
            f'<table class="agate scores"><thead><tr><th></th>{head1}</tr><tr><th>Experiment</th>{head2}</tr></thead>'
            f'<tbody>{"".join(rows)}<tr class="limit"><th scope="row">Limit</th>{limit_row}</tr></tbody></table></article>')


def app(settings, results: Path) -> FastAPI:
    from .cli import build

    store, embedder, reranker, llm, judge, _ = build(settings)
    api = FastAPI(title="cited-answers")
    api.mount("/static", StaticFiles(directory=STATIC), name="static")

    @api.get("/", response_class=HTMLResponse)
    def home(q: str = Query("")) -> str:
        from .pipeline import ask

        form = f'<form class="ask" action="/"><label for="q">Ask the documents</label><input id="q" name="q" value="{e(q)}" autocomplete="off" required><button>Ask</button></form>'
        if not q.strip():
            return shell("Ask the documents", form)
        reply = ask(q, store, embedder, reranker, llm, SearchSettings(mode=settings.mode, send=settings.send), judge=judge)
        return shell(q, form + answer_page(q, reply, store))

    @api.get("/scores", response_class=HTMLResponse)
    def scores() -> str:
        path = results / "experiments.json"
        data = json.loads(path.read_text(encoding="utf-8"))["experiments"] if path.exists() else []
        return shell("Scores", scores_page(data))

    return api
