FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/apps/api/src:/app/packages/contracts/src

WORKDIR /app

COPY packages/contracts/pyproject.toml packages/contracts/pyproject.toml
COPY packages/contracts/src packages/contracts/src
COPY apps/api/pyproject.toml apps/api/pyproject.toml
COPY apps/api/src apps/api/src

RUN pip install --no-cache-dir ./packages/contracts ./apps/api \
    && addgroup --system yieldbridge \
    && adduser --system --ingroup yieldbridge yieldbridge

USER yieldbridge
EXPOSE 8000

CMD ["python", "-m", "yieldbridge_api.server"]
