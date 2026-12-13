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
RUN <<'SH'
set -eu
if [ "$INSTALL_VOSK" = "true" ]; then
    python - <<'PY'
from hashlib import sha256
from io import BytesIO
from urllib.request import urlopen
from zipfile import ZipFile

url = "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip"
digest = "20663dcac4d5cb783a579c54d98339344a688e4ec6e1b4a4b059fd1235454cc7"
with urlopen(url, timeout=90) as response:
    contents = response.read(50 * 1024 * 1024)
if sha256(contents).hexdigest() != digest:
    raise SystemExit("Unexpected Vosk model archive")
with ZipFile(BytesIO(contents)) as model:
    model.extractall("/opt/vosk")
PY
fi
SH

RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --create-home app \
    && mkdir -p /app/.model-cache && chown -R app:app /app
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app backend/app ./backend/app
COPY --chown=app:app backend/migrations ./backend/migrations
COPY --chown=app:app backend/knowledge_samples ./backend/knowledge_samples

USER app
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "8192", "--no-access-log", "--forwarded-allow-ips", "*"]
