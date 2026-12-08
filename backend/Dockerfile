# Backend image: API and ingest worker. Builds for linux/arm64 (Spark) and
# linux/amd64 (Threadripper); torch is the CUDA build on both.
FROM ghcr.io/astral-sh/uv:0.9.5 AS uv

FROM python:3.13-slim-bookworm

# OpenCV (RapidOCR, Docling) needs libGL and GLib.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev --extra cuda

# Docling's models are baked in so that ingest needs no downloads at runtime.
RUN docling-tools models download layout tableformer rapidocr -o /opt/docling-models
ENV DOCLING_ARTIFACTS_PATH=/opt/docling-models \
    HF_HUB_OFFLINE=1 \
    HAYSTACK_TELEMETRY_ENABLED=False

COPY src ./src
RUN uv sync --frozen --no-dev --extra cuda

# Runs unprivileged. UID 1000 is the hosts' first user, so what the
# container writes to a bind mount (data/) belongs to them; another host
# passes --build-arg UID=<its user's ID>. The Hugging Face cache (the
# chunker's tokenizer) is mounted read-only at HF_HOME.
ARG UID=1000
RUN useradd --uid "${UID}" --create-home lancy \
    && mkdir -p /app/data \
    && chown lancy /app/data
ENV HF_HOME=/home/lancy/.cache/huggingface
USER lancy

CMD ["uvicorn", "lancy.api:app", "--host", "0.0.0.0", "--port", "8090"]
