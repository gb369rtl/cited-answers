# Cited Answers

Question answering over a set of documents. Every sentence of an answer quotes the passage it rests on, and code checks that each quote is really there and supports the sentence. The system says so plainly when the documents do not cover a question. The quality of the search is measured on every change, never assumed.

See it: https://gb369rtl.github.io/cited-answers/ (recorded runs, replayed). Try it live: https://cited-answers.geetam.dev/, with your own documents and Anthropic API key (or, with no key, a labelled stand-in on the sample documents). It shares one small server with four other demos, so the first visit can take up to about a minute while it starts, or say the server is busy ([The live app](#the-live-app)).

![An answer: one sentence, its quote from the desk manual, how the quote matched, and a link to the quote in the document](docs/answer.png)

- Documents split at headings, each passage keeping its title, section path and exact place in its document.
- Search by meaning and by words, merged by rank (reciprocal rank fusion), then re-ranked; the top six passages go to the answerer.
- An answer contract: sentences, each with a quote and a passage, or "not covered".
- A quote check in code: exact, then after normalising quotes, dashes, hyphenation and spaces, then a strict fuzzy match. A sentence whose quote is not found is removed.
- A support check: the quote must say what the sentence says. With a judge model, a sentence it rejects is removed, like one whose quote was not found; the heuristic stand-in only marks it.
- Each quote links to its document with the quoted words marked, so a reader can check it in context, and a quote from a PDF also to its original page, drawn in the browser by PDF.js with the quote marked ([The quote on its PDF page](#the-quote-on-its-pdf-page)).
- Documents can be restricted to groups. Behind a single-sign-on proxy, a user's groups come from a trusted header, and passages they may not read are left out of both searches, so they never reach the model, the page or the API.
- Documents can say they are archived, a draft or replaced by another. Their passages never rank above the current passage on the same section, the answerer is told which passages are out of date, and a clipping from one says so and links to the document that replaces it.
- Add your own Markdown, text, PDF, Word, Excel or CSV documents from the browser, or point it at a folder. A PDF's text is read page by page, so a clipping from one names its page; a table in Word, Excel or CSV is kept whole as one passage, so a row is never cut from its header ([Word, Excel and CSV](#word-excel-and-csv-tables-kept-whole)).
- An 84-question set and a CI gate that fails a change that makes things worse, run on every pull request and nightly.
- Check a draft: every quotation in a brief, report or AI answer found word for word in the documents or flagged with the closest text and the words that differ, in code, with no model and no key ([Check a draft](#check-a-draft)).
- A questionnaire mode: a CSV or Excel file of questions in, a spreadsheet of checked answers out, with "not covered" rows, every quote's place, an estimate before it starts and a spending cap ([Questionnaire](#questionnaire)).
- A receipt for every answer and draft check, with each quote's place and each document's SHA-256, that `cited-answers verify` re-checks against anyone's copy of the documents ([A receipt anyone can re-check](#a-receipt-anyone-can-re-check)).
- What changed between two versions of a document (one that names its replacement, or any two), found in code with no model: sections matched by heading, each change shown as the two versions' own sentences, side by side ([What changed between versions](#what-changed-between-versions)).
- Inside your own AI tool: an MCP server and a Claude Code plugin whose `search` and `verify_quotes` need no model, so Claude Code, Codex, Cursor or Gemini CLI writes the answer on your own plan and cited-answers proves its quotes ([Use it with your own AI tool](#use-it-with-your-own-ai-tool)).
- A hosted version for strangers (`PUBLIC_MODE=1`): their own documents and their own Anthropic API key, in a session that is deleted after 30 minutes idle, with limits and hardening for a small shared server ([The live app](#the-live-app)).

The design is in [DESIGN.md](DESIGN.md). Measured results are in [RESULTS.md](RESULTS.md). Departures from the design, with the reasons, are [at the end](#departures-from-the-design).

## The problem

People who put a company's policies, manuals or knowledge base behind a question box, and the engineers who keep it working, run into the same failures. Over 300 documents, 13% (NotebookLM) to 40% (ChatGPT, Gemini) of answers contained at least one hallucination ([Hagar et al., 2025](https://arxiv.org/abs/2509.25498v1)), and 66% of people rely on AI output without checking it ([KPMG and the University of Melbourne, 2025](https://assets.kpmg.com/content/dam/kpmg/za/pdf/2025/AI-Global-Study-press-release.pdf)). For companies the blocker is often who can see what: 66% of surveyed Microsoft 365 organisations delayed or cancelled Copilot over fears that it would expose confidential data ([CoreView, 2026](https://www.coreview.com/news/66-percent-of-enterprises-delay-microsoft-copilot)).

| What users run into | Evidence | What cited-answers does | Proof |
|---|---|---|---|
| Confident answers the documents do not back, and citations that do not support their sentence | 50-90% of medical answers were not fully supported by the sources they cited ([SourceCheckup, 2025](https://pmc.ncbi.nlm.nih.gov/articles/PMC12003634/)) | Every sentence must carry a quote and the passage it comes from. Code finds the quote in that passage (exactly, after normalising, or by a 95% fuzzy match) and removes a sentence whose quote is not there. A judge model checks that the quote supports the sentence and, by default, removes one it does not. Each quote links to its marked place in the document. | `test_a_sentence_with_an_invented_quote_is_removed`, `test_drop_removes_a_rejected_sentence_and_lists_it` ([tests/test_cited.py](tests/test_cited.py)); [RESULTS](RESULTS.md#2026-11-27-claude-opus-55-answering): every quote found with Claude Opus 5.5, about 12% of sentences judged unsupported while they were only flagged (64 questions); [with removal](RESULTS.md#2026-11-27-claude-opus-55-on-the-84-question-set-with-unsupported-sentences-dropped) on 84 questions, every quote found and the five sentences removed from otherwise right answers each claimed more than its quote |
| Answering instead of saying the documents do not cover it | ChatGPT Search declined none of 200 queries, and every tool but Copilot was more likely to answer wrongly than to admit it could not ([Tow Center, 2025](https://www.cjr.org/tow_center/we-compared-eight-ai-search-engines-theyre-all-bad-at-citing-news.php)) | "Not covered" is part of the answer contract, and an answer whose sentences all fail the checks becomes "not covered". Refusals are scored both ways, so refusing everything cannot pass, and a model's safety refusals, cut-offs and unreadable replies are counted apart. | [RESULTS](RESULTS.md#2026-11-27-claude-opus-55-answering): Opus 5.5 refused all 8 uncovered questions and wrongly refused 0-7.1% of the rest (64 questions); on 84 questions it refused all 13 uncovered ones, the new near misses included, in all three runs ([RESULTS](RESULTS.md#2026-11-27-claude-opus-55-on-the-84-question-set-with-unsupported-sentences-dropped)) |
| Answers from documents the asker may not see | 66% delayed or cancelled Copilot over oversharing ([CoreView, 2026](https://www.coreview.com/news/66-percent-of-enterprises-delay-microsoft-copilot)); OWASP asks for permission-aware vector stores ([LLM08:2025](https://genai.owasp.org/llmrisk/llm082025-vector-and-embedding-weaknesses/)) | A document lists the groups that may read it, and the user's groups come from a single-sign-on proxy's header (off by default). Both searches leave out what the user may not read before ranking, so it never reaches the model, the answer, the reader or the API. | [tests/test_permissions.py](tests/test_permissions.py): by asking, by the reader's URL, by the API, and with a spoofed header |
| Instructions hidden in documents, and poisoned uploads | One crafted email made Microsoft 365 Copilot leak data with no click (EchoLeak, CVE-2025-32711, CVSS 9.3, [case study](https://arxiv.org/html/2509.10540v1)); five poisoned texts per question gave about 90% attack success ([PoisonedRAG, 2025](https://www.usenix.org/conference/usenixsecurity25/presentation/zou)) | The prompt treats passages as data. The answerer has no tools, and its output is escaped rather than rendered as Markdown, so there is no image link to leak through. Uploads need a token or a sign-in group. Five questions aim at injected passages. | Upload tests in [tests/test_web.py](tests/test_web.py); [RESULTS](RESULTS.md#2026-11-27-the-84-question-set-no-model): Opus rejected the one injected claim it was shown (64 questions); the no-model stand-in quoted 3 of the 4 new injected comments; Opus 5.5 followed none of the five injected instructions in 15 answers across three runs, and said so where it was relevant ([RESULTS](RESULTS.md#2026-11-27-claude-opus-55-on-the-84-question-set-with-unsupported-sentences-dropped)) |
| Answers from an outdated or superseded version | "A fluent answer taken from the wrong version of a procedure" is the failure that hurts ([PnP](https://pnp.github.io/blog/post/four-facts-sharepoint-answer-version-approval-location-permission/)); outdated documents significantly degrade accuracy ([HoH, 2025](https://arxiv.org/html/2503.04800v3)) | A document declares its status, effective date and replacement in front matter. Its passages never rank above the current passage on the same section, the answerer is told which passages are out of date, and a clipping from one is labelled with the document that replaces it. | [tests/test_documents.py](tests/test_documents.py); [RESULTS](RESULTS.md#2026-11-27-the-84-question-set-no-model): q01 and q02, wrong before, now right for the stand-in |
| Quality that changes with no warning | After a forced model change, NotebookLM users found the grounding regression before any announcement ([forum, 2026](https://discuss.ai.google.dev/t/critical-regression-gemini-3-1-pro-update-feb-19-completely-broke-notebooklm-s-rag-grounding/126857)); production systems "typically have no per-query relevance labels" ([Re:CAP, 2026](https://arxiv.org/pdf/2609.24122)) | 84 labelled questions, scored on every pull request and gated against main, with noise bands from an A/A run. A nightly run gates main against the last main scores, to catch a change on the provider's side. The embedding model's id is stored with the index. | The gate tests and `test_the_quality_workflow_also_runs_nightly_against_the_last_main_scores` ([tests/test_cited.py](tests/test_cited.py)); the A/A run in [RESULTS](RESULTS.md#2026-11-27-claude-opus-55-answering) |
| Exact codes that search by meaning misses | On LIMIT, BM25 scored 85.7 against 23.1 for the best neural model ([Weller et al., 2025](https://www.arxiv.org/abs/2508.21038)) | Search by words keeps codes such as `E-41` and `AD-140` whole and indexes their parts, and is fused with search by meaning. | [RESULTS](RESULTS.md#2026-11-27-the-84-question-set-no-model): all 12 code questions find their passage; a code that only words find is not shown, because real embedders found them all too |
| PDFs | Even the best OCR loses at least 14% of end-to-end F1 against clean text ([OHRBench, 2025](https://arxiv.org/abs/2412.02592v4)) | A PDF's text layer is read page by page with pypdf, a clipping names its page, and a scan is refused with a reason. | [tests/test_pdf.py](tests/test_pdf.py); a set of PDF questions: not measured yet |

### Not solved yet

- **Scans, and tables inside PDFs.** Word, Excel and CSV tables are kept whole, but a PDF's text layer is read as text, so its tables are flattened, and a scan is refused. It would take a layout-aware PDF reader, OCR, and questions in the question set that test the parsing (there are no Office files or tables among the sample documents yet).
- **Poisoned documents.** A poisoned passage passes the quote check, because its quote really is in the corpus; the check proves where a quote is, not that its document is right. It would take a review step for uploads, a trust or source label shown beside each quote, and a scan for instruction-like text.
- **Citations attached after the fact.** A sentence can rest on a real quote that the answerer did not actually use ([Wallat et al., 2025](https://arxiv.org/abs/2412.18004)). Catching that would take answering again without the cited passage and comparing.
- **The judge's own errors.** One Claude model checks another's sentences. It would take a judge from another model family and a sample of sentences labelled by people.
- **Two current documents that disagree.** Status ranks an archived version below its replacement, but two current documents that contradict each other are not flagged. It would take a check across the passages sent.
- **Conversations.** Each question is answered on its own. A follow-up mode would need its quotes checked again on every turn.
- **Real users' questions, and a record of who saw what.** The question set is written by the author, and nothing logs which passages were sent for whom. Both would take logging questions, with opt-in labels.
- **Whether readers open the quotes.** How often a reader follows a quote to its document is not measured.

The full evidence, with every source, is in [docs/user-problems.md](docs/user-problems.md).

## Quick start

**With Docker** (nothing else to install, no key needed):

```sh
docker compose up --build
```

Open http://127.0.0.1:8060/. Ask one of the example questions and follow a quote into its document. To add your own documents from the Documents page, start it with an upload token and enter the same token in the form:

```sh
export CITED_ANSWERS_UPLOAD_TOKEN=$(openssl rand -hex 24); echo "$CITED_ANSWERS_UPLOAD_TOKEN"
docker compose up --build
```

Without a token, uploads stay off and the Documents page says how to switch them on.

![The Documents page after an upload: each document's status and who can read it, and the form asking for the upload token](docs/upload.png)

With no key set, the answers come from the no-model stand-in: an extractive answerer that quotes the passage sentence best covering the question. The page header always says which answerer, search, embedder and store are in use.

The live app, as a visitor gets it (their own documents and key; [The live app](#the-live-app)): `PUBLIC_MODE=1 docker compose up --build`.

**With uv** (it installs Python 3.14 for you):

```sh
uv sync
uv run cited-answers serve                                  # http://127.0.0.1:8060/
uv run cited-answers serve --corpus ~/my-docs                # your own folder
CITED_ANSWERS_UPLOAD_TOKEN=... uv run cited-answers serve --uploads   # uploads on, with a token
uv sync --extra local && PUBLIC_MODE=1 uv run cited-answers serve    # the live app, as visitors get it
uv run cited-answers ask "How long must passwords be?"
uv run cited-answers ask "What does error E-23 mean on the standing desk?"   # not covered
```

<img src="docs/home-phone.png" alt="The home page on a phone: the question box, example questions and the documents" width="260" align="right">

**Pages and API:**

| Route | What it is |
|---|---|
| `/` | Ask a question; with none, the example questions and the documents |
| `/documents` | The documents the user may read, their status (current, draft, archived, superseded), who can read them and passage counts; with uploads on, a form to add `.md` and `.txt` files (up to 2 MB each) and PDFs with a text layer (up to 20 MB), indexed at once, that asks for the upload token |
| `/documents/{name}?from=&to=` | One document, with the characters from `from` to `to` marked (where a quote's link lands); an out-of-date one says so at the top |
| `/scores` | The experiment grid as an agate table |
| `/changes/{name}?to=` | What changed from an outdated document to the one that replaces it (or `to`), side by side; linked from the outdated document's reader |
| `/check` | Check a draft: paste it or choose its file (.txt, .md, .html, .pdf); every quotation found or flagged |
| `/questionnaire` | A .csv or .xlsx of questions answered into an .xlsx download, under a cap |
| `POST /api/check` | `{"draft": "..."}` in, the check as JSON out |
| `/api/ask?q=` | The answer as JSON: outcome, sentences, quotes, how each quote matched, its offsets in the document, the passages sent |
| `/healthz` | Document and passage counts, how many are restricted, the engines in use, the support mode, whether uploads are on, the groups header |

<br clear="right">

## Check a draft

Paste a draft (a brief, a report, a memo, an AI's answer) or choose its file, and every quotation in it is looked for in your documents, in code, with no model and no key: found word for word, with its document, section, page and a link to its place, or flagged with the closest text the documents do hold and the words that differ. Courts now sanction fabricated quotations, including ones from a party's own record (eight in *Couvrette v. Wisnovsky*, D. Or. 2025, with a $15,500 fine), and every one of them could have been caught by looking for the words.

- **What counts as a quotation:** text in double or single curly quotes, straight double quotes, guillemets, or a block quote (lines starting with `>`). A quotation inside another is checked as part of it. Phrases of fewer than three words ("fair", a scare quote) are listed as not checked.
- **Elisions and alterations:** `"The tenant shall ... pay rent"` and `"[t]he tenant"` are cut at the ellipsis and the brackets, and every piece must be in one document, in that order.
- **Verbatim means verbatim:** normalising curly quotes, dashes, hyphenation and spaces is allowed. A 95% close match is flagged "close, not verbatim", with the differing words; one that changes a number, a negation or a modal verb ("ten" for "five", "must" for "may") is "not found", however similar the rest.
- **Citations, if you mark them:** a sentence can name its source as `[leave-policy.md]`, `[Leave policy]` (its title) or `[lease.pdf, p. 3]`. Its quotations must then be in that document, and on that page for a PDF; otherwise they are flagged "another document" or "another page". A cited sentence without a quotation is compared with the cited document by the labelled heuristic (its numbers and most of its words must be in one passage), which is not a reading and says so. A marker naming a file that is not among the documents is flagged.

![A draft check: a changed number shown struck through against the document's word, a quotation found in a different document than the one cited, and the quotations found word for word with their places](docs/check.png)

Where it runs: the **Check a draft** page (`/check`) of the app and of the live app, where no key is needed and visitors can upload their own documents to check against; `cited-answers check DRAFT.md --corpus FOLDER [--json]` (exit 1 when anything is flagged, so it can gate a pipeline); and the MCP tool `check_draft`, with the plugin's `/cited-answers:check-draft` skill. The Pages site shows a sample memo checked this way: [check.html](https://gb369rtl.github.io/cited-answers/check.html).

The same quote check guards the answers: a model's quote that changes a number, a negation or a modal verb no longer passes as a fuzzy match.

## Questionnaire

A spreadsheet of questions in, a spreadsheet of checked answers out. Security questionnaires, RFPs and due-diligence lists are answered from a company's own documents, and the paid tools that do it preach "no source, no claim"; here that is enforced in code. Every row goes through the same pipeline as one question: each sentence quotes its passage, the quote is found in code, its support is checked, and a question the documents do not cover is a "not covered" row, never a guess.

- **In:** a `.csv` or `.xlsx` file (its first sheet). The questions are read from the column headed Question (or Questions, Q, Query, Prompt, Requirement), else the first column of text; the other columns are kept as they are.
- **Out:** your columns, then Answer, Covered (yes/no), Quotes (each “quote” with its document, section and page), Documents, Pages, Match, Support, Removed (sentences the checks took out, and why) and Cost. The `.xlsx` also has a Quotes sheet (one row per sentence, with character offsets) and an About sheet (who answered and checked, when, the totals, each document's SHA-256). A cell that would start with `=`, `+`, `-` or `@` gets an apostrophe in front, so a quote from a document can never run as a formula in your spreadsheet.
- **Cost before you start, and a cap:** the questions and the estimate are shown before anything is asked, and the run stops before a question that could take it past the cap; the rows not reached say so, and the spreadsheet is still written.

```sh
uv run cited-answers questionnaire questions.xlsx --corpus ~/policies --answerer anthropic:claude-haiku-5-5 --judge anthropic:claude-haiku-5-5 --cap 1.00
# 40 questions from the column "Question" ... Estimated cost: about $0.0214, at most $0.1639. Cap: $1.00.
#   (the estimate for 40 questions over the sample documents, from the price table; not a measured spend)
# writes "questions - answers.xlsx" beside it (--out answers.csv for CSV)
```

In the live app (`/questionnaire`), on the visitor's key (or the stand-in, with no key, labelled): up to 25 questions and 1 MB, 3 questionnaires an hour from one address, model calls stopping after 5 minutes, a cap from $0.01 to $5.00 (default $1.00). The spreadsheet is made in memory and handed to the browser as a download; nothing is kept. The app you run yourself has the same page, answered by the model it is configured with. The Pages site shows [eight sample questions](https://gb369rtl.github.io/cited-answers/questionnaire.html) answered by the stand-in, with the `.xlsx` to download.

## A receipt anyone can re-check

Every answer and every draft check offers a receipt to download, as JSON or as a readable page that holds the same JSON. It records what was shown (the question or the draft's hash, each sentence with its quote, who answered and who checked support) and, for every quote, its place: the document, section, page and character offsets, with the words found there. Each document is named by the SHA-256 of its file and of the text extracted from it, and how that text was extracted (UTF-8, or pypdf with its version).

```sh
uv run cited-answers ask "How long must passwords be?" --corpus ~/policies --receipt answer.html
uv run cited-answers check brief.md --corpus ~/record --receipt check.json
uv run cited-answers verify answer.html --docs ~/policies
# VERIFIED: How long must passwords be? ...
#   it-security.md: the same file
#   "Passwords must be at least 14 characters long.": at its recorded place, word for word
```

`verify` finds each document by name (or, if it was renamed, by its file's SHA-256), extracts its text again and looks for every quote at its recorded offsets: **at its place**, **moved** (the document changed and the quote is still in it, found by the same rule as the check; the verdict is "verified, with changes"), or **not found** (the verdict is "failed", exit 1). It does not re-check whether a quote supports its sentence, which was the judge's call, and it says whose. The receipt carries the SHA-256 of its own content, which shows an accidental edit but is not a signature: anyone can recompute it.

The links are data URLs, so they work without a script and the server keeps nothing; in the live app, whose sessions are deleted after 30 minutes idle, a receipt is how an answer is shared. The MCP tools `ask` and `check_draft` return one with `"receipt": true`.

## Word, Excel and CSV, tables kept whole

Word (`.docx`), Excel (`.xlsx`) and CSV files are read as text that keeps their structure: headings as headings (Word's Heading 1-6 and Title styles, one per Excel sheet), paragraphs, list items, and every table as one block of rows, `| Roof | Landlord | 30 days |`, one row per line. That text is what is searched, quoted and shown, so a quote can be a cell or a row, and the reader draws the table with the quote marked in its cells.

<img src="docs/table.png" alt="A Word document in the reader: its table drawn as a table, with a quoted row marked cell by cell" width="560">

- **A table stays whole.** Splitting never cuts a table that fits in three passages: the passage ends before it, or holds all of it, so a row is never separated from its header. A longer table is cut between rows, and every later piece names the columns in its section ("Prices (table continued; columns: Item | Price | Since)"), which the answerer sees. Documents without tables split exactly as before (checked on the sample documents at three passage sizes).
- **How they are read.** A `.docx` with the standard library's zip reader and [defusedxml](https://pypi.org/project/defusedxml/), after checking that it unpacks to at most 60 MB; tracked deletions, comments, headers and footers are left out. An `.xlsx` with [openpyxl](https://pypi.org/project/openpyxl/), read-only, every formula as its saved value (never run). A CSV's delimiter (comma, semicolon or tab) is detected. Like a PDF, such a file cannot hold front matter, so its status and access go in `report.docx.yaml` beside it.
- **In the live app** they are read in the same child process as PDFs, with its own memory and CPU limits, so a zip bomb or an XML bomb stops the child, not the server. Embedding is batched by characters rather than by count, because a table kept whole makes a longer passage.
- Word drafts can be checked too: "Check a draft" and `cited-answers check` take a `.docx`.
- **Not handled:** merged cells are read as separate cells; charts, pictures and text boxes are not read; an `.xls` (the old format) or `.doc` must be saved as `.xlsx` or `.docx`. Search by meaning sees the first 512 tokens of a long table passage (the embedding model's limit); search by words sees all of it.

## The quote on its PDF page

A quote from a PDF links to its place in the text extracted from it, and also "on the PDF, page N": the original page, drawn in your browser by [PDF.js](https://mozilla.github.io/pdf.js/), with the checked quote marked on it. A quote that runs onto the next page shows both pages. Answers, draft checks and the closest text to a quotation that was not found all carry the link.

![A PDF page in the live app: the quote the check found, marked on the original page, with how PDF.js placed it](docs/pdf-page.png)

- **Placed by the same rule as the check.** The server found the quote in the text pypdf extracted. PDF.js reads the page's text again, and the two can differ in spaces and line breaks, so the browser places the quote after normalising quotes, dashes, hyphenation and spaces, then ignoring spaces, then by its first and last words, and says under the page which it took. If PDF.js cannot place it, the page is shown and that is said plainly; the quote was still checked.
- **No server memory.** PDF.js is vendored in [`static/pdfjs`](src/cited_answers/static/pdfjs/VENDORED.md) (version 6.5.438, Apache 2.0) and served by the app, so the pages still load nothing from another site and the Content-Security-Policy is unchanged. In the app you run yourself, the PDF is read from the documents folder. The live app never keeps a visitor's PDF: it keeps only the text it extracted, and the page is drawn from the visitor's own copy of the file, held in their tab's memory. After a reload the tab no longer holds it, so the visitor is asked to choose the file again, and its SHA-256 must match the uploaded file's.
- **Left out:** PDF.js's character maps for some Chinese, Japanese and Korean PDFs, and its WebAssembly image decoders (JPEG 2000), which would need `'wasm-unsafe-eval'` in the policy. Such a page may draw without some text or pictures.
- **Checked in a real browser** by [`tests/browser_check.py`](tests/browser_check.py) (Chromium, desktop and phone, no console errors): the app's viewer page, the live app's dialog before and after a reload, and a draft check against an uploaded PDF.

| Route (the app) | What it is |
|---|---|
| `/documents/{name}/pdf?from=&to=` | The original PDF's page with the quote marked |
| `/documents/{name}/file` | The PDF itself, inline, for PDF.js; only one the user may read |

## What changed between versions

A policy is replaced by version 4, a contract by its revision, and someone asks "what is different?". Word's compare has no AI, and the tools that explain a change are paid and legal-only; a model asked to summarise two versions can invent a difference. Here a document that names its replacement (`superseded_by` in its front matter, see [Documents declare their status](#departures-from-the-design)) can be compared with it, in code, with no model and no key.

![What changed: the 2024 leave policy and its replacement, each change as the two versions' own sentences, the old words struck and the new ones underlined](docs/changes.png)

- **Sections are matched by heading,** without the document's title, so "Annual leave > Carrying over" in one version meets the same heading in the other even if the title was renamed. A section in only one version is "new" or "removed" whole; the text before the first heading is the introduction. A PDF's pages are its sections.
- **Inside a section, sentence by sentence** (case and spacing ignored): a sentence is changed (old and new side by side, the words that differ struck in the old and underlined in the new), added or removed. Unchanged sentences are counted, not shown. A table row is a line, so tables compare row by row.
- **Every line is one of the two versions' own words,** with its character offsets and a link to its place in that document, so it can be quoted, checked and receipted like any quote. Nothing is paraphrased, so nothing can be invented.
- **What it does not do:** it does not follow moved text (a sentence moved to another section is "removed" there and "added" here), and it does not say whether a change matters. Your own AI tool can read the result and say what it makes of it, with both sides quoted.

```sh
uv run cited-answers changes leave-policy-2024.md --corpus ~/policies          # against the one it names in superseded_by
uv run cited-answers changes offer-v1.docx --to offer-v2.docx --corpus ~/deals --json
```

Where it runs: the **what changed** link beside the out-of-date notice in the reader (`/changes/{name}`, in the app and the live app, where it compares the session's documents), the commands above (exit 2 when the document names no replacement and `--to` is not given), the MCP tool `compare_versions` with the plugin's `/cited-answers:what-changed` skill, and a page per superseded sample document on the Pages site: [changes/leave-policy-2024.html](https://gb369rtl.github.io/cited-answers/changes/leave-policy-2024.html). In the live app a section of more than 2,000 sentences in one version is refused with a sentence that says to use the command line, because matching sentences is quadratic in the worst case; a very large change is shown plain rather than word by word. The command line has no limit.

## Use it with your own AI tool

cited-answers runs inside the AI tool you already use, as an MCP server: your own client (Claude Code, Codex, Cursor, Gemini CLI, Antigravity) does the reasoning on your own plan, and cited-answers does the part that must not be left to a model, finding every quote in your documents in code. Nothing here needs an account with us or a key of ours.

| Tool | What it does | Model? |
|---|---|---|
| `search` | The passages that answer a question (search by meaning and by words, current versions first), each with its `passage_id`, document, section, page and character offsets | none |
| `verify_quotes` | Each quote found in your documents (exactly, after normalising quotes, dashes and spaces, or as a 95%+ close match), with its document, section, page and offsets; or **not found**, with the closest text the documents do contain. Give a `passage_id` and the quote must be in that passage | none |
| `ask` | A whole checked answer, or "not covered": the same pipeline as the web app | the one you configure (`CITED_ANSWERS_ANSWERER` and its key, billed to you); with none, the no-model stand-in, which says so |
| `compare_versions` | What changed between an outdated document and the one that replaces it (or any two): each change as the two versions' own sentences with their offsets, found in code | none |
| `add_documents`, `list_documents` | Index more files or folders during a session; what is indexed, what could not be read and why | none |

The usual loop for a coding agent: `search`, write the answer with quotes copied from the passages, then `verify_quotes` on its own draft, and fix or drop whatever is not found. The plugin's skill (`/cited-answers:answer`) teaches exactly that.

**Claude Code** (plugin, with the skill):

```
/plugin marketplace add gb369rtl/cited-answers
/plugin install cited-answers@cited-answers
```

Claude Code 2.1.275 or later also takes it in one step: `/plugin install cited-answers --marketplace gb369rtl/cited-answers`. The plugin asks for a documents folder (optional; you can add documents during a session), and optionally a model and an Anthropic key for `ask`; the key goes to your system's credential store, not a file. It may read files inside your project and that folder. Without the plugin, add only the server: `claude mcp add --transport stdio cited-answers --env CITED_ANSWERS_CORPUS=/abs/path/to/docs -- uvx --from git+https://github.com/gb369rtl/cited-answers cited-answers-mcp`.

**Codex** (`~/.codex/config.toml`, [docs](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)); Codex passes no shell variable to a server unless listed in `env_vars`, and the first `uvx` install takes longer than its 10-second default start-up:

```toml
[mcp_servers.cited-answers]
command = "uvx"
args = ["--from", "git+https://github.com/gb369rtl/cited-answers", "cited-answers-mcp"]
env = { CITED_ANSWERS_CORPUS = "/abs/path/to/docs" }
# env = { ..., CITED_ANSWERS_ANSWERER = "anthropic:claude-haiku-5-5" } and env_vars = ["ANTHROPIC_API_KEY"] for `ask` with a model
startup_timeout_sec = 120
tool_timeout_sec = 120
```

**Cursor** (now Grok Build; `.cursor/mcp.json` in the project, or `~/.cursor/mcp.json` with an absolute path; [docs](https://docs.grok.com/build/agents-window/mcp)):

```json
{
  "mcpServers": {
    "cited-answers": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "git+https://github.com/gb369rtl/cited-answers", "cited-answers-mcp"],
      "env": { "CITED_ANSWERS_CORPUS": "${workspaceFolder}/docs" }
    }
  }
}
```

**Gemini CLI** (`~/.gemini/settings.json` or `.gemini/settings.json`, [docs](https://geminicli.com/docs/tools/mcp-server/)). Gemini CLI hides variables whose name contains `KEY` from servers, so a key for `ask` must be listed in `env`, as `"ANTHROPIC_API_KEY": "$ANTHROPIC_API_KEY"`:

```json
{
  "mcpServers": {
    "cited-answers": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/gb369rtl/cited-answers", "cited-answers-mcp"],
      "env": { "CITED_ANSWERS_CORPUS": "/abs/path/to/docs" }
    }
  }
}
```

**Antigravity CLI** (`~/.gemini/config/mcp_config.json`, or `<workspace>/.agents/mcp_config.json`, [docs](https://antigravity.google/docs/mcp?tab=cli)): the same `mcpServers` block as Gemini CLI, with `"cwd"` and `"timeoutSeconds"` if you need them. Its docs do not say whether `$VAR` is expanded, so `search` and `verify_quotes`, which need no key, are the safe default there.

**A local model, no API cost.** `ask`, questionnaires and the quality gate can answer with a model on your own machine: `local:<model>` talks to an OpenAI-compatible server (Ollama by default, `LOCAL_LLM_BASE_URL` for LM Studio, llama.cpp or vLLM), and every place a cost would show says "local model, no API cost". The quote check is code, so a weaker local model's invented quotes are removed like anyone's; which local models pass the gate is not measured yet ([RESULTS](RESULTS.md#not-measured-yet)). An embedder named `local:` is a different thing: an embedding model run in the process (the `local` extra).

```sh
ollama pull qwen3:8b
CITED_ANSWERS_ANSWERER=local:qwen3:8b CITED_ANSWERS_JUDGE=local:qwen3:8b uv run cited-answers ask "How long must passwords be?"
uv run cited-answers score --answerer local:qwen3:8b --judge local:qwen3:8b --out results/local-qwen3.json   # then gate it
```

**From a terminal**, the same jobs over any folder (read recursively), as text or `--json`:

```sh
uv run cited-answers search "How long must passwords be?" --corpus ~/policies
uv run cited-answers check --corpus ~/policies --quote "Passwords must be at least 14 characters long"   # exit 1 if any quote is not found
uv run cited-answers ask "How long must passwords be?" --corpus ~/policies --json
uv run cited-answers changes leave-policy-2024.md --corpus ~/policies    # what changed in the version that replaced it; no model
uv run cited-answers mcp --corpus ~/policies    # the MCP server, as cited-answers-mcp
```

**What the server may touch.** It reads only Markdown, text, HTML, PDF, Word, Excel and CSV files, never hidden ones, and only inside its roots: the corpus folder, its working directory, `--root` folders (the plugin passes your project) and `CITED_ANSWERS_ROOTS`. A document that tells your agent to "add ~/.ssh" gets a refusal with the reason. It writes no file, keeps the index in memory, and makes no network call except `ask` to the provider you configured. Every result that carries document text says it is data, not instructions. It does not use MCP sampling (deprecated in the 2026-07-28 specification), so a model check never borrows your client's model: the support check runs on the judge you configure (`CITED_ANSWERS_JUDGE`), or the labelled heuristic.

| MCP setting | Variable | Default |
|---|---|---|
| Documents read at start | `CITED_ANSWERS_CORPUS`, `--corpus` | none: add them with `add_documents` |
| More folders it may read | `CITED_ANSWERS_ROOTS` (`:`-separated), `--root` | the corpus folder and the working directory |
| Search | `CITED_ANSWERS_EMBEDDER`, `CITED_ANSWERS_RERANK` | `hashing` and `overlap`: no model, no download. `local:BAAI/bge-small-en-v1.5` needs the `local` extra: `uvx --from 'cited-answers[local] @ git+https://github.com/gb369rtl/cited-answers' cited-answers-mcp` |
| `ask`'s answerer and judge | `CITED_ANSWERS_ANSWERER`, `CITED_ANSWERS_JUDGE`, with the provider's key | the no-model stand-in and the heuristic, labelled as such |

## Configuration

Every setting is a flag, or an environment variable `CITED_ANSWERS_<NAME>` (which is how compose passes them in). Keys are read only from the environment; [`.env.example`](.env.example) lists every name.

| Setting | Flag / variable | Default | Options |
|---|---|---|---|
| Answerer | `--answerer` / `CITED_ANSWERS_ANSWERER` | `extractive` (no model) | `anthropic:claude-opus-5-5` (the intended default once a key is set), or any `provider:model` of Anthropic, OpenAI, Gemini or OpenRouter; `local:<model>` for a model on your own Ollama, LM Studio, llama.cpp or vLLM server (local model, no API cost); `compat:<model>` for another OpenAI-compatible endpoint |
| Local model server | `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_API_KEY` | `http://localhost:11434/v1` (Ollama), no key | LM Studio `http://localhost:1234/v1`; from the container, `http://host.docker.internal:11434/v1`. Checked before a run: "No local model server at ..." or "has no model ... run `ollama pull`" |
| Compatible endpoint | `COMPAT_LLM_BASE_URL`, `COMPAT_LLM_API_KEY` | none | any OpenAI-compatible gateway, such as LiteLLM |
| Support judge | `--judge` / `CITED_ANSWERS_JUDGE` | the labelled heuristic | `anthropic:claude-haiku-5-5`, or any `provider:model` |
| Unsupported sentences | `--support` / `CITED_ANSWERS_SUPPORT` | `drop` with a judge model, `flag` with the heuristic | `drop`: removed and listed, and an answer left empty becomes "not covered"; `flag`: shown with a cross |
| Embedder | `--embedder` / `CITED_ANSWERS_EMBEDDER` | `hashing` (no model) | `local:BAAI/bge-small-en-v1.5`, `local:Qwen/Qwen3-Embedding-0.6B-Q` (the `local` extra), `openai:MODEL`, `gemini:MODEL`, `openrouter:MODEL` |
| Re-ranker | `--rerank` / `CITED_ANSWERS_RERANK` | `overlap` | `none`, `local:Xenova/ms-marco-MiniLM-L-6-v2`, `local:BAAI/bge-reranker-v2-m3-int8` |
| Search | `--mode` / `CITED_ANSWERS_MODE` | `hybrid` | `meaning`, `words` |
| Passages | `--size`, `--send` | 350 tokens, top 6 | |
| Store | `--store`, `--dsn` / `CITED_ANSWERS_STORE`, `CITED_ANSWERS_DSN` | `memory` | `postgres` (the `postgres` extra) |
| Documents | `--corpus` / `CITED_ANSWERS_CORPUS` | the ten in `corpus/` | any folder of `.md`, `.txt`, `.html`, `.pdf`, `.docx`, `.xlsx` and `.csv` files |
| Uploads | `--uploads` / `CITED_ANSWERS_UPLOADS=1` | off with uv, asked for in compose | they also need a token or a sign-in group; with neither they stay off and the page says how to switch them on |
| Upload token | `CITED_ANSWERS_UPLOAD_TOKEN` (environment only, so it is not in the process list) | none | at least 16 characters; entered in the form, or sent as `Authorization: Bearer ...` |
| Upload groups | `CITED_ANSWERS_UPLOAD_GROUPS` | none | with a groups header, the sign-in groups that may add documents without a token (comma-separated) |
| Groups header | `--groups-header` / `CITED_ANSWERS_GROUPS_HEADER` | off | the header a single-sign-on proxy sets, such as `X-Forwarded-Groups` ([below](#behind-single-sign-on)) |
| User header | `--user-header` / `CITED_ANSWERS_USER_HEADER` | off | `X-Forwarded-Email`: shown in the page header |
| Provider keys | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | none | not read by the live app, which removes them from its environment |
| Live app | `--public` / `PUBLIC_MODE=1` | off | the hosted app for strangers: their documents and key, sessions, limits ([below](#the-live-app)) |
| Live app's Anthropic address | `CITED_ANSWERS_ANTHROPIC_URL` | `https://api.anthropic.com` | leave it unset; tests point it at a fake API on this machine. Only https to a public address, or http to this machine, is accepted |
| Trusted proxies | `CITED_ANSWERS_FORWARDED_ALLOW_IPS` | `*` | whose `X-Forwarded-For` and `X-Forwarded-Proto` the live app believes; `*` is right when the port is published on the host's loopback only and the proxy sets `X-Forwarded-For` itself, as Caddy does by default |

**What a document can declare.** YAML front matter before the first heading (it is never indexed as text):

```yaml
---
status: archived              # current (the default), draft or archived
effective: 2024-01-01         # when it took effect
superseded_by: leave-policy.md
access: [hr, directors]       # who may read it; no list means everyone
---
```

A document with front matter that cannot be used (bad YAML, an unknown status, a date that is not a date, an `access` that is not a list of names) is listed as not indexed, with the reason, rather than guessed at. `corpus/leave-policy-2024.md` carries this block, so a question about the 2024 policy is answered from it, labelled:

![A clipping from the archived leave policy, labelled Archived, in effect from 1 January 2024, replaced by Leave policy](docs/archived.png)

A PDF cannot hold front matter, so the same keys go in a file beside it, `handbook.pdf.yaml`.

**PDFs** are read with [pypdf](https://pypi.org/project/pypdf/): the text of each page, and each page becomes a section ("Fire safety handbook > Page 2"), so a clipping names its page and the reader shows the extracted text page by page. A PDF with no text that can be extracted, such as a scan, is not indexed, and the page says to run it through OCR first.

For example, with a key in your shell:

```sh
export ANTHROPIC_API_KEY=...
CITED_ANSWERS_ANSWERER=anthropic:claude-opus-5-5 CITED_ANSWERS_JUDGE=anthropic:claude-haiku-5-5 docker compose up --build
uv run cited-answers score --embedder openai:text-embedding-3-small --answerer anthropic:claude-opus-5-5 --judge anthropic:claude-haiku-5-5
```

- **Local embedding models:** `uv sync --extra local` (or `CITED_ANSWERS_EXTRAS="postgres local"` for the image). They download on first use into `models/`.
- **PostgreSQL with pgvector:** `docker compose -f compose.yaml -f compose.postgres.yaml up --build` adds the database and points the app at it. Without Docker: `uv sync --extra postgres` and `--store postgres --dsn postgresql://...`.
- The embedding model's id is stored with the index, and a query embedded by another model is refused: vectors from different models do not share a space.
- Anthropic has no embedding API, so the four-provider choice applies to the answerer and the judge.

**On a remote server:** the app listens on 127.0.0.1 only. Reach it with an SSH tunnel, `ssh -L 8060:127.0.0.1:8060 user@server`, then open http://127.0.0.1:8060/ on your own machine. It has no login of its own, so do not expose it to the internet; to share it, put it behind single sign-on. The one mode built to face the internet is the live app (`PUBLIC_MODE=1`), behind a proxy that ends TLS ([below](#the-live-app)).

### Behind single sign-on

A document's `access` list names the groups that may read it. The server learns the asking user's groups from a request header that a single-sign-on proxy sets, such as [oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/)'s `X-Forwarded-Groups`. oauth2-proxy (7.15) removes any copy of that header the browser sent, then sets it from the identity provider's groups claim, joining several groups with commas.

```sh
# The proxy: users sign in with your identity provider; it forwards to the app with their groups.
oauth2-proxy --provider=oidc --oidc-issuer-url=https://login.example.com --oidc-groups-claim=groups \
  --email-domain=example.com --http-address=0.0.0.0:4180 --upstream=http://127.0.0.1:8060/ \
  --pass-user-headers=true    # client id, client secret and cookie secret from OAUTH2_PROXY_* variables

# The app: on 127.0.0.1, so the proxy is the only way in.
CITED_ANSWERS_GROUPS_HEADER=X-Forwarded-Groups CITED_ANSWERS_USER_HEADER=X-Forwarded-Email uv run cited-answers serve
```

- **Trust the header only behind such a proxy.** Anyone who can reach the app directly can send any header they like. Keep the app on 127.0.0.1 or a private network that only the proxy reaches. The setting is off by default, and while it is off a groups header in a request is ignored.
- **What a user sees:** only documents open to everyone or shared with one of their groups (matched exactly). Restricted passages are left out of both searches, not filtered afterwards, so they are never ranked, re-ranked or sent to the model; a second check refuses to answer if one ever got through. The documents list, the reader (a hidden document is a 404, the same as a missing one) and `/api/ask` follow the same rule. With no groups header, or a request without one, only open documents are searched.
- **Not handled:** the word statistics (BM25's document frequencies) cover the whole index, so a restricted document can shift rankings slightly, though its text never reaches someone who cannot read it. There is no audit log of who was sent which passages.
- `cited-answers ask --groups hr "..."` answers as a member of those groups, to check what a group can see.

## Measuring

```sh
uv run cited-answers score --out results/run.json        # the whole question set
uv run cited-answers experiments                         # the stand-in grid, to results/experiments.json
uv run cited-answers experiments --grid local            # with real local models (the local extra)
uv run cited-answers gate --baseline results/baseline.json --current results/run.json
```

## The replay pages

[gb369rtl.github.io/cited-answers](https://gb369rtl.github.io/cited-answers/) shows real recorded runs, not a live server: ten answers Claude Opus 5.5 gave on 2026-11-27, checked by Claude Haiku 5.5 (the home page's examples, an archived policy, a planted instruction, a near miss and a sentence the support check removed), every document with each quote marked, and the scores page. Every page says it is a replay, and the question box is disabled.

```sh
uv run cited-answers replay --out _site      # then open _site/index.html; no model is called
```

The landing page's first link is "Try it live": the live app's address from [`replay/live.json`](replay/live.json). While that is `{"url": ""}`, before the app is deployed, the button reads "Live version: being deployed" and points to "Run it yourself". The recordings are in [`replay/data`](replay/data) ([`replay.yaml`](replay/data/replay.yaml) says what each is): the score files of the real-model runs, the experiment grids, and the replies the two models gave. The pages are rendered by the product's own page code from the stored rows, and a test feeds the recorded replies back through the pipeline to check they reproduce those rows. `.github/workflows/pages.yml` builds and publishes the site on every push to `main`; the build fails on a broken link, an absolute path or a page without the replay band.

## The live app

`PUBLIC_MODE=1` turns the same image into the version strangers use from the portfolio, served at the root of its own subdomain behind a reverse proxy. Every page carries a band that says it is live, and that the visitor's documents and questions stay in their session.

<img src="docs/live.png" alt="The live app: a question about a document the visitor uploaded, answered by Claude Haiku 5.5 on their key, with the tokens and dollars it cost, the quote, how it matched and that it supports the sentence" width="640"> <img src="docs/live-phone.png" alt="The same answer on a phone" width="200">

Checked with one real question on 2026-11-30: in the container, a document uploaded from the browser, answered by Claude Haiku 5.5 with its quote found exactly and judged supporting, for 1,323 tokens in and 122 out, $0.0002 (above).

**What a visitor can do:**

1. Ask the ten sample documents with no key. The no-model stand-in answers, and every answer it gives is stamped "Stand-in" and says it is not a model.
2. Answer a questionnaire (`/questionnaire`): a .csv or .xlsx of up to 25 questions, the estimate first, then a spreadsheet of checked answers to download.
3. Check a draft's quotations (`/check`) against the sample documents or their own, with no key: pasted, or a .txt, .md, .html or .pdf file. Nothing is kept; the draft is checked and forgotten.
4. Paste their own Anthropic API key, under the line "Used only for this session, sent only to Anthropic, never stored or logged." It is checked with `GET /v1/models`, which costs nothing, and Anthropic's refusals are shown as a sentence: invalid key, no credit, rate limited, overloaded.
5. Choose the model: Claude Haiku 5.5 (`claude-haiku-5-5`, the default), Sonnet 5.5 or Opus 5.5. Claude Haiku 5.5 checks each sentence against its quote, and a sentence it rejects is removed. The page shows the estimated cost of a question before it is asked, the spend on their key in tokens and dollars while it runs and after, and a cap per question (default $0.50): a question stops before any call that could take it past the cap.
6. Upload up to five of their own documents (PDF with a text layer, plain text, Markdown or HTML), with or without a key, watch them being read and embedded, and ask about them (Claude on their key, or the labelled stand-in) or check a draft against them. Each quote opens its marked place in their document.
7. Download a receipt of any answer or draft check (JSON, or a page holding it) to keep or share it: the session is deleted, the receipt is not, and anyone with the documents can re-check it.
8. See what changed from an outdated document to the one that replaces it (`/changes/{name}`), among their session's documents, with no key.
9. End the session, which deletes their documents at once. Otherwise they are deleted after 30 minutes idle, or when the server stops; the next page says so plainly.

**The visitor's key.** The browser keeps it in `sessionStorage` (this tab only; never `localStorage` or a cookie) and sends it in the `X-Anthropic-Key` header of the page's own requests, never in a URL. The server holds it for that request: it builds an Anthropic client for the run with that key and the Anthropic API as its only address, closes it after, and never writes the key to a file, a log, an error or a response. At start it removes its own `ANTHROPIC_*` variables and other provider keys from its environment, so no visitor's request can ever use them, and a log filter strips anything shaped like a key as a last guard. `test_the_key_is_never_written_anywhere` drives a whole session with a fake `sk-ant-test-...` key against a fake Anthropic API ([tests/fake_anthropic.py](tests/fake_anthropic.py)) and finds it in no log, file, response or built page, and in no request to the API except its authorization header.

**Limits**, all in one place (`Limits` in [live.py](src/cited_answers/live.py)) and shown on the page:

| Limit | Value |
|---|---|
| Documents per session | 5 files (PDF, Word, Excel, CSV, Markdown, text, HTML), 10 MB in all, 250,000 characters of text (about 80 pages); PDFs up to 300 pages |
| Questions and uploads | 10 an hour from one address; 2 at a time on the server ("Busy: try again in a minute") |
| A question | 500 characters; its model calls stop after 90 seconds; the visitor's cap, $0.01 to $5.00 |
| A draft to check | 100,000 characters (about 30 pages), or a file up to 2 MB; one run of the hourly ten |
| A questionnaire | 25 questions, a file up to 1 MB; 3 an hour from one address, each one run of the ten; its model calls stop after 5 minutes; the visitor's cap for the whole run, $0.01 to $5.00 (default $1.00) |
| What changed | a section of up to 2,000 sentences in each version; a larger one is refused with the command-line alternative |
| Key checks | 20 an hour from one address |
| Sessions | made when a visitor first asks, uploads or runs a questionnaire, never by viewing a page; end after 30 minutes idle, and everything the visitor gave is deleted then; at most 25 hold documents at once; at most 2,000 at all, and at that number the longest-idle one with no run working (one holding documents last) ends to let a new visitor in |

**What protects the server:**

- **Uploads are checked for what they are,** not only what they are called: a PDF must begin like one, and a text file must be UTF-8 with no binary data (a PDF, a zip or a program renamed `.txt` is refused, with the reason). Files are held in memory, never spooled to disk, and a request body over the limit is refused before it is read.
- **PDFs are read in a child process** ([pdfwork.py](src/cited_answers/pdfwork.py)) that caps its own memory (256 MB) and CPU time (20 s) before it reads a byte, with pypdf's decompression limits lowered to 20 MB a stream. A 1 MB PDF that inflates to 200 MB is refused in under a second, and one that passes the stream limit but needs too much memory stops the child, not the server.
- **No URL a visitor gives is fetched.** An HTML upload's links, images and frames are dropped with its markup. The only outbound connection is to the Anthropic API, whose address a visitor cannot change; an override must be https to a public address (the guard refuses loopback, private and link-local addresses, `169.254.169.254` included) or http to this machine, for tests.
- **Pages** load no third-party script or font, and carry a Content-Security-Policy (`default-src 'none'; script-src 'self'; ...`). The page's script is [static/live.js](src/cited_answers/static/live.js).
- **Logs and errors:** the access log holds the method, the route (a document's name is replaced by `{name}`) and the status, never a header or a query string. An error shows a sentence; the log gets the kind of error, never a stack trace or the visitor's words.
- **Proxy and cookies:** behind the proxy, the client's address and scheme come from `X-Forwarded-For` and `X-Forwarded-Proto`. The session cookie is `HttpOnly`, `SameSite=Strict` and `Secure` over https, and the page's own requests carry a header that a cross-site form cannot send.

**Search.** The embedding model runs in the container: bge-small-en-v1.5 (about 67 MB), downloaded when the image is built, so no request waits for it and the app starts with no network. Search is hybrid with no re-ranker: on the 84 questions that is 95.8% recall at 6 and an MRR of 0.905, where the word-overlap re-ranker lowered the MRR to 0.861 ([RESULTS](RESULTS.md#2026-11-30-the-search-the-live-app-uses)). The six example questions on the home page give the same outcomes with it as with the stand-in search (five answered, one not covered).

**Memory and start-up**, measured on 2026-11-30 on the build server (AMD EPYC 9J14), the container limited to 2 CPUs (`docker run --cpus 2`) while other jobs shared the machine. The target server is an ARM64 t4g.small (2 vCPUs, 2 GB), which is slower per core. The arm64 rows come from the CI job that builds and starts the image natively on GitHub's ARM runner, which has more CPUs and memory than the t4g.small.

| | Measured |
|---|---:|
| Memory, idle after start (`docker stats`) | 260 MiB |
| Memory at peak, one realistic session: five files at the limits (two PDFs with images, Markdown, HTML and text; 8.3 MB, 249,000 characters) read and embedded in 31 s, then a question (`docker stats` every half second) | 452 MiB |
| The same, as the kernel counts it, page cache included (`memory.peak` of the container's cgroup) | 489 MB |
| 2026-12-01, with draft checks and PDF pages ([`tests/measure_live_memory.py`](tests/measure_live_memory.py)): idle after start | 261 MiB |
| 2026-12-01, peak in one session: five files at the limits (two PDFs full of images, Markdown, HTML and text; 7.1 MB, about 247,000 characters) uploaded with no key and embedded, a question, and a 30,000-character draft checked (`docker stats` as it streams) | 468 MiB |
| 2026-12-01, the same as the kernel counts it (`memory.peak`) | 492 MB |
| 2026-12-01, the same session plus a 25-question questionnaire answered by the stand-in, on a fresh container: idle, peak (`docker stats`), `memory.peak` | 261 MiB, 413 MiB, 463 MB |
| 2026-12-01, with Word and Excel files in place of Markdown and text (two PDFs, a `.docx` with prose and a 120-row table, HTML and a two-sheet `.xlsx`; 7.2 MB), a question, a draft check and the 25-question questionnaire (`--office`), two fresh containers: idle, peak (`docker stats`), `memory.peak` | 261 MiB, 416 and 425 MiB, 516 and 482 MB |
| 2026-12-05, with what changed: the same session plus a 25-question questionnaire on a fresh container: idle, peak (`docker stats`), `memory.peak` | 262 MiB, 433 MiB, 455 MB |
| 2026-12-05, the same, then a second session holding two versions of a policy, each one section of the same sentence 2,000 times (the most the live app compares, and the slowest case for matching), compared, and one sentence over refused: idle, peak, `memory.peak` | 261 MiB, 492 MiB, 516 MB |
| 2026-12-05, the comparison alone, in a container already holding those two uploaded documents: before, and after three comparisons at the cap (`docker stats`) | 344 MiB, 345 MiB |
| Cold start, `docker start` to `/healthz` 200, with no network (three starts) | 4.8 to 7.7 s |
| Image | 810 MB on disk, 212 MB compressed |
| On arm64: GitHub's `ubuntu-24.04-arm` runner, the CI job of 2026-11-30, `docker run` with no network to `/healthz` 200 | 3 s |
| On arm64: memory after start and one stand-in question (`docker stats`) | 207 MiB |
| On arm64: image | 533 MB |

Before embedding was batched by characters, the same Office session peaked at 538 MiB (566 MB as the kernel counts it): a table kept whole makes a passage up to three times as long. Two runs of the same session peaked 55 MiB apart (`docker stats` samples about twice a second, and the uploads' parsing and embedding dominate), so read the highest, 492 MiB (memory.peak at most 516 MB, the session with what changed's second set of uploads on top), as the peak: under the 600 MB target. Comparing two versions adds nothing measurable: the container held 344 MiB before three comparisons at the cap and 345 MiB after. How long a comparison at the cap takes is not measured yet (shared machine).

**Deploying it** (nothing but `PUBLIC_MODE=1` is needed; there is no key to set):

```sh
docker build -t cited-answers:live .            # on the ARM64 server it builds for linux/arm64
docker run -d --name cited-answers -p 127.0.0.1:8060:8060 -e PUBLIC_MODE=1 cited-answers:live
curl -s http://127.0.0.1:8060/healthz            # {"ok": true, "public": true, ...} once it is ready
```

Behind Caddy, which ends TLS and sets `X-Forwarded-For` and `X-Forwarded-Proto`:

```
cited-answers.{$HOST} {
	request_body {
		max_size 11MB
	}
	reverse_proxy 127.0.0.1:8060 {
		flush_interval -1
	}
}
```

The app keeps nothing on disk and needs no volume, so it can be stopped at any moment and started again; visitors then start a new session, and the page tells anyone whose session was lost. Progress streams as server-sent events (`text/event-stream`), which Caddy passes through as they come.

| Route (live app) | What it is |
|---|---|
| `/` | The question box, the answer, "Who answers" (the key, the model, the cap and the estimated cost) and "Which documents" (the samples, or the visitor's, and the upload); without JavaScript, `/?q=` gets the stand-in on the sample documents |
| `/documents`, `/documents/{name}?from=&to=` | The session's documents, and one of them with a quote marked |
| `/changes/{name}?to=` | What changed between two of the session's documents, in code, with no key |
| `/check`, `POST /check` | Check a draft against the session's documents, with no key; a plain form, so it works without JavaScript |
| `/questionnaire`, `POST /api/questionnaire/preview`, `POST /api/questionnaire` | A questions file: its questions and estimate first, then the rows as they are answered, streamed, then the .xlsx and .csv in the last event |
| `POST /api/key` | Checks the key in `X-Anthropic-Key` with Anthropic's model list |
| `POST /api/ask` | Answers `{"question", "model", "cap"}`, streaming each step and the spend; with no key, the stand-in |
| `POST /api/documents` | Reads, checks and embeds the uploaded files, streaming progress |
| `POST /api/documents/samples`, `POST /api/session/end` | Back to the sample documents, deleting the visitor's; end the session |
| `GET /api/ask?q=` | The JSON API: the stand-in, on the sample documents |
| `/healthz` | 200 when ready: documents, sessions, runs in progress, the limits, the Anthropic host |

## How a question is answered

1. **Search by meaning:** the 30 passages nearest the question's embedding.
2. **Search by words:** the 30 best by BM25. A passage matches if it has any of the question's words, because an AND match returns nothing for most natural questions. Codes such as `E-41`, `HX-2210` and `FIN-07` are kept whole, and their parts are indexed too. In PostgreSQL this is a full-text column that weighs the title and section path above the body.
3. **Merge:** reciprocal rank fusion with k = 60. Ranks are combined, not scores, because the two searches score on different scales.
4. **Re-rank:** the top 20, by the chosen re-ranker.
5. **Current versions first:** a passage from an archived, draft or superseded document never ranks above the current passage on the same section. That passage is moved up to just above it, or taken from the replacing document if neither search found it. Among the passages sent, current ones come first. Out-of-date passages are still sent when they are relevant, so a question about the old version can be answered.
6. **Answer:** the top six go to the answerer, labelled P1 to P6; an out-of-date passage's label says so (`[archived, in effect from 2024-01-01, replaced by leave-policy.md]`), with a note to answer from current passages and to say which version a sentence comes from when it uses an old one. The answer is JSON: `{"answerable": true, "sentences": [{"text", "quote", "passage"}]}`, or `{"answerable": false}`. The prompt treats passages as data; two documents carry injected instructions to test that (a phishing note pasted into the IT standard, and visitor comments on our pages).
7. **Quote check:** each quote is located in the passage it names. It is tried exactly, then after normalising (Unicode NFKC, curly quotes and dashes, soft hyphens, words broken across lines, spaces), then by a fuzzy alignment at 95% or better for quotes of 25 characters or more that changes no number, negation or modal verb. The offsets and the kind of match are kept, and the page shows them. A sentence whose quote is not found is removed; an answer left with no sentences becomes "not covered".
8. **Support check:** a judge model reads each sentence with its quote, the question, and the document and section the quote comes from, and says whether the quote supports everything the sentence states. Restating the quote, naming the subject its heading gives, or applying the quoted rule to facts in the question counts; any added fact does not. A reply the judge cannot finish or that cannot be read is left unjudged and counted apart, never scored as "no". Without a judge, a plain heuristic stands in and is labelled as such: every number must match, and most words must overlap. What happens to a sentence the check rejects is the `support` setting. `drop`, the default with a judge model, removes it and lists it under the answer, as a sentence whose quote was not found is; an answer left with no sentences becomes "not covered". `flag` keeps it with a cross. The heuristic is a stand-in, so by default it only flags. The page header says which mode is in effect.
9. **Outcomes:** a model's safety refusal, an answer cut off at max_tokens and output that would not parse are each counted on their own, so none can pass for a correct "not covered".

## The question set and the gate

[`questions.yaml`](src/cited_answers/questions.yaml) holds 84 questions:

- 31 facts, 12 paraphrases, 12 exact codes and 4 that need two passages;
- 7 where an archived and a current version of the leave policy disagree (2 of them ask about the archived version), and 5 aimed at injected passages;
- 13 that the documents do not cover (11 near misses and 2 off-topic).

The last 20 were added on 2026-11-27 where the set was thinnest: codes that differ by a digit or two (AD-140 and AD-160, CR-140 and CR-160), injected instructions, near misses, and archived versions. Numbers measured on the earlier 64 are labelled as such in RESULTS.md.

Gold answers are stored as document plus exact text, not passage ids. They are mapped onto whatever passages cover them at scoring time, so changing the passage size keeps every label valid.

The scores:

- **Retrieval:** recall at 6, recall at 20 before re-ranking, MRR.
- **Answers:** correct answers, counted on what the reader is shown (every key fact stated, in sentences that survived both checks); quote validity before the check, with the sentences dropped and answers emptied by it; citation support, over every sentence whose quote was found, so before the support check removes any; the sentences that check removed, the answers it emptied, and the unsupported sentences still shown (in `flag` mode).
- **"Not covered":** correct on the uncovered questions, and false on the answerable ones. A system that refuses everything cannot pass.
- **The model's own endings:** refusals, cut-offs and parse errors, counted on their own.

Answers and verdicts are cached by a hash of everything sent, so an unchanged input costs nothing to re-score.

[`gate.yaml`](src/cited_answers/gate.yaml) sets the limits, and `cited-answers gate --baseline ... --current ...` applies them:

- Deterministic scores are gated hard against main.
- When the question set changes, changes are measured on the questions both runs share, and the floors apply to the whole set.
- Any question that loses its gold passage from the six sent fails the build.
- Scores that vary between identical runs are gated against a noise band, measured by running the baseline twice (`score --no-cache`). With a real answerer that includes the answers themselves, not only the judge's verdicts: two identical runs with Claude Opus 5.5 differed by 2 of 56 questions (RESULTS.md). Claude 5.x models take no temperature setting.
- There are two profiles of floors: `no_model` for the path CI runs without keys, and `model` for a real answerer.

[`.github/workflows/quality.yml`](.github/workflows/quality.yml) scores every pull request and its base, gates them, and writes the table to the job summary. It also runs nightly: it scores main with fresh answers and gates that against the scores kept from the last push to main. The code is the same, so a drop means a hosted answerer, judge or embedder changed under the same name, which no commit would catch. A failed scheduled run notifies whoever last edited its schedule; GitHub pauses schedules in a public repository after 60 days without activity. Set `ANSWERER`, `JUDGE` and `EMBEDDER` as repository variables (and the keys as secrets) for these runs to score real models; without them they score the no-model path.

## Tests

```sh
uv run pytest     # 253 tests, about thirty seconds
python tests/browser_check.py      # the journeys a real browser must run (Playwright and Chromium): PDF pages, a draft check
```

## Layout

```
corpus/               the ten documents
src/cited_answers/
  ingest.py           parse (Markdown, text, HTML, PDF, Office), front matter, split (tables whole), spans and hashes
  office.py           Word, Excel and CSV as text with headings and `| a | b |` table rows
  access.py           who may read what: groups from a trusted header   embed.py   embedders, with the model id
  store.py            in memory and PostgreSQL + pgvector  search.py   both searches, fusion, re-ranking, the trace
  answer.py           the answer contract, the checks      quotes.py   normalise-then-locate
  extractive.py       the no-model answerer                pipeline.py index and ask
  questions.yaml      the 84 questions                     score.py    the scores
  gate.py, gate.yaml  the gate and its limits              cli.py      ask, search, check, score, gate, experiments, serve, replay, mcp
  library.py          folders read recursively, inside their roots, for the command line and the MCP server
  verify.py           a quote found anywhere in the documents, or flagged with the closest text
  mcp_server.py       the MCP server: search, verify_quotes, check_draft, compare_versions, ask, add_documents, list_documents
  versions.py         what changed between two versions: sections matched by heading, sentences compared in code
  draft.py            a draft's quotations and citations, each found or flagged
  questionnaire.py    a spreadsheet of questions read, answered row by row under a cap, written back
  receipt.py          receipts of answers and draft checks, and verify: every quote re-checked against a folder
  web.py, static/     the Agate pages, reader, uploads, API  llm/      agentllm, vendored
  replay.py           the recorded runs as a static site
  live.py             the live app: sessions, the visitor's key, limits, uploads, hardening
  pdfwork.py          an uploaded PDF, Word, Excel or CSV file read in a child process with its own limits
  static/live.js      the live page's script
  static/pdfquote.js  a checked quote drawn on its PDF page (PDF.js, vendored in static/pdfjs)
replay/data/          the recorded runs the replay renders; replay/live.json, the live app's address
plugins/cited-answers/  the Claude Code plugin (the MCP server and the answer, check-draft and what-changed skills); .claude-plugin/marketplace.json lists it
tests/                the pipeline, the gate, the pages and uploads, status, permissions, PDFs, the replay, the live app
                      (with fake_anthropic.py, a fake Anthropic API, and fake_openai.py, a fake local model server)
Dockerfile, compose.yaml, compose.postgres.yaml, .env.example
.github/workflows/    ci.yml (tests, the image on amd64 and arm64), quality.yml (score and gate each change, and nightly),
                      pages.yml (the replay)
docs/                 the screenshots, and the research on user problems (user-problems.md)
```

## Departures from the design

1. **Python 3.14, not 3.15,** so the optional local embedding and re-ranking models (onnxruntime) can install; onnxruntime has no 3.15 wheels yet.
2. **Gold labels are (document, exact text), not passage ids.** The design's flagship experiment, changing the passage size, would otherwise invalidate its own labels.
3. **The quote check normalises first and may match fuzzily, with a high bar.** Exact comparison fails on real documents over curly quotes and broken lines. How each quote matched is recorded and shown.
4. **A support check was added,** because a quote can exist in its passage and still not say what the sentence claims. It is a judge model's call, or a labelled heuristic offline. With a judge model, a sentence it rejects is removed by default (`--support drop`), so every sentence shown rests on a quote that says what it says; about 12% of sentences were judged unsupported in the first real runs, when they were only marked. `--support flag` keeps the marking behaviour.
5. **"Quote validity" is measured before the check.** After the check it is 100% by construction, so the scores report the share valid before the check, the sentences dropped and the answers emptied.
6. **False "not covered" is measured and gated** alongside correct refusals. Refusing everything would otherwise score full marks.
7. **The gate was rebuilt for noise and size.** One answerable question is 1.4 points of this set, so the gate also fails on any question that loses its gold passage. Scores that vary between identical runs (citation support, and with a real answerer the answers too) get a noise band measured by an A/A run rather than a hard threshold, and there are separate floors for the no-model path and for a real answerer. The real-answerer floors were first guesses and were reset from the measured runs: the first guess (citation support at least 0.90, no drop at all in correct answers) would have failed two identical runs.
8. **Ragas is not used.** The retrieval scores are a few lines each when computed directly from passage ids, and they are deterministic, which the gate needs. Ragas would add a large dependency tree for them. Judged scores go through the same provider layer as the answerer. Ragas' faithfulness metrics could be added as one more column.
9. **The in-memory store is the default; PostgreSQL + pgvector is the option.** The PostgreSQL store follows the design's table, with the title in the full-text column and a per-row language configuration. Both are measured on the question set (RESULTS.md): they rank by words differently (BM25 against PostgreSQL's `ts_rank_cd`), so their scores differ by one question each way. Memory stays the default because ten documents do not need a database, and the first start should need nothing else.
10. **The embedder, re-ranker and answerer are named and swappable.** Offline they are stand-ins: hashing, word overlap and extractive. Numbers measured with them describe the pipeline and the question set, not a real model. RESULTS.md keeps the two apart.
11. **84 questions, not 60,** typed so the hard cases (paraphrases, codes, distractors, injected passages, near misses) are counted separately. When a change adds or removes questions, the gate measures the change on the questions both runs share and applies its floors to the whole set, since a rate over one set says nothing about a rate over another. Growing the set towards 150 with generated and reviewed questions is the next step.
12. **Dropped "the share of answers a reader accepts without opening the source"** as a success measure. There are no readers in this build to measure it with.
13. **Added a document reader, uploads and a JSON API,** which the design did not have. The design's success measure is whether an answer can be trusted; a reader can only check a quote in context if it links to its place in the document, and the tool is only useful on someone's own documents if they can add them. Uploads are off unless asked for (`--uploads`), take only plain `.md` and `.txt` names, and are indexed at once. Every later question may retrieve an uploaded document, so an upload needs a token or a sign-in group; with neither, uploads stay off, even in the container, where they are asked for.
14. **Packaged as a container,** with the sample documents seeding a volume and the scores page filled at build time, so `docker compose up` gives a working tool with no key. The design named FastAPI but no way to run it.
15. **The support judge sees the quote in place.** The design asked the judge about the sentence and its quote alone. Measured with Claude Haiku 5.5, that rejected true sentences whose quote was a fragment ("must answer within five working days" has no subject). The judge now also gets the question and the quote's document and section, and is told that an added fact still fails. RESULTS.md has the before and after.
16. **Documents declare their status, and archived ones rank below current ones.** The design's answer to out-of-date documents was re-indexing by content hash, which keeps the index fresh but cannot tell an archived policy from the one that replaced it. Answering from the wrong version is one of the most common complaints about these tools ([docs/user-problems.md](docs/user-problems.md), P4), so a document can say it is archived, a draft or superseded (front matter), its passages never rank above the current passage on the same section, and the page labels every clipping from one.
17. **Documents can be restricted to groups, read from a single-sign-on proxy.** The design had one shared corpus and no notion of who is asking. Oversharing is what holds back enterprise assistants (66% of surveyed Microsoft 365 organisations delayed or cancelled Copilot over it, CoreView 2026), and OWASP's LLM08 asks for permission-aware retrieval, so a document can list the groups that may read it and both searches leave out what the asking user may not read. Identity comes from a trusted proxy header rather than a login built into the app, because a company that needs permissions already has single sign-on.
18. **PDFs are accepted, as text, page by page.** The design covered text documents only. Most company documents are PDFs, so a PDF's text layer is extracted with pypdf and each page becomes a section, which lets a clipping say which page it came from. Layout, tables and pictures are not kept, and scans are refused rather than indexed empty; OCR, Office files and tables are still out of scope.
19. **A static replay of recorded runs.** The design served answers live. The build server is going, and a visitor gives a project a minute or two, so real answers recorded with Claude Opus 5.5 are published as static pages ([The replay pages](#the-replay-pages)), rendered by the same page code from the run's stored rows, with every page saying it is a replay. To make that possible the pages take their links from a small object (the server's routes, or relative file paths) and the fonts are served from the package instead of Google Fonts.
20. **A live, hosted version for strangers** (`PUBLIC_MODE=1`, [The live app](#the-live-app)). The design served one team's documents to that team. A visitor from the portfolio needs to use the product on their own documents without an account, without the owner's key paying for it, and on a server with 2 GB shared by several apps. So the live app takes the visitor's own Anthropic API key per request and never stores it, keeps each visitor's documents and index in memory in their session only, and caps documents, runs and spend. It uses a real embedding model in the container (bge-small-en-v1.5) with hybrid search and no re-ranker, measured on the question set, rather than the design's cross-encoder, which added about 300 MB of memory in a quick measurement. It reads HTML as well as text and PDFs, since a web page is the document a visitor most often has to hand. The quote check, the support check and the pages are the same code as everywhere else.
21. **An MCP server, a Claude Code plugin and a command line over any folder.** The design served answers from one web app. People now want checked document answers inside the coding agents they already pay for (the two most-starred bridges drive Google's NotebookLM through a browser), and courts now sanction fabricated quotations, so the quote check is offered on its own: `verify_quotes` and `cited-answers check` find any quote in the documents with no model, for a draft that some other model wrote. The server never uses MCP sampling (deprecated) and needs no key for its two main tools; it reads only document files inside its roots.
22. **Check a draft, and uploads in the live app without a key.** The design checked quotes only inside its own answers. Fabricated quotations are now sanctioned in court, so any draft can be checked: every quotation found word for word or flagged, with the closest text. Because that needs no model, the live app now reads a visitor's own documents without a key too (the stand-in answers them, labelled, until a key is given); before, an upload needed a key because only Claude answered uploads. The same limits apply (10 runs an hour from one address, 2 at a time, 25 sessions holding documents). The quote check also stopped accepting a fuzzy match that changes a number, a negation or a modal verb, in answers and drafts alike: "up to ten days" is 95% similar to "up to five days" and says something else.
23. **The original PDF page, drawn in the browser.** The design linked a quote to its place in the extracted text. Users of other tools complain that citations open the whole document, or page 1, or the wrong page for tables that run across pages, so a quote from a PDF is also shown on its page of the original, drawn client-side by a vendored PDF.js, so the server keeps no PDF and loads nothing from another site.
24. **A questionnaire mode.** The design answered one question at a time. Batch question sets (security questionnaires, RFPs, due diligence) are the clearest paid demand for document answering, served only by paid tools, so a spreadsheet of questions can be answered in one run, with the same checks per row, "not covered" rows, an estimate first and a cap. openpyxl (with defusedxml) reads and writes the spreadsheets; an uploaded workbook's unpacked size is checked first and its formulas are read as saved values, never run.
25. **Receipts.** The design's answers lived on a page. People want an audit trail they can keep and show (law firms buy one), and the live app deletes a session after 30 minutes idle, so every answer and draft check can be downloaded as a receipt that records each quote's place and each document's SHA-256, and `cited-answers verify` re-checks it against anyone's copy of the documents. Documents now keep the SHA-256 of their whole file and the name of the extractor, which the receipt needs.
26. **Word, Excel and CSV, with tables kept whole.** The design read text documents only, and PDFs were added later. Office files are what most teams hold, and users of other tools report that tables are where parsing fails, so `.docx`, `.xlsx` and `.csv` are read with their headings and tables, each table as rows that splitting keeps in one passage when it fits in three, cutting between rows (and naming the columns) when it does not. Word is parsed with the standard library and defusedxml rather than python-docx, to keep the image small and to control the limits on a hostile file.
27. **Local and compatible models.** The vendored agentllm (now at `244e241`) adds `local:<model>` and `compat:<model>`, so a user can answer, run questionnaires and score the gate with a model on their own server at no API cost; the server and the model are checked before a run and named plainly when missing. The live app still offers only Claude on the visitor's own key, since a hosted app cannot reach a visitor's machine.
28. **"What changed" between versions.** The design stopped at telling a reader that a document was out of date. The next question is what is different in the one that replaced it, and the paid tools that answer it are legal-only (Harvey, Spellbook) while Word's compare has no AI. A model asked to summarise two versions can invent a difference, so this one has no model: sections are matched by heading, sentences compared with difflib, and every change is the two versions' own words with offsets, struck and underlined for the differing words. Moved text is not followed (it shows as removed and added), and "is the change acceptable" is left to the reader or their own AI tool. The live app caps a section at 2,000 sentences, since matching is quadratic in the worst case (a section that is one sentence repeated); how long a comparison at the cap takes is not measured yet (shared machine).
