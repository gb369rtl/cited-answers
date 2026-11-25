"""A question's search: by meaning and by words, merged by rank, re-ranked, cut to the passages the answerer sees.

Reciprocal rank fusion: a passage scores the sum of 1 / (k + rank) over the lists it appears
in (k = 60). Ranks, not scores, so two searches on different scales combine without tuning.
Every stage is kept in the trace, so the answer page can show where each passage came from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from .embed import Embedder
from .store import Store, tokens


@dataclass
class Trace:
    by_meaning: list[str] = field(default_factory=list)
    by_words: list[str] = field(default_factory=list)
    fused: list[str] = field(default_factory=list)
    reranked: list[str] = field(default_factory=list)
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
           text_of: Callable[[str], str] | None = None) -> Trace:
    s = s or SearchSettings()
    t = Trace()
    if s.mode in ("hybrid", "meaning"):
        q = embedder.embed([question], kind="query")[0]
        t.by_meaning = [pid for pid, _ in store.search_vector(q, s.each, embedder.id)]
    if s.mode in ("hybrid", "words"):
        t.by_words = [pid for pid, _ in store.search_words(question, s.each)]
    lists = [x for x in (t.by_meaning, t.by_words) if x]
    t.fused = rrf(lists, s.rrf_k) if len(lists) > 1 else (lists[0] if lists else [])
    top = t.fused[: s.rerank_top]
    text_of = text_of or (lambda pid: store.passage(pid).indexed_text)
    t.reranked = reranker.rerank(question, [(pid, text_of(pid)) for pid in top]) + t.fused[s.rerank_top:]
    t.sent = t.reranked[: s.send]
    return t
