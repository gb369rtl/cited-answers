"""cited-answers: index, ask, score the question set, gate a change, run the experiments, serve the pages.

    cited-answers ask "How long must passwords be?" [--corpus FOLDER] [--json]
    cited-answers search "passwords" [--corpus FOLDER] [--limit 6] [--json]     passages, no model
    cited-answers check --quote "..." [--quote "..."] [--corpus FOLDER] [--json]  quotes found in the documents, no model
    cited-answers check DRAFT.md [--corpus FOLDER] [--json]   every quotation in a draft found or flagged, no model
    cited-answers questionnaire QUESTIONS.xlsx [--corpus FOLDER] [--out ANSWERS.xlsx] [--cap 1.00]
    cited-answers changes OLD.md [--to NEW.md] [--corpus FOLDER] [--json]   what changed between two versions, no model
    cited-answers verify RECEIPT.json --docs FOLDER     re-check an answer's or a check's receipt against the documents
    cited-answers mcp [--corpus FOLDER]     the MCP server over stdio (also the cited-answers-mcp command)
    cited-answers score [--out results/run.json] [settings]
    cited-answers gate --baseline results/baseline.json --current results/run.json
    cited-answers experiments [--out results/experiments.json]
    cited-answers serve [--port 8060] [--host 0.0.0.0] [--corpus FOLDER] [--uploads] [--groups-header X-Forwarded-Groups]
    PUBLIC_MODE=1 cited-answers serve       the hosted app: visitors' own documents and keys, sessions and limits (live.py)
    cited-answers replay [--out _site]      the recorded runs in replay/data as static pages; no model is called

Settings: --embedder hashing|openai:MODEL|gemini:MODEL|openrouter:MODEL|local:MODEL,
--rerank none|overlap|local:MODEL, --answerer extractive|PROVIDER:MODEL (default extractive,
the no-model stand-in), --judge PROVIDER:MODEL (default: the heuristic), --support drop|flag (what
happens to a sentence the judge rejects; default drop with a judge model, flag with the heuristic),
--mode hybrid|meaning|words,
--size TOKENS, --send N, --store memory|postgres (with --dsn). Each setting can also come from the
environment as CITED_ANSWERS_<NAME> (CITED_ANSWERS_ANSWERER, ...). Keys come from the environment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .pipeline import CORPUS, ask, index
from .search import CrossEncoderRerank, NoRerank, OverlapRerank, SearchSettings

CACHE = Path("data/answer-cache.json")


@dataclass
class Settings:
    embedder: str = "hashing"
    rerank: str = "overlap"
    answerer: str = "extractive"
    judge: str | None = None
    support: str = ""  # drop | flag; empty means drop with a judge model, flag with the heuristic stand-in
    mode: str = "hybrid"
    size: int = 350
    send: int = 6
    store: str = "memory"
    dsn: str = ""

    def __post_init__(self) -> None:
        if self.support not in ("", "drop", "flag"):
            raise ValueError(f"support must be drop or flag, not {self.support!r}")

    @property
    def support_mode(self) -> str:
        """What happens to a sentence the support check rejects. The heuristic is a stand-in, so it only flags."""
        return self.support or ("drop" if self.judge else "flag")

    def public(self) -> dict[str, Any]:
        """The settings as written into results: a password in the DSN is masked, the support mode is the one in effect."""
        import re

        return {**asdict(self), "support": self.support_mode, "dsn": re.sub(r"(://[^:/@]+:)[^@]*@", r"\1***@", self.dsn)}

    @property
    def label(self) -> str:
        return f"{self.mode} · {self.size} tokens · rerank {self.rerank} · top {self.send} · {self.embedder} · {self.answerer}"


def search_parts(s: Settings, offline: bool = False):
    """An empty index and the search's engines: store, embedder, re-ranker.
    `offline`: a local embedding model must already be in models/ (the hosted image carries it); nothing is downloaded."""
    from .embed import make_embedder
    from .store import MemoryStore, PgStore

    embedder = make_embedder(s.embedder, offline=offline)
    store = PgStore(s.dsn, embedder.dims) if s.store == "postgres" else MemoryStore()
    reranker = {"none": NoRerank(), "overlap": OverlapRerank()}.get(s.rerank) or CrossEncoderRerank(s.rerank.split(":", 1)[1])
    return store, embedder, reranker


def build_search(s: Settings, corpus: Path = CORPUS, offline: bool = False):
    """The index and the search, with no model for answering or judging: store, embedder, re-ranker, index report."""
    store, embedder, reranker = search_parts(s, offline)
    report = index(corpus, store, embedder, s.size)
    return store, embedder, reranker, report


def build(s: Settings, corpus: Path = CORPUS):
    store, embedder, reranker, report = build_search(s, corpus)
    if s.answerer == "extractive":
        from .extractive import extractive_llm

        llm = extractive_llm()
    else:
        from .llm import make_llm

        llm = make_llm(s.answerer)
    judge = None
    if s.judge:
        from .llm import make_llm

        judge = make_llm(s.judge)
    return store, embedder, reranker, llm, judge, report


class CachedLLM:
    """Answers and verdicts cached by a hash of everything sent: unchanged inputs give the same answer, for free."""

    def __init__(self, llm, cache: dict[str, Any]):
        self.llm, self.cache = llm, cache
        self.spec = llm.spec

    def complete(self, **kw):
        from .llm import AssistantMessage, Response, Usage

        key = hashlib.sha256(json.dumps([self.llm.spec, kw.get("system"), [getattr(m, "text", "") for m in kw.get("messages", [])]]).encode()).hexdigest()
        if key in self.cache:
            c = self.cache[key]
            return Response(AssistantMessage(c["text"]), c["stop"], Usage(cost_usd=0.0, cost_source="cached"), "cache", self.llm.model, 0.0)
        r = self.llm.complete(**kw)
        if r.stop in ("end", "refusal", "max_tokens"):
            self.cache[key] = {"text": r.message.text, "stop": r.stop}
        return r


def run_set(s: Settings, use_cache: bool = True) -> dict[str, Any]:
    from .score import aggregate, gold_spans, load_questions, score_one

    t0 = time.perf_counter()
    store, embedder, reranker, llm, judge, report = build(s)
    build_seconds = time.perf_counter() - t0
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if use_cache and CACHE.exists() else {}
    if s.answerer != "extractive":
        llm = CachedLLM(llm, cache)
        judge = CachedLLM(judge, cache) if judge else None
    questions = load_questions()
    spans = gold_spans(questions, CORPUS)
    rows = []
    for q in questions:
        reply = ask(q.question, store, embedder, reranker, llm, SearchSettings(mode=s.mode, send=s.send), judge=judge,
                    on_unsupported=s.support_mode)
        rows.append(score_one(q, reply, spans[q.id], store))
    if use_cache and cache:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache), encoding="utf-8")
    summary = aggregate(rows)
    summary["support_judge"] = s.judge or "heuristic (no judge model)"
    summary["support_mode"] = s.support_mode
    summary["load_and_index_seconds"] = round(build_seconds, 2)
    return {"settings": s.public(), "label": s.label, "index": {"documents": report.documents, "passages": report.passages,
                                                               "not_indexed": report.not_indexed}, "summary": summary, "rows": rows}


def library_command(args, s: Settings) -> int:
    """ask, search and check over a folder (library.py): text for a person, or --json."""
    from .access import Viewer, parse_groups
    from .library import open_library

    lib = open_library(s, args.corpus)
    for name, why in lib.not_indexed:
        print(f"not indexed: {name}: {why}", file=sys.stderr)
    if not lib.documents:
        print(f"No documents could be read in {args.corpus}.", file=sys.stderr)
        return 2
    emit = (lambda data: print(json.dumps(data, indent=1, ensure_ascii=False))) if args.json else None
    if args.command == "changes":
        return changes_command(args, lib, emit)
    if args.command == "search":
        passages = lib.search(args.query, args.limit)
        if emit:
            emit({"query": args.query, "passages": passages})
        for p in [] if emit else passages:
            page = f", page {p['page']}" if p.get("page") else ""
            print(f"{p['passage_id']}  {p['section']}{page}\n    {p['text'][:300]}{'…' if len(p['text']) > 300 else ''}")
        return 0
    if args.command == "check" and args.draft:
        return check_draft_command(args, lib, emit)
    if args.command == "check":
        if not args.quote:
            print("Give a draft to check, or one or more --quote to look for.", file=sys.stderr)
            return 2
        checked = [lib.check(q) for q in args.quote]
        found = sum(c["found"] for c in checked)
        if emit:
            emit({"checked": checked, "found": found, "not_found": len(checked) - found})
        for c in [] if emit else checked:
            print(f"“{c['quote']}”\n    {c['verdict']}" + (f": {c['title']} › {c['section'].split(' > ', 1)[-1]}"
                                                         + (f", page {c['page']}" if c.get("page") else "") if c["found"] else ""))
            if not c["found"] and c.get("closest"):
                print(f"    closest ({c['similarity']:.0f}%), in {c['closest']['title']}: “{c['closest']['text']}”")
        return 0 if found == len(checked) else 1
    from .mcp_server import answer_models

    try:
        llm, judge, answered_by, judged_by = answer_models(s)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    r = lib.answer(args.question, llm, judge, s.support_mode, viewer=Viewer(parse_groups([args.groups])))
    if args.receipt:
        from .receipt import answer_receipt

        write_receipt(args.receipt, answer_receipt(r, lib.store, lib.documents, answered_by, judged_by))
    if emit:
        emit(lib.reply_json(r, answered_by, judged_by))
        return 0
    if r.answer.outcome != "answered":
        print(f"The documents do not cover this. ({r.answer.outcome})")
    for sent in r.answer.sentences:
        p_ = lib.store.passage(sent.passage_id)
        print(f"{sent.text}\n    “{sent.quote}” — {p_.section} [{sent.located.how} match{'' if sent.supported is not False else ', not supported'}]")
    for why, removed in (("its quote was not found", r.answer.dropped), ("its quote does not support it", r.answer.unsupported)):
        for sent in removed:
            print(f"Removed ({why}): {sent.text}")
    return 0


def questionnaire_command(args, s: Settings) -> int:
    """cited-answers questionnaire QUESTIONS: estimate, then answer every row, then write the spreadsheet."""
    from .library import open_library
    from .mcp_server import answer_models
    from .questionnaire import (Counted, QuestionnaireError, about_sheet, answer_all, question_bound, read_questions,
                                summary, write_csv, write_xlsx)

    try:
        q = read_questions(args.questions.name, args.questions.read_bytes())
    except (OSError, QuestionnaireError) as exc:
        print(f"Could not read the questions: {exc}", file=sys.stderr)
        return 2
    try:
        llm, judge, answered_by, judged_by = answer_models(s)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    lib = open_library(s, args.corpus)
    if not lib.documents:
        print(f"No documents could be read in {args.corpus}.", file=sys.stderr)
        return 2
    llm, judge = Counted(llm), (Counted(judge) if judge else None)
    chars = sum(len(p.text) for p in lib.store.passages.values()) / max(len(lib.store.passages), 1)
    bound = question_bound(llm, judge, chars)
    n = len(q.rows)
    print(f"{n} questions from the column \u201c{q.columns[q.question_col]}\u201d of {args.questions.name}"
          f"{f' ({q.skipped_blank} blank rows skipped)' if q.skipped_blank else ''}, answered by {answered_by}.", flush=True)
    local = all(m is None or m.provider in ("local", "scripted") for m in (llm, judge)) and llm.provider == "local"
    if local:
        print("Cost: local model, no API cost; the dollar cap does not apply.", flush=True)
    elif bound is None:
        print("Cost: unknown (a model without a price); the dollar cap cannot apply.", flush=True)
    else:
        print(f"Estimated cost: about ${n * bound[0]:.4f}, at most ${n * bound[1]:.4f}. Cap: ${args.cap:.2f}.", flush=True)
    if not args.yes and sys.stdin.isatty() and input("Answer them? [y/N] ").strip().lower() not in ("y", "yes"):
        return 1

    def spent() -> float | None:
        costs = [m.cost for m in (llm, judge) if m is not None]
        return None if any(c is None for c in costs) else sum(costs)

    def stop() -> str | None:
        so_far = spent()
        if bound is not None and so_far is not None and so_far + bound[1] > args.cap:
            return f"stopped: the next question could take the run past the cap of ${args.cap:.2f} (${so_far:.4f} spent)"
        return None

    def answer_one(question: str):
        before = spent()
        reply = lib.answer(question, llm, judge, s.support_mode)
        after = spent()
        return reply, (after - before) if before is not None and after is not None else None

    def progress(i: int, total: int, row) -> None:
        print(f"  {i}/{total} {'answered' if row.outcome == 'answered' else row.error or 'not covered'}: {row.question[:70]}",
              file=sys.stderr)

    rows = answer_all(q.questions, answer_one, lib.store, lib.documents, progress, stop, heuristic=judge is None)
    out = args.out or args.questions.with_name(f"{args.questions.stem} - answers.xlsx")
    if out.suffix.lower() == ".csv":
        out.write_bytes(write_csv(q, rows))
    else:
        out.write_bytes(write_xlsx(q, rows, about_sheet(answered_by, judged_by, lib.documents, rows, args.questions.name)))
    sm = summary(rows)
    cost = ("local model, no API cost" if local else f"${sm['cost_usd']:.4f}" if sm["cost_usd"] is not None else "unknown")
    print(f"{sm['answered']} answered, {sm['not_covered']} not covered, {sm['not_answered']} not answered; "
          f"{sm['quotes']} quotes, every one found in its passage; cost {cost}. Written to {out}")
    return 0


def changes_command(args, lib, emit) -> int:
    """cited-answers changes OLD [--to NEW]: the two versions' own sentences, side by side."""
    from .versions import compare_json

    old = lib.documents.get(args.document)
    new = lib.documents.get(args.to or (old.meta.superseded_by if old else "") or "")
    if old is None or new is None:
        named = sorted(n for n, d in lib.documents.items() if d.meta.superseded_by)
        print(f"No such pair: give a document that names its replacement in superseded_by ({', '.join(named) or 'none here'}), "
              f"or --to the newer one.", file=sys.stderr)
        return 2
    data = compare_json(old, new)
    if emit:
        emit(data)
        return 0
    print(f"From {old.title} ({old.name}) to {new.title} ({new.name}): {len(data['changes'])} changes, "
          f"{data['unchanged_sentences']} sentences the same. No model was used.")
    for c in data["changes"]:
        print(f"\n[{c['kind']}] {c['section']}")
        for p in c["old"]:
            print(f"  - {p['text']}")
        for p in c["new"]:
            print(f"  + {p['text']}")
    return 0


def write_receipt(path: Path, r: dict) -> None:
    from .receipt import receipt_html

    text = receipt_html(r) if path.suffix.lower() in (".html", ".htm") else json.dumps(r, ensure_ascii=False, indent=1)
    path.write_text(text, encoding="utf-8")
    print(f"Receipt written to {path}; re-check it with: cited-answers verify {path} --docs FOLDER", file=sys.stderr)


def verify_command(args) -> int:
    """cited-answers verify RECEIPT --docs FOLDER: 0 verified (or verified with changes), 1 failed, 2 unreadable."""
    from .receipt import load_receipt, verify_receipt

    try:
        r = load_receipt(args.receipt)
    except (OSError, ValueError) as exc:
        print(f"Could not read the receipt: {exc}", file=sys.stderr)
        return 2
    if not args.docs.is_dir():
        print(f"No folder at {args.docs}", file=sys.stderr)
        return 2
    out = verify_receipt(r, args.docs)
    if args.json:
        print(json.dumps(out, indent=1, ensure_ascii=False))
    else:
        what = r.get("question") or f"a draft check of {r.get('draft_characters', '?')} characters"
        print(f"{out['verdict'].upper()}: {what} (receipt made {r['made_at']}"
              f"{'' if out['receipt_intact'] else '; the receipt was edited after it was made'})")
        for d in out["documents"]:
            print(f"  {d['document']}: {d['verdict']}")
        for q in out["quotes"]:
            print(f"  “{q['quote'][:90]}”: {q['verdict']}")
        print(f"  Not re-checked: {out['not_rechecked']}")
    return 1 if out["verdict"] == "failed" else 0


def check_draft_command(args, lib, emit) -> int:
    """cited-answers check DRAFT: every quotation found or flagged. Exit 1 if anything is flagged, 2 if it cannot be read."""
    from .draft import check_draft, draft_text, word_diff

    try:
        text = sys.stdin.read() if args.draft == "-" else draft_text(args.draft, Path(args.draft).read_bytes())
    except (OSError, ValueError) as exc:
        print(f"Could not read the draft: {exc}", file=sys.stderr)
        return 2
    report = check_draft(text, lib)
    data = report.as_dict()
    if args.receipt:
        from .receipt import draft_receipt

        write_receipt(args.receipt, draft_receipt(text, data, lib.documents))
    if emit:
        emit(data)
        return 1 if report.flagged else 0
    sm = data["summary"]
    print(f"{sm['quotations']} quotations and {sm['cited_sentences']} cited sentences checked against "
          f"{data['documents_checked']} documents, in code (no model): {sm['found']} found word for word, "
          f"{sm['flagged']} flagged, {sm['skipped_short']} short phrases not checked.")

    def place(c: dict) -> str:
        page = f", page {c['page']}" if c.get("page") else ""
        return f"{c.get('title') or c.get('document')} › {(c.get('section') or '').split(' > ', 1)[-1]}{page}"

    for heading, items in (("FLAGGED", [i for i in data["items"] if i["flagged"]]), ("FOUND", [i for i in data["items"] if not i["flagged"]])):
        if items:
            print(f"\n{heading}")
        for i in items:
            print(f"line {i['line']:<4} {i['status'].replace('_', ' ')}: “{i['text'][:160]}”\n           {i['verdict']}")
            c = i.get("check") or {}
            if c.get("found") and c.get("document"):
                print(f"           {place(c)}")
            elif c.get("closest"):
                diff = " ".join(w if k == "same" else f"[-{w}-]" if k == "draft" else f"{{+{w}+}}"
                                for k, w in word_diff(c.get("quote") or i["text"], c["closest"]["text"]))
                print(f"           closest ({c['similarity']:.0f}%), {place(c['closest'])}:\n           {diff}")
    return 1 if report.flagged else 0


EXPERIMENTS = [
    ("baseline", {}),
    ("words only", {"mode": "words"}),
    ("meaning only", {"mode": "meaning"}),
    ("no re-rank", {"rerank": "none"}),
    ("passages of 200 tokens", {"size": 200}),
    ("passages of 600 tokens", {"size": 600}),
    ("top 3 sent", {"send": 3}),
    ("top 20 sent", {"send": 20}),
]


# Real local models (the `local` extra): the research's recommended embedder and re-ranker, and a light pair.
LOCAL_EXPERIMENTS = [
    ("stand-in baseline", {}),
    ("bge-small, hybrid, MiniLM re-rank", {"embedder": "local:BAAI/bge-small-en-v1.5", "rerank": "local:Xenova/ms-marco-MiniLM-L-6-v2"}),
    ("bge-small, meaning only, no re-rank", {"embedder": "local:BAAI/bge-small-en-v1.5", "mode": "meaning", "rerank": "none"}),
    ("bge-small, hybrid, no re-rank", {"embedder": "local:BAAI/bge-small-en-v1.5", "rerank": "none"}),
    ("Qwen3-0.6B, hybrid, bge-reranker-v2-m3", {"embedder": "local:Qwen/Qwen3-Embedding-0.6B-Q", "rerank": "local:BAAI/bge-reranker-v2-m3-int8"}),
    ("Qwen3-0.6B, meaning only, no re-rank", {"embedder": "local:Qwen/Qwen3-Embedding-0.6B-Q", "mode": "meaning", "rerank": "none"}),
    ("Qwen3-0.6B, hybrid, no re-rank", {"embedder": "local:Qwen/Qwen3-Embedding-0.6B-Q", "rerank": "none"}),
]


def by_type(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for r in rows:
        t = out.setdefault(r["type"], {"n": 0, "recall6": [], "correct": 0})
        t["n"] += 1
        if "recall6" in r:
            t["recall6"].append(r["recall6"])
        t["correct"] += bool(r.get("correct"))
    return {k: {"n": v["n"], "recall_at_6": round(sum(v["recall6"]) / len(v["recall6"]), 3) if v["recall6"] else None, "correct": v["correct"]}
            for k, v in out.items()}


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="cited-answers", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)

    helps = {"support": "what happens to a sentence the support check rejects: drop (removed) or flag (kept, marked); "
                        "default drop with a --judge model, flag with the heuristic"}

    def settings_args(sp):
        for f, default in asdict(Settings()).items():
            kind = type(default) if default is not None else str
            env = os.environ.get(f"CITED_ANSWERS_{f.upper()}")
            sp.add_argument(f"--{f}", type=kind, default=kind(env) if env else default,
                            choices=("", "drop", "flag") if f == "support" else None,
                            help=f"{helps[f] + '; ' if f in helps else ''}default {default!r}; or set CITED_ANSWERS_{f.upper()}")

    def corpus_arg(sp):
        sp.add_argument("--corpus", "--docs", type=Path, default=Path(os.environ.get("CITED_ANSWERS_CORPUS") or CORPUS),
                        help="the folder of documents, read recursively (or CITED_ANSWERS_CORPUS; default: the samples)")
        sp.add_argument("--json", action="store_true", help="print the result as JSON")

    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--groups", default="", help="answer as a user in these groups (comma-separated); default: no groups, "
                                                "so only documents open to everyone are searched")
    a.add_argument("--receipt", type=Path, help="also write a receipt of the answer (.json, or .html for a page holding it)")
    corpus_arg(a)
    settings_args(a)
    se = sub.add_parser("search", help="the passages a question finds, with their places; no model")
    se.add_argument("query")
    se.add_argument("--limit", type=int, default=6)
    corpus_arg(se)
    settings_args(se)
    ck = sub.add_parser("check", help="check every quotation in a draft, or given quotes, against the documents; no model")
    ck.add_argument("draft", nargs="?", help="a draft (.txt, .md, .html, .pdf or .docx; - for standard input): every quotation in "
                                             "it is looked for, and [document, p. N] citations are checked")
    ck.add_argument("--quote", action="append", default=[], help="a quote to look for (repeatable)")
    ck.add_argument("--receipt", type=Path, help="with a draft: also write a receipt of the check (.json or .html)")
    corpus_arg(ck)
    settings_args(ck)
    qn = sub.add_parser("questionnaire", help="a CSV or XLSX of questions in, a spreadsheet of checked answers out")
    qn.add_argument("questions", type=Path, help="the questions: .csv or .xlsx (the column headed Question, or the first "
                                                 "column of text)")
    qn.add_argument("--out", type=Path, help="where to write the answers (.xlsx or .csv; default: beside the questions, "
                                             "named '<name> - answers.xlsx')")
    qn.add_argument("--cap", type=float, default=1.00, help="stop before a question that could take the run past this "
                                                            "many US dollars (default 1.00; priced models only)")
    qn.add_argument("--yes", action="store_true", help="answer without asking after showing the estimate")
    corpus_arg(qn)
    settings_args(qn)
    cg = sub.add_parser("changes", help="what changed between two versions of a document; no model")
    cg.add_argument("document", help="the older version (by name in the folder)")
    cg.add_argument("--to", default="", help="the newer version (default: the one the document names in superseded_by)")
    corpus_arg(cg)
    settings_args(cg)
    vf = sub.add_parser("verify", help="re-check a receipt's quotes against a folder of the documents")
    vf.add_argument("receipt", type=Path, help="the receipt: .json, or the .html page holding it")
    vf.add_argument("--docs", type=Path, required=True, help="the folder holding the documents (read recursively)")
    vf.add_argument("--json", action="store_true")
    mc = sub.add_parser("mcp", help="the MCP server over stdio, for Claude Code, Codex, Cursor and other MCP clients")
    mc.add_argument("--corpus", type=Path, default=None, help="the folder to index at start (or CITED_ANSWERS_CORPUS)")
    mc.add_argument("--root", type=Path, action="append", default=[], help="another folder add_documents may read")
    sc = sub.add_parser("score")
    sc.add_argument("--out", type=Path, default=Path("results/run.json"))
    sc.add_argument("--no-cache", action="store_true",
                    help="ask the models afresh instead of reusing cached answers (for an A/A run that measures noise)")
    settings_args(sc)
    g = sub.add_parser("gate")
    g.add_argument("--baseline", type=Path, required=True)
    g.add_argument("--current", type=Path, required=True)
    g.add_argument("--summary", type=Path, help="also append the report here (GITHUB_STEP_SUMMARY)")
    e = sub.add_parser("experiments")
    e.add_argument("--out", type=Path, default=Path("results/experiments.json"))
    e.add_argument("--grid", choices=("standin", "local"), default="standin", help="local: real embedding and re-ranking models (the local extra)")
    settings_args(e)
    sv = sub.add_parser("serve")
    sv.add_argument("--port", type=int, default=8060)
    sv.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to listen on every interface (as in the container)")
    sv.add_argument("--corpus", type=Path, default=Path(os.environ.get("CITED_ANSWERS_CORPUS") or CORPUS),
                    help="the folder of .md, .txt and .pdf documents to answer from (or CITED_ANSWERS_CORPUS)")
    sv.add_argument("--uploads", action="store_true", default=os.environ.get("CITED_ANSWERS_UPLOADS") == "1",
                    help="let the Documents page add files to the corpus folder (or CITED_ANSWERS_UPLOADS=1); it also needs "
                         "CITED_ANSWERS_UPLOAD_TOKEN (at least 16 characters, given with each upload) or, with --groups-header, "
                         "CITED_ANSWERS_UPLOAD_GROUPS (comma-separated)")
    sv.add_argument("--groups-header", default=os.environ.get("CITED_ANSWERS_GROUPS_HEADER", ""),
                    help="read each user's groups from this request header, set by a single-sign-on proxy such as oauth2-proxy "
                         "(X-Forwarded-Groups); trust it only when the server is reachable through that proxy alone. "
                         "Off by default (or CITED_ANSWERS_GROUPS_HEADER)")
    sv.add_argument("--user-header", default=os.environ.get("CITED_ANSWERS_USER_HEADER", ""),
                    help="the header that names the user, shown in the page header (X-Forwarded-Email; or CITED_ANSWERS_USER_HEADER)")
    sv.add_argument("--public", action="store_true", default=os.environ.get("PUBLIC_MODE") == "1",
                    help="the hosted app (or PUBLIC_MODE=1): visitors bring their own documents and Anthropic API key, with "
                         "sessions, limits and hardening (live.py); the server's own keys are never used")
    settings_args(sv)
    rp = sub.add_parser("replay", help="render the recorded runs in replay/data as a static site; no model is called")
    rp.add_argument("--out", type=Path, default=Path("_site"))
    rp.add_argument("--data", type=Path, default=Path("replay/data"))
    args = p.parse_args(argv)
    if args.command == "replay":
        from .replay import build_site, check_site

        pages = build_site(args.data, args.out)
        problems = check_site(args.out)
        print(f"{len(pages)} pages in {args.out}")
        for line in problems:
            print(line, file=sys.stderr)
        return 1 if problems else 0
    if args.command == "mcp":
        from .mcp_server import main as mcp_main

        return mcp_main((["--corpus", str(args.corpus)] if args.corpus else []) + [x for r in args.root for x in ("--root", str(r))])
    s = Settings(**{f: getattr(args, f) for f in asdict(Settings()) if hasattr(args, f)})

    if args.command in ("ask", "search", "check", "changes"):
        return library_command(args, s)
    if args.command == "questionnaire":
        return questionnaire_command(args, s)
    if args.command == "verify":
        return verify_command(args)
    elif args.command == "score":
        result = run_set(s, use_cache=not args.no_cache)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(json.dumps(result["summary"], indent=1))
    elif args.command == "gate":
        from .gate import gate_files

        ok, report = gate_files(args.baseline, args.current)
        print(report)
        if args.summary:
            with args.summary.open("a", encoding="utf-8") as f:
                f.write(report + "\n")
        return 0 if ok else 1
    elif args.command == "experiments":
        from .measure_info import describe

        out = {"machine": describe(), "experiments": []}
        for name, change in (LOCAL_EXPERIMENTS if args.grid == "local" else EXPERIMENTS):
            r = run_set(Settings(**{**asdict(s), **change}))
            out["experiments"].append({"name": name, "settings": r["settings"], "summary": r["summary"], "by_type": by_type(r["rows"])})
            print(f"{name:26} recall@6 {r['summary']['recall_at_6']}  correct {r['summary']['correct_rate']}  "
                  f"not covered right {r['summary']['correct_not_covered_rate']}  wrongly {r['summary']['false_not_covered_rate']}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    elif args.command == "serve" and args.public:
        import logging

        import uvicorn

        from .live import live_app, public_settings

        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        api = live_app(public_settings(s), Path("results"), args.corpus)
        print(f"live (public mode) on http://{args.host}:{args.port}/", flush=True)
        # Behind Caddy: the client's address and scheme come from X-Forwarded-For and X-Forwarded-Proto. The port is
        # published on the host's loopback only, so only the proxy can set them.
        uvicorn.run(api, host=args.host, port=args.port, proxy_headers=True,
                    forwarded_allow_ips=os.environ.get("CITED_ANSWERS_FORWARDED_ALLOW_IPS") or "*", access_log=False,
                    log_config=None, server_header=False, timeout_graceful_shutdown=5)
    elif args.command == "serve":
        import uvicorn

        from .web import app

        print(f"pages on http://{args.host}:{args.port}/", flush=True)
        uvicorn.run(app(s, Path("results"), args.corpus, uploads=args.uploads, groups_header=args.groups_header,
                        user_header=args.user_header), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
