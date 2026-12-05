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

## 2. Check a draft's quotations against your own documents

**The gap.** In legal work the failure has moved from invented cases to fabricated quotations, including quotations
from the parties' own record. The [Maryland State Bar Association](https://msba.org/site/content/News-and-Publications/News/General-News/Confronting_the_Hard%20Numbers_Behind_Lawyers_AI_and_Phantom_Precedents.aspx)
counts 1,240 reported instances in US filings by July 2026, and the database it cites covers "false quotes". In
*Couvrette v. Wisnovsky* (D. Or., 2025-12-12) three briefs held eight fabricated quotations; they were struck, the claims
dismissed with prejudice and the lead lawyer fined $15,500 ([WSBA](https://nwsidebar.wsba.org/2026/03/02/parade-of-horribles-federal-court-in-oregon-surveys-sanctions-for-ai-fake-citations/)).
Outside law, "professionals spend more time verifying AI work than ..." ([HN 47651871](https://news.ycombinator.com/item?id=47651871)),
and a ChatGPT Projects user found "fabricated citations (!), falsely attributing a specific sentence to my uploaded
files" ([OpenAI community](https://community.openai.com/t/fabricated-citations-from-project-documents/1260660)). The one
product that does this deterministically, Clearbrief's Cite Check Report, is a paid Word add-in
([LawNext](https://www.lawnext.com/2025/12/clearbrief-launches-cite-check-report-to-give-law-firm-partners-an-audit-trail-against-ai-hallucinations.html)).
I found no open-source equivalent.

**What cited-answers does now.** "Check a draft" finds every quotation (curly or straight quotes, guillemets, block
quotes; elisions and bracketed alterations allowed, in order) in the user's documents, in code with no model and no
key, or flags it: not found (with the closest text and the words that differ), close but not verbatim, or found in
another document or on another page than a `[document, p. N]` citation names. A fuzzy match may not change a number,
a negation or a modal verb, in drafts and in answers. It runs in the app and the live app (`/check`, no key; visitors
can upload their own documents without one), on the command line (`cited-answers check DRAFT`, exit 1 when anything is
flagged) and over MCP (`check_draft`), and the Pages site shows a sample memo checked.

**Still open.** No check of quotations against case law or any source outside the user's documents. A cited sentence
without a quotation is compared by a heuristic only (numbers and most words), not judged by a model. Word drafts arrive
with Word ingestion (section 6); the order of pieces in an elided quotation is checked, their distance apart is not.

## 3. The quote marked on its page of the original PDF

**The gap.** Citations land on the document, not the line. In November 2026 alone Open WebUI (159,970 stars) had
reports that citations from one PDF "open the same page" ([#35118](https://github.com/open-webui/open-webui/issues/35118)),
that the page number "is lost when the tool result is converted into a citation" so the PDF opens at the beginning
([#35108](https://github.com/open-webui/open-webui/issues/35108)), and that small PDFs lose their page numbers
([#33810](https://github.com/open-webui/open-webui/issues/33810)). AnythingLLM users ask for a pane where "Clicking a
citation in chat scrolls or highlights that content" ([#3738](https://github.com/Mintplex-Labs/anything-llm/issues/3738)).
RAGFlow highlights only the first page of a cross-page table ([#16735](https://github.com/infiniflow/ragflow/issues/16735)),
Kotaemon's highlight works "less than once in ten times" with a small local model
([#541](https://github.com/Cinnamon/kotaemon/issues/541)), Glean falls back to document level "when matching is
uncertain" ([Glean](https://docs.glean.com/user-guide/assistant/glean-chat/glean-chat-citations/deep-linked-citations)),
and Microsoft 365 Copilot's deep citations reach PDFs only after general availability in February 2027
([roadmap 523223](https://www.microsoft.com/releasecommunications/api/v1/m365/523223)).

**What cited-answers does now.** Every quote from a PDF, in answers and in draft checks, links to its original page
drawn in the browser by a vendored PDF.js (6.5.438) with the code-checked quote marked; a quote across two pages shows
both. The browser places it by the check's own rule (normalised, then ignoring spaces, then by its first and last
words) and says which, so a placement never depends on the model. The live app keeps no PDF: the page is drawn from the
visitor's own copy in their tab, re-chosen and hash-checked after a reload, so it costs the server no memory, and the
Content-Security-Policy still allows only the app's own scripts.

**Still open.** Scanned PDFs (no text layer) are still refused, so there is no highlight on a scan. Placement uses the
text items' widths, so a mark can be a few characters short on unusual fonts; rotated text is not handled. CJK
character maps and JPEG 2000 decoders are not vendored.

## 4. A questionnaire of questions answered into a spreadsheet, every answer checked

**The gap.** Batch question sets are the clearest money-backed demand for document answering, and only paid tools serve
it: Hebbia Matrix answers documents-by-questions grids with citations ([Contrary Research](https://research.contrary.com/company/hebbia)),
ConveyorAI "Answers only from what it finds in your sources, then checks that every claim is backed by a cited source"
([Conveyor docs](https://docs.conveyor.com/docs/everything-ai)), SecurityPal lists why questionnaire AI goes wrong
(outdated libraries, misread questions; [SecurityPal](https://www.securitypalhq.com/blog/why-your-ai-questionnaire-tool-gets-answers-wrong)),
and NotebookLM's Data Tables export comparisons to Sheets ([Glasp](https://glasp.co/articles/notebooklm-2026)). The
vendors' own rule is "Mark any question without an approved statement as NO SOURCE. RULE: No source, no claim."
([AirOps](https://www.airops.com/prompts/rfp-ai-search)). I found no open-source tool that does it with checked quotes and
"not covered" rows.

**What cited-answers does now.** `cited-answers questionnaire FILE` and the `/questionnaire` page (app and live app) read
a CSV or XLSX, answer each row with the full pipeline, and write the input's columns plus the answer, Covered yes/no,
each quote with its document, section and page, how it matched, the support verdict, removed sentences and the cost;
the XLSX adds a sheet of every quote with offsets and one with who answered and each document's SHA-256. The questions
and an estimate come first; the run stops before a question could pass the cap. Formula injection is blocked in every
cell, and an uploaded workbook is checked for its unpacked size and parsed with defusedxml.

**Still open.** One question per row: no documents-by-questions grid ("what does each contract say about X") yet,
though it is the same engine restricted per document. No answer library of approved past answers. The live app answers
up to 25 rows a run on its small server; the command line has no row limit beyond 500.

## 5. A receipt of an answer that anyone can re-check against the documents

**The gap.** Law firms buy an audit trail that proves review happened: Clearbrief's Cite Check Report gives partners "an
audit trail" against AI hallucinations ([LawNext](https://www.lawnext.com/2025/12/clearbrief-launches-cite-check-report-to-give-law-firm-partners-an-audit-trail-against-ai-hallucinations.html)).
NotebookLM has no export, so a third party built one ([HN 46406002](https://news.ycombinator.com/item?id=46406002));
AnythingLLM added chat export to PDF only in June 2026 ([PR #5800](https://github.com/Mintplex-Labs/anything-llm/pull/5800)).
Courts stress that "judicial patience for unverified citations has evaporated" ([MSBA](https://msba.org/site/content/News-and-Publications/News/General-News/Confronting_the_Hard%20Numbers_Behind_Lawyers_AI_and_Phantom_Precedents.aspx)).
An export is not a check: I found no tool whose saved answer a third party can re-verify against the documents.

**What cited-answers does now.** Every answer and draft check can be downloaded as a receipt (JSON, or a readable page
holding the same JSON): each quote with its document, section, page, offsets and the words there, each document's
SHA-256 (file and extracted text) and extractor, who answered and who judged support. `cited-answers verify RECEIPT
--docs FOLDER` finds every quote again: at its place, moved (verified, with changes) or not found (failed, exit 1),
finding a renamed document by its hash. In the live app the receipt is how an answer outlives its 30-minute session.

**Still open.** A receipt is not signed: its own SHA-256 shows an edit, not who made it (signing would need a key the
user holds). Support verdicts cannot be re-checked without the same judge model. No receipt for a whole questionnaire
yet (its About sheet carries the documents' SHA-256, and each row's quotes carry offsets).

## 6. Word, Excel and CSV, with tables kept whole

**The gap.** "The hardest part in RAQ is document parsing ... once you start having tables, tables going multiple pages
... that part becomes really hard and accuracy suffers" ([HN 46085800](https://news.ycombinator.com/item?id=46085800)).
RAGFlow users ask to preview how Word and Excel files were parsed into blocks ([#9517](https://github.com/infiniflow/ragflow/issues/9517))
and report cross-page tables highlighted only on their first page ([#16735](https://github.com/infiniflow/ragflow/issues/16735));
an AnythingLLM user's 8 MB CSV was answered wrongly ([#3115](https://github.com/Mintplex-Labs/anything-llm/issues/3115));
Glean shows tables as plain text in its deep citations ([Glean](https://developers.glean.com/guides/chat/deep-linked-citations)).
NotebookLM added Word and Sheets in 2026, so this is table stakes ([Glasp](https://glasp.co/articles/notebooklm-2026)).
Everyone parses these files; I found none that checks quotes against table cells.

**What cited-answers does now.** `.docx`, `.xlsx` and `.csv` are read as text with headings and tables, each table a
block of `| a | b |` rows. Splitting keeps a table whole in one passage when it fits in three, so a row never loses its
header; a longer one is cut between rows and every piece names the columns. Quotes of a cell or a row are found by the
usual check, and the reader draws the table with the quote marked in its cells. In the live app the files are parsed
in the memory-limited child process (zip and XML bombs stop the child), and embedding is batched by characters, which
kept the measured peak at 416-425 MiB with Word and Excel files in the session.

**Still open.** Tables inside PDFs are still flattened (pypdf text). No OCR for scans. Merged cells, charts and text
boxes are not read. The question set has no Office or table questions yet, so this parsing is tested by unit tests,
not scored by the gate.

## 7. A local model, with the same checks

**The gap.** Open-source users ask first for local and offline use: "So you wanna build a local RAG?" drew 390 points
([HN 46080364](https://news.ycombinator.com/item?id=46080364)), and one commenter wants "a local, fully offline and
open-source software ... producing references to the original sources" ([HN 46085885](https://news.ycombinator.com/item?id=46085885)).
After *United States v. Heppner* held a defendant's AI chats unprivileged, in part on the consumer terms
([Debevoise](https://www.debevoise.com/insights/publications/2026/02/sdny-rules-ai-generated-documents-are-not-protect)),
keeping documents on one's own machine matters in law too. But citation features degrade with small models: Kotaemon's
highlight works "less than once in ten times" with Llama3.1-8B ([#541](https://github.com/Cinnamon/kotaemon/issues/541)),
and none of the tools that run local models publishes per-model quote and refusal scores.

**What cited-answers does now.** `local:<model>` answers (and judges, and scores the gate) through the user's own
Ollama, LM Studio, llama.cpp or vLLM server, via the shared agentllm provider; the server and the model are checked
before a run with a plain sentence when either is missing, and costs read "local model, no API cost". Because the quote
check is code, a local model's invented quotes are removed like any model's, and a sentence whose quote is not found
never reaches the reader. The MCP server, the plugin and the container take the same setting.

**Still open.** Which local models pass the gate is **not measured yet**: this build server runs no model server. The
command to measure one is in RESULTS.md. The hosted app cannot reach a visitor's machine, so it stays on Claude with the
visitor's key.

## 8. What changed between two versions of a document

**The gap.** The wrong-version answer is one of the commonest complaints (problem P4 in [user-problems.md](user-problems.md)), and
once a reader knows a document was replaced, the next question is what is different. The tools that answer it are paid
and legal-only: Harvey says a commercial redline "can carry 100 or more tracked changes" and separates "what changed" from
"whether the change is acceptable" ([Harvey](https://www.harvey.ai/blog/ai-contract-comparison)); Spellbook's 2026 guide says
some tools "excel at precise redlines, others at semantic risk review" ([Spellbook](https://www.spellbook.legal/learn/best-ai-legal-document-comparison-software)).
Word's compare has no AI, and I found no independent benchmark of AI version comparison, nor any account of how these
tools treat moved or renumbered clauses.

**What cited-answers does now.** A document that names its replacement (`superseded_by`), or any two documents, can be
compared with no model and no key: sections are matched by heading (the title ignored), sentences compared with difflib,
and every change is shown as the two versions' own sentences side by side, with their offsets and a link to each place,
the differing words struck in the old and underlined in the new. Nothing is paraphrased, so a difference cannot be
invented, and each side can be quoted, checked and receipted like any quote. It is the "what changed" half only; whether a
change is acceptable is left to the reader or to their own AI tool, which can call it over MCP (`compare_versions`, with
the plugin's `what-changed` skill). It is a page in the app and the live app (linked from an outdated document's reader),
a command (`cited-answers changes OLD [--to NEW]`) and a page per superseded sample on the Pages site. The live app
refuses a section of more than 2,000 sentences in one version, since the matching is quadratic in the worst case.

**Still open.** Moved or renumbered text is not followed: it shows as removed in one place and added in another. A change
of a single word inside a long sentence marks the word but does not say what it means; there is no model-written summary of
each change (every claim quoting both versions was the design's second step, left out so the page can never be wrong).
Tracked changes inside a Word file are not read (they are left out of the text, as in section 6). Contradictions between
two current documents are not looked for.

