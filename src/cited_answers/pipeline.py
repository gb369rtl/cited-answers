"""The whole path: index a folder, and answer a question. The same path answers a person and the question set."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .access import EVERYONE, Viewer
from .answer import Answer, answer, check_support
from .embed import Embedder
from .ingest import Passage, read_documents, split
from .llm import LLM
from .search import Reranker, SearchSettings, Trace, search
from .store import Store

CORPUS = Path(__file__).resolve().parents[2] / "corpus"


@dataclass
class IndexReport:
    documents: int
    passages: int
    replaced: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    not_indexed: list[tuple[str, str]] = field(default_factory=list)  # (document, why)


def index(folder: str | Path, store: Store, embedder: Embedder, size_tokens: int = 350, overlap_tokens: int = 40) -> IndexReport:
    docs, failed = read_documents(folder)
    known = store.documents()
    report = IndexReport(len(docs), 0, not_indexed=failed)
    for doc in docs:
        if known.get(doc.name) == doc.hash:
            report.unchanged.append(doc.name)
            continue
        passages = split(doc, size_tokens, overlap_tokens)
        vectors = embedder.embed([p.indexed_text for p in passages], kind="passage")
        store.replace_document(doc, passages, vectors, embedder.id)
        report.replaced.append(doc.name)
        report.passages += len(passages)
    return report


@dataclass
class Reply:
    question: str
    trace: Trace
    passages: list[Passage]
    answer: Answer
    seconds: float


def ask(question: str, store: Store, embedder: Embedder, reranker: Reranker, llm: LLM, settings: SearchSettings | None = None,
        judge: LLM | None = None, support: bool = True, on_unsupported: str = "flag", viewer: Viewer = EVERYONE,
        progress: Callable[..., None] | None = None) -> Reply:
    """Answer as `viewer`: only passages they may read are searched, and only those reach the answerer.

    `progress(stage, **details)` is told as each step starts or ends (the hosted app streams it to the page):
    "searched" (passages), "answering", "quotes checked" (kept, dropped), "judging" (n, of)."""
    note = progress or (lambda stage, **details: None)
    t0 = time.perf_counter()
    trace = search(question, store, embedder, reranker, settings, viewer=viewer)
    passages = [store.passage(pid) for pid in trace.sent]
    if not all(viewer.can_see(p.meta) for p in passages):  # the searches filter already; this is the second lock
        raise PermissionError("a passage the asking user may not read reached the answer step")
    note("searched", passages=len(passages))
    note("answering")
    a = answer(question, passages, llm)
    note("quotes checked", kept=len(a.sentences), dropped=len(a.dropped))
    if support:
        check_support(a, judge, question, {p.id: p for p in passages}, on_unsupported,
                      progress=lambda n, of: note("judging", n=n, of=of))
    return Reply(question, trace, passages, a, time.perf_counter() - t0)
