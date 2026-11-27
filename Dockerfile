# cited-answers: the answer pages, the document reader and the JSON API on port 8060.
#   docker build -t cited-answers:dev .
#   docker build -t cited-answers:dev --build-arg EXTRAS="postgres local" .   # with local embedding models
FROM python:3.14-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ARG EXTRAS="postgres"
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project $(for e in $EXTRAS; do printf -- '--extra %s ' "$e"; done)
COPY README.md ./
COPY src ./src
COPY corpus ./corpus
RUN uv sync --frozen --no-dev $(for e in $EXTRAS; do printf -- '--extra %s ' "$e"; done) \
 && .venv/bin/cited-answers experiments --out results/experiments.json > /dev/null

FROM python:3.14-slim
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
RUN mkdir -p data models && chown app:app data models
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
EXPOSE 8060
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8060/healthz', timeout=4)"]
CMD ["cited-answers", "serve", "--host", "0.0.0.0", "--port", "8060"]
