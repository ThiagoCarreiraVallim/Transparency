#!/bin/sh
# Entrypoint de produção: aplica migrations e sobe a API.
set -e

echo "[entrypoint] aplicando migrations..."
python -m alembic upgrade head

echo "[entrypoint] iniciando uvicorn..."
exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
