# Cited Answers

Question answering over documents where every sentence carries a verified quote, and retrieval and faithfulness are scored on every change.

**Stack:** Python, PostgreSQL, pgvector, FastAPI, Ragas, GitHub Actions

> This is the design this project is built from. It is the same text the portfolio shows for this project.

---

# Overview

## What it is
Question answering over a set of documents, where every answer quotes the lines it rests on, and where the quality of the search is measured on every change and never assumed.

## The problem
Teams build a system that answers questions from their documents, try ten questions by hand, and ship it. Then someone changes how the documents are split, or swaps a model, and nobody knows whether answers got better or worse. Meanwhile the system sometimes answers confidently from a passage that does not say that.

## How it works, in short
Documents are split into passages and stored in PostgreSQL, both as vectors and as searchable text. A question is searched both ways, and the two result lists are merged and re-ranked. The answerer may use only the top passages, must quote the lines it used, and must say when the documents do not hold the answer. Each quote is then checked in code against the passage. A fixed set of questions runs through the same path in CI, and a change that lowers the scores fails the build.

## What it covers
- Splitting documents by their headings, keeping the title and section on every passage
- Search by meaning and by exact words, merged into one ranking
- A re-ranking step
- Answers in which every sentence carries a quote and a passage
- A code check that each quote really appears in its passage
- Saying so when the documents do not cover a question
- Scores for retrieval and for faithfulness on a fixed question set
- A CI check with thresholds

## At a glance
| | |
|---|---|
| Input | A question, and a set of documents |
| Output | An answer with quotes, or a plain statement that the documents do not cover it |
| Stack | Python, PostgreSQL with pgvector, FastAPI, Ragas, GitHub Actions |
| Judged by | Recall of the right passage, faithfulness of the answer, and correct refusals |

## Where it stands
Designed end to end.

---

# Architecture

## The parts

- Documents (storage)
- Split and embed
- Postgres, pgvector (storage)
- Question (a person)
- Hybrid search, then re-rank
- Answer with quotes
- Question set (storage)
- Faithfulness, recall
- CI check

## How they connect

- Documents -> Split and embed
- Split and embed -> Postgres, pgvector
- Question -> Hybrid search, then re-rank
- Postgres, pgvector -> Hybrid search, then re-rank  (passages)
- Hybrid search, then re-rank -> Answer with quotes
- Question set -> Faithfulness, recall
- Answer with quotes -> Faithfulness, recall
- Faithfulness, recall -> CI check

The top row is the index and the scoring. The bottom row is one question. The same path that answers a person is the one the question set measures.

## What each part does
- **Split and embed.** Parses each document, splits it at headings and by size, and embeds each passage with its title and section.
- **Postgres with pgvector.** One table of passages, with a vector index and a full-text index.
- **Hybrid search.** Two searches, merged by rank, then re-ranked by a cross-encoder.
- **Answerer.** Writes sentences that each carry a quote and a passage, or refuses.
- **Quote check.** Code that confirms each quote is in its passage.
- **Question set and scorer.** The fixed questions, and the numbers computed from them.
- **CI check.** Compares the numbers with the main branch and fails the build on a drop.

## What crosses each arrow
- **Store to search.** The 30 nearest passages by meaning and the 30 best by words.
- **Search to answerer.** The top six passages after re-ranking.
- **Answerer to scorer.** The answer, its quotes, and the passages it was given.
- **Scorer to CI.** Six numbers, and whether each is within its threshold.

---

# Technical

## Indexing, step by step
1. **Parse.** A document is read into plain text with its headings kept.
2. **Split.** It is split first at headings, then by size, into passages of about 350 tokens with a small overlap.
3. **Label.** Each passage keeps the document title and its section path, for example Leave policy > Sick leave.
4. **Embed.** The title, the section path and the text are embedded together, so a passage knows where it sits.
5. **Store.** The passage goes into PostgreSQL with its vector and a searchable text column.

## A question, step by step
1. **Search by meaning.** The question is embedded, and the 30 nearest passages are fetched.
2. **Search by words.** The same question runs as a full-text query, and the 30 best matches are fetched.
3. **Merge.** The two lists are combined with reciprocal rank fusion: each passage scores one divided by 60 plus its rank, summed over the lists it appears in.
4. **Re-rank.** A cross-encoder reads the question against each of the top 20 and re-orders them.
5. **Answer.** The top six go to the answerer. It returns sentences, each with a quote and a passage id, or it returns that the passages do not answer the question.
6. **Verify the quotes.** Code checks that each quote appears in the passage it names. A sentence whose quote is not found is removed.
7. **Reply.** The answer is shown with its quotes, and each quote links to the document and section.

## The table that holds the index
```
create table chunks (
  id            bigserial primary key,
  document_id   bigint references documents(id),
  section_path  text,
  body          text,
  embedding     vector(1024),
  tsv           tsvector generated always as (
                  setweight(to_tsvector('english', coalesce(section_path, '')), 'A') ||
                  to_tsvector('english', body)
                ) stored
);
create index on chunks using hnsw (embedding vector_cosine_ops);
create index on chunks using gin (tsv);
```

## What the answerer returns
```
{
  "answerable": true,
  "sentences": [
    { "text": "Sick leave beyond three days needs a doctor's note.",
      "quote": "a medical certificate is required for absences of more than three days",
      "chunk_id": 4812 }
  ]
}
```

## Decisions, and what I turned down
- **One database.** Vectors and text search both live in PostgreSQL. There is one thing to run, back up and keep consistent.
- **Search both ways.** Meaning finds a paraphrase. Exact words find a part number, an error code or a name, which vectors often miss.
- **Merge by rank, not by score.** The two searches score on different scales. Ranks can be combined without tuning.
- **Quotes, checked in code.** A model can be asked to cite and still invent. Whether a quote is in a passage is a string comparison, so that part is not left to a model.
- **Refusal is a first-class answer.** A system that always answers will sometimes answer from nothing.
- **Scores gate changes.** A new passage size or a new prompt has to prove itself on the question set before it merges.
- **I turned down a separate vector database.** It would be another system to run, for a document set of this size.

## When things go wrong
| What happens | What the system does |
|---|---|
| Nothing relevant is found | Answers that the documents do not cover it |
| A quote is not in its passage | Drops that sentence. If none are left, it refuses |
| A document fails to parse | Lists it as not indexed |
| A document changes | Its passages are replaced, tracked by a hash of the content |
| The text is not in English | The word search uses a plain configuration, and the search by meaning carries more of the weight |

---

# Build

## Build order
| Stage | What I build | It is done when |
|---|---|---|
| 1 | Parsing, splitting and the table | A folder of documents becomes passages with section paths |
| 2 | Search by meaning | A question returns sensible passages |
| 3 | Search by words, and the merge | A part number that the first search missed is now found |
| 4 | The answerer and the quote check | A sentence with an invented quote is removed |
| 5 | The question set | 60 questions with their right passages are written down |
| 6 | Scoring, and the CI check | A deliberately bad change fails the build |
| 7 | Re-ranking, measured | The table shows what it adds and what it costs |

## How it is measured
A set of 60 questions, written against the documents.
- 40 that the documents answer, each with the passages that hold the answer
- 10 that the documents do not answer
- 10 that turn on an exact term, such as a code or a name

| Number | What it shows | How it is counted |
|---|---|---|
| Recall at 6 | Whether the right passage reached the answerer | Plain counting against the known passages |
| Context precision | Whether the useful passages rank near the top | Ragas |
| Faithfulness | Whether the answer says only what the passages say | Ragas |
| Response relevancy | Whether the answer addresses the question | Ragas |
| Correct refusals | How many of the 10 unanswerable questions were refused | Plain counting |
| Quote validity | Whether every quote is in its passage | Always, because the code enforces it |

In CI the set runs on every pull request that touches indexing, search or prompts. The build fails if recall or faithfulness drops by more than two points against the main branch, or if fewer than nine of the ten unanswerable questions are refused. The scores are posted on the pull request as a table.

## The experiments this makes cheap
Passage size. How many passages to send. Word search on or off. Re-ranking on or off. Each is one pull request and one row in a table.

## After the first version
- Tables and images inside documents
- Questions that need several documents put together

## Reading behind this design
- [Hybrid search in Postgres](https://supabase.com/docs/guides/ai/hybrid-search): full-text search and pgvector merged by rank
- [Ragas](https://docs.ragas.io): the metrics

---

# Product

## The problem
A company puts its policies behind a chat box. An employee asks how much notice they must give, and gets a confident answer taken from the wrong policy. Nobody finds out, because nothing shows where the answer came from, and nothing was measuring the system after the day it launched.

## Who it is for
Teams with a manual, a set of policies or a knowledge base that people ask questions about, and the engineers who have to keep the answers good.

## How someone uses it
A person asks a question and gets a short answer. Under each sentence is the exact line it came from, with the document and the section. If the documents do not cover the question, they are told that plainly. An engineer who changes the system opens a pull request and sees six numbers move, before anything reaches a user.

## In scope
- Text documents
- Answers with quotes
- The scored question set and the CI check

## Left out on purpose
- Tables and images inside documents
- Answers that need reasoning across several documents
- Remembering earlier turns of a conversation

## How success is judged
- Recall and faithfulness on the question set
- Correct refusals
- The share of answers a reader accepts without opening the source

## Risks
| Risk | What stands in the way |
|---|---|
| A question set that is too easy | It includes questions with no answer and questions that turn on an exact term |
| An answer that sounds right and is not in the documents | The quote check, and the faithfulness score |
| Scores that drift without anyone noticing | The CI check on every change |
| Out-of-date documents | Re-indexing by content hash |

## What already exists
Every platform offers question answering over documents. What this build adds is the discipline around it: quotes that are verified in code, and a score that every change has to pass.
