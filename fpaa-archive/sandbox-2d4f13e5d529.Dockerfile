FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends git bash && rm -rf /var/lib/apt/lists/*
RUN python -m pip install --no-cache-dir numpy pyyaml pillow pyarrow
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch
WORKDIR /app