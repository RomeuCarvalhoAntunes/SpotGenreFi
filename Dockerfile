FROM node:22-bookworm-slim AS codex
RUN npm install --global @openai/codex@0.179.0

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
COPY --from=codex /usr/local/bin/node /usr/local/bin/node
COPY --from=codex /usr/local/lib/node_modules/@openai /usr/local/lib/node_modules/@openai
RUN ln -s /usr/local/lib/node_modules/@openai/codex/bin/codex.js /usr/local/bin/codex
COPY requirements.txt ./
RUN pip install --disable-pip-version-check -r requirements.txt \
    && python -m playwright install --with-deps chromium \
    && useradd --create-home --uid 1000 genrefi \
    && mkdir -p /app/data \
    && chown -R genrefi:genrefi /app
COPY --chown=genrefi:genrefi app ./app
COPY --chown=genrefi:genrefi docs/lastfm-tag-candidates.json ./docs/lastfm-tag-candidates.json
USER genrefi
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
