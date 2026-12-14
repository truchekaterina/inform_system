#!/usr/bin/env bash
# Одноразовый PostgreSQL принимает соединения только через случайный порт loopback.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ! -e .env.test ]]
export POSTGRES_PASSWORD
POSTGRES_PASSWORD=$(openssl rand -hex 24)
id=$(docker run --rm -d --tmpfs /var/lib/postgresql/data -p 127.0.0.1::5432 \
  -e POSTGRES_PASSWORD pgvector/pgvector:0.8.1-pg15-bookworm)
trap 'docker stop "$id" >/dev/null' EXIT
port=$(docker port "$id" 5432/tcp)
[[ $port =~ ^127\.0\.0\.1:[0-9]+$ ]]
for i in {1..45}; do
  if docker exec "$id" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  sleep 1
done
docker exec "$id" pg_isready -h 127.0.0.1 -U postgres
umask 077
PGHOST=127.0.0.1 PGPORT="${port##*:}" POSTGRES_SUPERUSER_PASSWORD="$POSTGRES_PASSWORD" \
  python scripts/provision_local_test.py
unset POSTGRES_PASSWORD
test -s .env.test
# Сначала обезличиваем JUnit, затем возвращаем исходный код завершения pytest.
result=0
RUN_E5=1 python -m pytest -q --tb=no --show-capture=no tests/unit tests/integration tests/system \
  --junitxml="$RUNNER_TEMP/pytest.xml" >"$RUNNER_TEMP/pytest.log" 2>&1 || result=$?
python ci/check.py pytest
exit "$result"
