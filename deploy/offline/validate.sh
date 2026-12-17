#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
unset COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES COMPOSE_PATH_SEPARATOR ASTRA_VOLUME
export COMPOSE_DISABLE_ENV_FILE=1
for key in POSTGRES MIGRATION_OWNER FILTER_API FILTER_WORKER FILTER_OPERATOR REGISTRY_SERVICE BOOTSTRAP_SPECIALIST BOOTSTRAP_EMPLOYEE; do
  password=$(openssl rand -hex 24)
  export "${key}_PASSWORD=$password"
done

# Only compare public fields. Never print the rendered environment.
docker compose -f compose.yaml --profile tools config --format json | python -c '
import json,sys
cfg=json.load(sys.stdin)

def expect(field, actual, expected):
    if actual != expected:
        raise SystemExit(f"{field}: ожидалось {expected!r}, получено {actual!r}")

expect("project", cfg.get("name"), "vr-astra")
expect("pgdata", cfg["volumes"]["pgdata"]["name"], "vr-astra-pgdata")
for name,net in cfg["networks"].items():
    expect(name+".internal", net.get("internal"), True)
expect("services", sorted(cfg["services"]), ["cli","filter","migrate","postgres","provision","registry","worker"])
for name,s in cfg["services"].items():
    expect(name+".pull_policy", s.get("pull_policy"), "never")
    expect(name+".build", "build" in s, False)
    expect(name+".ports", bool(s.get("ports")), False)
    expect(name+".image", s.get("image"), "vr-db:15-astra" if name in ("postgres","provision") else "vr-app:5-qwen")
    expect(name+".swap", s.get("memswap_limit"), s["mem_limit"])
    env=s["environment"]
    expect(name+".DEEPSEEK", any(k.startswith("DEEPSEEK") for k in env), False)
    if name=="filter":
        for key in ("mem_limit","memswap_limit"):
            expect(name+"."+key, str(s.get(key)), str(1536*1024*1024))
        for model in ("qwen","e5"):
            expect(name+"."+model+".read_only", any(v["target"]=="/app/models/"+model and v.get("read_only") for v in s["volumes"]), True)
        expect(name+".MODEL_TYPE", env.get("MODEL_TYPE"), "qwen")
        expect(name+".ASTRA_OFFLINE", env.get("ASTRA_OFFLINE"), "1")
'
python -m json.tool local-llm.json >/dev/null
require_line(){
  grep -qF -- "$1" "$2" || { echo "$2: отсутствует $1" >&2; exit 1; }
}
require_line 'tar --no-same-owner -xf' deploy.sh
require_line 'sha256sum --strict --quiet -c "$archive.sha256"' deploy.sh
require_line 'exec bash "$target/manage.sh" deploy' deploy.sh
require_line 'deploy)' manage.sh
require_line 'apk --repositories-file /dev/null --no-network add /native/apk/*.apk' app.Dockerfile
require_line 'COPY --from=native /generate /usr/local/bin/vr-generate' app.Dockerfile
if grep -Eil 'https?://|apk add|apt-get|git clone|curl |wget |^ADD |^# syntax' *.Dockerfile; then
  echo "Обнаружена внешняя зависимость сборки" >&2
  exit 1
fi
require_line '--no-index' app.Dockerfile
require_line '--network none --no-cache --pull=false' manage.sh
