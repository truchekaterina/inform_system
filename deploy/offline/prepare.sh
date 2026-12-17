#!/usr/bin/env bash
# Connected preparation host. Reuse audited immutable inputs; the PostgreSQL image and
# Astra system packages are reused unchanged, only the application image is rebuilt.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
inputs=$(realpath "${1:?input directory}")
out=$(realpath -m "${2:?new output directory}")
[[ ! -e $out && ! -e $out.tar && ! -e $out.tar.sha256 ]]
mkdir "$out" "$out/source" "$out/images" "$out/sbom" "$out/build"
git archive HEAD | tar -xf - -C "$out/source"
git rev-parse HEAD >"$out/VERSION"
cp "$out"/source/deploy/offline/{manage.sh,deploy.sh,compose.yaml,app.Dockerfile,README_FIRST.md} "$out/"
cp "$out/source/deploy/offline/context.ignore" "$out/.dockerignore"
cp -a "$inputs/packages" "$out/"
cp -a "$inputs/build/wheels" "$out/build/"
# Неизменившийся образ PostgreSQL и его SBOM берутся из проверенных входов без пересборки.
cp "$inputs/images/db.tar" "$out/images/db.tar"
cp "$inputs/sbom/db.json" "$inputs/sbom/db-full.json" "$out/sbom/"

for base in vr-python:312 vr-wolf:312; do
  docker image inspect "$base" >/dev/null 2>&1 || { docker image load -i "$inputs/build/bases.tar"; break; }
done
docker build --network none --no-cache --pull=false -f "$out/app.Dockerfile" -t vr-app:5-smoke "$out"
docker image save -o "$out/images/app.tar" vr-app:5-smoke
docker run --rm --network none --entrypoint python vr-app:5-smoke -c \
  "import sys; sys.path.insert(0, '/app'); import importlib.util as u; assert all(u.find_spec(n) is None for n in ('onnxruntime','tokenizers','numpy')); import ssl, fastapi, httpx, psycopg, pydantic, rdflib, argon2, yaml; from src.filter.adapters.embedding import local_model, identity; assert identity()[0] == 'demo-lexical-hash'; assert len(local_model().query('Какой срок оформления пропуска?')) == 384"

trivy_run(){
  docker run --rm --network none -v "$out/images:/images:ro" -v "$out/sbom:/sbom" \
    -v "${TRIVY_CACHE:-$HOME/.cache/trivy}:/root/.cache/trivy" \
    aquasec/trivy@sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c "$@"
}
trivy_run image --input /images/app.tar --scanners vuln,secret --skip-db-update --offline-scan \
  --list-all-pkgs --format json -o /sbom/app-full.json
trivy_run convert --format cyclonedx -o /sbom/app.json /sbom/app-full.json
trivy_run convert --severity HIGH,CRITICAL --exit-code 1 --format table /sbom/app-full.json

docker image inspect --format '{{.RepoTags}} {{.Id}} {{.Size}} {{.Architecture}}' vr-app:5-smoke vr-db:15-astra >"$out/IMAGE-INFO"
[[ -z $(find "$out" \( -type l -o -name .env -o -name .env.test -o -name '*.key' -o -name .git \) -print -quit) ]]
cd "$out"
find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum >SHA256SUMS
sha256sum --strict --quiet -c SHA256SUMS
tar -cf "$out.tar" .
cd "$(dirname "$out")"
sha256sum "$(basename "$out").tar" >"$out.tar.sha256"
# Внешний установщик кладётся рядом с архивом и его суммой (вне архива).
cp "$out/deploy.sh" ./deploy.sh
