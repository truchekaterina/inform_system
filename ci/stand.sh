#!/usr/bin/env bash
# Выполняется только после проверки образа на одноразовом runner GitHub.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $COMPOSE_PROJECT_NAME =~ ^ci-[0-9]+-[0-9]+$ ]]
[[ $(docker image inspect "$CI_IMAGE" --format '{{.Id}}') == "$IMAGE_ID" ]]
[[ $(docker image inspect "$DB_IMAGE" --format '{{.Id}}') == "$DB_ID" ]]
docker compose up --wait --wait-timeout 120 --no-build postgres
for command in provision migrate "cli bootstrap" "cli reindex-documents"; do
  read -ra args <<< "$command"
  docker compose --profile tools run --rm --no-deps -T "${args[@]}" >"$RUNNER_TEMP/stand.log" 2>&1 || {
    echo "::error::Не выполнена команда $command"
    exit 1
  }
done
# Загружаем реальную E5 до запуска Filter, чтобы не держать две копии модели.
docker compose --profile tools run --rm --no-deps -T --entrypoint python \
  -v "$PWD/tests/pdf_fixture.py:/app/pdf_fixture.py:ro" cli - < ci/runtime.py
echo "runtime=success" >> "$GITHUB_OUTPUT"
docker compose up -d --no-build --wait --wait-timeout 180 filter worker registry
for service in postgres filter worker registry; do
  id=$(docker compose ps -q "$service")
  [[ $(docker inspect "$id" --format '{{.State.Health.Status}}') == healthy ]]
  if [[ $service == postgres ]]; then
    [[ $(docker inspect "$id" --format '{{.Image}}') == "$DB_ID" ]]
  else
    [[ $(docker inspect "$id" --format '{{.Image}}') == "$IMAGE_ID" ]]
  fi
done
