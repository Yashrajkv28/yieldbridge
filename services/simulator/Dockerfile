FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/services/simulator/src:/app/packages/contracts/src

WORKDIR /app

COPY packages/contracts/pyproject.toml packages/contracts/pyproject.toml
COPY packages/contracts/src packages/contracts/src
COPY services/simulator/pyproject.toml services/simulator/pyproject.toml
COPY services/simulator/src services/simulator/src

RUN pip install --no-cache-dir ./packages/contracts ./services/simulator \
    && addgroup --system yieldbridge \
    && adduser --system --ingroup yieldbridge yieldbridge \
    && install -d -m 0700 -o yieldbridge -g yieldbridge /var/lib/yieldbridge-simulator

USER yieldbridge
CMD ["python", "-m", "yieldbridge_simulator.service"]
