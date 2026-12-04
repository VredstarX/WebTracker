FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TRACKER_CONFIG=/config/tracker.toml \
    TRACKER_DB=/data/tracker.db \
    TRACKER_HOST=0.0.0.0 \
    TRACKER_PORT=8765

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
 && useradd --create-home --uid 1000 tracker \
 && mkdir -p /data \
 && chown tracker /data

USER tracker
VOLUME /data
EXPOSE 8765

HEALTHCHECK --interval=1m --timeout=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/v1/health', timeout=4)" || exit 1

CMD ["tracker", "serve"]
