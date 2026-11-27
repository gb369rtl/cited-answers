"""A question's search: by meaning and by words, merged by rank, re-ranked, cut to the passages the answerer sees.

Reciprocal rank fusion: a passage scores the sum of 1 / (k + rank) over the lists it appears
in (k = 60). Ranks, not scores, so two searches on different scales combine without tuning.

After re-ranking, a passage from an outdated document (archived, draft, or replaced by another)
never ranks above the current passage on the same section: that passage is moved up to just
above it, or fetched from the replacing document if neither search found it. Among the passages
sent, current ones come first. Outdated passages are still sent when they are relevant, labelled,
so a question about an old version can be answered and the answerer can see the two disagree.

Every stage is kept in the trace, so the answer page can show where each passage came from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from .access import EVERYONE, Viewer
from .embed import Embedder
from .ingest import Passage
from .store import Store, tokens


@dataclass
class Trace:
    by_meaning: list[str] = field(default_factory=list)
    by_words: list[str] = field(default_factory=list)
    fused: list[str] = field(default_factory=list)
    reranked: list[str] = field(default_factory=list)
    ordered: list[str] = field(default_factory=list)  # re-ranked, then outdated passages below the current ones
    promoted: list[str] = field(default_factory=list)  # current passages moved above an outdated one on their section
    sent: list[str] = field(default_factory=list)


class Reranker(Protocol):
    name: str

    def rerank(self, question: str, passages: list[tuple[str, str]]) -> list[str]: ...


class NoRerank:
    name = "none"

    def rerank(self, question: str, passages: list[tuple[str, str]]) -> list[str]:
        return [pid for pid, _ in passages]


class OverlapRerank:
    """A stand-in reranker with no model: how much of the question's wording a passage covers, words and pairs."""

    name = "word-overlap"

    def rerank(self, question: str, passages: list[tuple[str, str]]) -> list[str]:
        q = tokens(question)
        q_pairs = set(zip(q, q[1:]))
        scored = []
        for i, (pid, text) in enumerate(passages):
            t = tokens(text)
            words = len(set(q) & set(t)) / max(len(set(q)), 1)
            pairs = len(q_pairs & set(zip(t, t[1:]))) / max(len(q_pairs), 1)
            scored.append((words + pairs - i * 1e-4, pid))  # ties keep the fused order
        return [pid for _, pid in sorted(scored, reverse=True)]


class CrossEncoderRerank:
    """A local cross-encoder over onnxruntime (the `local` extra), for example BAAI/bge-reranker-base."""

    def __init__(self, model: str = "Xenova/ms-marco-MiniLM-L-6-v2", cache_dir: str = "models"):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.model = TextCrossEncoder(model_name=model, cache_dir=cache_dir)
        self.name = f"cross-encoder:{model}"

    def rerank(self, question: str, passages: list[tuple[str, str]]) -> list[str]:
        scores = list(self.model.rerank(question, [t for _, t in passages]))
        return [pid for _, pid in sorted(zip(scores, [p for p, _ in passages]), reverse=True)]


def section_key(p: Passage) -> str:
    """Where a passage sits in its document, without the document's title: "Annual leave > Carrying over"."""
    return p.section.split(" > ", 1)[1].strip().lower() if " > " in p.section else ""


def order_by_status(ranked: list[str], passage_of: Callable[[str], Passage], document_passages: Callable[[str], list[Passage]],
                    send: int) -> tuple[list[str], list[str]]:
    """Returns the order and the current passages it moved up. See the module's docstring for the rule."""
    out, promoted = list(ranked), []
    meta = {pid: passage_of(pid) for pid in out}
    i = 0
    while i < len(out):
        p = meta[out[i]]
        key = section_key(p)
        if p.meta.outdated and (key or p.meta.superseded_by):
            def same(q: Passage) -> bool:
                return (not q.meta.outdated and section_key(q) == key
                        and (q.document == p.meta.superseded_by if p.meta.superseded_by else bool(key)))

            if not any(same(meta[x]) for x in out[:i]):
                below = next((j for j in range(i + 1, len(out)) if same(meta[out[j]])), None)
                if below is not None:
                    pid = out.pop(below)
                elif p.meta.superseded_by and i < send:  # not found by either search: take it from the replacing document
                    q = next((q for q in document_passages(p.meta.superseded_by) if same(q)), None)
                    pid = q.id if q else None
                    if q:
                        meta[q.id] = q
                else:
                    pid = None
                if pid is not None:
                    out.insert(i, pid)
                    promoted.append(pid)
                    i += 1
        i += 1
    window = out[:send]
    window = [x for x in window if not meta[x].meta.outdated] + [x for x in window if meta[x].meta.outdated]
    return window + out[send:], promoted


def rrf(lists: list[list[str]], k: int = 60) -> list[str]:
    score: dict[str, float] = {}
    for ranked in lists:
        for rank, pid in enumerate(ranked, 1):
            score[pid] = score.get(pid, 0.0) + 1.0 / (k + rank)
    return [pid for pid, _ in sorted(score.items(), key=lambda x: -x[1])]


@dataclass
class SearchSettings:
    mode: str = "hybrid"  # hybrid | meaning | words
    each: int = 30  # passages fetched by each search
    rerank_top: int = 20
    send: int = 6  # passages the answerer is given
    rrf_k: int = 60


def search(question: str, store: Store, embedder: Embedder, reranker: Reranker, s: SearchSettings | None = None,
           text_of: Callable[[str], str] | None = None, viewer: Viewer = EVERYONE) -> Trace:
    """Only passages `viewer` may read are searched, so no other passage is ranked, re-ranked or sent."""
    s = s or SearchSettings()
    t = Trace()
    if s.mode in ("hybrid", "meaning"):
        q = embedder.embed([question], kind="query")[0]
        t.by_meaning = [pid for pid, _ in store.search_vector(q, s.each, embedder.id, viewer)]
    if s.mode in ("hybrid", "words"):
        t.by_words = [pid for pid, _ in store.search_words(question, s.each, viewer)]
    lists = [x for x in (t.by_meaning, t.by_words) if x]
    t.fused = rrf(lists, s.rrf_k) if len(lists) > 1 else (lists[0] if lists else [])
    top = t.fused[: s.rerank_top]
    text_of = text_of or (lambda pid: store.passage(pid).indexed_text)
    t.reranked = reranker.rerank(question, [(pid, text_of(pid)) for pid in top]) + t.fused[s.rerank_top:]
    t.ordered, t.promoted = order_by_status(t.reranked, store.passage, lambda name: store.document_passages(name, viewer), s.send)
    t.sent = t.ordered[: s.send]
    return t
