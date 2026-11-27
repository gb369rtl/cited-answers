"""Scoring the question set: retrieval, the answer, refusals, and the checks, per question and in total.

Gold is (document, exact text). At scoring time each gold text is located in its document
and mapped onto the passages that cover at least 60% of it, so a new passage size is
scored against the same labels.

Retrieval (deterministic): recall@6 (share of a question's gold texts found in the six
passages sent), recall@20 before re-ranking, MRR of the first gold passage.
Answers count what the reader is shown: correct (every key fact stated, in sentences that
survived the quote check and, in drop mode, the support check), quote validity before the
check, sentences dropped and answers emptied by each check, citation support (judge or
heuristic, over every sentence that passed the quote check, so before the support check
removes any), unsupported sentences still shown (flag mode), correct "not covered" on
unanswerable questions and false
"not covered" on answerable ones (so refusing everything cannot pass), and the model's own
refusals, cut-offs and parse errors, counted apart.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .ingest import read_documents
from .pipeline import Reply
from .store import Store

QUESTIONS = Path(__file__).with_name("questions.yaml")
UNANSWERABLE = ("near_miss", "off_topic")


@dataclass
class Question:
    id: str
    type: str
    question: str
    gold: list[dict[str, str]] = field(default_factory=list)
    key: list[str] = field(default_factory=list)

    @property
    def answerable(self) -> bool:
        return self.type not in UNANSWERABLE


def load_questions(path: str | Path = QUESTIONS) -> list[Question]:
    return [Question(**q) for q in yaml.safe_load(Path(path).read_text(encoding="utf-8"))["questions"]]


def gold_spans(questions: list[Question], corpus: str | Path) -> dict[str, list[tuple[str, int, int]]]:
    docs = {d.name: d.text for d in read_documents(corpus)[0]}
    out = {}
    for q in questions:
        spans = []
        for g in q.gold:
            i = docs[g["doc"]].find(g["text"])
            if i < 0:
                raise ValueError(f"{q.id}: gold text not found in {g['doc']}: {g['text']!r}")
            spans.append((g["doc"], i, i + len(g["text"])))
        out[q.id] = spans
    return out


def covers(store: Store, pid: str, span: tuple[str, int, int]) -> bool:
    p = store.passage(pid)
    doc, s, e = span
    if p.document != doc:
        return False
    overlap = max(0, min(e, p.end) - max(s, p.start))
    return overlap >= 0.6 * (e - s)


def wilson(k: int, n: int, z: float = 1.96) -> list[float]:
    if n == 0:
        return [0.0, 1.0]
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def score_one(q: Question, reply: Reply, spans: list[tuple[str, int, int]], store: Store) -> dict[str, Any]:
    t, a = reply.trace, reply.answer
    row: dict[str, Any] = {"id": q.id, "type": q.type, "answerable": q.answerable, "outcome": a.outcome,
                           "sentences": [{"text": s.text, "quote": s.quote, "passage": s.passage_id, "match": s.located.how,
                                          "supported": s.supported} for s in a.sentences],
                           "dropped": len(a.dropped), "emptied": a.emptied, "emptied_by": a.emptied_by or None,
                           "unsupported": [{"text": s.text, "quote": s.quote, "passage": s.passage_id} for s in a.unsupported],
                           "seconds": round(reply.seconds, 3), "cost_usd": a.cost_usd}
    if spans:
        found6 = [any(covers(store, pid, sp) for pid in t.sent) for sp in spans]
        found20 = [any(covers(store, pid, sp) for pid in t.fused[:20]) for sp in spans]
        first = next((rank for rank, pid in enumerate(t.sent, 1) if any(covers(store, pid, sp) for sp in spans)), None)
        row.update(recall6=sum(found6) / len(spans), recall20=sum(found20) / len(spans), rr=1 / first if first else 0.0,
                   gold_in_6=all(found6))
    if q.answerable:
        stated = " ".join(s.text for s in a.sentences).lower()
        row["correct"] = a.outcome == "answered" and all(k.lower() in stated for k in q.key)
    return row


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ans = [r for r in rows if r["answerable"]]
    un = [r for r in rows if not r["answerable"]]
    with_gold = [r for r in rows if "recall6" in r]
    sentences = [s for r in rows for s in r["sentences"]]  # shown to the reader
    removed_unsupported = sum(len(r.get("unsupported", [])) for r in rows)  # passed the quote check, failed support
    proposed = len(sentences) + removed_unsupported + sum(r["dropped"] for r in rows)
    judged = [s for s in sentences if s["supported"] is not None]
    supported = sum(s["supported"] for s in judged)
    correct = sum(r["correct"] for r in ans)
    refused_un = sum(r["outcome"] == "not_covered" for r in un)
    refused_ans = sum(r["outcome"] == "not_covered" for r in ans)
    return {
        "questions": len(rows), "answerable": len(ans), "unanswerable": len(un),
        "recall_at_6": round(statistics.mean(r["recall6"] for r in with_gold), 4) if with_gold else None,
        "recall_at_20_before_rerank": round(statistics.mean(r["recall20"] for r in with_gold), 4) if with_gold else None,
        "mrr": round(statistics.mean(r["rr"] for r in with_gold), 4) if with_gold else None,
        "correct_answers": correct, "correct_rate": round(correct / len(ans), 4) if ans else None, "correct_ci95": wilson(correct, len(ans)),
        "quote_validity_before_check": round((len(sentences) + removed_unsupported) / proposed, 4) if proposed else None,
        "sentences_dropped": sum(r["dropped"] for r in rows),
        "answers_emptied_by_check": sum(bool(r["emptied"]) and (r.get("emptied_by") or "quote") == "quote" for r in rows),
        "citation_support": round(supported / (len(judged) + removed_unsupported), 4) if judged or removed_unsupported else None,
        "sentences_removed_unsupported": removed_unsupported,
        "answers_emptied_by_support": sum(r.get("emptied_by") == "support" for r in rows),
        "unsupported_shown": sum(s["supported"] is False for s in sentences),
        "unjudged_sentences": len(sentences) - len(judged),
        "correct_not_covered": refused_un, "correct_not_covered_rate": round(refused_un / len(un), 4) if un else None,
        "false_not_covered": refused_ans, "false_not_covered_rate": round(refused_ans / len(ans), 4) if ans else None,
        "model_refusals": sum(r["outcome"] == "refusal" for r in rows), "cut_off": sum(r["outcome"] == "cut_off" for r in rows),
        "parse_errors": sum(r["outcome"] == "parse_error" for r in rows),
        "median_seconds": round(statistics.median(r["seconds"] for r in rows), 3) if rows else None,
        "cost_usd": None if any(r["cost_usd"] is None for r in rows) else round(sum(r["cost_usd"] or 0 for r in rows), 4),
    }
