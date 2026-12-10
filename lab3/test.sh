#!/usr/bin/env bash
# Усі тести lab3 однією командою: ./test.sh
# Емулятор + функції (unit і інтеграційні з PostgreSQL у тимчасовому Docker-контейнері).
# Додаткові аргументи передаються в pytest, напр.: ./test.sh -v  або  ./test.sh -k history
set -euo pipefail
cd "$(dirname "$0")"

PYTHON=python3
[[ -x .venv/bin/python ]] && PYTHON=.venv/bin/python

PG=lab3-test-pg
PORT=5434
docker rm -f "$PG" >/dev/null 2>&1 || true
docker run -d --rm --name "$PG" -p "$PORT:5432" \
  -e POSTGRES_USER=test -e POSTGRES_PASSWORD=test -e POSTGRES_DB=test postgres:16-alpine >/dev/null
trap 'docker stop "$PG" >/dev/null 2>&1 || true' EXIT

echo "waiting for PostgreSQL..."
until docker exec "$PG" pg_isready -h 127.0.0.1 -U test >/dev/null 2>&1; do sleep 1; done

echo "== emulator =="
(cd emulator && "../$PYTHON" -m pytest -q "$@")

echo "== functions =="
(cd functions && DB_HOST=localhost DB_PORT=$PORT DB_USER=test DB_PASSWORD=test DB_NAME=test DB_SSL=disable \
  "../$PYTHON" -m pytest -q "$@")
