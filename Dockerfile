FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /srv/transparency

# Lockfile garante builds reproduzíveis (mesmas versões do uv.lock).
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv && uv sync --frozen --no-dev --no-install-project --extra scraping && uv run --no-sync playwright install --with-deps chromium

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
COPY scripts ./scripts
COPY docker/entrypoint.sh ./entrypoint.sh
ENV PATH="/srv/transparency/.venv/bin:$PATH"
RUN uv sync --frozen --no-dev --extra scraping && chmod +x entrypoint.sh

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000

ENTRYPOINT ["./entrypoint.sh"]
