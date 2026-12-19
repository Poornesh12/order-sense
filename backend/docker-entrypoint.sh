#!/bin/sh
set -e

echo "waiting for postgres..."
until pg_isready -h postgres -p 5432 -U ordersense -q; do sleep 1; done

alembic upgrade head

if [ "$SEED_ON_START" = "true" ]; then
  python -m app.cli seed
fi

exec uvicorn app.main:app --host 0.0.0.0 --port 8080 --reload --reload-dir app
