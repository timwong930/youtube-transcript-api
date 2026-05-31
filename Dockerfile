FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY youtube_transcript_api ./youtube_transcript_api
COPY server.py ./server.py

RUN pip install --no-cache-dir --upgrade pip setuptools wheel poetry-core \
    && pip install --no-cache-dir .

EXPOSE 6000

CMD ["python", "server.py"]
