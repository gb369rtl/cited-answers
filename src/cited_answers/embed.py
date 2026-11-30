"""Embedders: turn text into vectors. The model id is stored with the index; a query with another model is refused.

Anthropic has no embedding API, so the four-provider choice applies to the answerer and
the judge. Embeddings come from:
- `hashing`: a stand-in with no model and no network. Word and character n-grams hashed
  into 1,024 dimensions. It finds shared words and word pieces, not meaning; it exists
  for tests, CI and the offline demo, and its search-by-meaning numbers say so.
- `openai:<model>` (text-embedding-3-small/large at 1,024 dimensions), `gemini:<model>`
  (gemini-embedding-001 at 1,024), `openrouter:<model>` (its OpenAI-compatible endpoint).
- `local:<model>`: fastembed over onnxruntime (the `local` extra), for example BAAI/bge-small-en-v1.5.
"""

from __future__ import annotations

import hashlib
import os
import re
from typing import Protocol

import numpy as np

DIMS = 1024


class Embedder(Protocol):
    id: str
    dims: int

    def embed(self, texts: list[str], kind: str = "passage") -> np.ndarray: ...


def _unit(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    return m / np.where(n == 0, 1, n)


class HashingEmbedder:
    id = "hashing-ngrams-1024"
    dims = DIMS

    def embed(self, texts: list[str], kind: str = "passage") -> np.ndarray:
        out = np.zeros((len(texts), DIMS), dtype=np.float32)
        for i, text in enumerate(texts):
            words = re.findall(r"[a-z0-9]+(?:[-.][a-z0-9]+)*", text.lower())
            feats = [f"w:{w}" for w in words] + [f"b:{a}_{b}" for a, b in zip(words, words[1:])]
            for w in words:
                padded = f"#{w}#"
                feats += [f"c:{padded[j:j + 4]}" for j in range(max(len(padded) - 3, 1))]
            for f in feats:
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
                out[i, h % DIMS] += 1.0 if h >> 63 else -1.0
        return _unit(out)


class OpenAIEmbedder:
    def __init__(self, model: str = "text-embedding-3-small", provider: str = "openai", dims: int = DIMS):
        import openai

        if provider == "openrouter":
            self.client = openai.OpenAI(base_url="https://openrouter.ai/api/v1", api_key=os.environ["OPENROUTER_API_KEY"])
        else:
            self.client = openai.OpenAI()
        self.model, self.dims, self.provider = model, dims, provider
        self.id = f"{provider}:{model}:{dims}"

    def embed(self, texts: list[str], kind: str = "passage") -> np.ndarray:
        out = []
        for i in range(0, len(texts), 128):
            r = self.client.embeddings.create(model=self.model, input=texts[i:i + 128], dimensions=self.dims)
            out += [d.embedding for d in r.data]
        return _unit(np.asarray(out, dtype=np.float32))


class GeminiEmbedder:
    def __init__(self, model: str = "gemini-embedding-001", dims: int = DIMS):
        from google import genai

        self.client, self.model, self.dims = genai.Client(), model, dims
        self.id = f"gemini:{model}:{dims}"

    def embed(self, texts: list[str], kind: str = "passage") -> np.ndarray:
        from google.genai import types

        task = "RETRIEVAL_QUERY" if kind == "query" else "RETRIEVAL_DOCUMENT"
        out = []
        for i in range(0, len(texts), 100):
            r = self.client.models.embed_content(model=self.model, contents=texts[i:i + 100],
                                                 config=types.EmbedContentConfig(task_type=task, output_dimensionality=self.dims))
            out += [e.values for e in r.embeddings]
        return _unit(np.asarray(out, dtype=np.float32))


class LocalEmbedder:
    """`offline`: use the model files already in `cache_dir` and never download (the hosted app, whose image carries them).
    onnxruntime's memory arena is off, so memory used for a batch is given back afterwards."""

    def __init__(self, model: str = "BAAI/bge-small-en-v1.5", cache_dir: str = "models", offline: bool = False):
        from fastembed import TextEmbedding

        self.model = TextEmbedding(model_name=model, cache_dir=cache_dir, local_files_only=offline, enable_cpu_mem_arena=False)
        self.dims = len(next(iter(self.model.embed(["x"]))))
        self.id = f"local:{model}:{self.dims}"

    def embed(self, texts: list[str], kind: str = "passage") -> np.ndarray:
        fn = self.model.query_embed if kind == "query" else self.model.passage_embed
        return _unit(np.asarray(list(fn(texts)), dtype=np.float32))


def make_embedder(spec: str = "hashing", offline: bool = False) -> Embedder:
    if spec == "hashing":
        return HashingEmbedder()
    provider, _, model = spec.partition(":")
    if provider in ("openai", "openrouter"):
        return OpenAIEmbedder(model or "text-embedding-3-small", provider)
    if provider == "gemini":
        return GeminiEmbedder(model or "gemini-embedding-001")
    if provider == "local":
        return LocalEmbedder(model or "BAAI/bge-small-en-v1.5", offline=offline)
    raise ValueError(f"unknown embedder {spec!r}; use hashing, openai:..., gemini:..., openrouter:... or local:...")
