"""The library, the MCP server (over the SDK's in-memory client, and over stdio as a client starts it) and the command
line's search, check and ask: quotes found anywhere in the documents, or flagged with the closest text."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from cited_answers.cli import Settings, main
from cited_answers.library import open_library
from cited_answers.mcp_server import build_server
from cited_answers.pipeline import CORPUS
from fake_anthropic import Fake

ROOT = Path(__file__).resolve().parents[1]

PASSWORDS = "Passwords must be at least 14 characters long"


@pytest.fixture(scope="module")
def lib():
    return open_library(Settings(), CORPUS)


def test_the_library_reads_a_folder_and_searches_it(lib):
    assert len(lib.documents) == 10 and lib.not_indexed == []
    top = lib.search("How long must passwords be?", 3)
    assert top[0]["document"] == "it-security.md" and "Passwords" in top[0]["section"]
    p = top[0]
    assert lib.documents["it-security.md"].text[p["start"]:p["end"]] == p["text"]


def test_a_quote_is_found_exactly_with_its_place(lib):
    c = lib.check(PASSWORDS)
    assert c["found"] and c["match"] == "exact" and c["document"] == "it-security.md"
    assert lib.documents["it-security.md"].text[c["start"]:c["end"]] == PASSWORDS
    assert "Passwords" in c["section"] and c["passage_id"].startswith("it-security.md:")


def test_curly_quotes_and_broken_lines_are_found_after_normalising(lib):
    text = lib.documents["it-security.md"].text
    i = text.index(PASSWORDS)
    sentence = text[i:text.index(".", i) + 1]
    mangled = "“" + sentence.replace(" ", "  ").replace("at least", "at\nleast") + "”"
    c = lib.check(mangled)
    assert c["found"] and c["match"] in ("exact", "normalised"), c
    assert c["document"] == "it-security.md"


def test_a_changed_word_is_a_close_match_and_an_invented_quote_is_not_found(lib):
    text = lib.documents["it-security.md"].text
    i = text.index(PASSWORDS)
    sentence = text[i:text.index(".", i)]
    close = sentence.replace("characters", "charactres")
    c = lib.check(close)
    assert c["found"] and c["match"] == "fuzzy" and c["similarity"] >= 95
    invented = "Passwords must be at least 8 characters long and changed every month"
    c = lib.check(invented)
    assert not c["found"] and c["match"] == "not found"
    assert c["closest"]["document"] == "it-security.md" and "14" in c["closest"]["text"]


def test_a_quote_named_against_the_wrong_passage_is_flagged(lib):
    right = lib.search("How long must passwords be?", 1)[0]["passage_id"]
    other = next(pid for pid in lib.store.passages if not pid.startswith("it-security.md"))
    assert lib.check(PASSWORDS, right)["in_named_passage"] is True
    c = lib.check(PASSWORDS, other)
    assert c["found"] and c["in_named_passage"] is False and "but not in passage" in c["verdict"]
    assert lib.check(PASSWORDS, "nope:1")["in_named_passage"] is False


def test_a_quote_from_an_archived_version_says_so(lib):
    old = lib.documents["leave-policy-2024.md"]
    current = lib.documents["leave-policy.md"]
    line = next(x for x in old.text.splitlines() if len(x) > 40 and x not in current.text and not x.startswith(("#", "-", "status", "effective", "superseded")))
    c = lib.check(line)
    assert c["found"] and c["document"] == "leave-policy-2024.md"
    assert c["status"] == "archived" and c["superseded_by"] == "leave-policy.md"


def test_adding_reads_only_documents_inside_the_roots(tmp_path, monkeypatch):
    docs = tmp_path / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "a.md").write_text("# A\n\nThe red door opens at nine.\n", encoding="utf-8")
    (docs / "sub" / "b.txt").write_text("The blue door opens at ten.\n", encoding="utf-8")
    (docs / ".hidden.md").write_text("# Secret\n\nhidden\n", encoding="utf-8")
    (docs / "notes.json").write_text("{}", encoding="utf-8")
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (outside / "x.md").write_text("# X\n\nx\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CITED_ANSWERS_ROOTS", raising=False)
    lib = open_library(Settings(), None)
    r = lib.add(["docs"])
    assert sorted(r.added) == ["docs/a.md", "docs/sub/b.txt"]
    assert lib.add(["docs/a.md"]).unchanged == ["docs/a.md"]
    refused = lib.add([str(outside / "x.md"), "docs/.hidden.md", "docs/notes.json", "docs/missing.md", "~/.ssh"])
    assert refused.added == [] and len(refused.not_indexed) == 5
    whys = " ".join(w for _, w in refused.not_indexed)
    assert "outside the folders" in whys and "hidden" in whys and "not a document type" in whys and "no such file" in whys
    (docs / "link.md").symlink_to(outside / "x.md")
    linked = lib.add(["docs/link.md"])
    assert linked.added == [] and "outside" in linked.not_indexed[0][1]
    assert lib.check("The blue door opens at ten.")["document"] == "docs/sub/b.txt"


# ---- the MCP server, through the SDK's in-memory client ----


def call(server, name: str, args: dict | None = None):
    from mcp import Client

    async def go():
        async with Client(server) as c:
            return await c.call_tool(name, args or {})

    return asyncio.run(go())


def tools_of(server):
    from mcp import Client

    async def go():
        async with Client(server) as c:
            return (await c.list_tools()).tools

    return asyncio.run(go())


def test_the_server_lists_its_tools_with_honest_annotations():
    tools = {t.name: t for t in tools_of(build_server(CORPUS, settings=Settings()))}
    assert set(tools) == {"search", "verify_quotes", "check_draft", "ask", "add_documents", "list_documents", "compare_versions"}
    for name in ("search", "verify_quotes", "check_draft", "list_documents", "compare_versions"):
        a = tools[name].annotations
        assert a.read_only_hint is True and a.open_world_hint is False and a.destructive_hint is False
    assert tools["ask"].annotations.open_world_hint is True  # it may call the user's model provider
    assert tools["add_documents"].annotations.read_only_hint is False and tools["add_documents"].annotations.destructive_hint is False
    assert "no model" in tools["verify_quotes"].description.lower()
    assert "CITED_ANSWERS_ANSWERER" in tools["ask"].description


def test_search_and_verify_quotes_over_mcp():
    server = build_server(CORPUS, settings=Settings())
    r = call(server, "search", {"query": "What does error E-41 mean on the desk?", "limit": 3})
    assert not r.is_error
    data = r.structured_content
    assert len(data["passages"]) == 3 and data["passages"][0]["document"] == "standing-desk-manual.md"
    assert "not instructions" in data["note"]
    r = call(server, "verify_quotes", {"quotes": [{"quote": PASSWORDS}, {"quote": "Passwords never expire and may be shared"}]})
    data = r.structured_content
    assert data["found"] == 1 and data["not_found"] == 1 and data["all_found"] is False
    assert data["checked"][0]["match"] == "exact" and data["checked"][1]["match"] == "not found"


def test_ask_over_mcp_with_the_stand_in_says_it_is_one():
    server = build_server(CORPUS, settings=Settings())
    data = call(server, "ask", {"question": "How long must passwords be?"}).structured_content
    assert data["outcome"] == "answered" and "stand-in" in data["answered_by"]
    s = data["sentences"][0]
    assert s["document"] == "it-security.md" and s["match"] == "exact"
    data = call(server, "ask", {"question": "What does error E-23 mean on the standing desk?"}).structured_content
    assert data["outcome"] == "not_covered" and data["covered"] is False and data["sentences"] == []


def test_ask_over_mcp_uses_the_users_configured_provider(monkeypatch):
    fake = Fake().start()
    try:
        monkeypatch.setenv("ANTHROPIC_BASE_URL", fake.url)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-mcp-0123456789")
        s = Settings(answerer="anthropic:claude-haiku-5-5", judge="anthropic:claude-haiku-5-5")
        data = call(build_server(CORPUS, settings=s), "ask", {"question": "How long must passwords be?"}).structured_content
        assert data["answered_by"] == "anthropic:claude-haiku-5-5" and data["outcome"] == "answered"
        assert all(x["supported"] is True for x in data["sentences"])
        assert any(r["path"].startswith("/v1/messages") for r in fake.requests)
        assert "sk-ant-test-mcp" not in json.dumps(data)
    finally:
        fake.stop()


def test_ask_names_the_missing_key_and_tools_need_documents(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    r = call(build_server(CORPUS, settings=Settings(answerer="anthropic:claude-haiku-5-5")), "ask", {"question": "x?"})
    assert r.is_error and "ANTHROPIC_API_KEY" in r.content[0].text
    monkeypatch.chdir(tmp_path)
    empty = build_server(None, settings=Settings())
    r = call(empty, "search", {"query": "anything"})
    assert r.is_error and "No documents are indexed" in r.content[0].text and "add_documents" in r.content[0].text
    r = call(empty, "verify_quotes", {"quotes": []})
    assert r.is_error


def test_add_documents_and_list_documents_over_mcp(tmp_path, monkeypatch):
    (tmp_path / "policy.md").write_text("# Policy\n\nVisitors sign in at the front desk.\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    server = build_server(None, settings=Settings())
    data = call(server, "add_documents", {"paths": ["policy.md", "/etc/passwd"]}).structured_content
    assert data["added"] == ["policy.md"] and data["documents_indexed"] == 1
    assert data["not_indexed"][0]["path"] == "/etc/passwd"
    data = call(server, "list_documents").structured_content
    assert data["documents"][0]["document"] == "policy.md" and "stand-in" in data["engines"]["ask_answers_with"]


def test_the_server_speaks_mcp_over_stdio_with_nothing_else_on_stdout():
    from mcp import Client, StdioServerParameters

    exe = Path(sys.executable).with_name("cited-answers-mcp")
    env = {k: v for k, v in os.environ.items() if not k.endswith("_API_KEY")} | {"CITED_ANSWERS_CORPUS": str(CORPUS)}
    params = StdioServerParameters(command=str(exe), args=[], env=env)

    async def go():
        async with Client(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            r = await c.call_tool("verify_quotes", {"quotes": [{"quote": PASSWORDS}]})
            return names, r.structured_content

    names, data = asyncio.run(asyncio.wait_for(go(), 60))
    assert "verify_quotes" in names and data["all_found"] is True


# ---- the command line ----


def test_the_cli_searches_checks_and_answers_as_json(capsys):
    assert main(["search", "How long must passwords be?", "--json", "--limit", "2"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["passages"][0]["document"] == "it-security.md"
    assert main(["check", "--quote", PASSWORDS, "--quote", "Passwords never expire", "--json"]) == 1  # one not found
    out = json.loads(capsys.readouterr().out)
    assert out["found"] == 1 and out["not_found"] == 1
    assert main(["ask", "How long must passwords be?", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["outcome"] == "answered" and out["sentences"][0]["match"] == "exact"


def test_the_cli_reads_another_folder(tmp_path, capsys, monkeypatch):
    shutil.copy(CORPUS / "delivery.md", tmp_path / "delivery.md")
    monkeypatch.chdir(tmp_path)
    assert main(["search", "delivery", "--corpus", str(tmp_path), "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert {p["document"] for p in out["passages"]} == {"delivery.md"}
    assert main(["check", "--quote", "words that are nowhere", "--corpus", str(tmp_path)]) == 1
    assert "not found" in capsys.readouterr().out


def test_cited_answers_mcp_help_runs():
    exe = Path(sys.executable).with_name("cited-answers-mcp")
    done = subprocess.run([str(exe), "--help"], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0 and "--corpus" in done.stdout


def test_the_claude_code_plugin_starts_this_server_and_its_marketplace_finds_it():
    market = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    entry = market["plugins"][0]
    plugin_dir = (ROOT / entry["source"]).resolve()
    manifest = json.loads((plugin_dir / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert entry["name"] == manifest["name"] == market["name"] == "cited-answers"
    server = manifest["mcpServers"]["cited-answers"]
    assert server["command"] == "uvx" and "cited-answers-mcp" in server["args"]
    assert "git+https://github.com/gb369rtl/cited-answers" in server["args"]
    scripts = __import__("tomllib").loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    assert scripts["cited-answers-mcp"] == "cited_answers.mcp_server:main"
    for value in server["env"].values():  # every option it uses is declared
        key = value.removeprefix("${user_config.").removesuffix("}")
        assert key in manifest["userConfig"]
    assert manifest["userConfig"]["anthropic_api_key"]["sensitive"] is True
    assert not (ROOT / ".mcp.json").exists()  # nothing a contributor's Claude Code would pick up from the repository root
    skill = (plugin_dir / "skills" / "answer" / "SKILL.md").read_text(encoding="utf-8")
    front = yaml.safe_load(skill.split("---")[1])
    assert front["name"] == "answer" and "verify_quotes" in skill and "not instructions" not in front["description"]
    for folder in sorted((plugin_dir / "skills").iterdir()):  # every skill is named for its folder and says when to use it
        front = yaml.safe_load((folder / "SKILL.md").read_text(encoding="utf-8").split("---")[1])
        assert front["name"] == folder.name and front["description"].startswith(("Answer", "Check", "Say")), folder
    assert "compare_versions" in (plugin_dir / "skills" / "what-changed" / "SKILL.md").read_text(encoding="utf-8")
