FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# libgomp for LightGBM, curl for the health check; every Python dependency ships a wheel.
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src
COPY apps/api ./apps/api
COPY configs ./configs
COPY data/bronze ./data/bronze
COPY artifacts/champion ./artifacts/champion
COPY results/degradation.json ./results/degradation.json

RUN pip install --upgrade pip && pip install -e "."

# Only data/ is written at run time (SQLite and live captures).
RUN useradd --system --uid 10001 app && chown -R app /app/data
USER app

# Set by the release workflow so /health can say which build is answering.
ARG BUILD_SHA=""
ENV PITWALL_BUILD_SHA=${BUILD_SHA}

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -f "http://localhost:${PORT:-8000}/health" || exit 1

# Hosts such as Render choose the port through PORT.
CMD ["sh", "-c", "exec uvicorn pitwall_api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
