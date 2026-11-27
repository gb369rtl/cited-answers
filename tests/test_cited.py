"""Stages 1 to 7 on the no-model path: splitting, both searches, the quote check, the answer contract, scoring, the gate, the pages."""

from __future__ import annotations

import json
from dataclasses import asdict

import pytest
from fastapi.testclient import TestClient

from cited_answers.answer import answer, heuristic_support
from cited_answers.cli import Settings, build, run_set
from cited_answers.embed import HashingEmbedder
from cited_answers.gate import compare
from cited_answers.ingest import Document, read_documents, split
from cited_answers.llm import ScriptedLLM, Turn
from cited_answers.pipeline import CORPUS
from cited_answers.quotes import locate
from cited_answers.score import gold_spans, load_questions
from cited_answers.search import rrf
from cited_answers.store import IndexMismatch, MemoryStore


def test_documents_become_passages_with_section_paths_and_exact_spans():
    docs, failed = read_documents(CORPUS)
    assert len(docs) == 9 and failed == []
    leave = next(d for d in docs if d.name == "leave-policy.md")
    passages = split(leave, 350)
    assert all(leave.text[p.start:p.end] == p.text for p in passages)
    assert any(p.section == "Leave policy > Sick leave > Evidence" for p in passages)
    long = Document("long.md", "Long", "# Long\n\n## Part\n\n" + "A sentence that goes on. " * 300, "h")
    pieces = split(long, 100, 10)
    assert len(pieces) > 5 and all(len(p.text) <= 100 * 4 + 50 for p in pieces)


def test_word_search_finds_codes_and_the_index_knows_its_model():
    store, embedder, *_ = build(Settings())
    top = [store.passage(pid).section for pid, _ in store.search_words("What is part HX-2210?", 3)]
    assert "Fixings" in top[0]
    top = [store.passage(pid).section for pid, _ in store.search_words("error E-41", 3)]
    assert "E-41" in top[0]
    with pytest.raises(IndexMismatch):
        store.search_vector(embedder.embed(["x"], "query")[0], 3, "openai:text-embedding-3-small:1024")


def test_rank_fusion():
    assert rrf([["a", "b", "c"], ["c", "a"]])[:2] == ["a", "c"]


def test_the_quote_check_normalises_but_is_not_fooled():
    passage = "A medical certificate (a fit note) is required for absences of more than seven calendar days."
    assert locate("is required for absences of more than seven", passage).how == "exact"
    assert locate("A medical certificate (a fit note) is required", passage.replace("(a fit", "(a  fit")).how == "normalised"
    curly = "Damage found on delivery must be reported within 48 hours"
    assert locate("damage found on delivery must be reported within 48 hours", curly).found
    assert locate("cer­tificate (a fit note) is required", passage).found  # a soft hyphen
    assert locate("A medical certi-\nficate", "A medical certi-\nficate").found
    assert not locate("is required for absences of more than three calendar days", passage).found
    fuzzy = locate("A medical certificate (a fit note) is required for absenses of more than seven", passage)
    assert fuzzy.found and fuzzy.how == "fuzzy"


def passages():
    store, *_ = build(Settings())
    return [store.passage(pid) for pid in list(store.passages)[:3]], store


def test_a_sentence_with_an_invented_quote_is_removed():
    ps, _ = passages()
    real = ps[0].text.split(". ")[0]
    reply = json.dumps({"answerable": True, "sentences": [
        {"text": "A true sentence.", "quote": real, "passage": "P1"},
        {"text": "An invented one.", "quote": "this text appears in no passage at all", "passage": "P2"}]})
    a = answer("q", ps, ScriptedLLM([Turn(reply)]))
    assert a.outcome == "answered" and len(a.sentences) == 1 and len(a.dropped) == 1
    only_invented = json.dumps({"answerable": True, "sentences": [{"text": "x", "quote": "never said anywhere in these passages", "passage": "P1"}]})
    b = answer("q", ps, ScriptedLLM([Turn(only_invented)]))
    assert b.outcome == "not_covered" and b.emptied


def test_a_model_refusal_or_a_bad_answer_is_not_a_correct_not_covered():
    ps, _ = passages()
    assert answer("q", ps, ScriptedLLM([Turn("I can't help with that.", stop="refusal")])).outcome == "refusal"
    assert answer("q", ps, ScriptedLLM([Turn("{\"answerable\": tr", stop="max_tokens")])).outcome == "cut_off"
    assert answer("q", ps, ScriptedLLM([Turn("not json at all")])).outcome == "parse_error"
    assert answer("q", ps, ScriptedLLM([Turn('{"answerable": false}')])).outcome == "not_covered"


def test_support_needs_the_quote_to_say_what_the_sentence_says():
    assert heuristic_support("Full-time staff get 27 days of leave.", "Full-time employees receive 27 days of paid annual leave")
    assert not heuristic_support("Full-time staff get 29 days of leave.", "Full-time employees receive 27 days of paid annual leave")


def test_every_gold_label_is_in_its_document():
    questions = load_questions()
    spans = gold_spans(questions, CORPUS)
    assert len(questions) == 64 and sum(not q.answerable for q in questions) == 8
    assert all(spans[q.id] for q in questions if q.answerable)


@pytest.fixture(scope="module")
def baseline():
    return run_set(Settings(), use_cache=False)


def test_the_no_model_baseline_scores(baseline):
    s = baseline["summary"]
    assert s["questions"] == 64 and s["recall_at_6"] >= 0.7 and s["quote_validity_before_check"] == 1.0
    assert s["correct_not_covered"] + s["false_not_covered"] <= 64


def test_the_gate_passes_an_unchanged_run_and_fails_a_bad_change(baseline):
    ok, report = compare(baseline, json.loads(json.dumps(baseline)))
    assert ok, report
    bad = run_set(Settings(**{**asdict(Settings()), "mode": "meaning", "rerank": "none", "send": 2}), use_cache=False)
    ok, report = compare(baseline, bad)
    assert not ok and "[!CAUTION]" in report and "lost their gold passage" in report


def test_the_pages(baseline, tmp_path):
    from cited_answers.web import app

    (tmp_path / "experiments.json").write_text(json.dumps({"experiments": [{"name": "baseline", "settings": baseline["settings"],
                                                                             "summary": baseline["summary"]}]}), encoding="utf-8")
    c = TestClient(app(Settings(), tmp_path))
    page = c.get("/", params={"q": "How long must passwords be?"}).text
    assert "14 characters" in page and "match in passage" in page and "How these passages were found" in page
    none = c.get("/", params={"q": "Who won the 2026 football World Cup?"}).text
    assert "The documents do not cover this." in none
    assert "Recall@6" in c.get("/scores").text


def test_hashing_embedder_is_deterministic_and_unit_length():
    e = HashingEmbedder()
    a, b = e.embed(["leave policy"]), e.embed(["leave policy"])
    assert (a == b).all() and abs(float((a[0] ** 2).sum()) - 1) < 1e-5


def test_a_judge_that_gives_no_verdict_is_not_counted_as_unsupported():
    from cited_answers.answer import judge_support

    cut = Turn('{"suppo', stop="max_tokens")
    assert judge_support("s", "q", ScriptedLLM([cut, Turn("no idea")])) is None
    assert judge_support("s", "q", ScriptedLLM([cut, Turn('{"supported": true}')])) is True
    assert judge_support("s", "q", ScriptedLLM([Turn('{"supported": false}')])) is False
    scripted = ScriptedLLM([Turn('{"supported": true}')])
    judge_support("Managers answer within five days.", "must answer within five working days", scripted,
                  question="How fast must a manager answer?", where="Leave policy > Requests")
    sent = scripted.requests[0].messages[0].text
    assert "How fast must a manager answer?" in sent and "Leave policy > Requests" in sent


def test_model_profile_takes_noise_as_noise_and_fails_a_real_drop():
    base = {"settings": {"answerer": "anthropic:claude-opus-5-5"}, "rows": [{"id": "q1", "gold_in_6": True}],
            "summary": {"recall_at_6": 0.93, "recall_at_20_before_rerank": 0.98, "mrr": 0.87, "correct_rate": 0.911,
                        "correct_not_covered_rate": 1.0, "false_not_covered_rate": 0.071, "quote_validity_before_check": 1.0,
                        "citation_support": 0.879}}
    aa = {**base, "summary": {**base["summary"], "correct_rate": 0.875, "citation_support": 0.870}}  # the measured A/A pair
    ok, report = compare(base, aa)
    assert ok and "within noise" in report
    worse = {**base, "summary": {**base["summary"], "correct_rate": 0.80}}
    ok, report = compare(base, worse)
    assert not ok and "noise band" in report
    lost = {**base, "rows": [{"id": "q1", "gold_in_6": False}]}
    assert not compare(base, lost)[0]
