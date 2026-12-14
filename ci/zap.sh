#!/usr/bin/env bash
# Анализируем запись только после успешного завершения всех проверок HTTP.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && -s $RUNNER_TEMP/zap/session.har ]]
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
