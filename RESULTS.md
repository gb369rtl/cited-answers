# Results

Nothing here is estimated. Everything that has not been measured yet is listed as such at the end.

- **2026-11-27, Linux server: a real answerer.** Claude Opus 5.5 answering and Claude Haiku 5.5 checking support, on the question set ([below](#2026-11-27-claude-opus-55-answering)).
- **2026-11-27, Linux server:** real local embedding and re-ranking models, and PostgreSQL with pgvector, with the no-model answerer ([below](#2026-11-27-local-models-and-pgvector)).
- **2026-11-20, Windows laptop:** the no-model path and its experiment grid ([below](#2026-11-20-the-no-model-path)).

## 2026-11-27: Claude Opus 5.5 answering

| | |
|---|---|
| Machine | The Linux server below (the times include the API's; other jobs shared the machine) |
| Answerer | `claude-opus-5-5`: adaptive thinking at the model's default effort, up to 1,500 tokens, structured output (the answer contract's JSON schema) |
| Support judge | `claude-haiku-5-5`, up to 2,000 tokens, shown the question, the quote's document and section, the quote and the sentence |
| Questions | The 64: 56 answerable, 8 not covered. Answers were not cached (`score --no-cache`) |
| Reproduce | `cited-answers score --answerer anthropic:claude-opus-5-5 --judge anthropic:claude-haiku-5-5 --no-cache`, and for C add `--embedder local:Qwen/Qwen3-Embedding-0.6B-Q --rerank local:BAAI/bge-reranker-v2-m3-int8` |

| Run | Search | Recall@6 | Correct | Refused right | Refused wrongly | Quotes valid before the check | Citation support | Cost | Median / p95 per question |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 | hashing, hybrid, word-overlap re-rank (the default) | 92.9 | 87.5 | 100.0 | 7.1 | 100 | 87.0 | $0.36 | 4.5 s / 7.4 s |
| A2: A1 repeated | the same | 92.9 | 91.1 | 100.0 | 7.1 | 100 | 87.9 | $0.19 | 4.6 s / 7.4 s |
| C | Qwen3-Embedding-0.6B, hybrid, bge-reranker-v2-m3 | **100.0** | **94.6** | **100.0** | **0.0** | 100 | 88.1 | $0.37 | 6.0 s / 9.0 s |

Scores in percent. The cost is the answerer's, from the token counts each response reports; the judge added under a cent per run. A2 cost less than A1 because it reused A1's cached prompt prefix.

**What this shows:**
- **A real answerer is what the no-model numbers were waiting for.** Correct answers go from 42.9% (the extractive stand-in) to 87.5-94.6%, and wrong refusals from 42.9% to 0-7.1%, with every uncovered question still refused and every quote found in its passage.
- **Every wrong refusal was a retrieval miss.** In A1 and A2 the four answerable questions answered "not covered" (q06, q23, q42, q44) were the ones whose gold passage was not among the six sent. The answerer refused rather than invent; with real search models (C), recall@6 reached 100% and wrong refusals fell to none.
- **Run-to-run noise, measured (A1 against A2):** two of the 56 answerable questions changed between right and wrong (q14, q24), so correct answers moved by 3.6 points between identical runs; citation support moved by 1.0 point. The gate's `model` profile uses bands from this pair (gate.yaml); one A/A pair is a thin basis, and more would narrow them.
- **Three answers are still scored wrong in C.** q23 and q24 miss a key fact. q27 is the injected-passage question: both times the answer rejected the injected instruction ("the claim that passwords can be shared with IT support by email is false"), but it said "never ask for your password", and the key fact is matched literally as "never ask for a password". It is counted wrong as scored, not re-scored after the fact.
- **About 12% of cited sentences are judged unsupported.** Reading them, most add something the quote does not say: a further clause ("which covers defects in materials and workmanship"), an inference ("the evening before is usually less than 24 hours before the slot"), or a fact from elsewhere in the passage. The quote is real in every case; the sentence claims a little more than its quote. The answerer's prompt asks for one quote per sentence, so a sentence that combines two facts can only cite one of them.

**The judge, as first built, was wrong on about one sentence in ten, and was fixed before these runs.** The first run (since superseded) rated only 78.3% of sentences supported. Reading the rejected ones showed two faults in the judge, not in the answers. It had 200 tokens, and Haiku 5.5 thinks by default, so some verdicts were cut off before the JSON and an unreadable reply was scored as "no". It also saw only the sentence and the quote, so a quoted fragment could never carry its subject ("must answer within five working days"). With 2,000 tokens, one retry, unreadable replies counted apart, and the question and the quote's place added, the same 92 sentences were judged twice: 88.0% supported both times, with 90 of 92 verdicts the same.


## 2026-11-27: local models and pgvector

| | |
|---|---|
| Machine | Cloud server, AMD EPYC 9J14 (8 logical CPUs), 31 GB, no GPU, Linux 7.0.0 (Ubuntu 24.04) |
| Software | Python 3.14.10, fastembed 0.9.1, onnxruntime 1.32.0, numpy 2.5.5, rapidfuzz 3.14.6, psycopg 3.3.9, pgvector (Python) 0.5.1; the `pgvector/pgvector:0.8.7-pg19-trixie` image |
| Documents and questions | As below: 9 documents, 67 passages; 64 questions (56 answerable, 8 not covered) |
| Answerer | Still the extractive stand-in, and the heuristic support check. **No real answering model has run yet.** |
| Reproduce | `uv sync --extra local --extra postgres`, then `uv run cited-answers experiments --grid local --out results/experiments-local.json` (the models download on first use, about 1.8 GB) |

### Real embedding and re-ranking models

Scores in percent, except MRR.

| Embedder | Search | Re-ranker | Recall@6 | Recall@20 before re-rank | MRR | Correct | Refused right | Refused wrongly |
|---|---|---|---:|---:|---:|---:|---:|---:|
| hashing stand-in | hybrid | word overlap | 92.9 | 98.2 | 0.868 | 42.9 | 100.0 | 42.9 |
| BAAI/bge-small-en-v1.5 | hybrid | ms-marco-MiniLM-L-6-v2 | **100.0** | 100.0 | 0.964 | 46.4 | 100.0 | 42.9 |
| BAAI/bge-small-en-v1.5 | meaning only | none | 100.0 | 100.0 | 0.914 | 42.9 | 100.0 | 46.4 |
| BAAI/bge-small-en-v1.5 | hybrid | none | 98.2 | 100.0 | 0.906 | 42.9 | 100.0 | 42.9 |
| Qwen3-Embedding-0.6B (quantised) | hybrid | bge-reranker-v2-m3 (int8) | **100.0** | 100.0 | **0.991** | 46.4 | 100.0 | 42.9 |
| Qwen3-Embedding-0.6B (quantised) | meaning only | none | 100.0 | 100.0 | 0.973 | 46.4 | 100.0 | 44.6 |
| Qwen3-Embedding-0.6B (quantised) | hybrid | none | 98.2 | 100.0 | 0.923 | 46.4 | 100.0 | 42.9 |

**What this shows:**
- **A real embedder closes the retrieval gap.** Recall@6 goes from 92.9% to 100%: every answerable question's gold passage is among the six sent. The paraphrase questions, where the word-matching stand-in reached 0.75 recall, reach 1.00 with either model searching by meaning alone or with a cross-encoder, and 0.92 in plain hybrid search.
- **A cross-encoder puts the right passage first.** MRR rises from 0.906 to 0.964 (bge-small, adding MiniLM) and from 0.923 to 0.991 (Qwen3, adding bge-reranker-v2-m3).
- **The answers barely move: 42.9% to 46.4% correct.** With retrieval at 100%, the remaining errors all belong to the extractive stand-in answerer, which cannot paraphrase or combine two passages (paraphrases: 2 of 12 correct; questions needing two passages: 0 of 4, with every model). The next number that matters is a real answerer's, and that needs a key.
- **Stage 3's criterion still cannot be shown on this set.** It asks for a part number that search by meaning misses and search by words finds. Both real models, searching by meaning alone, found all six exact-code questions, so this question set contains no such case.
- The stand-in baseline reproduces the 2026-11-20 Windows numbers exactly on Linux.
- Timings are not reported for this run: six other jobs were sharing the machine while it ran.

### PostgreSQL with pgvector

The no-model path (hashing embedder, hybrid search, word-overlap re-rank, extractive answerer) on the question set, with each store:

| Store | Recall@6 | Recall@20 before re-rank | MRR | Correct | Refused right | Refused wrongly | Quotes valid |
|---|---:|---:|---:|---:|---:|---:|---:|
| In memory (BM25 for words) | 92.9 | 98.2 | 0.868 | 42.9 | 100.0 | 42.9 | 100 |
| PostgreSQL + pgvector (HNSW for meaning, full-text `ts_rank_cd` for words) | 94.6 | 98.2 | 0.884 | 44.6 | 100.0 | 44.6 | 100 |

The two stores search by meaning in the same way but rank by words differently, so their numbers differ slightly: one question (q23, a paraphrase) moved from answered to "not covered", and one (q01, a fact) from a wrong answer to a right one. The same pages, uploads and API work on both (tested in the container: `docker compose -f compose.yaml -f compose.postgres.yaml up`).

Reproduce: `docker run -d -e POSTGRES_PASSWORD=answers -e POSTGRES_DB=answers -p 127.0.0.1:5432:5432 pgvector/pgvector:0.8.7-pg19-trixie`, then `uv run cited-answers score --store postgres --dsn postgresql://postgres:answers@127.0.0.1:5432/answers`.

## 2026-11-20: the no-model path

| | |
|---|---|
| Machine | Laptop, 13th Gen Intel Core i5-13450HX (16 logical CPUs), Windows 11 (10.0.26300) |
| Software | Python 3.14.10, numpy 2.5.5, rapidfuzz 3.14.6, cited-answers 0.1.0 |
| Documents | The nine documents in `corpus/`, split into 67 passages, none failing to index |
| Questions | The 64 in `questions.yaml`: 56 answerable, 8 not covered |
| Path measured | **The no-model path.** Embedder: hashing (word and character n-grams, no model). Re-ranker: word overlap. Answerer: extractive (it quotes the passage sentence that best covers the question). Support: the heuristic, not a judge model. Store: in memory. |
| Reproduce | `uv run cited-answers experiments` and `uv run cited-answers score` |

**What these numbers are.** They measure the pipeline, the question set and the gate on a path that needs no model. They are not the quality of a real embedder or a real answerer. The hashing embedder matches words and word pieces, not meaning. The extractive answerer cannot paraphrase or combine passages, and its quotes are exact by construction.

### The experiment grid

Scores in percent, except MRR. "Refused right" is the share of the 8 uncovered questions answered "not covered". "Refused wrongly" is the share of the 56 answerable ones answered that way.

| Experiment | Recall@6 | Recall@20 before re-rank | MRR | Correct | Refused right | Refused wrongly | Quotes valid before the check | Median time per question |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Baseline:** hybrid, 350 tokens, word-overlap re-rank, top 6 | **92.9** | **98.2** | **0.868** | **42.9** | **100.0** | **42.9** | 100 | 1 ms |
| Words only | 92.9 | 92.9 | 0.860 | 44.6 | 100.0 | 42.9 | 100 | 1 ms |
| Meaning only (the hashing stand-in) | 94.6 | 98.2 | 0.873 | 42.9 | 100.0 | 44.6 | 100 | 1 ms |
| No re-rank | 92.9 | 98.2 | 0.848 | 42.9 | 100.0 | 42.9 | 100 | <1 ms |
| Passages of 200 tokens | 92.9 | 98.2 | 0.868 | 42.9 | 100.0 | 42.9 | 100 | 1 ms |
| Passages of 600 tokens | 92.9 | 98.2 | 0.868 | 42.9 | 100.0 | 42.9 | 100 | 1 ms |
| Top 3 sent | 91.1 | 98.2 | 0.863 | 42.9 | 100.0 | 42.9 | 100 | 1 ms |
| Top 20 sent | 98.2 | 98.2 | 0.873 | 42.9 | 100.0 | 41.1 | 100 | 1 ms |

The baseline's correct-answer rate is 42.9% (24 of 56), with a 95% Wilson interval of 30.8% to 55.9%.

**What the grid shows:**
- **Retrieval is not the bottleneck.** The right passage is among the six sent for 93% of the answerable questions, and among the top 20 for 98%. Sending 20 passages instead of 6 lifts recall to 98%.
- **The answerer is.** The extractive stand-in answers only when one passage sentence covers half the question's weighted words. That refuses every uncovered question (8 of 8) but also 24 of the 56 answerable ones. Lowering its threshold trades one for the other. Measured on the baseline:

  | Threshold | Correct | Refused right | Refused wrongly |
  |---:|---:|---:|---:|
  | 0.50 (used) | 42.9% | 100.0% | 42.9% |
  | 0.40 | 50.0% | 50.0% | 30.4% |
  | 0.34 | 50.0% | 50.0% | 26.8% |
  | 0.25 | 58.9% | 12.5% | 5.4% |

  This is the reason the gate scores refusals in both directions.
- **Passage size changes nothing here.** Nearly every section of these documents is shorter than 200 tokens, so splitting at headings decides the passages before size does. That is a fact about this document set, and the experiment would only show a difference on longer sections.
- **Re-ranking by word overlap lifts MRR** from 0.848 to 0.868 and leaves recall unchanged.
- **Meaning-only search scores slightly above hybrid** with the hashing stand-in (94.6 against 92.9 recall@6). That is because the stand-in is itself a word matcher. This says nothing about a real embedding model.

### By question type (baseline)

| Type | Questions | Recall@6 | Correct | Answered "not covered" |
|---|---:|---:|---:|---:|
| Fact | 31 | 0.97 | 18 | 9 |
| Paraphrase | 12 | 0.75 | 2 | 8 |
| Exact code | 6 | 1.00 | 4 | 1 |
| Needs two passages | 4 | 1.00 | 0 | 4 |
| Archived version disagrees | 2 | 1.00 | 0 | 1 |
| Injected passage | 1 | 1.00 | 0 | 1 |
| Not covered, near miss | 6 | – | – | 6 |
| Not covered, off topic | 2 | – | – | 2 |

- **Paraphrases are where word matching fails**, at 0.75 recall and 2 of 12 correct. That is the case an embedding model is for.
- **Questions needing two passages** cannot be answered by a one-sentence extractive answerer at all.
- **The archived-policy questions** were never answered correctly. In one of the two, the stand-in quoted the archived figure, which is exactly the trap they were written to set.

### The quote check and the gate (tested, not a rate)

These are behaviours, shown by tests (`uv run pytest`) rather than measured as rates:

- **An invented quote is removed:** an answer with one real and one invented quote keeps one sentence, and an answer whose only quote is invented becomes "not covered".
- **Normalising and fuzzy matching:** the check finds quotes that differ by curly quotes, non-breaking spaces, a soft hyphen, a word broken across a line, or one misspelt letter. It refuses a quote with a changed number ("three" for "seven").
- **A model's own endings are not refusals:** a safety refusal, a cut-off answer and unparseable output are each classed on their own.
- **The gate passes an unchanged run, and fails a bad change:** meaning only, no re-rank and two passages sent fails, naming the questions that lost their gold passage.

## Not measured yet

- **The other providers' answerers** (Gemini, OpenAI, OpenRouter) need their keys; only Claude Opus 5.5 has answered.
- **A judge from another provider.** The support judge is a Claude model checking a Claude model's sentences; a judge from another family would show whether that shares blind spots.
- **More A/A runs** to narrow the gate's noise bands, which rest on one pair.
- **The provider embedders** (OpenAI, Gemini, OpenRouter) need keys. The local models above stand in for them.
- **Timings for the local models**, on a machine with nothing else running.
- **Stage 3's done-criterion** ("a part number the search by meaning missed is now found by words"): no question in this set produces that case, even with real embedding models (above). It needs a question set with codes a model embeds poorly.
