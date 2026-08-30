# Build context is the repo ROOT (see docker-compose.yml) so the image can see
# pyproject.toml + uv.lock. uv is internal to the image build, so operators only
# need Docker installed.
FROM python:3.11-slim

# uv binary, copied from the official image.
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Runtime native libs for WeasyPrint (cairo/pango/gdk-pixbuf). psycopg2-binary
# and torch ship self-contained wheels, so no build toolchain is needed.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libcairo2 \
        libpango-1.0-0 \
        libpangocairo-1.0-0 \
        libgdk-pixbuf-2.0-0 \
        libffi-dev \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# 1) Dependency layer — cached unless the lock changes.
COPY pyproject.toml uv.lock .python-version README.md ./
RUN uv sync --frozen --no-install-project --no-dev

# 2) Project layer — the building_diagnostics package itself.
COPY backend/ ./backend/
RUN uv sync --frozen --no-dev

# 3) Development scripts and evaluation question set. Baking these in lets anyone
#    run them with:
#      docker compose run --rm backend python scripts/<name>.py
#    No host uv needed; networking from config/.env; sys.path bootstrap resolves
#    /app/backend so `from building_diagnostics...` works here.
COPY scripts/ ./scripts/
COPY evaluation/ ./evaluation/
COPY pipeline/ ./pipeline/

EXPOSE 8000

# Ingestion can also run as a module:
#   docker compose run --rm backend python -m building_diagnostics.ingestion.run
# Acceptance/retrieval scripts run in-container with no overrides, e.g.:
#   docker compose run --rm backend python scripts/test_connections.py
CMD ["uvicorn", "building_diagnostics.api:app", "--host", "0.0.0.0", "--port", "8000"]
