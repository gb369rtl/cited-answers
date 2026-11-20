# Results

Measured on **2026-11-20**. Nothing here is estimated. Everything that has not been measured yet is listed as such at the end.

| | |
|---|---|
| Machine | Laptop, 13th Gen Intel Core i5-13450HX (16 logical CPUs), Windows 11 (10.0.26300) |
| Software | Python 3.14.10, numpy 2.5.5, rapidfuzz 3.14.6, cited-answers 0.1.0 |
| Documents | The nine documents in `corpus/`, split into 67 passages, none failing to index |
| Questions | The 64 in `questions.yaml`: 56 answerable, 8 not covered |
| Path measured | **The no-model path.** Embedder: hashing (word and character n-grams, no model). Re-ranker: word overlap. Answerer: extractive (it quotes the passage sentence that best covers the question). Support: the heuristic, not a judge model. Store: in memory. |
| Reproduce | `uv run cited-answers experiments` and `uv run cited-answers score` |

**What these numbers are.** They measure the pipeline, the question set and the gate on a path that needs no model. They are not the quality of a real embedder or a real answerer. The hashing embedder matches words and word pieces, not meaning. The extractive answerer cannot paraphrase or combine passages, and its quotes are exact by construction.

## The experiment grid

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

## By question type (baseline)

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

## The quote check and the gate (tested, not a rate)

These are behaviours, shown by tests (`uv run pytest`) rather than measured as rates:

- **An invented quote is removed:** an answer with one real and one invented quote keeps one sentence, and an answer whose only quote is invented becomes "not covered".
- **Normalising and fuzzy matching:** the check finds quotes that differ by curly quotes, non-breaking spaces, a soft hyphen, a word broken across a line, or one misspelt letter. It refuses a quote with a changed number ("three" for "seven").
- **A model's own endings are not refusals:** a safety refusal, a cut-off answer and unparseable output are each classed on their own.
- **The gate passes an unchanged run, and fails a bad change:** meaning only, no re-rank and two passages sent fails, naming the questions that lost their gold passage.

## Not measured yet

- **Any real model.** The answerer (Claude Opus 5.5 by default, or a Gemini, OpenAI or OpenRouter model), the judge (Claude Haiku 5.5), and the embedders (OpenAI, Gemini, OpenRouter) all need keys. Until then there is no correct-answer rate, citation support or pre-check quote validity for a real model.
- **Local embedding and re-ranking models** (fastembed over onnxruntime): their model files have not been downloaded.
- **PostgreSQL with pgvector:** the store is written, but the pgvector image has not been pulled, so it has not run.
- **Stage 3's done-criterion** ("a part number the search by meaning missed is now found by words") needs a real embedder. The hashing stand-in matches codes by their characters, so it does not miss them.
- **Re-ranking cost with a cross-encoder** (design stage 7): only the no-model re-ranker has been timed.
- **The judge's noise band:** an A/A run with a judge model sets `citation_support`'s noise, so the 0.03 in `gate.yaml` is a placeholder until then.
