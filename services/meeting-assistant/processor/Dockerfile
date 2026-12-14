FROM python:3.12-slim

# WITH_WHISPER=0 makes the image much smaller if the Whisper fallback is not used
ARG WITH_WHISPER=1
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PYTHONDONTWRITEBYTECODE=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg curl tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY requirements.txt requirements-whisper.txt ./
RUN pip install -r requirements.txt \
 && if [ "$WITH_WHISPER" = "1" ]; then pip install -r requirements-whisper.txt; fi

COPY app ./app
COPY static ./static
COPY glossary ./glossary

RUN useradd -m -u 10001 app && mkdir -p /data && chown app:app /data
USER app
ENV DATA_DIR=/data HF_HOME=/data/hf

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/api/health || exit 1

# A single process only: the queue worker runs as a thread inside this process.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
