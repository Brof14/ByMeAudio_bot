ARG TINYASR_REF=c2e03f26442ab2e4b9e14c3919a85eede2f86d84

FROM rust:1.88-bookworm AS tinyasr-builder
ARG TINYASR_REF

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential git \
    && rm -rf /var/lib/apt/lists/*

RUN git clone --filter=blob:none --no-checkout \
      https://github.com/dkaraush/tinyasr.git /tmp/tinyasr \
    && cd /tmp/tinyasr \
    && git checkout "$TINYASR_REF" \
    && git sparse-checkout init --cone \
    && git sparse-checkout set src include

COPY native/tinyasr_server.c /tmp/tinyasr_server.c

RUN cd /tmp/tinyasr \
    && cargo build --release --features c-api \
    && mkdir -p /out \
    && cc -O2 -std=c11 -Wall -Wextra \
      -I/tmp/tinyasr/include \
      /tmp/tinyasr_server.c \
      /tmp/tinyasr/target/release/libtinyasr.a \
      -ldl -lpthread -lm -lrt -lutil \
      -o /out/bymeaudio-tinyasr

FROM debian:bookworm-slim AS model-assets
ARG TINYASR_REF

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gzip \
    && rm -rf /var/lib/apt/lists/*

RUN set -eux; \
    base="https://raw.githubusercontent.com/dkaraush/tinyasr/$TINYASR_REF/models"; \
    mkdir -p /models; \
    curl -fsSL --retry 4 "$base/en-ru-uk.tzf.gz" | gzip -dc > /models/en-ru-uk.tzf; \
    curl -fsSL --retry 4 "$base/silero_vad.onnx.gz" | gzip -dc > /models/silero_vad.onnx; \
    curl -fsSL --retry 4 "$base/tinypar.tpar.gz" | gzip -dc > /models/tinypar.tpar; \
    curl -fsSL --retry 4 "$base/tinylid.bin.gz" | gzip -dc > /models/tinylid.bin; \
    test -s /models/en-ru-uk.tzf; \
    test -s /models/silero_vad.onnx; \
    test -s /models/tinypar.tpar; \
    test -s /models/tinylid.bin

FROM python:3.11-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/
COPY bot.py ./
COPY --from=tinyasr-builder /out/bymeaudio-tinyasr /usr/local/bin/bymeaudio-tinyasr
COPY --from=model-assets /models/ /app/models/

RUN groupadd --gid 10001 bymeaudio \
    && useradd --uid 10001 --gid 10001 --no-create-home bymeaudio \
    && mkdir -p /app/data \
    && chown -R bymeaudio:bymeaudio /app

USER bymeaudio
CMD ["python", "bot.py"]
