FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /usr/local/bin/

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        gcc \
        libc6-dev \
        binutils \
        gdb \
        file \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/repo
