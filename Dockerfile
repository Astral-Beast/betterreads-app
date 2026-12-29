FROM python:3.13-slim

# The user that owns the files BetterReads writes, including those on a NAS.
ARG UID=1000

WORKDIR /app
COPY pyproject.toml README.md ./
COPY betterreads ./betterreads
RUN pip install --no-cache-dir . && rm -rf /app/* \
    && useradd --uid "$UID" --create-home reader \
    && install -d -o reader -g reader /data /archive

USER reader
ENV BETTERREADS_DATA=/data BETTERREADS_ARCHIVE=/archive BETTERREADS_HOST=0.0.0.0 PYTHONUNBUFFERED=1
EXPOSE 8000
HEALTHCHECK CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
CMD ["python", "-m", "betterreads.web"]
