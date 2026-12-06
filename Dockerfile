FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/backend \
    HOME=/home/voiceguard \
    TMPDIR=/tmp

WORKDIR /app

RUN groupadd --gid 10001 --system voiceguard \
    && useradd --uid 10001 --gid voiceguard --system --create-home --home-dir /home/voiceguard --shell /sbin/nologin voiceguard

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY --chown=voiceguard:voiceguard backend /app/backend
COPY --chown=voiceguard:voiceguard data /app/data
COPY --chown=voiceguard:voiceguard benchmarks /app/benchmarks

RUN chown -R voiceguard:voiceguard /app /home/voiceguard

USER voiceguard:voiceguard

WORKDIR /app/backend

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["sh", "-c", "python -m app.utils.wait_for_services && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
