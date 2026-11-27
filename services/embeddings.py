"""Cached FastEmbed BGE-small (384-dim) embedding service with strict memory guardrails."""

from __future__ import annotations

import gc
from typing import Iterable

MODEL_NAME = "BAAI/bge-small-en-v1.5"
EMBEDDING_DIM = 384
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


def _load_fastembed_model():
    """Load FastEmbed BGE-small once (~130 MB RAM)."""
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=MODEL_NAME)


try:
    import streamlit as st

    @st.cache_resource(show_spinner="Loading search intelligence...")
    def get_embedding_model():
        return _load_fastembed_model()

except Exception:

    def get_embedding_model():
        return _load_fastembed_model()


def embed_documents(texts: Iterable[str], batch_size: int = 25) -> list[list[float]]:
    """Embed document chunks (without query prefix) in batches of 25 and free buffers."""
    items = [t if t and t.strip() else " " for t in texts]
    if not items:
        return []

    model = get_embedding_model()
    vectors: list[list[float]] = []

    for start in range(0, len(items), batch_size):
        batch = items[start : start + batch_size]
        batch_vecs = list(model.embed(batch))
        for vec in batch_vecs:
            vectors.append([float(x) for x in vec.tolist()])
        del batch_vecs
        gc.collect()

    return vectors


# Backwards-compatible alias
embed_texts = embed_documents


def embed_query(text: str) -> list[float]:
    """Embed a single search query with the official BGE retrieval prefix."""
    cleaned = (text or "").strip()
    prefixed = (
        cleaned
        if cleaned.startswith(BGE_QUERY_PREFIX)
        else f"{BGE_QUERY_PREFIX}{cleaned}"
    )
    return embed_documents([prefixed], batch_size=1)[0]
