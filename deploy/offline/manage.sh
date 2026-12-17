#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
fail(){ echo "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || fail "Требуются права root"
[[ $(uname -m) == x86_64 && -r /etc/astra_version ]] &&
  { grep -Eq '(^| )1\.8\.7(\.|$)' /etc/astra_version ||
    { [[ -r /etc/astra/build_version ]] && grep -Eq '^1\.8\.7(\.|$)' /etc/astra/build_version; }; } || fail "Ожидается Astra SE 1.8.7 x86_64"
# Compose must use the installation files even when called from a CI shell.
unset MODEL_TYPE ASTRA_OFFLINE COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES \
  COMPOSE_PATH_SEPARATOR DOCKER_HOST DOCKER_CONTEXT BUILDX_BUILDER DOCKER_DEFAULT_PLATFORM
export DOCKER_HOST=unix:///var/run/docker.sock
unset POSTGRES_PASSWORD MIGRATION_OWNER_PASSWORD FILTER_API_PASSWORD FILTER_WORKER_PASSWORD \
 FILTER_OPERATOR_PASSWORD REGISTRY_SERVICE_PASSWORD BOOTSTRAP_SPECIALIST_PASSWORD BOOTSTRAP_EMPLOYEE_PASSWORD
dc(){ docker compose -p vr-astra -f compose.yaml --env-file state/env "$@"; }
verify(){
  [[ -s SHA256SUMS ]] || fail "Нет SHA256SUMS"
  [[ -s models/qwen/qwen2.5-0.5b-instruct-q4_k_m.gguf ]] || fail "Нет модели Qwen GGUF"
  sha256sum --strict --quiet -c SHA256SUMS
  [[ -s models/e5/model.onnx && -s models/e5/tokenizer.json ]] || fail "Нет E5"
}
packages(){
  verify
  [[ $PWD =~ ^/[a-zA-Z0-9_./-]+$ ]] || fail "Распакуйте в /opt/vr"
  local lists
  local -a apt
  lists=$(mktemp -d)
  trap 'rm -rf -- "$lists"' EXIT
  printf 'deb file:%s/packages/main 1.8_x86-64 main non-free mainplus\ndeb file:%s/packages/extended 1.8_x86-64 main\n' "$PWD" "$PWD" >"$lists/local.list"
  apt=(apt-get --no-install-recommends -o Dir::Etc::sourcelist="$lists/local.list" -o Dir::Etc::sourceparts=- -o Dir::State::lists="$lists" -o Acquire::Languages=none)
  "${apt[@]}" update --error-on=any
  "${apt[@]}" install docker.io docker-buildx docker-compose-v2 firefox-esr openssl iproute2 curl
  systemctl start docker
  rm -rf -- "$lists"
  trap - EXIT
}
case ${1:-} in
  verify) verify; exit ;;
  packages) packages; exit ;;
esac
docker_ready(){ docker info >/dev/null; docker compose version; }
# deploy ставит Docker из комплекта, поэтому проверка Docker идёт после пакетов.
[[ ${1:-} == deploy ]] || docker_ready
app=vr-app:5-qwen
db=vr-db:15-astra
volume=vr-astra-pgdata
if [[ -f state/volume ]]; then read -r volume <state/volume; fi
export ASTRA_VOLUME=$volume
ready(){ [[ -f state/installed ]] && docker volume inspect "$volume" >/dev/null || fail "Нет установленной системы или тома"; }
stop_proxy(){
  if systemctl is-active --quiet vr-astra-https.service; then
    systemctl stop vr-astra-https.service
  fi
}
stop(){
  stop_proxy
  dc stop
}
start(){
  ready
  for image in "$app" "$db"; do
    docker image inspect "$image" >/dev/null || fail "Нет локального образа $image"
  done
  dc up -d --wait --wait-timeout 240 --pull never --no-build
  # Internal bridges do not publish Docker ports. Forward encrypted TCP on loopback.
  ip=$(docker inspect -f '{{(index .NetworkSettings.Networks "vr-astra_frontend").IPAddress}}' "$(dc ps -q filter)")
  [[ $ip =~ ^[0-9.]+$ ]] || fail "Нет адреса Filter"
  stop_proxy
  systemd-run --collect --unit=vr-astra-https -p DynamicUser=yes -p NoNewPrivileges=yes \
    /usr/bin/systemd-socket-activate -l 127.0.0.1:8443 /lib/systemd/systemd-socket-proxyd "$ip:8443"
  dc exec -T filter python -c 'from pathlib import Path; import sys; sys.exit(0 if Path("/sys/fs/cgroup/memory.swap.max").read_text().strip()=="0" else "Swap Filter не отключён")'
  curl -4 --retry 5 --retry-connrefused --fail --silent --show-error --noproxy '*' --cacert state/certs/ca.pem https://localhost:8443/readyz
}
setup(){
  local mode=$1 image platform ports i
  verify
  grep -qw sse4_2 /proc/cpuinfo && grep -qw bmi2 /proc/cpuinfo || fail "Нужны SSE4.2 и BMI2"
  if [[ -f state/installed ]]; then start; return; fi
  [[ -x /lib/systemd/systemd-socket-proxyd ]] || fail "Нет systemd-socket-proxyd"
  for cmd in openssl ss curl systemd-socket-activate systemd-run; do command -v "$cmd" >/dev/null || fail "Нет $cmd"; done
  [[ $(df -Pk . | awk 'END{print $4}') -gt 8388608 ]] || fail "Нужно 8 ГиБ"
  ports=$(ss -Hltn 'sport = :8443')
  [[ -z $ports ]] || fail "Порт 8443 занят"
  if [[ $mode == build ]]; then
    docker buildx version
    docker image load -i build/bases.tar
    for base in vr-python:312 vr-ext:15 vr-wolf:312 vr-pg:15; do docker image inspect "$base" >/dev/null; done
    for i in db app; do
      docker build --network none --no-cache --pull=false -f "$i.Dockerfile" -t "${!i}" .
    done
  else
    for i in db app; do docker image load -i "images/$i.tar"; done
  fi
  for image in "$app" "$db"; do
    platform=$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$image")
    [[ $platform == linux/amd64 ]] || fail "Неожиданная платформа $image"
  done
  if [[ ! -e state ]]; then
    volumes=$(docker volume ls -q)
    if grep -Fxq "$volume" <<<"$volumes"; then fail "Обнаружен чужой том"; fi
    mkdir -m 700 state state/certs
    for key in POSTGRES MIGRATION_OWNER FILTER_API FILTER_WORKER FILTER_OPERATOR REGISTRY_SERVICE BOOTSTRAP_SPECIALIST BOOTSTRAP_EMPLOYEE; do
      password=$(openssl rand -hex 24)
      echo "${key}_PASSWORD=$password" >>state/env
    done
    chown 10001:10001 state/certs
    docker run --pull never --network none --rm -v "$PWD/state/certs:/out" "$app" python scripts/make_certs.py --dir /out
    chown root:root state/certs state/certs/{ca.key,postgres.key}
    chmod 644 state/certs/*.pem
    touch state/prepared
  fi
  [[ -f state/prepared ]] || fail "Неполная конфигурация state"
  dc --profile tools config -q
  dc up -d --wait --pull never --no-build postgres
  run(){ dc run --rm --no-deps --pull never "$@"; }
  run provision
  run migrate
  if [[ ! -f state/bootstrapped ]]; then run cli bootstrap; touch state/bootstrapped; fi
  run --entrypoint python cli -m scripts.approve_demo
  run cli reindex-documents
  touch state/installed
  start
}
check(){
  ready
  dc ps
  for service in postgres registry worker filter; do
    id=$(dc ps -q "$service")
    [[ -n $id ]] || fail "$service остановлен"
    status=$(docker inspect -f '{{.State.Health.Status}}' "$id")
    [[ $status == healthy ]] || fail "$service: ожидалось healthy, получено $status"
  done
  dc exec -T filter python scripts/healthcheck.py https://filter:8443/readyz /run/secrets/ca.pem
  curl -4 --silent --show-error --fail --noproxy '*' --cacert state/certs/ca.pem https://localhost:8443/readyz
  echo
}
summary(){
  echo
  echo "Готово. Вход в браузере: https://localhost:8443/login"
  echo "Сертификат самоподписанный: в Firefox ESR нажмите «Дополнительно…» → «Принять риск и продолжить»."
  echo "Начальные учётные записи (пароли из state/env, в отчёты не сохраняйте):"
  grep '^BOOTSTRAP_' state/env | sed 's/^/  /'
}
case ${1:-} in
  deploy)
    packages
    docker_ready
    setup install
    check
    summary ;;
  install|build) setup "$1" ;;
  start) start ;;
  stop) stop ;;
  check) check ;;
  logs) dc logs --tail 15 ;;
  outbox)
    ready
    shift
    dc run --rm --no-deps --pull never cli outbox "$@" ;;
  backup)
    ready
    [[ ! -e ${2:?Укажите новый файл} && ! -L $2 && ! -e $2.sha256 && ! -L $2.sha256 ]] || fail "Файл существует"
    stop
    docker run --rm --network none --pull never -v "$volume:/data:ro" --entrypoint tar "$db" -C /data -cf - . >"$2"
    sha256sum "$2" >"$2.sha256" ;;
  restore)
    ready
    [[ ${3:-} == CONFIRM ]] || fail "Нужно CONFIRM"
    [[ $(sha256sum -- "$2") == "$(cat "$2.sha256")" ]] || fail "Повреждена копия"
    stop
    new=$(docker volume create --label com.docker.compose.project=vr-astra --label com.docker.compose.volume=pgdata)
    docker run -i --rm --network none --pull never -v "$new:/data" --entrypoint sh "$db" -ec 'cd /data; tar xf -; test -s PG_VERSION' <"$2"
    echo "$new" >state/volume
    echo "Восстановлен том $new. Исходный том сохранён." ;;
  *) fail "verify | packages | deploy | install | build | start | stop | check | logs | outbox list | outbox retry --event-id UUID | backup FILE | restore FILE CONFIRM" ;;
esac
