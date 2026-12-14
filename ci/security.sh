#!/usr/bin/env bash
# Сканеры не пишут исходный текст находок в журнал GitHub.
set -euo pipefail
tmp=$RUNNER_TEMP/scans
mkdir -p "$tmp" reports
case "$1" in
  gitleaks)
    mkdir "$tmp/tracked"
    git checkout-index -a --prefix="$tmp/tracked/"
    result=0
    for mode in git dir; do
      path="$tmp/tracked"
      opts=()
      if [[ $mode == git ]]; then
        path=$PWD
        opts=(--log-opts=--all)
      fi
      docker run --rm --user "$(id -u):$(id -g)" --network none -v "$path:/repo:ro" -v "$tmp:/out" -w /repo \
        -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/repo \
        zricethezav/gitleaks@sha256:cdbb7c955abce02001a9f6c9f602fb195b7fadc1e812065883f695d1eeaba854 \
        "$mode" --config /repo/ci/gitleaks.toml --redact=100 --report-path "/out/$mode.json" \
        "${opts[@]}" . >"$tmp/$mode.log" 2>&1 || result=$?
    done
    python ci/check.py gitleaks
    exit "$result"
    ;;
  bandit)
    bandit --exit-zero -q -r src scripts -f json -o "$tmp/bandit.json" >"$tmp/bandit.log" 2>&1
    python ci/check.py bandit
    ;;
  audit)
    result=0
    pip-audit --disable-pip --no-deps --progress-spinner off -r requirements.lock \
      -f json -o "$tmp/audit.json" >"$tmp/audit.log" 2>&1 || result=$?
    python ci/check.py audit
    exit "$result"
    ;;
  trivy)
    # Анализируем экспорт именно того образа, который затем передаётся на публикацию.
    run_trivy() {
      docker run --rm -v "$tmp:/work" aquasec/trivy@sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c "$@"
    }
    run_trivy image --input /work/image.tar --scanners vuln --timeout 12m --no-progress \
      --list-all-pkgs --format json -o /work/trivy.json
    run_trivy convert --format cyclonedx -o /work/sbom.json /work/trivy.json
    # Пустой SBOM или перечень от другого образа нельзя считать подтверждением состава.
    python - "$tmp" <<'PY'
import json
import sys
from pathlib import Path
root = Path(sys.argv[1])
sbom = json.loads((root / "sbom.json").read_bytes())
image = json.loads((root / "trivy.json").read_bytes())["Metadata"]["ImageID"]
properties = sbom["metadata"]["component"]["properties"]
ids = [p["value"] for p in properties if p["name"] == "aquasecurity:trivy:ImageID"]
if sbom["bomFormat"] != "CycloneDX" or not sbom["components"] or not image or ids != [image]:
    sys.exit("Не подтверждён состав проверенного образа")
print("Компонентов CycloneDX:", len(sbom["components"]))
PY
    cp "$tmp/sbom.json" reports/sbom.json
    # Решение по находкам принимаем после стенда, чтобы собрать оба отчёта.
    ;;
  *) exit 2 ;;
esac
