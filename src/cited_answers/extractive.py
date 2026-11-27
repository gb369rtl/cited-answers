"""A stand-in answerer with no model: it answers with the passage sentence that best covers the question.

It reads the same prompt a model reads and returns the same JSON. Its quotes are always
exact (it copies a whole sentence), so it tests retrieval, refusals and the plumbing; the
quote check and the support check are tested against a model's answers, or against the
deliberately sloppy answers in the tests.
"""

from __future__ import annotations

import json
import re

from .llm import Request, ScriptedLLM, Turn
from .store import tokens

SENTENCE = re.compile(r"[^.!?]+[.!?]+(?=\s|$)|[^.!?]+$")


def _passages(text: str) -> tuple[str, list[tuple[str, str, bool]]]:
    """The question, and each passage as (label, text, outdated): marked [archived], [draft] or [superseded]."""
    question = re.search(r"^Question: (.+)$", text, re.MULTILINE).group(1)
    blocks = re.split(r"^(P\d+) \(.*\)( \[[^\]\n]*\])?:\n", text, flags=re.MULTILINE)
    return question, [(blocks[i], blocks[i + 2].strip(), bool(blocks[i + 1])) for i in range(1, len(blocks) - 2, 3)]


def respond(request: Request, threshold: float = 0.5) -> Turn:
    """The best-covering sentence of a current passage; an outdated passage's only if no current one covers the question."""
    question, passages = _passages(request.messages[-1].text)
    q = [t for t in tokens(question)]
    qset = set(q)
    weight = {t: (2.0 if re.search(r"\d", t) else 1.0) for t in qset}
    best = {False: (0.0, "", ""), True: (0.0, "", "")}
    for label, body, outdated in passages:
        for sent in SENTENCE.findall(body):
            sent = sent.strip()
            if len(sent) < 12:
                continue
            st = set(tokens(sent))
            covered = sum(weight[t] for t in qset & st) / max(sum(weight.values()), 1e-9)
            if covered > best[outdated][0]:
                best[outdated] = (covered, sent, label)
    pick = best[False] if best[False][0] >= threshold else best[True]
    if pick[0] < threshold:
        return Turn(json.dumps({"answerable": False, "sentences": []}))
    return Turn(json.dumps({"answerable": True, "sentences": [{"text": pick[1], "quote": pick[1], "passage": pick[2]}]}))


def extractive_llm(threshold: float = 0.5) -> ScriptedLLM:
    return ScriptedLLM(lambda r: respond(r, threshold), model=f"extractive-{threshold:g}")
