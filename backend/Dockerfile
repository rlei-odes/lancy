# Backend image: API and ingest worker. Builds for linux/arm64 (Spark) and
# linux/amd64 (Threadripper); torch is the CUDA build on both.
#
# The Python dependencies are 13 GB, most of it PyTorch and NVIDIA's CUDA
# libraries. They go into their own layer, which changes only when one of
# them does: a bump of any other dependency, or a release (which writes
# Lancy's version into uv.lock), rebuilds and re-pulls only the small layers
# after it.
FROM ghcr.io/astral-sh/uv:0.9.5 AS uv

FROM python:3.13-slim-bookworm AS base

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

# PyTorch, triton and the NVIDIA/CUDA packages from the lock, with their
# hashes. The stages below copy only this file, so their layers stay cached
# while it is unchanged.
FROM base AS torch-requirements
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-dev --extra cuda --no-emit-project --no-header \
    | awk '/^[^ #]/ { keep = ($1 ~ /^(torch|torchvision|triton|nvidia-|cuda-)/) } keep' \
    > /torch-requirements.txt

FROM base AS torch
COPY --from=torch-requirements /torch-requirements.txt /tmp/
RUN uv venv /app/.venv \
    && uv pip install --python /app/.venv --no-deps --require-hashes -r /tmp/torch-requirements.txt

# Docling's models are baked in so that ingest needs no downloads at runtime.
# Downloaded in a stage of their own: the image copies the result, a layer
# that changes only when the models do.
FROM torch AS docling-models
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev --extra cuda \
    && docling-tools models download layout tableformer rapidocr -o /opt/docling-models

FROM torch
COPY --from=docling-models /opt/docling-models /opt/docling-models
ENV DOCLING_ARTIFACTS_PATH=/opt/docling-models \
    HF_HUB_OFFLINE=1 \
    HAYSTACK_TELEMETRY_ENABLED=False

# The other dependencies; PyTorch's layer already satisfies its part of the
# lock. ⚠️ The arm64 wheel of nvidia-cusparselt-cu13 names its platform sbsa
# inside, aarch64 in its file name: uv takes the installed copy for a foreign
# one and would reinstall it, 220 MB, on every sync. It stays as PyTorch's
# layer installed it (--inexact: not removed either).
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev --extra cuda \
        --inexact --no-install-package nvidia-cusparselt-cu13

COPY src ./src
RUN uv sync --frozen --no-dev --extra cuda \
        --inexact --no-install-package nvidia-cusparselt-cu13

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
