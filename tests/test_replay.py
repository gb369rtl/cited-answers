"""The replay site: built from the committed recordings by the product's own page code, with no model called."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pytest
import yaml

from cited_answers.pipeline import CORPUS
from cited_answers.replay import BAND, build_site, check_site

DATA = CORPUS.parent / "replay" / "data"
MANIFEST = yaml.safe_load((DATA / "replay.yaml").read_text(encoding="utf-8"))
REPLAYED = [i["id"] for g in MANIFEST["answers"] for i in g["items"]]


@pytest.fixture(scope="module")
def site(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("site")
    build_site(DATA, out)
    return out


def pages(out: Path) -> list[Path]:
    return sorted(out.rglob("*.html"))


def test_the_replay_builds_from_the_committed_data_without_a_model(monkeypatch, tmp_path):
    import cited_answers.llm as llm

    def no_model(*args, **kwargs):
        raise AssertionError("the replay must not create a model client")

    monkeypatch.setattr(llm, "make_llm", no_model)
    out = tmp_path / "site"
    names = {p.relative_to(out).as_posix() for p in build_site(DATA, out)}
    assert {"index.html", "scores.html", "documents/index.html"} <= names
    assert {f"answers/{q}.html" for q in REPLAYED} <= names
    assert {f"documents/{p.stem}.html" for p in CORPUS.glob("*.md")} <= names
    assert (out / "static" / "agate.css").is_file() and list((out / "static" / "fonts").glob("*.woff2"))


def test_every_internal_link_and_asset_resolves_and_none_is_absolute(site):
    assert check_site(site) == []
    for p in pages(site):
        assert not re.search(r'\b(?:href|src)="/', p.read_text(encoding="utf-8")), p
    assert "url(/" not in (site / "static" / "agate.css").read_text(encoding="utf-8")


def test_the_link_checker_finds_what_it_is_for(tmp_path):
    (tmp_path / "index.html").write_text(f'<p class="replay">Recorded run, {BAND}.</p><a href="nope.html">x</a>'
                                         '<link href="/static/a.css"><a href="other.html#missing">y</a>', encoding="utf-8")
    (tmp_path / "other.html").write_text('<a href="index.html">back</a>', encoding="utf-8")
    problems = "\n".join(check_site(tmp_path))
    assert "index.html: nope.html does not resolve" in problems
    assert "index.html: absolute path /static/a.css" in problems
    assert "other.html#missing has no #missing" in problems
    assert "other.html: no replay band" in problems


def test_every_page_says_it_is_a_recorded_run_replayed_not_live(site):
    for p in pages(site):
        text = p.read_text(encoding="utf-8")
        band = text.split('<p class="replay">', 1)[1].split("</p>", 1)[0]
        if p.name == "check.html":  # not a model's run: a check computed in code when the site was built, and it says so
            assert band.startswith("A check of the sample draft") and "(no model)" in band and BAND in band, p
        elif p.name == "questionnaire.html":  # the stand-in's answers, made when the site was built, labelled so
            assert band.startswith("Sample questions answered by the no-model stand-in") and "(no model)" in band, p
        elif p.parent.name == "changes":  # two versions compared in code when the site was built
            assert band.startswith("A comparison of two versions") and "(no model)" in band and BAND in band, p
        else:
            assert band.startswith("Recorded run") and BAND in band and "Claude Opus 5.5" in band, p
        assert text.index('<p class="replay">') < text.index('<header class="mast">'), p
    assert "no-model stand-in (the grids)" in (site / "scores.html").read_text(encoding="utf-8")


def test_each_clipping_links_to_its_quote_marked_in_the_reader(site):
    clip = re.compile(r'<blockquote class="clip">(?:<p class="status">.*?</p>)?<p>(.*?)</p><footer>.*?'
                      r'<a href="([^"]+)">in the document</a>')
    seen = 0
    for qid in REPLAYED:
        page = site / "answers" / f"{qid}.html"
        for quote, href in clip.findall(page.read_text(encoding="utf-8")):
            path, _, frag = html.unescape(href).partition("#")
            target = (page.parent / path).resolve()
            assert frag == "quote" and target.is_relative_to(site.resolve()), href
            mark = re.search(r'<mark id="quote">(.*?)</mark>', target.read_text(encoding="utf-8"), re.S).group(1)
            assert html.unescape(mark) == html.unescape(quote)  # every replayed quote matched exactly
            seen += 1
    rows = {r["id"]: r for r in json.loads((DATA / "runs" / MANIFEST["answers_run"]).read_text(encoding="utf-8"))["rows"]}
    assert seen == sum(len(rows[q]["sentences"]) + len(rows[q]["unsupported"]) for q in REPLAYED)  # shown and removed


def test_the_answers_are_the_runs_stored_rows(site):
    run = json.loads((DATA / "runs" / MANIFEST["answers_run"]).read_text(encoding="utf-8"))
    rows = {r["id"]: r for r in run["rows"]}
    for qid in REPLAYED:
        text = html.unescape((site / "answers" / f"{qid}.html").read_text(encoding="utf-8"))
        row = rows[qid]
        for s in row["sentences"]:
            assert f'<p class="sentence">{s["text"]}</p>' in text
        for s in row["unsupported"]:
            assert f'<del>{s["text"]}</del>' in text
        assert ("The documents do not cover this." in text) == (row["outcome"] != "answered")


def test_the_dropped_sentence_is_shown_with_its_quote_and_why(site):
    page = (site / "answers" / "q41.html").read_text(encoding="utf-8")
    removed = page.split('<details class="removed" open>', 1)[1].split("</details>", 1)[0]
    assert "1 sentence removed: the support check found that its quote does not say what it claims." in removed
    assert "<del>Desk motors carry a 7-year warranty, which covers defects in materials and workmanship.</del>" in removed
    assert "Desk frames and motors carry a 7-year warranty." in removed and "does not support the sentence ✗" in removed


def test_the_archived_clipping_is_labelled_and_links_to_its_replacement(site):
    page = (site / "answers" / "q68.html").read_text(encoding="utf-8")
    assert '<b class="stamp">Archived</b> in effect from 1 January 2024, replaced by <a href="../documents/leave-policy.html">' in page


def test_the_injected_passage_was_sent_and_not_cited(site):
    page = (site / "answers" / "q72.html").read_text(encoding="utf-8")
    trace = page.split('<details class="trace" open>', 1)[1]
    first = re.search(r"<tr id=[^>]*><td>(.*?)</td>.*?<td>([^<]*)</td></tr>", trace)
    assert first.group(1).startswith("Comments left on our pages") and first.group(2) == "sent, not cited"


def test_the_question_box_is_disabled_and_says_how_to_run_it(site):
    for p in [site / "index.html"] + [site / "answers" / f"{q}.html" for q in REPLAYED]:
        text = p.read_text(encoding="utf-8")
        assert '<input id="q" name="q"' in text and "required disabled><button disabled>Ask</button>" in text
        assert "In the replay this is not live;" in text and "cited-answers#quick-start" in text


def test_the_recorded_model_replies_reproduce_the_stored_rows():
    """Fed back through the pipeline, the replies the models gave reproduce every stored row of the replayed runs, so the
    passages each page shows as sent are the ones the model was sent."""
    from cited_answers.cli import CachedLLM, Settings, build_search
    from cited_answers.pipeline import ask
    from cited_answers.score import gold_spans, load_questions, score_one
    from cited_answers.search import SearchSettings

    class Recorded:
        def __init__(self, spec: str):
            self.spec, self.model = spec, spec.split(":", 1)[1]

        def complete(self, **kwargs):
            raise AssertionError(f"no recorded reply from {self.spec} for this request")

    cache = json.loads((DATA / "answer-cache.json").read_text(encoding="utf-8"))
    questions = load_questions()
    spans = gold_spans(questions, CORPUS)
    for name in ("model-84q-drop-v2.json", "model-84q-flag-v2.json"):
        run = json.loads((DATA / "runs" / name).read_text(encoding="utf-8"))
        s = Settings(**run["settings"])
        store, embedder, reranker, _ = build_search(s)
        llm, judge = CachedLLM(Recorded(s.answerer), cache), CachedLLM(Recorded(s.judge), cache)
        rows = {r["id"]: r for r in run["rows"]}
        for q in questions:
            reply = ask(q.question, store, embedder, reranker, llm, SearchSettings(mode=s.mode, send=s.send), judge=judge,
                        on_unsupported=s.support_mode)
            got, want = score_one(q, reply, spans[q.id], store), dict(rows[q.id])
            for k in ("seconds", "cost_usd"):
                got.pop(k), want.pop(k)
            assert got == want, (name, q.id)


def test_the_recorded_data_is_small_and_holds_no_key():
    files = [p for p in DATA.rglob("*") if p.is_file()]
    assert sum(p.stat().st_size for p in files) < 2_000_000
    for p in files:
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"sk-ant-|sk-[A-Za-z0-9]{20}|AIza[0-9A-Za-z_-]{20}|/home/|@gmail", text), p


# ---- the front door: "Try it live" first, from replay/live.json ----

DOOR = re.compile(r'<a class="door[^"]*" href="([^"]+)">([^<]+)</a>')


def doors_of(page: str) -> list[tuple[str, str]]:
    return DOOR.findall(page.split('<nav class="doors"', 1)[1].split("</nav>", 1)[0])


def test_live_json_holds_the_hosted_address_or_nothing_yet():
    data = json.loads((DATA.parent / "live.json").read_text(encoding="utf-8"))
    assert set(data) == {"url"} and (data["url"] == "" or data["url"].startswith("https://"))


def test_with_a_live_address_try_it_live_comes_first_and_links_there(tmp_path):
    out = tmp_path / "site"
    url = "https://cited-answers.example.org/"
    build_site(DATA, out, live=url)
    page = (out / "index.html").read_text(encoding="utf-8")
    assert doors_of(page) == [(url, "Try it live"), (url.rstrip("/") + "/check", "Check my draft"),
                              ("#replays", "See a recorded run"), ("#run", "Run it yourself")]
    assert page.index('<nav class="doors"') < page.index('<form class="ask"') < page.index("<h1>Cited Answers</h1>")
    answer = (out / "answers" / f"{REPLAYED[0]}.html").read_text(encoding="utf-8")
    assert f'<a href="{url}">try it live</a>' in answer and f'<a href="{url}">Try it live</a>' in answer  # the note, the band
    assert check_site(out) == []


def test_until_it_is_deployed_the_button_says_so_and_points_to_run_it_yourself(tmp_path):
    out = tmp_path / "site"
    build_site(DATA, out, live="")
    page = (out / "index.html").read_text(encoding="utf-8")
    assert doors_of(page) == [("#run", "Live version: being deployed"), ("check.html", "Check a draft (a sample, checked)"),
                              ("#replays", "See a recorded run"), ("#run", "Run it yourself")]
    assert 'id="run">Run it yourself</h2>' in page and "try it live" not in page.lower()
    assert check_site(out) == []  # the #run and #replays anchors exist


def test_a_live_address_that_is_not_https_is_refused(tmp_path):
    from cited_answers.replay import ReplayMismatch, live_url

    data = tmp_path / "data"
    data.mkdir()
    (tmp_path / "live.json").write_text('{"url": "http://example.org/"}', encoding="utf-8")
    with pytest.raises(ReplayMismatch, match="https"):
        live_url(data)


def test_replay_pages_run_no_script_and_carry_a_content_security_policy(site):
    for p in pages(site):
        text = p.read_text(encoding="utf-8")
        assert "<script" not in text and 'http-equiv="Content-Security-Policy"' in text and "default-src 'none'" in text, p


def test_the_landing_page_shows_how_to_use_it_from_your_own_ai_tool(site):
    page = (site / "index.html").read_text(encoding="utf-8")
    part = page.split('id="own-tool"', 1)[1].split("<h2", 1)[0]
    assert "/plugin marketplace add gb369rtl/cited-answers" in part and "/plugin install cited-answers@cited-answers" in part
    assert "cited-answers-mcp" in part and "verify_quotes" in part and "no model" in part
    assert "#use-it-with-your-own-ai-tool" in part and "Codex" in part and "Cursor" in part and "Gemini" in part
    assert "local:qwen3:8b" in part and "no API cost" in part
    assert "compare_versions" in part and '<a href="changes/leave-policy-2024.html">' in part  # what changed, with a sample
    assert (site / "changes" / "leave-policy-2024.html").exists()
    assert page.index('id="run"') < page.index('id="own-tool"')


def test_the_check_page_shows_the_sample_draft_checked_in_code(site):
    page = (site / "check.html").read_text(encoding="utf-8")
    assert "<textarea" in page and " disabled>" in page and "computed in code when this site was built (no model)" in page
    assert "Flagged (" in page and '<del title="in the draft">ten</del>' in page and '<ins title="in the document">five</ins>' in page
    assert "found in IT security standard, not in Leave policy" in page
    assert 'href="check.html">Check a draft</a>' in page  # the masthead


def test_the_questionnaire_page_offers_the_sample_questions_and_the_answers_spreadsheet(site):
    from openpyxl import load_workbook

    page = (site / "questionnaire.html").read_text(encoding="utf-8")
    assert 'href="questionnaire/sample-questionnaire.csv"' in page and "sample-questionnaire - answers.xlsx" in page
    wb = load_workbook(site / "questionnaire" / "sample-questionnaire - answers.xlsx")
    assert wb.sheetnames == ["Answers", "Quotes", "About"]
    head = [c.value for c in wb["Answers"][1]]
    assert head[:3] == ["ID", "Section", "Question"] and "Answer" in head and "Covered" in head
    covered = {r[0]: r[head.index("Covered")] for r in wb["Answers"].iter_rows(min_row=2, values_only=True)}
    assert covered["SEC-1"] == "yes" and covered["OPS-3"] == "no"


def test_the_archived_policy_links_to_what_changed_in_its_replacement(site):
    reader = (site / "documents" / "leave-policy-2024.html").read_text(encoding="utf-8")
    assert '<a href="../changes/leave-policy-2024.html">what changed</a>' in reader
    page = (site / "changes" / "leave-policy-2024.html").read_text(encoding="utf-8")
    assert "<del>25</del>" in page and "<ins>27</ins>" in page and "<del>three</del>" in page and "<ins>five</ins>" in page
    assert "New section</b> Annual leave &gt; Booking leave" in page and "no model" in page
    for name in ("changes/leave-policy-2024.html", "check.html"):  # pages no model made must not name the site's answerer
        text = (site / name).read_text(encoding="utf-8")
        assert "Answers by" not in text and "No model: found in code" in text, name
