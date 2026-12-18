#!/usr/bin/env bash
# Третий аргумент разрешает использовать проверенные образы без пересборки.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
inputs=$(realpath "${1:?input directory}")
out=$(realpath -m "${2:?new output directory}")
[[ ! -e $out && ! -e $out.tar && ! -e $out.tar.sha256 ]]
for repo in main extended; do
  grep -qx 'Version: 1.8.1.6' "$inputs/packages/$repo/dists/1.8_x86-64/InRelease"
done
if [[ -n ${3:-} ]]; then
  # Повторное использование проверенных образов при изменении только установщика.
  prior=$(realpath "$3")
  git diff --exit-code 2f8c3f1 HEAD -- src scripts ui sql fixtures requirements-runtime.lock
  mkdir -p "$out/source/deploy" "$out/images" "$out/sbom"
  cp -a "$inputs/packages" "$out/"
  cp -a deploy/init "$out/source/deploy/"
  cp deploy/offline/{manage.sh,deploy.sh,compose.yaml,README_FIRST.md} "$out/"
  cp "$prior"/images/{app,db}.tar "$out/images/"
  cp "$prior"/sbom/{app,db}{,-full}.json "$out/sbom/"
  cp "$prior/IMAGE-INFO" "$out/"
  echo "astra-1.8.1-r1 / приложение 2f8c3f1" >"$out/VERSION"
  (cd "$out" && sha256sum --strict --quiet -c - <<'SUMS'
ae8210cd9851c0f1227296162399869f40b85a51e10cfd497f770bce1e441465 *./IMAGE-INFO
02608c987b9ca8d6367404be58b2b3f842c090d46f94f50b71ee33f1503bb792 *./images/app.tar
14b7e495f6d8b8c140ab364d306f835b184425ca6c4259c0aab14b3b35a0c1dd *./images/db.tar
26f3d9ea5aa70624d6ee08b847c50286b9694b5e402902d3cb8617224f96b72c *./sbom/app-full.json
09b143b21dbea87801bb32a7e7f09c07c53363372fc845f052b70c49f1972ddd *./sbom/app.json
87d5a27d0ac004bddbf8689b85919b9f87af076229e3d7013b87d6c8d4de3545 *./sbom/db-full.json
af11d3b571b45b1bd5ba0fbc04de3e5771e680db6c2a499143dd4d4b48af61ad *./sbom/db.json
SUMS
  )
else
mkdir "$out" "$out/source" "$out/images" "$out/sbom" "$out/build"
git archive HEAD src scripts sql ui fixtures pyproject.toml README.md requirements-runtime.lock deploy/init deploy/offline | tar -xf - -C "$out/source"
git rev-parse HEAD >"$out/VERSION"
cp "$out"/source/deploy/offline/{manage.sh,deploy.sh,compose.yaml,app.Dockerfile,README_FIRST.md} "$out/"
cp "$out/source/deploy/offline/context.ignore" "$out/.dockerignore"
cp -a "$inputs/packages" "$out/"
mkdir "$out/build/wheels"
while IFS='=' read -r pkg version; do
  version=${version#=}
  version=${version%$'\r'}
  [[ -n $pkg ]] || continue
  pkg=${pkg,,}
  cp "$inputs/build/wheels/${pkg//-/_}-$version-"*.whl "$out/build/wheels/"
done <"$out/source/requirements-runtime.lock"
# Неизменившийся образ PostgreSQL берётся из проверенных входов без пересборки.
cp "$inputs/images/db.tar" "$out/images/db.tar"
docker load -i "$out/images/db.tar"

for base in vr-python:312 vr-wolf:312; do
  docker image inspect "$base" >/dev/null 2>&1 || { docker image load -i "$inputs/build/bases.tar"; break; }
done
docker build --network none --no-cache --pull=false --label "org.opencontainers.image.revision=$(cat "$out/VERSION")" -f "$out/app.Dockerfile" -t vr-app:5-smoke "$out"
docker image save -o "$out/images/app.tar" vr-app:5-smoke
docker run --rm --network none --entrypoint python vr-app:5-smoke -c \
  "import sys; sys.path.insert(0, '/app'); import importlib.util as u; assert all(u.find_spec(n) is None for n in ('onnxruntime','tokenizers','numpy')); import scripts.bootstrap, src.filter.api.app, src.registry.app; import ssl, fastapi, httpx, psycopg, pydantic, rdflib, argon2, yaml; from src.filter.adapters.embedding import local_model, identity; assert identity()[0] == 'demo-lexical-hash'; assert len(local_model().query('Какой срок оформления пропуска?')) == 384"

mount_path(){
  if command -v cygpath >/dev/null; then cygpath -m "$1"; else echo "$1"; fi
}
trivy_run(){
  MSYS_NO_PATHCONV=1 docker run --rm --pull never --network none -v "$(mount_path "$out/images"):/images:ro" -v "$(mount_path "$out/sbom"):/sbom" \
    -v "$(mount_path "${TRIVY_CACHE:-$HOME/.cache/trivy}"):/root/.cache/trivy" \
    aquasec/trivy@sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c "$@"
}
for kind in app db; do
trivy_run image --input /images/$kind.tar --scanners vuln,secret --skip-db-update --offline-scan \
  --list-all-pkgs --format json -o /sbom/$kind-full.json
trivy_run convert --format cyclonedx -o /sbom/$kind.json /sbom/$kind-full.json
trivy_run convert --severity HIGH,CRITICAL --exit-code 1 --format table /sbom/$kind-full.json

done
docker image inspect --format '{{.RepoTags}} {{.Id}} {{.Size}} {{.Architecture}}' vr-app:5-smoke vr-db:15-astra >"$out/IMAGE-INFO"
fi
python - "$out" <<'PY'
import hashlib, json, pathlib, sys, tarfile
base = pathlib.Path(sys.argv[1])
for kind in ("db", "app"):
    with tarfile.open(base / "images" / (kind+".tar")) as archive:
        manifest, = json.load(archive.extractfile("manifest.json"))
        image = "sha256:"+hashlib.sha256(archive.extractfile(manifest["Config"]).read()).hexdigest()
    report = json.loads((base / "sbom" / (kind+"-full.json")).read_bytes())
    bom = json.loads((base / "sbom" / (kind+".json")).read_bytes())
    props = bom["metadata"]["component"]["properties"]
    if (report["Metadata"]["ImageID"] != image or not bom["components"] or
            [p["value"] for p in props if p["name"] == "aquasecurity:trivy:ImageID"] != [image]):
        raise SystemExit("SBOM mismatch: "+kind)
PY
[[ -z $(find "$out" \( -type l -o -name .env -o -name .env.test -o -name '*.key' -o -name .git \) -print -quit) ]]
cd "$out"
find . -type f ! -path ./SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum >SHA256SUMS
sha256sum --strict --quiet -c SHA256SUMS
tar -cf "$out.tar" .
cd "$(dirname "$out")"
sha256sum "$(basename "$out").tar" >"$out.tar.sha256"
# Внешний установщик кладётся рядом с архивом и его суммой (вне архива).
cp "$out/deploy.sh" ./deploy.sh
cp "$out/README_FIRST.md" ./README_FIRST.md
