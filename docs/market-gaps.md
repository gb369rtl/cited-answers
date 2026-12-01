# Market gaps: what document-QA users ask for and do not get, and what cited-answers now does about it

The evidence was gathered on 2026-12-01 (GitHub issues and Hacker News through their APIs, vendor documentation, court
reporting). The complaints have moved from "is there a citation" to "does it land on the line", courts now sanction
fabricated quotations, and people want checked document answers inside the coding agents they already use. Each
section says what was missing, the evidence, what cited-answers does now, and what is still open.

## 1. Checked document answers inside your own AI tool (MCP server, plugin, command line)

**The gap.** The two most-starred ways to get grounded document answers into Claude Code or Codex drive Google's
consumer NotebookLM through a browser: [jacob-bd/gemini-notebook-mcp-cli](https://github.com/jacob-bd/gemini-notebook-mcp-cli)
(6,651 stars) and [PleasePrompto/notebooklm-mcp](https://github.com/PleasePrompto/notebooklm-mcp) (3,455 stars,
archived September 2026, citations "pulled from the DOM citation panel"). Open-source document MCP servers return
passages, but none of those inspected checks that a quote is really in the document or says "not covered":
[haiku.rag](https://github.com/ggozad/haiku.rag) has page citations and no quote-existence check;
[arabold/docs-mcp-server](https://github.com/arabold/docs-mcp-server) targets library docs. Anthropic's
[Citations API](https://platform.claude.com/docs/en/build-with-claude/citations) guarantees valid pointers only to its
own callers and "cannot be used together with structured outputs".

**What cited-answers does now.** An MCP server (`cited-answers-mcp`, stdio, runnable with
`uvx --from git+https://github.com/gb369rtl/cited-answers cited-answers-mcp`) with `search` and `verify_quotes`, which
need no model and no key, `ask` (a checked answer or "not covered" with the user's own configured provider, or a
labelled stand-in), and `add_documents`/`list_documents`. A Claude Code plugin (`/plugin install
cited-answers@cited-answers`) bundles it with a skill that teaches the loop: search, write with exact quotes, verify,
fix. Verified snippets for Codex, Cursor, Gemini CLI and Antigravity are in the README. The same jobs run from a
terminal: `cited-answers search|check|ask --corpus FOLDER [--json]`.

How it keeps to the rules of the user's tools: the host model does the reasoning, so nothing borrows a subscription;
MCP sampling is not used (deprecated in the [2026-07-28 specification](https://modelcontextprotocol.io/specification/2026-07-28/changelog));
the server reads only document files inside its roots, never hidden ones; every result with document text is labelled
as data, not instructions; tool annotations say which tools are read-only and which reach a provider.

**Still open.** No Streamable HTTP endpoint with OAuth for team deployments (stdio only). No MCP App card to show a
clipping inside the client. The index is in memory and rebuilt at each start (fast with the default no-model search;
slower with a local embedding model on a large folder).
