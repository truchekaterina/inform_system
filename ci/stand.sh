#!/usr/bin/env bash
# Выполняется только после проверки образа на одноразовом runner GitHub.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $COMPOSE_PROJECT_NAME =~ ^ci-[0-9]+-[0-9]+$ ]]
[[ $(docker image inspect "$CI_IMAGE" --format '{{.Id}}') == "$IMAGE_ID" ]]
docker compose up --wait --wait-timeout 120 --no-build postgres
for command in provision migrate "cli bootstrap" "cli reindex-documents"; do
  read -ra args <<< "$command"
  docker compose --profile tools run --rm --no-deps -T "${args[@]}" >"$RUNNER_TEMP/stand.log" 2>&1 || {
    echo "::error::Не выполнена команда $command"
    exit 1
  }
done
docker compose up -d --no-build --wait --wait-timeout 180 filter worker registry
for service in postgres filter worker registry; do
  id=$(docker compose ps -q "$service")
  [[ $(docker inspect "$id" --format '{{.State.Health.Status}}') == healthy ]]
  if [[ $service != postgres ]]; then
    [[ $(docker inspect "$id" --format '{{.Image}}') == "$IMAGE_ID" ]]
  fi
done
mkdir "$RUNNER_TEMP/zap"
python ci/smoke.py
cp ci/zap.yaml "$RUNNER_TEMP/zap/plan.yaml"
# ZAP читает только обезличенную запись, не имеет сети и не получает паролей.
sudo chown -R 1000:1000 "$RUNNER_TEMP/zap"
result=0
docker run --rm --network none -v "$RUNNER_TEMP/zap:/zap/wrk:rw" \
  ghcr.io/zaproxy/zaproxy@sha256:d0fa70b1d435b883ed66ab97f8b50a5406dc75e9fbaeef80a8884293c8f9437c \
  zap.sh -cmd -autorun /zap/wrk/plan.yaml >"$RUNNER_TEMP/zap.log" 2>&1 || result=$?
sudo chown -R "$(id -u):$(id -g)" "$RUNNER_TEMP/zap"
python ci/check.py zap
exit "$result"
