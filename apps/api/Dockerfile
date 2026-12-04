# The Proviso API: FastAPI + Z3. Works on Render, Hugging Face Spaces, Fly, or any Docker host.
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 \
    PORT=8000

# Hugging Face Spaces runs containers as uid 1000; the app writes to .proviso/ at runtime.
RUN useradd --create-home --uid 1000 proviso
WORKDIR /app
RUN chown proviso /app
USER proviso

# Dependencies first, so code changes do not reinstall them.
COPY --chown=proviso pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY --chown=proviso src ./src
COPY --chown=proviso skills ./skills
COPY --chown=proviso ablations ./ablations
COPY --chown=proviso cassettes ./cassettes
RUN uv sync --locked --no-dev

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/api/health')"
CMD ["sh", "-c", "exec proviso serve --host 0.0.0.0 --port \"$PORT\""]
