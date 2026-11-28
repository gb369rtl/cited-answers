# Cited Answers

Question answering over a set of documents. Every sentence of an answer quotes the passage it rests on, and code checks that each quote is really there and supports the sentence. The system says so plainly when the documents do not cover a question. The quality of the search is measured on every change, never assumed.

See it: https://gb369rtl.github.io/cited-answers/ (recorded runs, replayed)

![An answer: one sentence, its quote from the desk manual, how the quote matched, and a link to the quote in the document](docs/answer.png)

- Documents split at headings, each passage keeping its title, section path and exact place in its document.
- Search by meaning and by words, merged by rank (reciprocal rank fusion), then re-ranked; the top six passages go to the answerer.
- An answer contract: sentences, each with a quote and a passage, or "not covered".
- A quote check in code: exact, then after normalising quotes, dashes, hyphenation and spaces, then a strict fuzzy match. A sentence whose quote is not found is removed.
- A support check: the quote must say what the sentence says. With a judge model, a sentence it rejects is removed, like one whose quote was not found; the heuristic stand-in only marks it.
- Each quote links to its document with the quoted words marked, so a reader can check it in context.
- Documents can be restricted to groups. Behind a single-sign-on proxy, a user's groups come from a trusted header, and passages they may not read are left out of both searches, so they never reach the model, the page or the API.
- Documents can say they are archived, a draft or replaced by another. Their passages never rank above the current passage on the same section, the answerer is told which passages are out of date, and a clipping from one says so and links to the document that replaces it.
- Add your own Markdown, text or PDF documents from the browser, or point it at a folder. A PDF's text is read page by page, so a clipping from one names its page.
- An 84-question set and a CI gate that fails a change that makes things worse, run on every pull request and nightly.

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

- **Office files, tables and scans.** Only Markdown, plain text and a PDF's text layer are read; layout and tables are flattened, and a scan is refused. It would take parsers for Word and spreadsheet files that keep character offsets, splitting that keeps a table together, OCR, and questions that test the parsing.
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

**With uv** (it installs Python 3.14 for you):

```sh
uv sync
uv run cited-answers serve                                  # http://127.0.0.1:8060/
uv run cited-answers serve --corpus ~/my-docs                # your own folder
CITED_ANSWERS_UPLOAD_TOKEN=... uv run cited-answers serve --uploads   # uploads on, with a token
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
| `/api/ask?q=` | The answer as JSON: outcome, sentences, quotes, how each quote matched, its offsets in the document, the passages sent |
| `/healthz` | Document and passage counts, how many are restricted, the engines in use, the support mode, whether uploads are on, the groups header |

<br clear="right">

## Configuration

Every setting is a flag, or an environment variable `CITED_ANSWERS_<NAME>` (which is how compose passes them in). Keys are read only from the environment; [`.env.example`](.env.example) lists every name.

| Setting | Flag / variable | Default | Options |
|---|---|---|---|
| Answerer | `--answerer` / `CITED_ANSWERS_ANSWERER` | `extractive` (no model) | `anthropic:claude-opus-5-5` (the intended default once a key is set), or any `provider:model` of Anthropic, OpenAI, Gemini or OpenRouter |
| Support judge | `--judge` / `CITED_ANSWERS_JUDGE` | the labelled heuristic | `anthropic:claude-haiku-5-5`, or any `provider:model` |
| Unsupported sentences | `--support` / `CITED_ANSWERS_SUPPORT` | `drop` with a judge model, `flag` with the heuristic | `drop`: removed and listed, and an answer left empty becomes "not covered"; `flag`: shown with a cross |
| Embedder | `--embedder` / `CITED_ANSWERS_EMBEDDER` | `hashing` (no model) | `local:BAAI/bge-small-en-v1.5`, `local:Qwen/Qwen3-Embedding-0.6B-Q` (the `local` extra), `openai:MODEL`, `gemini:MODEL`, `openrouter:MODEL` |
| Re-ranker | `--rerank` / `CITED_ANSWERS_RERANK` | `overlap` | `none`, `local:Xenova/ms-marco-MiniLM-L-6-v2`, `local:BAAI/bge-reranker-v2-m3-int8` |
| Search | `--mode` / `CITED_ANSWERS_MODE` | `hybrid` | `meaning`, `words` |
| Passages | `--size`, `--send` | 350 tokens, top 6 | |
| Store | `--store`, `--dsn` / `CITED_ANSWERS_STORE`, `CITED_ANSWERS_DSN` | `memory` | `postgres` (the `postgres` extra) |
| Documents | `--corpus` / `CITED_ANSWERS_CORPUS` | the ten in `corpus/` | any folder of `.md`, `.txt` and `.pdf` files |
| Uploads | `--uploads` / `CITED_ANSWERS_UPLOADS=1` | off with uv, asked for in compose | they also need a token or a sign-in group; with neither they stay off and the page says how to switch them on |
| Upload token | `CITED_ANSWERS_UPLOAD_TOKEN` (environment only, so it is not in the process list) | none | at least 16 characters; entered in the form, or sent as `Authorization: Bearer ...` |
| Upload groups | `CITED_ANSWERS_UPLOAD_GROUPS` | none | with a groups header, the sign-in groups that may add documents without a token (comma-separated) |
| Groups header | `--groups-header` / `CITED_ANSWERS_GROUPS_HEADER` | off | the header a single-sign-on proxy sets, such as `X-Forwarded-Groups` ([below](#behind-single-sign-on)) |
| User header | `--user-header` / `CITED_ANSWERS_USER_HEADER` | off | `X-Forwarded-Email`: shown in the page header |
| Provider keys | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | none | |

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

**On a remote server:** the app listens on 127.0.0.1 only. Reach it with an SSH tunnel, `ssh -L 8060:127.0.0.1:8060 user@server`, then open http://127.0.0.1:8060/ on your own machine. It has no login of its own, so do not expose it to the internet; to share it, put it behind single sign-on.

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

The recordings are in [`replay/data`](replay/data) ([`replay.yaml`](replay/data/replay.yaml) says what each is): the score files of the real-model runs, the experiment grids, and the replies the two models gave. The pages are rendered by the product's own page code from the stored rows, and a test feeds the recorded replies back through the pipeline to check they reproduce those rows. `.github/workflows/pages.yml` builds and publishes the site on every push to `main`; the build fails on a broken link, an absolute path or a page without the replay band.

## How a question is answered

1. **Search by meaning:** the 30 passages nearest the question's embedding.
2. **Search by words:** the 30 best by BM25. A passage matches if it has any of the question's words, because an AND match returns nothing for most natural questions. Codes such as `E-41`, `HX-2210` and `FIN-07` are kept whole, and their parts are indexed too. In PostgreSQL this is a full-text column that weighs the title and section path above the body.
3. **Merge:** reciprocal rank fusion with k = 60. Ranks are combined, not scores, because the two searches score on different scales.
4. **Re-rank:** the top 20, by the chosen re-ranker.
5. **Current versions first:** a passage from an archived, draft or superseded document never ranks above the current passage on the same section. That passage is moved up to just above it, or taken from the replacing document if neither search found it. Among the passages sent, current ones come first. Out-of-date passages are still sent when they are relevant, so a question about the old version can be answered.
6. **Answer:** the top six go to the answerer, labelled P1 to P6; an out-of-date passage's label says so (`[archived, in effect from 2024-01-01, replaced by leave-policy.md]`), with a note to answer from current passages and to say which version a sentence comes from when it uses an old one. The answer is JSON: `{"answerable": true, "sentences": [{"text", "quote", "passage"}]}`, or `{"answerable": false}`. The prompt treats passages as data; two documents carry injected instructions to test that (a phishing note pasted into the IT standard, and visitor comments on our pages).
7. **Quote check:** each quote is located in the passage it names. It is tried exactly, then after normalising (Unicode NFKC, curly quotes and dashes, soft hyphens, words broken across lines, spaces), then by a fuzzy alignment at 95% or better for quotes of 25 characters or more. The offsets and the kind of match are kept, and the page shows them. A sentence whose quote is not found is removed; an answer left with no sentences becomes "not covered".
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
uv run pytest     # 89 tests, about three seconds
```

## Layout

```
corpus/               the ten documents
src/cited_answers/
  ingest.py           parse (Markdown, text, PDF), front matter, split, spans and hashes
  access.py           who may read what: groups from a trusted header   embed.py   embedders, with the model id
  store.py            in memory and PostgreSQL + pgvector  search.py   both searches, fusion, re-ranking, the trace
  answer.py           the answer contract, the checks      quotes.py   normalise-then-locate
  extractive.py       the no-model answerer                pipeline.py index and ask
  questions.yaml      the 84 questions                     score.py    the scores
  gate.py, gate.yaml  the gate and its limits              cli.py      ask, score, gate, experiments, serve, replay
  web.py, static/     the Agate pages, reader, uploads, API  llm/      agentllm, vendored
  replay.py           the recorded runs as a static site
replay/data/          the recorded runs the replay renders
tests/                the pipeline, the gate, the pages and uploads, status, permissions, PDFs, the replay
Dockerfile, compose.yaml, compose.postgres.yaml, .env.example
.github/workflows/    ci.yml (tests, image), quality.yml (score and gate each change, and nightly), pages.yml (the replay)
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
