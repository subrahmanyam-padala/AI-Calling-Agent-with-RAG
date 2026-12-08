FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY backend/requirements.txt backend/requirements-voice-local.txt ./backend/
ARG INSTALL_VOSK=false
RUN if [ "$INSTALL_VOSK" = "true" ]; then \
      pip install --no-cache-dir -r backend/requirements-voice-local.txt; \
    else \
      pip install --no-cache-dir -r backend/requirements.txt; \
    fi

RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --create-home app \
    && mkdir -p /app/.model-cache && chown -R app:app /app
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app backend/app ./backend/app
COPY --chown=app:app backend/migrations ./backend/migrations
COPY --chown=app:app backend/knowledge_samples ./backend/knowledge_samples

USER app
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "8192", "--no-access-log", "--forwarded-allow-ips", "*"]
