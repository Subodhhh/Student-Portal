# Paper reader worker: reads uploaded question papers (PDF with OCR, Word directly) into drafts. Needs an NVIDIA GPU for the OCR models.
# Build (context ./institute-backend):  docker compose --profile ocr build institute-paper-reader-worker
# NOT BUILT OR RUN YET in this repository's tests: the paddlepaddle-gpu wheel must match the host's CUDA version (see PADDLE_INDEX).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

# Shared library and the paper service code (the worker runs inst_paper.paper_read_worker)
COPY institute-common /opt/institute-common
RUN pip install --no-cache-dir -r /opt/institute-common/requirements.txt && pip install --no-cache-dir --no-deps /opt/institute-common

# KaTeX checks that every read equation can be displayed (node is only used for that; the reader works without it, flagging the paper)
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /opt/katex-install && cd /opt/katex-install && npm install katex@0.19.1 && mv node_modules/katex /opt/katex && rm -rf /opt/katex-install

ARG PADDLE_INDEX=https://www.paddlepaddle.org.cn/packages/stable/cu126/
COPY institute-paper-reader/requirements.txt /tmp/reader-requirements.txt
RUN pip install --no-cache-dir -r /tmp/reader-requirements.txt --extra-index-url ${PADDLE_INDEX}

# torch (CUDA 13) and paddle (CUDA 12) both install into nvidia/nccl; the CUDA 12 copy overwrites the newer one and torch then fails to
# import (undefined symbol ncclCommResume). Putting the newer NCCL back keeps both working (verified on the GTX 1650, 2026-12-09).
RUN pip install --no-cache-dir --force-reinstall --no-deps nvidia-nccl-cu13==2.30.7

# LibreOffice makes a PDF copy of a Word paper, only so staff can see its pages while reviewing (word_preview.py). Placed here, after the
# big installs, so adding it does not make torch and paddle download again.
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer fonts-liberation fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY institute-paper-service/inst_paper ./inst_paper
COPY institute-paper-reader/paper_reader ./paper_reader

RUN useradd --create-home --uid 10001 appuser && mkdir -p /var/institute/files /models && chown appuser /var/institute/files /models
USER appuser
# Models live on a volume, so they are downloaded once and never baked into the image (a few GB).
ENV FILE_STORE_DIR=/var/institute/files SERVICE_NAME=institute-paper-reader HF_HOME=/models/hf PADDLE_PDX_CACHE_HOME=/models/paddle \
    KATEX_DIR=/opt/katex PAPER_READER=paper_reader.reader:PaddleVLReader

CMD ["python", "-m", "inst_paper.paper_read_worker", "loop"]
