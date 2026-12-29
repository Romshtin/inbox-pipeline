FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

COPY inbox ./inbox

# Ollama на хосте: в Docker Desktop доступен как host.docker.internal.
# Для Ocak поменяй LLM_PROVIDER=ocak и OCAK_BASE_URL=http://host.docker.internal:8090/v1
ENV LLM_PROVIDER=ollama \
    OLLAMA_BASE_URL=http://host.docker.internal:11434 \
    OLLAMA_MODEL=qwen2.5:7b

CMD ["python", "-m", "inbox_pipeline", "process", "inbox"]
