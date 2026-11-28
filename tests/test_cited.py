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
    assert len(docs) == 10 and failed == []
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
    assert len(questions) == 84 and sum(not q.answerable for q in questions) == 13
    assert all(spans[q.id] for q in questions if q.answerable)


@pytest.fixture(scope="module")
def baseline():
    return run_set(Settings(), use_cache=False)


def test_the_no_model_baseline_scores(baseline):
    s = baseline["summary"]
    assert s["questions"] == 84 and s["recall_at_6"] >= 0.7 and s["quote_validity_before_check"] == 1.0
    assert s["correct_not_covered"] + s["false_not_covered"] <= 84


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


def test_the_scores_table_rules_each_group_at_its_first_column(baseline):
    """The rule between setup, retrieval and answer scores sits where each group starts, whatever the setup columns."""
    import re

    from cited_answers.web import scores_page

    run = {"name": "baseline", "settings": baseline["settings"], "summary": baseline["summary"]}
    for setup, first in ((None, 6), ([("embedder", "Embedder"), ("rerank", "Re-rank")], 3)):
        page = scores_page([run, run], setup=setup)
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page)[1:]:  # each row below the group headings
            cells = re.findall(r"<t[hd]([^>]*)>", row)
            assert [i for i, c in enumerate(cells) if 'class="' in c and " g" in c.replace('"', " ")] == [first, first + 3]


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


# ---- what happens to a sentence the support judge rejects: drop (the default with a judge model) or flag ----

def _two_sentence_answer():
    from cited_answers.ingest import Passage

    p = Passage("leave-policy.md:0", "leave-policy.md", "Leave policy", "Leave policy > Annual leave > Entitlement",
                "Full-time employees receive 27 days of paid annual leave per leave year. After five years of continuous "
                "service the entitlement rises to 29 days.", 0, 0)
    reply = json.dumps({"answerable": True, "sentences": [
        {"text": "Full-time staff get 27 days of paid leave.", "quote": "Full-time employees receive 27 days of paid annual leave", "passage": "P1"},
        {"text": "Leave rises to 29 days after five years, and to 31 after ten.", "quote": "After five years of continuous service the entitlement rises to 29 days", "passage": "P1"}]})
    return p, reply


def test_settings_drop_unsupported_sentences_by_default_only_with_a_judge_model():
    assert Settings().support_mode == "flag"  # the heuristic is a stand-in, so it only flags
    assert Settings(judge="anthropic:claude-haiku-5-5").support_mode == "drop"
    assert Settings(judge="anthropic:claude-haiku-5-5", support="flag").support_mode == "flag"
    assert Settings(judge="anthropic:claude-haiku-5-5").public()["support"] == "drop"
    with pytest.raises(ValueError):
        Settings(support="hide")


def test_drop_removes_a_rejected_sentence_and_lists_it():
    from cited_answers.answer import check_support

    p, reply = _two_sentence_answer()
    judge = ScriptedLLM([Turn('{"supported": true}'), Turn('{"supported": false}')])
    a = check_support(answer("How much leave?", [p], ScriptedLLM([Turn(reply)])), judge, "How much leave?", {p.id: p}, on_unsupported="drop")
    assert a.outcome == "answered" and [s.text for s in a.sentences] == ["Full-time staff get 27 days of paid leave."]
    assert len(a.unsupported) == 1 and a.unsupported[0].supported is False and not a.emptied


def test_drop_turns_an_answer_with_no_supported_sentence_into_not_covered():
    from cited_answers.answer import check_support

    p, reply = _two_sentence_answer()
    judge = ScriptedLLM([Turn('{"supported": false}'), Turn('{"supported": false}')])
    a = check_support(answer("How much leave?", [p], ScriptedLLM([Turn(reply)])), judge, "How much leave?", {p.id: p}, on_unsupported="drop")
    assert a.outcome == "not_covered" and a.sentences == [] and len(a.unsupported) == 2
    assert a.emptied and a.emptied_by == "support"


def test_flag_keeps_a_rejected_sentence_and_marks_it():
    from cited_answers.answer import check_support

    p, reply = _two_sentence_answer()
    judge = ScriptedLLM([Turn('{"supported": true}'), Turn('{"supported": false}')])
    a = check_support(answer("How much leave?", [p], ScriptedLLM([Turn(reply)])), judge, "How much leave?", {p.id: p}, on_unsupported="flag")
    assert a.outcome == "answered" and [s.supported for s in a.sentences] == [True, False] and a.unsupported == []


def test_scores_count_what_the_reader_sees_in_both_modes():
    """Correct answers and refusals count the sentences shown; support and quote validity are measured before the drop."""
    from cited_answers.pipeline import Reply
    from cited_answers.score import Question, aggregate, score_one
    from cited_answers.search import Trace

    p, reply = _two_sentence_answer()
    q = Question("x1", "fact", "Do long-serving staff get more leave?", key=["29"])
    rows = {}
    for mode in ("drop", "flag"):
        from cited_answers.answer import check_support

        judge = ScriptedLLM([Turn('{"supported": true}'), Turn('{"supported": false}')])
        a = check_support(answer(q.question, [p], ScriptedLLM([Turn(reply)])), judge, q.question, {p.id: p}, on_unsupported=mode)
        rows[mode] = score_one(q, Reply(q.question, Trace(), [p], a, 0.0), [], None)
    assert rows["flag"]["correct"] is True  # the 29-day sentence is shown, flagged
    assert rows["drop"]["correct"] is False and len(rows["drop"]["unsupported"]) == 1  # it was removed, so it does not count
    drop, flag = aggregate([rows["drop"]]), aggregate([rows["flag"]])
    assert drop["citation_support"] == flag["citation_support"] == 0.5
    assert drop["quote_validity_before_check"] == flag["quote_validity_before_check"] == 1.0
    assert drop["sentences_removed_unsupported"] == 1 and drop["unsupported_shown"] == 0
    assert flag["sentences_removed_unsupported"] == 0 and flag["unsupported_shown"] == 1


def test_the_quality_workflow_also_runs_nightly_against_the_last_main_scores():
    """A hosted model can change on the provider's side with no commit; a scheduled run catches it."""
    import yaml

    from cited_answers.pipeline import CORPUS

    wf = yaml.safe_load((CORPUS.parent / ".github/workflows/quality.yml").read_text(encoding="utf-8"))
    on = wf[True] if True in wf else wf["on"]  # YAML 1.1 reads the key `on` as true
    cron = on["schedule"][0]["cron"].split()
    assert len(cron) == 5 and cron[2:] == ["*", "*", "*"], "nightly"
    steps = wf["jobs"]["score"]["steps"]
    fetch = next(s for s in steps if "gh run download" in s.get("run", ""))
    assert "--branch main" in fetch["run"] and "--event push" in fetch["run"] and "--status success" in fetch["run"]
    assert "schedule" in fetch["if"]
    gate = next(s for s in steps if "cited-answers gate" in s.get("run", ""))
    assert "push" in gate["if"] and "!=" in gate["if"]  # every event but a push to main is gated
    score = next(s for s in steps if "cited-answers score --out results/current.json" in s.get("run", ""))
    assert "--no-cache" in score["run"] or "NO_CACHE" in score["run"]
    assert wf["permissions"]["actions"] == "read"


def test_when_the_question_set_grows_the_gate_compares_the_questions_both_runs_share(baseline):
    """A pull request that adds hard questions is compared with main on the questions main also has; floors apply to all."""
    new = {"q80", "q81", "q82", "q83", "q84", "q74", "q75"}
    main = {**baseline, "rows": [r for r in baseline["rows"] if r["id"] not in new]}
    from cited_answers.score import aggregate

    main["summary"] = aggregate(main["rows"])
    ok, report = compare(main, baseline)
    assert ok, report
    assert "7 added" in report and f"{len(main['rows'])} questions both runs share" in report
    broken = json.loads(json.dumps(baseline))
    q = next(r for r in broken["rows"] if r["id"] == "q22")
    q.update(gold_in_6=False, recall6=0.0, correct=False, outcome="not_covered", sentences=[])
    broken["summary"] = aggregate(broken["rows"])
    ok, report = compare(main, broken)
    assert not ok and "q22" in report


def test_the_judge_is_told_an_outdated_passages_status_as_the_answerer_was():
    from cited_answers.answer import Answer, Sentence, check_support, status_tag
    from cited_answers.quotes import Located

    archived = next(p for d in read_documents(CORPUS)[0] if d.meta.outdated for p in split(d))
    assert status_tag(archived)
    judge = ScriptedLLM([Turn('{"supported": true}')])
    a = Answer("answered", [Sentence("Under the archived policy it was 25 days.", archived.text[:40], "P1", archived.id, Located(True, "exact"))])
    check_support(a, judge, "How much leave did the 2024 policy give?", {archived.id: archived}, on_unsupported="drop")
    assert status_tag(archived).strip() in judge.requests[0].messages[0].text



def test_the_measured_default_run_passes_the_model_floors():
    """Run D of 2026-11-27 (84 questions, Claude Opus 5.5, unsupported sentences dropped, the default search), scored
    against itself: the floors must not fail the configuration the project ships with."""
    d = {"settings": {"answerer": "anthropic:claude-opus-5-5"}, "rows": [{"id": "q1", "gold_in_6": True}],
         "summary": {"recall_at_6": 0.9437, "recall_at_20_before_rerank": 0.9859, "mrr": 0.8373, "correct_rate": 0.831,
                     "correct_not_covered_rate": 1.0, "false_not_covered_rate": 0.0704, "quote_validity_before_check": 1.0,
                     "citation_support": 0.8974}}
    ok, report = compare(d, d)
    assert ok, report
