"""Сборка FAISS-индекса по базе знаний.

Запуск из корня проекта:
    python scripts/build_index.py

Нужна запущенная Ollama с моделью bge-m3 (ollama pull bge-m3).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import faiss  # noqa: E402
import numpy as np  # noqa: E402

from inbox_pipeline.config import settings  # noqa: E402
from inbox_pipeline.retrieval import _embeddings, chunk_markdown  # noqa: E402


def main() -> int:
    files = sorted(settings.KB_DIR.glob("*.md"))
    if not files:
        print(f"В {settings.KB_DIR} нет .md файлов")
        return 1

    chunks: list[dict] = []
    for path in files:
        chunks.extend(chunk_markdown(path.read_text(encoding="utf-8"), path.name))

    print(f"Документов: {len(files)}, чанков: {len(chunks)}")
    print("Считаю эмбеддинги через Ollama (bge-m3)...")

    embeddings = _embeddings()
    vectors = embeddings.embed_documents([chunk["text"] for chunk in chunks])

    matrix = np.array(vectors, dtype=np.float32)
    faiss.normalize_L2(matrix)
    index = faiss.IndexFlatIP(matrix.shape[1])
    index.add(matrix)

    settings.KB_INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    faiss.write_index(index, str(settings.KB_INDEX_PATH))
    settings.KB_CHUNKS_PATH.write_text(
        json.dumps(chunks, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"Индекс: {settings.KB_INDEX_PATH} ({index.ntotal} векторов, {matrix.shape[1]} измерений)")
    print(f"Чанки:  {settings.KB_CHUNKS_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
