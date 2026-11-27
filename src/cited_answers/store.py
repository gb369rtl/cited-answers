"""Where passages live: searched by meaning (vectors) and by words.

MemoryStore needs nothing: exact cosine search and BM25 in Python. PgStore is the design's
one-database answer: PostgreSQL with pgvector (HNSW) and a full-text index, in one table.
Both record which embedding model built the index and refuse a query from another, since
vectors from different models do not share a space.

Both searches take the asking user (access.py) and leave out the passages that user may not
read before ranking, not after, so a restricted passage is never ranked or sent for them. The
default is EVERYONE: only documents open to everyone. Word statistics (BM25's document
frequencies) are computed over the whole index, so a restricted document can shift rankings a
little; its text never reaches a user who cannot read it.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Protocol

import numpy as np

from .access import EVERYONE, Viewer
from .ingest import DocMeta, Document, Passage

STOP = set("a an and are as at be by can do does for from has have how i if in is it its me my of on or should so than that the "
           "their them there they this to was we what when where which who why will with would you your am get got any also into "
           "about after before more most much many our out over under up very via was were".split())
TOKEN = re.compile(r"[a-z0-9]+(?:[-.:/][a-z0-9]+)*")


def tokens(text: str, drop_stop: bool = True) -> list[str]:
    """Words, keeping codes whole (E-41, HX-2210, FIN-07, 9:30), plus their parts, so 'hx-2210' also matches '2210'."""
    out = []
    for t in TOKEN.findall(text.lower()):
        if drop_stop and t in STOP:
            continue
        out.append(t)
        if re.search(r"[-.:/]", t):
            out += [p for p in re.split(r"[-.:/]", t) if p and p not in STOP]
    return out


class IndexMismatch(RuntimeError):
    pass


class Store(Protocol):
    embedder_id: str | None

    def replace_document(self, doc: Document, passages: list[Passage], vectors: np.ndarray, embedder_id: str) -> None: ...
    def search_vector(self, vector: np.ndarray, k: int, embedder_id: str, viewer: Viewer = EVERYONE) -> list[tuple[str, float]]: ...
    def search_words(self, query: str, k: int, viewer: Viewer = EVERYONE) -> list[tuple[str, float]]: ...
    def passage(self, pid: str) -> Passage: ...
    def document_passages(self, name: str, viewer: Viewer = EVERYONE) -> list[Passage]: ...
    def documents(self) -> dict[str, str]: ...
    def passage_counts(self) -> dict[str, int]: ...


class MemoryStore:
    def __init__(self):
        self.passages: dict[str, Passage] = {}
        self.vectors: dict[str, np.ndarray] = {}
        self.doc_hash: dict[str, str] = {}
        self.embedder_id: str | None = None
        self._index()

    def _index(self) -> None:
        self.ids = list(self.passages)
        self.matrix = np.stack([self.vectors[i] for i in self.ids]) if self.ids else np.zeros((0, 1), dtype=np.float32)
        self.tf = {}
        for pid in self.ids:
            p = self.passages[pid]
            # The title and section path count twice, like the design's weight-A setweight on section_path.
            self.tf[pid] = Counter(tokens(p.title + " " + p.section) * 2 + tokens(p.text))
        self.df = Counter(t for c in self.tf.values() for t in c)
        self.avg_len = (sum(sum(c.values()) for c in self.tf.values()) / len(self.tf)) if self.tf else 1.0

    def replace_document(self, doc: Document, passages: list[Passage], vectors: np.ndarray, embedder_id: str) -> None:
        if self.embedder_id not in (None, embedder_id):
            raise IndexMismatch(f"this index was built with {self.embedder_id}, not {embedder_id}; rebuild it")
        self.embedder_id = embedder_id
        for pid in [k for k, p in self.passages.items() if p.document == doc.name]:
            del self.passages[pid]
            del self.vectors[pid]
        for p, v in zip(passages, vectors):
            self.passages[p.id] = p
            self.vectors[p.id] = v
        self.doc_hash[doc.name] = doc.hash
        self._index()

    def search_vector(self, vector: np.ndarray, k: int, embedder_id: str, viewer: Viewer = EVERYONE) -> list[tuple[str, float]]:
        if embedder_id != self.embedder_id:
            raise IndexMismatch(f"the index was built with {self.embedder_id}; the query was embedded with {embedder_id}")
        visible = [i for i, pid in enumerate(self.ids) if viewer.can_see(self.passages[pid].meta)]
        if not visible:
            return []
        scores = self.matrix[visible] @ vector
        order = np.argsort(-scores)[:k]
        return [(self.ids[visible[i]], float(scores[i])) for i in order]

    def search_words(self, query: str, k: int, viewer: Viewer = EVERYONE, k1: float = 1.2, b: float = 0.75) -> list[tuple[str, float]]:
        """BM25, matching any of the query's words (an AND match returns nothing for most natural questions)."""
        q = set(tokens(query))
        n = len(self.ids)
        scored = []
        for pid, tf in self.tf.items():
            if not viewer.can_see(self.passages[pid].meta):
                continue
            length = sum(tf.values())
            s = 0.0
            for t in q:
                f = tf.get(t, 0)
                if f:
                    idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                    s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * length / self.avg_len))
            if s > 0:
                scored.append((pid, s))
        scored.sort(key=lambda x: -x[1])
        return scored[:k]

    def passage(self, pid: str) -> Passage:
        return self.passages[pid]

    def document_passages(self, name: str, viewer: Viewer = EVERYONE) -> list[Passage]:
        return sorted((p for p in self.passages.values() if p.document == name and viewer.can_see(p.meta)), key=lambda p: p.start)

    def documents(self) -> dict[str, str]:
        return dict(self.doc_hash)

    def passage_counts(self) -> dict[str, int]:
        return dict(Counter(p.document for p in self.passages.values()))


PG_SCHEMA = """
create extension if not exists vector;
create table if not exists index_meta (key text primary key, value text not null);
create table if not exists documents (name text primary key, title text not null, hash text not null);
create table if not exists chunks (
  id           text primary key,
  document     text not null references documents(name) on delete cascade,
  title        text not null,
  section_path text not null,
  body         text not null,
  start_char   integer not null,
  end_char     integer not null,
  lang         regconfig not null default 'english',
  status       text not null default 'current',
  effective    text,
  superseded_by text,
  access       text[],
  embedding    vector({dims}) not null,
  tsv          tsvector generated always as (
                 setweight(to_tsvector(lang, title || ' ' || section_path), 'A') || to_tsvector(lang, body)
               ) stored
);
-- Indexes built before a document could declare its status gain the columns here.
alter table chunks add column if not exists status text not null default 'current';
alter table chunks add column if not exists effective text;
alter table chunks add column if not exists superseded_by text;
alter table chunks add column if not exists access text[];
create index if not exists chunks_embedding on chunks using hnsw (embedding vector_cosine_ops);
create index if not exists chunks_tsv on chunks using gin (tsv);
"""


class PgStore:
    """PostgreSQL with pgvector (the `postgres` extra and a database with the vector extension)."""

    def __init__(self, dsn: str, dims: int = 1024):
        import psycopg
        from pgvector.psycopg import register_vector

        self.conn = psycopg.connect(dsn, autocommit=True)
        self.conn.execute("create extension if not exists vector")
        # With the access filter in the query, keep scanning the HNSW index until k visible rows are found (pgvector 0.8+).
        self.conn.execute("set hnsw.iterative_scan = strict_order")
        register_vector(self.conn)
        self.conn.execute(PG_SCHEMA.format(dims=dims))
        row = self.conn.execute("select value from index_meta where key = 'embedder'").fetchone()
        self.embedder_id = row[0] if row else None

    def replace_document(self, doc: Document, passages: list[Passage], vectors: np.ndarray, embedder_id: str) -> None:
        if self.embedder_id not in (None, embedder_id):
            raise IndexMismatch(f"this index was built with {self.embedder_id}, not {embedder_id}; rebuild it")
        with self.conn.transaction():
            self.conn.execute("insert into index_meta values ('embedder', %s) on conflict (key) do update set value = excluded.value", (embedder_id,))
            self.conn.execute("delete from documents where name = %s", (doc.name,))
            self.conn.execute("insert into documents values (%s, %s, %s)", (doc.name, doc.title, doc.hash))
            with self.conn.cursor() as cur:
                cur.executemany("insert into chunks (id, document, title, section_path, body, start_char, end_char, status, effective, "
                                "superseded_by, access, embedding) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                                [(p.id, p.document, p.title, p.section, p.text, p.start, p.end, p.meta.status, p.meta.effective,
                                  p.meta.superseded_by, list(p.meta.access) if p.meta.access is not None else None, v)
                                 for p, v in zip(passages, vectors)])
        self.embedder_id = embedder_id

    VISIBLE = "(access is null or access && %s::text[])"  # the passages the asking user may read

    def search_vector(self, vector: np.ndarray, k: int, embedder_id: str, viewer: Viewer = EVERYONE) -> list[tuple[str, float]]:
        if embedder_id != self.embedder_id:
            raise IndexMismatch(f"the index was built with {self.embedder_id}; the query was embedded with {embedder_id}")
        rows = self.conn.execute(f"select id, 1 - (embedding <=> %s) from chunks where {self.VISIBLE} order by embedding <=> %s limit %s",
                                 (vector, sorted(viewer.groups), vector, k)).fetchall()
        return [(r[0], float(r[1])) for r in rows]

    def search_words(self, query: str, k: int, viewer: Viewer = EVERYONE) -> list[tuple[str, float]]:
        # Any of the question's words (OR), not all of them, ranked by cover density.
        rows = self.conn.execute(
            "with q as (select to_tsquery('english', coalesce(nullif(array_to_string(tsvector_to_array(to_tsvector('english', %s)), ' | '), ''), 'xyzzy')) as q) "
            f"select id, ts_rank_cd(tsv, q.q) from chunks, q where tsv @@ q.q and {self.VISIBLE} order by 2 desc limit %s",
            (query, sorted(viewer.groups), k)).fetchall()
        return [(r[0], float(r[1])) for r in rows]

    COLUMNS = "id, document, title, section_path, body, start_char, end_char, status, effective, superseded_by, access"

    @staticmethod
    def _passage(r) -> Passage:
        return Passage(*r[:7], DocMeta(r[7], r[8], r[9], tuple(r[10]) if r[10] is not None else None))

    def passage(self, pid: str) -> Passage:
        r = self.conn.execute(f"select {self.COLUMNS} from chunks where id = %s", (pid,)).fetchone()
        if r is None:
            raise KeyError(pid)
        return self._passage(r)

    def document_passages(self, name: str, viewer: Viewer = EVERYONE) -> list[Passage]:
        rows = self.conn.execute(f"select {self.COLUMNS} from chunks where document = %s and {self.VISIBLE} order by start_char",
                                 (name, sorted(viewer.groups))).fetchall()
        return [self._passage(r) for r in rows]

    def documents(self) -> dict[str, str]:
        return dict(self.conn.execute("select name, hash from documents").fetchall())

    def passage_counts(self) -> dict[str, int]:
        return dict(self.conn.execute("select document, count(*) from chunks group by document").fetchall())
