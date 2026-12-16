#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
for key in POSTGRES MIGRATION_OWNER FILTER_API FILTER_WORKER FILTER_OPERATOR REGISTRY_SERVICE; do
  export "${key}_PASSWORD=$(openssl rand -hex 24)"
done
docker compose -f compose.yaml --profile tools config --format json | python -c '
import json,sys
cfg=json.load(sys.stdin)
assert all(n["internal"] for n in cfg["networks"].values())
assert len(cfg["services"]) == 7
for name,s in cfg["services"].items():
    assert s["pull_policy"]=="never" and "build" not in s and not s.get("ports")
    assert s["image"] in ("vr-app:5-astra","vr-db:15-astra")
    assert not any(k.startswith("DEEPSEEK") for k in s["environment"])
    if name=="filter":
        assert s["environment"]["MODEL_TYPE"]=="template"
        assert s["environment"]["ASTRA_OFFLINE"]=="1"
'
if grep -Ei 'https?://|apk add|apt-get|git clone|curl |wget |^ADD |^# syntax' *.Dockerfile; then exit 1; fi
grep -q -- '--no-index' app.Dockerfile
grep -q -- '--network none --no-cache --pull=false' manage.sh
