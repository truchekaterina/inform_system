#!/usr/bin/env bash
# Connected preparation host. Reuse an audited set of immutable inputs.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
inputs=$(realpath "${1:?input directory}")
out=$(realpath -m "${2:?new output directory}")
[[ ! -e $out && ! -e $out.tar && ! -e $out.tar.sha256 ]]
mkdir "$out" "$out/source" "$out/images" "$out/sbom"
git archive HEAD | tar -xf - -C "$out/source"
git rev-parse HEAD >"$out/VERSION"
cp "$out"/source/deploy/offline/{manage.sh,deploy.sh,compose.yaml,*.Dockerfile,README_FIRST.md} "$out/"
cp "$out/source/deploy/offline/context.ignore" "$out/.dockerignore"
for item in build models packages E5.md E5-code-LICENSE; do cp -a "$inputs/$item" "$out/"; done
cp "$out/source/deploy/offline/local-llm.json" "$out/sbom/"
cd "$out"
python3 - <<'PY'
import hashlib, json
from pathlib import Path
for component in json.loads(Path("sbom/local-llm.json").read_text())["components"]:
    path = Path(component["properties"][0]["value"])
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != component["hashes"][0]["content"]:
            raise SystemExit(f"Wrong release input: {path}")
PY
docker image load -i build/bases.tar
for i in db app; do
  tag=vr-app:5-qwen
  if [[ $i == db ]]; then tag=vr-db:15-astra; fi
  docker build --network none --no-cache --pull=false -f "$i.Dockerfile" -t "$tag" .
  docker image save -o "images/$i.tar" "$tag"
  trivy image --input "images/$i.tar" --scanners vuln,secret --list-all-pkgs --format json -o "sbom/$i-full.json"
  trivy convert --format cyclonedx -o "sbom/$i.json" "sbom/$i-full.json"
  trivy convert --severity HIGH,CRITICAL --exit-code 1 --format table "sbom/$i-full.json"
done
docker image inspect --format '{{.RepoTags}} {{.Id}} {{.Size}} {{.Architecture}}' vr-app:5-qwen vr-db:15-astra vr-ext:15 vr-wolf:312 vr-python:312 vr-pg:15 >IMAGE-INFO
[[ -z $(find . \( -type l -o -name .env -o -name .env.test -o -name '*.key' -o -name .git \) -print -quit) ]]
find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum >SHA256SUMS
sha256sum --strict --quiet -c SHA256SUMS
tar -cf "$out.tar" .
cd "$(dirname "$out")"
sha256sum "$(basename "$out").tar" >"$out.tar.sha256"
# Внешний установщик кладётся рядом с архивом и его суммой (вне архива).
cp "$out/deploy.sh" ./deploy.sh
