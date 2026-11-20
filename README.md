# Cited Answers

Question answering over a set of documents. Every sentence of an answer quotes the passage it rests on, and code checks that each quote is really there and supports the sentence. The system says so plainly when the documents do not cover a question. The quality of the search is measured on every change, never assumed.

- Documents split at headings, each passage keeping its title, section path and exact place in its document.
- Search by meaning and by words, merged by rank (reciprocal rank fusion), then re-ranked; the top six passages go to the answerer.
- An answer contract: sentences, each with a quote and a passage, or "not covered".
- A quote check in code: exact, then after normalising quotes, dashes, hyphenation and spaces, then a strict fuzzy match. A sentence whose quote is not found is removed.
- A support check: the quote must say what the sentence says.
- A 64-question set and a CI gate that fails a change that makes things worse.

The design is in [DESIGN.md](DESIGN.md). Measured results are in [RESULTS.md](RESULTS.md). Departures from the design, with the reasons, are [at the end](#departures-from-the-design).

## Try it offline

Needs [uv](https://docs.astral.sh/uv/) (it installs Python 3.14 for you). No key and no network: by default it uses the no-model path.

- **Embedder:** hashing, which finds shared words and word pieces, not meaning.
- **Re-ranker:** word overlap.
- **Answerer:** extractive. It answers with the passage sentence that best covers the question.

```sh
uv sync
uv run cited-answers ask "How long must passwords be?"
uv run cited-answers ask "What does error E-23 mean on the standing desk?"   # not covered
uv run cited-answers score --out results/run.json      # the whole question set
uv run cited-answers experiments                       # the experiment grid, to results/experiments.json
uv run cited-answers serve                             # http://127.0.0.1:8060 : the answer page and the scores page
```

## With real models

```sh
uv run cited-answers score --embedder openai:text-embedding-3-small --answerer anthropic:claude-opus-5-5 --judge anthropic:claude-haiku-5-5
```

- `--embedder` takes `hashing`, `openai:MODEL`, `gemini:MODEL`, `openrouter:MODEL` (all at 1,024 dimensions), or `local:MODEL` (fastembed over onnxruntime; `uv sync --extra local` once it is added). Anthropic has no embedding API, so the four-provider choice applies to the answerer and the judge.
- `--answerer` and `--judge` take any `provider:model` of Anthropic, OpenAI, Gemini or OpenRouter.
- `--rerank` takes `none`, `overlap`, or `local:MODEL` for a cross-encoder such as `BAAI/bge-reranker-base`.
- `--store postgres --dsn ...` uses PostgreSQL with pgvector in place of the in-memory store.
- Keys come from the environment.
- The embedding model's id is stored with the index, and a query embedded by another model is refused: vectors from different models do not share a space.

## How a question is answered

1. **Search by meaning:** the 30 passages nearest the question's embedding.
2. **Search by words:** the 30 best by BM25. A passage matches if it has any of the question's words, because an AND match returns nothing for most natural questions. Codes such as `E-41`, `HX-2210` and `FIN-07` are kept whole, and their parts are indexed too. In PostgreSQL this is a full-text column that weighs the title and section path above the body.
3. **Merge:** reciprocal rank fusion with k = 60. Ranks are combined, not scores, because the two searches score on different scales.
4. **Re-rank:** the top 20, by the chosen re-ranker.
5. **Answer:** the top six go to the answerer, labelled P1 to P6. The answer is JSON: `{"answerable": true, "sentences": [{"text", "quote", "passage"}]}`, or `{"answerable": false}`. The prompt treats passages as data; one document carries an injected instruction to test that.
6. **Quote check:** each quote is located in the passage it names. It is tried exactly, then after normalising (Unicode NFKC, curly quotes and dashes, soft hyphens, words broken across lines, spaces), then by a fuzzy alignment at 95% or better for quotes of 25 characters or more. The offsets and the kind of match are kept, and the page shows them. A sentence whose quote is not found is removed; an answer left with no sentences becomes "not covered".
7. **Support check:** a judge model is asked about each sentence and its own quote only: does the quote support it? Without a judge, a plain heuristic stands in and is labelled as such: every number must match, and most words must overlap.
8. **Outcomes:** a model's safety refusal, an answer cut off at max_tokens and output that would not parse are each counted on their own, so none can pass for a correct "not covered".

## The question set and the gate

[`questions.yaml`](src/cited_answers/questions.yaml) holds 64 questions:

- 31 facts, 12 paraphrases, 6 exact codes and 4 that need two passages;
- 2 where an archived policy says otherwise, and 1 aimed at the injected passage;
- 8 that the documents do not cover (6 near misses and 2 off-topic).

Gold answers are stored as document plus exact text, not passage ids. They are mapped onto whatever passages cover them at scoring time, so changing the passage size keeps every label valid.

The scores:

- **Retrieval:** recall at 6, recall at 20 before re-ranking, MRR.
- **Answers:** correct answers (every key fact stated, in sentences that survived the check); quote validity before the check, with the sentences dropped and answers emptied by it; citation support.
- **"Not covered":** correct on the uncovered questions, and false on the answerable ones. A system that refuses everything cannot pass.
- **The model's own endings:** refusals, cut-offs and parse errors, counted on their own.

Answers and verdicts are cached by a hash of everything sent, so an unchanged input costs nothing to re-score.

[`gate.yaml`](src/cited_answers/gate.yaml) sets the limits, and `cited-answers gate --baseline ... --current ...` applies them:

- Deterministic scores are gated hard against main.
- Any question that loses its gold passage from the six sent fails the build.
- Judged scores are gated against a noise band, measured by running the baseline twice. A judge model's verdicts vary between runs, and Claude 5.x models take no temperature setting.
- There are two profiles of floors: `no_model` for the path CI runs without keys, and `model` for a real answerer.

[`.github/workflows/quality.yml`](.github/workflows/quality.yml) scores every pull request and its base, gates them, and writes the table to the job summary.

## Tests

```sh
uv run pytest     # 12 tests, a few seconds
```

## Layout

```
corpus/               the nine documents
src/cited_answers/
  ingest.py           parse, split, spans and hashes     embed.py      embedders, with the model id
  store.py            in memory and PostgreSQL + pgvector  search.py   both searches, fusion, re-ranking, the trace
  answer.py           the answer contract, the checks      quotes.py   normalise-then-locate
  extractive.py       the no-model answerer                pipeline.py index and ask
  questions.yaml      the 64 questions                     score.py    the scores
  gate.py, gate.yaml  the gate and its limits              cli.py      ask, score, gate, experiments, serve
  web.py, static/     the Agate pages                      llm/        agentllm, vendored
.github/workflows/quality.yml
```

## Departures from the design

1. **Python 3.14, not 3.15,** so the optional local embedding and re-ranking models (onnxruntime) can install; onnxruntime has no 3.15 wheels yet.
2. **Gold labels are (document, exact text), not passage ids.** The design's flagship experiment, changing the passage size, would otherwise invalidate its own labels.
3. **The quote check normalises first and may match fuzzily, with a high bar.** Exact comparison fails on real documents over curly quotes and broken lines. How each quote matched is recorded and shown.
4. **A support check was added,** because a quote can exist in its passage and still not say what the sentence claims. It is a judge model's call, or a labelled heuristic offline.
5. **"Quote validity" is measured before the check.** After the check it is 100% by construction, so the scores report the share valid before the check, the sentences dropped and the answers emptied.
6. **False "not covered" is measured and gated** alongside correct refusals. Refusing everything would otherwise score full marks.
7. **The gate was rebuilt for noise and size.** One question is 1.6 points of this set, so the gate also fails on any question that loses its gold passage. Judged scores get a noise band rather than a hard threshold, and there are separate floors for the no-model path and for a real answerer.
8. **Ragas is not used.** The retrieval scores are a few lines each when computed directly from passage ids, and they are deterministic, which the gate needs. Ragas would add a large dependency tree for them. Judged scores go through the same provider layer as the answerer. Ragas' faithfulness metrics could be added as one more column.
9. **The in-memory store is the default and the one measured.** The PostgreSQL + pgvector store is written to the design's table, with the title in the full-text column and a per-row language configuration, but it has not been run yet: the pgvector image has not been pulled.
10. **The embedder, re-ranker and answerer are named and swappable.** Offline they are stand-ins: hashing, word overlap and extractive. Numbers measured with them describe the pipeline and the question set, not a real model. RESULTS.md keeps the two apart.
11. **64 questions, not 60,** typed so the hard cases (paraphrases, codes, distractors, near misses) are counted separately. Growing the set towards 150 with generated and reviewed questions is the next step.
12. **Dropped "the share of answers a reader accepts without opening the source"** as a success measure. There are no readers in this build to measure it with.
