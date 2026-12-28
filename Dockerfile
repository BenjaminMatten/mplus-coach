FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080 \
    GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY=TRUE

WORKDIR /app

COPY pyproject.toml README.md agent.py ./
COPY mplus_coach ./mplus_coach
COPY mplus-wcl-coach ./mplus-wcl-coach
COPY evals ./evals

RUN pip install --no-cache-dir ".[gcp]" \
    && useradd --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8080

CMD ["uvicorn", "mplus_coach.server:fastapi_app", "--host", "0.0.0.0", "--port", "8080"]
