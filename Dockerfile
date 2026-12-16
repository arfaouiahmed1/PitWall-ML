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

RUN pip install --upgrade pip && pip install -e "."

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "pitwall_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
