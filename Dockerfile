FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=6000 \
    MAX_BODY_BYTES=1048576

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app app

COPY pyproject.toml README.md LICENSE ./
COPY youtube_transcript_api ./youtube_transcript_api
COPY server.py ./server.py

RUN pip install --no-cache-dir . \
    && chown -R app:app /app

USER app

EXPOSE 6000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import json, urllib.request; data=json.load(urllib.request.urlopen('http://127.0.0.1:6000/health', timeout=3)); raise SystemExit(0 if data.get('ok') else 1)"

CMD ["python", "server.py"]
