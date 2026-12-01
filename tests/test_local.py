"""Answering with a model on the user's own server (`local:<model>`: Ollama, LM Studio, llama.cpp, vLLM), through the
vendored agentllm provider, against a fake OpenAI-compatible server: a plain sentence when no server answers or the model
is missing, and "local model, no API cost" wherever a cost would be shown. The live app never offers it."""

from __future__ import annotations

import asyncio
import json
import socket
from pathlib import Path

import pytest
from fake_openai import Fake

from cited_answers.cli import Settings, main
from cited_answers.mcp_server import build_server
from cited_answers.pipeline import CORPUS
from cited_answers.web import engines_line

QUESTION = "How long must passwords be?"


@pytest.fixture
def server(monkeypatch):
    f = Fake().start()
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", f.url)
    monkeypatch.delenv("LOCAL_LLM_API_KEY", raising=False)
    yield f
    f.stop()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_ask_answers_with_a_local_model_and_says_it_costs_nothing(server, capsys):
    assert main(["ask", QUESTION, "--answerer", "local:qwen3:8b", "--judge", "local:qwen3:8b", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["outcome"] == "answered" and out["sentences"][0]["supported"] is True
    assert out["answered_by"] == "local:qwen3:8b (local model, no API cost)" and out["cost_usd"] == 0.0
    assert any(r["path"] == "/v1/chat/completions" for r in server.requests)


def test_no_server_or_no_model_is_said_plainly(monkeypatch, capsys):
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", f"http://127.0.0.1:{free_port()}/v1")
    assert main(["ask", QUESTION, "--answerer", "local:qwen3:8b"]) == 2
    assert "No local model server at http://127.0.0.1:" in capsys.readouterr().err


def test_a_model_the_server_does_not_have_is_named(server, capsys):
    assert main(["ask", QUESTION, "--answerer", "local:mistral"]) == 2
    err = capsys.readouterr().err
    assert "has no model 'mistral'" in err and "ollama pull mistral" in err


def test_compat_needs_its_base_url(monkeypatch, capsys):
    monkeypatch.delenv("COMPAT_LLM_BASE_URL", raising=False)
    assert main(["ask", QUESTION, "--answerer", "compat:gpt-x"]) == 2
    assert "COMPAT_LLM_BASE_URL" in capsys.readouterr().err


def test_a_questionnaire_on_a_local_model_has_no_dollar_cost(server, tmp_path, capsys):
    q = tmp_path / "q.csv"
    q.write_text("Question\nHow long must passwords be?\nWhat does error E-23 mean on the standing desk?\n", encoding="utf-8")
    assert main(["questionnaire", str(q), "--yes", "--answerer", "local:qwen3:8b", "--cap", "0.01"]) == 0
    out = capsys.readouterr().out
    assert "Cost: local model, no API cost; the dollar cap does not apply." in out
    assert "cost local model, no API cost" in out and "0 not answered" in out


def test_mcp_ask_uses_a_local_model_named_in_its_environment(server):
    from mcp import Client

    async def go():
        async with Client(build_server(CORPUS, settings=Settings(answerer="local:llama3.2"))) as c:
            return (await c.call_tool("ask", {"question": QUESTION})).structured_content

    out = asyncio.run(go())
    assert out["outcome"] == "answered" and "local model, no API cost" in out["answered_by"]


def test_the_app_says_which_local_model_answers():
    line = engines_line(Settings(answerer="local:qwen3:8b", judge="local:qwen3:8b"))
    assert "Answers by local:qwen3:8b (local model, no API cost)" in line and "checked by local:qwen3:8b (local" in line


def test_the_live_app_offers_only_claude_on_the_visitors_key():
    from cited_answers.live import MODELS, public_settings

    assert set(MODELS) == {"claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"}
    assert public_settings(Settings(answerer="local:qwen3:8b")).answerer == "extractive"


def test_the_vendored_copy_is_agentllms_local_provider():
    llm = Path(__file__).resolve().parents[1] / "src" / "cited_answers" / "llm"
    assert "244e241" in (llm / "VENDORED.md").read_text(encoding="utf-8")
    from cited_answers.llm import PROVIDERS, check_endpoint, has_credentials

    assert {"local", "compat"} <= set(PROVIDERS) and has_credentials("local") and callable(check_endpoint)
