"""cited-answers: index, ask, score the question set, gate a change, run the experiments, serve the pages.

    cited-answers ask "How long must passwords be?"
    cited-answers score [--out results/run.json] [settings]
    cited-answers gate --baseline results/baseline.json --current results/run.json
    cited-answers experiments [--out results/experiments.json]
    cited-answers serve [--port 8060]

Settings: --embedder hashing|openai:MODEL|gemini:MODEL|openrouter:MODEL|local:MODEL,
--rerank none|overlap|local:MODEL, --answerer extractive|PROVIDER:MODEL (default extractive,
the no-model stand-in), --judge PROVIDER:MODEL (default: the heuristic), --mode hybrid|meaning|words,
--size TOKENS, --send N, --store memory|postgres (with --dsn). Keys come from the environment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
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
    mode: str = "hybrid"
    size: int = 350
    send: int = 6
    store: str = "memory"
    dsn: str = ""

    @property
    def label(self) -> str:
        return f"{self.mode} · {self.size} tokens · rerank {self.rerank} · top {self.send} · {self.embedder} · {self.answerer}"


def build(s: Settings, corpus: Path = CORPUS):
    from .embed import make_embedder
    from .store import MemoryStore, PgStore

    embedder = make_embedder(s.embedder)
    store = PgStore(s.dsn, embedder.dims) if s.store == "postgres" else MemoryStore()
    report = index(corpus, store, embedder, s.size)
    reranker = {"none": NoRerank(), "overlap": OverlapRerank()}.get(s.rerank) or CrossEncoderRerank(s.rerank.split(":", 1)[1])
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

    store, embedder, reranker, llm, judge, report = build(s)
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if use_cache and CACHE.exists() else {}
    if s.answerer != "extractive":
        llm = CachedLLM(llm, cache)
        judge = CachedLLM(judge, cache) if judge else None
    questions = load_questions()
    spans = gold_spans(questions, CORPUS)
    rows = []
    for q in questions:
        reply = ask(q.question, store, embedder, reranker, llm, SearchSettings(mode=s.mode, send=s.send), judge=judge)
        rows.append(score_one(q, reply, spans[q.id], store))
    if use_cache and cache:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache), encoding="utf-8")
    summary = aggregate(rows)
    summary["support_judge"] = s.judge or "heuristic (no judge model)"
    return {"settings": asdict(s), "label": s.label, "index": {"documents": report.documents, "passages": report.passages,
                                                               "not_indexed": report.not_indexed}, "summary": summary, "rows": rows}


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


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="cited-answers", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)

    def settings_args(sp):
        for f, default in asdict(Settings()).items():
            sp.add_argument(f"--{f}", type=type(default) if default is not None else str, default=default)

    a = sub.add_parser("ask")
    a.add_argument("question")
    settings_args(a)
    sc = sub.add_parser("score")
    sc.add_argument("--out", type=Path, default=Path("results/run.json"))
    settings_args(sc)
    g = sub.add_parser("gate")
    g.add_argument("--baseline", type=Path, required=True)
    g.add_argument("--current", type=Path, required=True)
    g.add_argument("--summary", type=Path, help="also append the report here (GITHUB_STEP_SUMMARY)")
    e = sub.add_parser("experiments")
    e.add_argument("--out", type=Path, default=Path("results/experiments.json"))
    settings_args(e)
    sv = sub.add_parser("serve")
    sv.add_argument("--port", type=int, default=8060)
    settings_args(sv)
    args = p.parse_args(argv)
    s = Settings(**{f: getattr(args, f) for f in asdict(Settings()) if hasattr(args, f)})

    if args.command == "ask":
        from .pipeline import ask as run

        store, embedder, reranker, llm, judge, _ = build(s)
        r = run(args.question, store, embedder, reranker, llm, SearchSettings(mode=s.mode, send=s.send), judge=judge)
        if r.answer.outcome != "answered":
            print(f"The documents do not cover this. ({r.answer.outcome})")
        for sent in r.answer.sentences:
            p_ = store.passage(sent.passage_id)
            print(f"{sent.text}\n    “{sent.quote}” — {p_.section} [{sent.located.how} match{'' if sent.supported is not False else ', not supported'}]")
    elif args.command == "score":
        result = run_set(s)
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
        for name, change in EXPERIMENTS:
            r = run_set(Settings(**{**asdict(s), **change}))
            out["experiments"].append({"name": name, "settings": r["settings"], "summary": r["summary"]})
            print(f"{name:26} recall@6 {r['summary']['recall_at_6']}  correct {r['summary']['correct_rate']}  "
                  f"not covered right {r['summary']['correct_not_covered_rate']}  wrongly {r['summary']['false_not_covered_rate']}")
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    elif args.command == "serve":
        import uvicorn

        from .web import app

        print(f"pages on http://127.0.0.1:{args.port}/")
        uvicorn.run(app(s, Path("results")), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
