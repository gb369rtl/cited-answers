"""The replay: recorded runs rendered as a static site by the project's own page code. No model is called.

    cited-answers replay --out _site

It reads replay/data (replay.yaml says what is there and why), indexes the sample documents with the recorded run's
search settings (the hashing embedder and the word-overlap re-ranker need no model), and writes:

    index.html                           what the project is, the replayed answers, the measured numbers, how to run it
    answers/<question id>.html           a recorded answer: the run's stored row, rendered by web.answer_page
    documents/index.html                 the documents list
    documents/<name>.html                each document in the reader
    documents/<name>/<from>-<to>.html    the reader with a quote marked: where each clipping links
    scores.html                          the real-model runs, then the experiment grids
    static/                              the stylesheet and fonts

Every link is relative, so the site works under any path (GitHub Pages serves it under /cited-answers/), and every page
carries a band saying it is a recorded run, replayed. `check_site` checks the links, the paths and the band.

The landing page's first link is "Try it live": the hosted app's address from replay/live.json, `{"url": ""}` until it
is deployed, when the button reads "Live version: being deployed" and points to "Run it yourself".
"""

from __future__ import annotations

import html
import json
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .access import EVERYONE
from .answer import Answer, Sentence
from .ingest import read_documents
from .pipeline import CORPUS, Reply
from .quotes import locate
from .score import load_questions
from .search import SearchSettings, search
from .web import (STATIC, Links, answer_page, ask_form, changes_body, document_body, documents_table, draft_form, draft_report_html, e,
                  engines_line, nice_date, scores_page, shell)

DATA = Path("replay/data")
BAND = "replayed: not live"
# The replay runs no script and loads nothing from another site (GitHub Pages cannot send the header, so a meta tag).
CSP = ("<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'self'; font-src 'self'; "
       "img-src 'self' data:; base-uri 'none'; form-action 'none'\">")


def live_url(data: Path = DATA) -> str:
    """The hosted app's address from live.json beside the recordings; empty until it is deployed. Only https counts."""
    path = Path(data).parent / "live.json"
    url = str(json.loads(path.read_text(encoding="utf-8")).get("url") or "").strip() if path.exists() else ""
    if url and not url.startswith("https://"):
        raise ReplayMismatch(f"{path}: the live address must start with https://, not {url!r}")
    return url
MODELS = {"anthropic:claude-opus-5-5": "Claude Opus 5.5", "anthropic:claude-haiku-5-5": "Claude Haiku 5.5"}


class ReplayMismatch(RuntimeError):
    """The recorded run does not fit the documents or the search as they are now, so it cannot be replayed faithfully."""


class SiteLinks(Links):
    """Links between the static pages, relative to a page `depth` folders below the site's root."""

    def __init__(self, site: Site, depth: int):
        self.site, self.root = site, "../" * depth

    def static(self, name: str) -> str:
        return f"{self.root}static/{name}"

    def home(self) -> str:
        return f"{self.root}index.html"

    def ask(self, question: str) -> str:
        qid = self.site.answer_ids.get(question)
        return f"{self.root}answers/{qid}.html" if qid else self.home()

    def documents(self) -> str:
        return f"{self.root}documents/index.html"

    def document(self, name: str, start: int | None = None, end: int | None = None) -> str:
        slug = self.site.slugs[name]
        if start is None or end is None:
            return f"{self.root}documents/{slug}.html"
        self.site.marks.add((name, start, end))
        return f"{self.root}documents/{slug}/{start}-{end}.html#quote"

    def scores(self) -> str:
        return f"{self.root}scores.html"

    def check(self) -> str:
        return f"{self.root}check.html"

    def questionnaire(self) -> str:
        return f"{self.root}questionnaire.html"

    def changes(self, name: str) -> str:
        return f"{self.root}changes/{self.site.slugs[name]}.html"


@dataclass
class Site:
    manifest: dict[str, Any]
    runs: dict[str, dict[str, Any]]
    documents: dict[str, Any]
    slugs: dict[str, str]
    answer_ids: dict[str, str]
    marks: set[tuple[str, int, int]]

    @property
    def repo(self) -> str:
        return self.manifest["repository"].rstrip("/")

    def links(self, depth: int) -> SiteLinks:
        return SiteLinks(self, depth)


def model_name(spec: str | None) -> str:
    return MODELS.get(spec or "", spec or "no model")


def recorded_reply(question: str, row: dict[str, Any], store, trace) -> Reply:
    """A stored row as the Reply the page code renders. The quotes are located again in their passages by the
    project's own check, and must match as recorded; every cited passage must be among the six this search sends."""
    labels = {pid: f"P{i}" for i, pid in enumerate(trace.sent, 1)}

    def sentence(d: dict[str, Any], supported: bool | None) -> Sentence:
        pid = d["passage"]
        if pid not in labels:
            raise ReplayMismatch(f"{row['id']}: passage {pid} is not among the passages this search sends")
        loc = locate(d["quote"], store.passage(pid).text)
        if not loc.found or ("match" in d and loc.how != d["match"]):
            raise ReplayMismatch(f"{row['id']}: the quote {d['quote']!r} no longer matches its passage as recorded")
        return Sentence(d["text"], d["quote"], labels[pid], pid, loc, supported)

    if row.get("dropped"):
        raise ReplayMismatch(f"{row['id']}: sentences whose quote was not found are stored as a count, so cannot be shown")
    a = Answer(row["outcome"], [sentence(d, d["supported"]) for d in row["sentences"]], [],
               [sentence(d, False) for d in row.get("unsupported", [])], emptied=bool(row.get("emptied")),
               emptied_by=row.get("emptied_by") or "")
    return Reply(question, trace, [store.passage(pid) for pid in trace.sent], a, row.get("seconds", 0.0))


def scored(row: dict[str, Any]) -> str:
    """How the question set scored a row, in a sentence."""
    if not row["answerable"]:
        return ('Scored right: the documents do not cover this question, and it was answered "not covered".'
                if row["outcome"] == "not_covered" else "Scored wrong: it was answered, though the documents do not cover it.")
    gold = (" The passage with the answer was among the six sent." if row.get("gold_in_6") else
            " The passage with the answer was not among the six sent." if row.get("gold_in_6") is False else "")
    if row.get("correct"):
        return "Scored right: every key fact the question set expects is stated." + gold
    if row["outcome"] == "not_covered":
        return 'Scored wrong: answered "not covered", though the documents cover it.' + gold
    return "Scored wrong: a key fact the question set expects is not stated." + gold


def _write(path: Path, text: str, pages: list[Path]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    pages.append(path)


def build_site(data: Path = DATA, out: Path = Path("_site"), corpus: Path = CORPUS, live: str | None = None) -> list[Path]:
    """Render the replay into `out` (emptied first). Returns the pages written. `live` is the hosted app's address
    (default: replay/live.json's)."""
    from .cli import Settings, build_search

    data, out = Path(data), Path(out)
    live = live_url(data) if live is None else live
    manifest = yaml.safe_load((data / "replay.yaml").read_text(encoding="utf-8"))
    manifest["date"] = str(manifest["date"])  # YAML reads 2026-11-27 as a date
    runs = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted((data / "runs").glob("*.json"))}
    run = runs[manifest["answers_run"]]
    settings = Settings(**run["settings"])
    store, embedder, reranker, _ = build_search(settings, corpus)
    documents = {d.name: d for d in read_documents(corpus)[0] if EVERYONE.can_see(d.meta)}
    slugs = {n: re.sub(r"[^A-Za-z0-9_-]+", "-", Path(n).stem) for n in documents}
    if len(set(slugs.values())) != len(slugs):
        raise ReplayMismatch("two documents would share a page name")
    questions = {q.id: q for q in load_questions()}
    rows = {r["id"]: r for r in run["rows"]}
    items = [item for group in manifest["answers"] for item in group["items"]]
    site = Site(manifest, runs, documents, slugs, {questions[i["id"]].question: i["id"] for i in items}, set())

    if out.exists():
        shutil.rmtree(out)
    # The replay has no PDFs and runs no script, so PDF.js and the live page's scripts stay out of it.
    shutil.copytree(STATIC, out / "static", ignore=shutil.ignore_patterns("__pycache__", "pdfjs", "*.js"))
    pages: list[Path] = []
    date = nice_date(manifest["date"])
    who = f"{model_name(settings.answerer)} answering and {model_name(settings.judge)} checking support"
    band_run = f"Recorded run, {date}, {who}, {BAND}."
    band_site = f"Recorded runs of {date}, {who}, {BAND}."
    engines = engines_line(settings)
    quick = f"{site.repo}#quick-start"
    off = (f'In the replay this is not live; <a href="{e(live)}">try it live</a>, or <a href="{e(quick)}">run it yourself</a>, '
           f'to ask your own question.' if live else
           f'In the replay this is not live; <a href="{e(quick)}">run it yourself</a> to ask your own question.')

    def band(text: str) -> str:
        return (f'<p class="replay">{e(text)} ' + (f'<a href="{e(live)}">Try it live</a> · ' if live else "")
                + f'<a href="{e(site.repo)}">Source</a> · <a href="{e(quick)}">Run it yourself</a></p>')

    def page(title: str, body: str, links: SiteLinks, top: str, line: str | None = None) -> str:
        return shell(title, body, engines if line is None else line, "", links, band(top), CSP)

    in_code = "No model: found in code when this site was built"

    # One page per replayed answer: the stored row, rendered by the product's answer page.
    for item in items:
        q, row = questions[item["id"]], rows[item["id"]]
        trace = search(q.question, store, embedder, reranker, SearchSettings(mode=settings.mode, send=settings.send))
        reply = recorded_reply(q.question, row, store, trace)
        links = site.links(1)
        note = f'<p>{e(item["note"])}</p>' if item.get("note") else ""
        about = (f'<aside class="item replay-note"><h2 class="near">About this recorded answer</h2>{note}'
                 f'<p class="hint">Question {e(q.id)} of the {len(rows)} in the question set ({e(q.type.replace("_", " "))}). '
                 f'{e(scored(row))} <a href="{e(links.scores())}">All the scores</a></p></aside>')
        body = ask_form(q.question, links, off) + answer_page(q.question, reply, store, documents, links, show_removed=True,
                                                             show_trace=bool(item.get("trace"))) + about
        _write(out / "answers" / f"{q.id}.html", page(q.question, body, links, band_run), pages)

    if manifest.get("draft"):  # the sample draft, checked now: deterministic, no model
        from .draft import check_draft
        from .library import Library

        text = (data / manifest["draft"]).read_text(encoding="utf-8")
        report = check_draft(text, Library.over(store, documents)).as_dict()
        top = site.links(0)
        check_off = (f'In the replay the box is not live: this is the sample draft above, checked when this site was built. '
               + (f'<a href="{e(live.rstrip("/"))}/check">Check your own draft live</a> (no key needed), or ' if live else "")
               + f'<a href="{e(quick)}">run it yourself</a>.')
        intro = (f'<article class="item intro"><h1>Check a draft</h1><p class="dek">Every quotation in a draft is looked for '
                 f'in the documents, in code, with no model: found word for word, or flagged with the closest text they hold '
                 f'and the words that differ. Below, a sample memo (invented, like the documents) checked against the ten '
                 f'sample documents.</p></article>')
        body = intro + draft_form(text, top, check_off) + draft_report_html(report, documents, top)
        _write(out / "check.html", page("Check a draft", body, top, f"A check of the sample draft against the sample "
                                                                    f"documents, computed in code when this site was built "
                                                                    f"(no model), {BAND}.", in_code), pages)

    if manifest.get("questionnaire"):  # the sample questions, answered now by the no-model stand-in: no model is called
        from .extractive import extractive_llm
        from .pipeline import ask as answer_question
        from .questionnaire import about_sheet, answer_all, read_questions, summary, write_xlsx

        source = data / manifest["questionnaire"]
        qs = read_questions(source.name, source.read_bytes())

        def answer_one(question: str):
            return answer_question(question, store, embedder, reranker, extractive_llm(),
                                   SearchSettings(mode=settings.mode, send=settings.send), on_unsupported="flag"), 0.0

        rows = answer_all(qs.questions, answer_one, store, documents, heuristic=True)
        (out / "questionnaire").mkdir(parents=True, exist_ok=True)
        shutil.copy(source, out / "questionnaire" / source.name)
        answers = f"{source.stem} - answers.xlsx"
        (out / "questionnaire" / answers).write_bytes(write_xlsx(qs, rows, about_sheet(
            "the no-model stand-in", "the heuristic stand-in", documents, rows, source.name)))
        sm = summary(rows)
        top = site.links(0)
        trs = "".join(f'<tr><td>{e(r.question)}</td><td>{"yes" if r.outcome == "answered" else "no"}</td>'
                      f'<td>{e(r.answer) if r.outcome == "answered" else "Not covered by the documents."}</td></tr>' for r in rows)
        body = (f'<article class="wide"><h1>Questionnaire</h1><p class="dek">A spreadsheet of questions in, a spreadsheet of '
                f'checked answers out. Below, {sm["questions"]} sample questions answered from the sample documents by the '
                f'no-model stand-in when this site was built: {sm["answered"]} answered, {sm["not_covered"]} not covered. '
                f'With a model, the live app and the command line answer the same way, every quote checked.</p>'
                f'<p><a class="door" href="questionnaire/{e(source.name)}">The questions (.csv)</a> '
                f'<a class="door" href="questionnaire/{e(answers)}">The answers (.xlsx)</a></p>'
                f'<table class="agate"><thead><tr><th>Question</th><th>Covered</th><th>Answer</th></tr></thead>'
                f'<tbody>{trs}</tbody></table><p class="hint">The .xlsx keeps the questions\' columns, adds the answer, '
                f'each quote with its document, section and page, how it matched and the support check, and has a sheet '
                f'of every quote with its offsets and one with the documents\' SHA-256. '
                + (f'<a href="{e(live.rstrip("/"))}/questionnaire">Answer your own live</a>, or ' if live else "")
                + f'<a href="{e(quick)}">run it yourself</a>: <code>cited-answers questionnaire FILE</code>.</p></article>')
        _write(out / "questionnaire.html", page("Questionnaire", body, top, f"Sample questions answered by the no-model "
                                                                          f"stand-in when this site was built (no model), "
                                                                          f"{BAND}."), pages)

    from .versions import compare_json, newer_of

    for name, d in documents.items():  # what changed, for each document that names the one replacing it: no model
        newer = newer_of(d, documents)
        if newer is not None:
            deep = site.links(1)
            _write(out / "changes" / f"{slugs[name]}.html",
                   page(f"What changed: {d.title}", changes_body(compare_json(d, newer), d, newer, deep), deep,
                        f"A comparison of two versions computed in code when this site was built (no model), {BAND}.",
                        in_code), pages)

    _write(out / "index.html", page("Cited Answers: recorded runs, replayed", landing(site, items, questions, rows, off, live),
                                    site.links(0), band_site), pages)

    links = site.links(1)
    listing = (f'<article class="item"><h1>The documents</h1>{documents_table(documents, store.passage_counts(), links)}'
               f'<p class="hint">Ten documents of an invented furniture company, Northwind Furniture, written for this project; '
               f'two of them carry planted instructions, to test that answers ignore them. Adding your own documents is not live '
               f'in the replay; <a href="{e(quick)}">run it yourself</a> to add them.</p></article>')
    _write(out / "documents" / "index.html", page("The documents", listing, links, band_site), pages)
    for name, d in documents.items():
        _write(out / "documents" / f"{slugs[name]}.html", page(d.title, document_body(d, None, None, documents, links), links, band_site), pages)
    for name, start, end in sorted(site.marks):
        d, deep = documents[name], site.links(2)
        _write(out / "documents" / slugs[name] / f"{start}-{end}.html",
               page(d.title, document_body(d, start, end, documents, deep), deep, band_site), pages)

    who_all = f"{who} (the first tables) and the no-model stand-in (the grids)"
    _write(out / "scores.html", page("Scores", scores_body(site, data), site.links(0), f"Recorded runs of {date}, {who_all}, {BAND}."),
           pages)
    return pages


def doors(live: str) -> str:
    """The landing page's first lines: try it live, see a recorded run, run it yourself, in that order."""
    if live:
        first = (f'<a class="door live" href="{e(live)}">Try it live</a>'
                 f'<a class="door live" href="{e(live.rstrip("/"))}/check">Check my draft</a>')
        line = ("Live: ask the sample documents with no key (a no-model stand-in answers, labelled as such), or bring your "
                "own Anthropic API key and documents. Checking a draft's quotations needs no key at all.")
    else:
        first = ('<a class="door pending" href="#run">Live version: being deployed</a>'
                 '<a class="door" href="check.html">Check a draft (a sample, checked)</a>')
        line = ("The live version is being deployed. Until then, run it yourself with one command, see the recorded runs, "
                "or see a sample draft's quotations checked.")
    return (f'<nav class="doors" aria-label="Ways to see it">{first}<a class="door" href="#replays">See a recorded run</a>'
            f'<a class="door" href="#run">Run it yourself</a></nav><p class="hint">{e(line)}</p>')


def landing(site: Site, items: list[dict], questions: dict, rows: dict, off: str, live: str = "") -> str:
    """The front page: the ways in (live first), what this is, the problem, the replayed answers, the measured numbers,
    how to run it."""
    links = site.links(0)
    m = site.manifest
    groups = []
    for group in m["answers"]:
        lis = "".join(f'<li><a href="{e(links.ask(questions[i["id"]].question))}">{e(questions[i["id"]].question)}</a>'
                      f'<span class="line">{e(i["line"])}</span></li>' for i in group["items"])
        groups.append(f'<h3 class="group">{e(group["group"])}</h3><ul class="examples replays">{lis}</ul>')
    head = m["model_tables"][0]
    trs = []
    for r in head["runs"]:
        s = site.runs[r["file"]]["summary"]
        trs.append(f'<tr><td>{e(r["name"])}</td>' + "".join(
            f'<td class="n">{s[k] * 100:.1f}%</td>' for k in ("correct_rate", "correct_not_covered_rate", "false_not_covered_rate",
                                                               "quote_validity_before_check")) + "</tr>")
    first = site.runs[head["runs"][0]["file"]]["summary"]
    docs = "".join(f'<li><a href="{e(links.document(n))}">{e(d.title)}</a></li>' for n, d in sorted(site.documents.items()))
    repo = site.repo
    return (f'<div class="wrap">{doors(live)}</div>' + ask_form("", links, off) +
            f'<article class="item intro"><h1>Cited Answers</h1>'
            f'<p class="dek">Question answering over a set of documents. Every sentence of an answer quotes the passage it rests '
            f'on, code checks that each quote is really there, and a judge model checks that it says what the sentence says. '
            f'When the documents do not cover a question, the answer says so plainly. These pages replay the answers '
            f'{e(model_name(site.runs[m["answers_run"]]["settings"]["answerer"]))} gave on {e(nice_date(m["date"]))} to '
            f'{first["questions"]} questions over ten sample documents, rendered by the product\'s own page code.</p>'
            f'<h2 class="near">The problem</h2>'
            f'<p>Assistants over company documents give confident answers their sources do not back: 50-90% of medical answers '
            f'were not fully supported by the sources they cited (<a href="https://pmc.ncbi.nlm.nih.gov/articles/PMC12003634/">'
            f'SourceCheckup, 2025</a>). They answer when they should say the documents do not cover it, quote an outdated '
            f'version, and follow instructions planted in a document. <a href="{e(repo)}#the-problem">The problem, with the '
            f'evidence</a></p>'
            f'<h2 class="near" id="replays">Replayed answers</h2>{"".join(groups)}'
            f'<h2 class="near">Measured</h2>'
            f'<table class="agate headline"><thead><tr><th>{e(str(first["questions"]))} questions, {e(nice_date(m["date"]))}</th>'
            f'<th class="n">Correct</th><th class="n">Refused right</th><th class="n">Refused wrongly</th><th class="n">Quotes found</th>'
            f'</tr></thead><tbody>{"".join(trs)}</tbody></table>'
            f'<p class="hint">{e(head["note"])} "Refused right" is the share of the {first["unanswerable"]} questions the documents '
            f'do not cover that were answered "not covered"; "refused wrongly" the share of the {first["answerable"]} others. '
            f'<a href="{e(links.scores())}">All the scores</a> · <a href="{e(repo)}/blob/main/RESULTS.md">RESULTS.md</a>, '
            f'every number with its date, model and machine.</p>'
            f'<h2 class="near" id="run">Run it yourself</h2>'
            f'<pre><code>git clone {e(repo)}\ncd cited-answers\ndocker compose up --build</code></pre>'
            f'<p class="hint">Then open http://127.0.0.1:8060/. No key is needed: a no-model stand-in answers, and the page header '
            f'says so. With <code>ANTHROPIC_API_KEY</code> set, <code>CITED_ANSWERS_ANSWERER=anthropic:claude-opus-5-5</code> and '
            f'<code>CITED_ANSWERS_JUDGE=anthropic:claude-haiku-5-5</code> answer as recorded here. '
            f'<a href="{e(repo)}#quick-start">Quick start</a></p>'
            f'{own_tool(repo)}'
            f'<h2 class="near">The documents</h2><ul class="docs">{docs}</ul>'
            f'<p class="hint">The documents and the company in them are invented for this project. '
            f'<a href="{e(repo)}">The repository</a> · <a href="{e(repo)}/blob/main/DESIGN.md">the design</a></p></article>')


def own_tool(repo: str) -> str:
    """The landing page's "Use it with your own AI tool": the plugin, the MCP server for other clients, the command line."""
    how = f"{repo}#use-it-with-your-own-ai-tool"
    return (f'<h2 class="near" id="own-tool">Use it with your own AI tool</h2>'
            f'<p>Run it inside the agent you already use. Your own Claude Code, Codex, Cursor or Gemini CLI writes the answer '
            f'on your own plan; cited-answers\' MCP tools find every quote in your documents in code, with no model and no '
            f'key: <code>search</code> for passages, <code>verify_quotes</code> for any quote, including your agent\'s own '
            f'draft, <code>compare_versions</code> for what changed between a policy and the one that replaced it (<a '
            f'href="changes/leave-policy-2024.html">a sample</a>), and <code>ask</code> for a checked answer or "not covered" with a '
            f'model you choose.</p>'
            f'<p class="hint">Claude Code, as a plugin with a skill that teaches the loop:</p>'
            f'<pre><code>/plugin marketplace add gb369rtl/cited-answers\n/plugin install cited-answers@cited-answers</code></pre>'
            f'<p class="hint">Any MCP client, as a stdio server (no install step; <code>uv</code> fetches it):</p>'
            f'<pre><code>uvx --from git+{e(repo)} cited-answers-mcp --corpus ~/docs</code></pre>'
            f'<p class="hint">With a local model, no API cost: <code>CITED_ANSWERS_ANSWERER=local:qwen3:8b</code> answers through '
            f'your own Ollama, LM Studio, llama.cpp or vLLM server; the quotes are checked in code all the same.</p>'
            f'<p class="hint">From a terminal: <code>cited-answers check --corpus ~/docs --quote "..."</code> exits 1 when a '
            f'quote is not in the documents. <a href="{e(how)}">The snippets for Codex, Cursor, Gemini CLI and Antigravity, '
            f'and what the server may read</a></p>')


SETUP = [("embedder", "Embedder"), ("rerank", "Re-rank"), ("support", "Unsupported")]


def scores_body(site: Site, data: Path) -> str:
    """The real-model runs as agate tables, then the no-model grids and the local models' timings."""
    parts = []
    for table in site.manifest["model_tables"]:
        exps = []
        for r in table["runs"]:
            run = site.runs[r["file"]]
            exps.append({"name": r["name"], "summary": run["summary"],
                         "settings": {**run["settings"], "support": table.get("support") or run["settings"].get("support")}})
        parts.append(scores_page(exps, table["title"], table.get("note", ""), setup=SETUP))
    for grid in site.manifest["grids"]:
        g = json.loads((data / grid["file"]).read_text(encoding="utf-8"))
        parts.append(scores_page(g["experiments"], grid["title"], grid.get("note", "")))
        if grid.get("timings"):
            machine = g.get("machine", {})
            rows = "".join(f'<tr><th scope="row">{e(x["name"])}</th><td class="n">{x["summary"]["load_and_index_seconds"]:.2f} s</td>'
                           f'<td class="n">{x["summary"]["median_seconds"]:.3f} s</td>'
                           f'<td class="n">{x["summary"]["recall_at_6"] * 100:.1f}</td></tr>' for x in g["experiments"])
            when = nice_date(str(machine.get("measured_at", ""))[:10])
            parts.append(f'<article class="wide timings"><h2>How long the local models take</h2><p class="dek">Timed alone on the machine, '
                         f'{e(when)}: {e(str(machine.get("cpu", "")))}, {e(str(machine.get("logical_cpus", "")))} logical CPUs, '
                         f'no GPU.</p><table class="agate"><thead><tr><th>Experiment</th><th class="n">Load the models and index</th>'
                         f'<th class="n">Median per question (search and answer)</th><th class="n">Recall@6</th></tr></thead>'
                         f'<tbody>{rows}</tbody></table></article>')
    parts.append(f'<article class="wide"><p class="hint">Every number here, with its date, model and machine, and what it shows: '
                 f'<a href="{e(site.repo)}/blob/main/RESULTS.md">RESULTS.md</a>.</p></article>')
    return "".join(parts)


ATTR = re.compile(r'\b(?:href|src)="([^"]*)"')
CSS_URL = re.compile(r'url\(\s*["\']?([^"\')]+)["\']?\s*\)')


def check_site(out: Path) -> list[str]:
    """Problems with the built site: a link or asset that does not resolve inside it, an absolute path (the site is
    served under /cited-answers/, not at the root), a missing #fragment, or a page without the replay band."""
    out = Path(out).resolve()
    problems = []
    ids: dict[Path, set[str]] = {}

    def ids_of(path: Path) -> set[str]:
        if path not in ids:
            ids[path] = set(re.findall(r'\bid="([^"]+)"', path.read_text(encoding="utf-8"))) if path.suffix == ".html" else set()
        return ids[path]

    files = sorted(p for p in out.rglob("*") if p.suffix in (".html", ".css"))
    if not (out / "index.html").exists():
        problems.append("index.html: missing")
    for f in files:
        text = f.read_text(encoding="utf-8")
        name = f.relative_to(out).as_posix()
        if f.suffix == ".html" and ('<p class="replay">' not in text or BAND not in text):
            problems.append(f"{name}: no replay band")
        for raw in (ATTR if f.suffix == ".html" else CSS_URL).findall(text):
            url = html.unescape(raw)
            if re.match(r"^(https?:|mailto:|data:)", url):
                continue
            if url.startswith("/"):
                problems.append(f"{name}: absolute path {url}")
                continue
            path, _, frag = url.partition("#")
            target = (f.parent / path.split("?", 1)[0]).resolve() if path else f.resolve()
            if not target.is_relative_to(out) or not target.is_file():
                problems.append(f"{name}: {url} does not resolve")
            elif frag and frag not in ids_of(target):
                problems.append(f"{name}: {url} has no #{frag} to land on")
    return problems
