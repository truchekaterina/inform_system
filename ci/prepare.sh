#!/usr/bin/env bash
# Только на одноразовом runner. Не используем локальный .env или рабочие сертификаты.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && $COMPOSE_PROJECT_NAME =~ ^ci-[0-9]+-[0-9]+$ ]]
[[ ! -e .env && ! -e .env.test && ! -e deploy/certs ]]
umask 077
python - <<'PY'
import re, secrets
from pathlib import Path
with open(".env", "x") as env:
    for key in re.findall(r"^([A-Z_]+_PASSWORD)=", Path(".env.example").read_text(), re.M):
        print(f"{key}={secrets.token_hex(24)}", file=env)
    print("MODEL_TYPE=template", file=env)
PY
python scripts/make_certs.py
# На Linux Compose монтирует файлы с исходными правами. Процессы работают с GID 10001.
sudo chgrp 10001 deploy/certs/{filter,registry,service_read,service_write}.key deploy/certs/*.pem
chmod 640 deploy/certs/{filter,registry,service_read,service_write}.key deploy/certs/*.pem
docker compose --profile tools config -q
docker compose --profile tools config --format json | python -c '
import json, os, sys
config = json.load(sys.stdin)
assert config["volumes"]["pgdata"]["name"] == os.environ["COMPOSE_PROJECT_NAME"] + "-pgdata"
for service in ("filter", "worker", "registry", "cli", "migrate"):
    assert config["services"][service]["image"] == os.environ["CI_IMAGE"]
for service in ("postgres", "provision"):
    assert config["services"][service]["image"] == os.environ["DB_IMAGE"]
env = config["services"]["filter"]["environment"]
assert env["MODEL_TYPE"] == "template" and "DEEPSEEK_API_KEY" not in env
'
