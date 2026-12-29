"""Поиск по базе знаний: нарезка, эмбеддинги, FAISS.

Это и есть RAG в чистом виде:
  документы → чанки → векторы → индекс → top-k по запросу → в промпт.

ИНТЕРВЬЮ: «RAG — retrieval-augmented generation: сначала достаём релевантные
куски из базы знаний, потом просим модель ответить с опорой на них и указать
источник». Главное — не «модель знает», а «модель читает то, что мы ей дали».
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import faiss
import numpy as np
from langchain_ollama import OllamaEmbeddings

from .config import settings


def chunk_markdown(text: str, source: str) -> list[dict]:
    """Режем документ по разделам `## `. Раздел — смысловая единица поиска."""
    lines = text.strip().splitlines()
    doc_title = source
    if lines and lines[0].startswith("# "):
        doc_title = lines[0][2:].strip()

    chunks: list[dict] = []
    section: str | None = None
    body: list[str] = []

    def flush() -> None:
        if section and body:
            text_body = "\n".join(body).strip()
            if text_body:
                chunks.append(
                    {
                        "text": f"{doc_title}. {section}\n{text_body}",
                        "source": source,
                        "section": section,
                    }
                )

    for line in lines[1:]:
        if line.startswith("## "):
            flush()
            section = line[3:].strip()
            body = []
        elif section is not None:
            body.append(line)
    flush()
    return chunks


def _embeddings() -> OllamaEmbeddings:
    return OllamaEmbeddings(
        model=settings.OLLAMA_EMBED_MODEL,
        base_url=settings.OLLAMA_BASE_URL,
    )


class KnowledgeBase:
    """FAISS-индекс поверх чанков базы знаний."""

    def __init__(self, index: faiss.Index, chunks: list[dict]) -> None:
        self.index = index
        self.chunks = chunks
        self.embeddings = _embeddings()

    @classmethod
    def load(cls) -> KnowledgeBase:
        if not settings.KB_INDEX_PATH.exists() or not settings.KB_CHUNKS_PATH.exists():
            raise FileNotFoundError(
                "Индекс базы знаний не найден. Запусти: python scripts/build_index.py"
            )
        index = faiss.read_index(str(settings.KB_INDEX_PATH))
        chunks = json.loads(settings.KB_CHUNKS_PATH.read_text(encoding="utf-8"))
        return cls(index, chunks)

    def search(self, query: str, top_k: int | None = None) -> list[dict]:
        top_k = top_k or settings.KB_TOP_K
        vector = np.array([self.embeddings.embed_query(query)], dtype=np.float32)
        faiss.normalize_L2(vector)
        scores, indices = self.index.search(vector, top_k)

        results: list[dict] = []
        for score, idx in zip(scores[0], indices[0]):
            if idx < 0:
                continue
            chunk = dict(self.chunks[idx])
            chunk["score"] = round(float(score), 3)
            results.append(chunk)
        return results


@lru_cache(maxsize=1)
def get_kb() -> KnowledgeBase | None:
    """Индекс грузим один раз; если он не собран — работаем без контекста."""
    try:
        return KnowledgeBase.load()
    except FileNotFoundError:
        return None
