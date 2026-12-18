#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
fail(){ echo "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || fail "Требуются права root"
[[ $(uname -m) == x86_64 && -r /etc/astra_version ]] &&
  grep -Eq '^1\.8\.1(\.[0-9]+)*[[:space:]]*$' /etc/astra_version ||
  fail "Ожидается Astra Linux SE 1.8.1 x86_64, обнаружено $(uname -m), версия $(cat /etc/astra_version 2>/dev/null || echo неизвестна)"

# Compose must use the installation files even when called from a CI shell.
unset COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES \
  COMPOSE_PATH_SEPARATOR DOCKER_HOST DOCKER_CONTEXT BUILDX_BUILDER DOCKER_DEFAULT_PLATFORM
export DOCKER_HOST=unix:///var/run/docker.sock
unset POSTGRES_PASSWORD MIGRATION_OWNER_PASSWORD FILTER_API_PASSWORD FILTER_WORKER_PASSWORD \
 FILTER_OPERATOR_PASSWORD REGISTRY_SERVICE_PASSWORD BOOTSTRAP_SPECIALIST_PASSWORD BOOTSTRAP_EMPLOYEE_PASSWORD
dc(){ docker compose -p vr-astra -f compose.yaml --env-file state/env "$@"; }
verify(){
  [[ -s SHA256SUMS ]] || fail "Нет SHA256SUMS"
  sha256sum --strict --quiet -c SHA256SUMS
}
packages(){
  verify
  [[ $PWD =~ ^/[a-zA-Z0-9_./-]+$ ]] || fail "Распакуйте в /opt/vr"
  local lists plan repo
  local -a apt
  for repo in main extended; do
    grep -qx 'Version: 1.8.1.6' "packages/$repo/dists/1.8_x86-64/InRelease" ||
      fail "Неверная версия локального репозитория $repo"
  done
  lists=$(mktemp -d /tmp/vr-apt.XXXXXXXX)
  trap "rm -rf -- '$lists'" EXIT
  # APT очищает каталог индексов. Список источников хранится отдельно.
  mkdir "$lists/index" "$lists/empty"
  chmod 755 "$lists" "$lists/index" "$lists/empty"
  printf 'deb file:%s/packages/main 1.8_x86-64 main non-free\ndeb file:%s/packages/extended 1.8_x86-64 main\n' "$PWD" "$PWD" >"$lists/local.list"
  apt=(apt-get --no-install-recommends --no-remove -o Acquire::Retries=0 -o Dir::Etc::sourcelist="$lists/local.list" -o Dir::Etc::sourceparts="$lists/empty" -o Dir::State::lists="$lists/index" -o Acquire::Languages=none)
  "${apt[@]}" update --error-on=any
  local -a required=(docker.io docker-compose-v2 openssl iproute2 curl)
  if ! command -v firefox-esr >/dev/null && ! command -v firefox >/dev/null; then
    required+=(firefox-esr)
  fi
  plan=$(LC_ALL=C "${apt[@]}" -s install "${required[@]}") || fail "APT не разрешил зависимости Astra 1.8.1"
  if grep -Eq '^Inst [^ ]+ \[|^Remv ' <<<"$plan"; then
    grep -E '^Inst [^ ]+ \[|^Remv ' <<<"$plan"
    fail "APT предлагает менять установленные пакеты. Установка остановлена до изменения ОС."
  fi
  DEBIAN_FRONTEND=noninteractive "${apt[@]}" install -y "${required[@]}"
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
app=vr-app:5-smoke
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
  touch state/stopped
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
  rm -f state/stopped
}
enable_boot(){
  # При загрузке адрес Filter может измениться. start заново определяет его.
  local unit=/etc/systemd/system/vr-astra-boot.service
  cat >state/vr-astra-boot.service <<'UNIT'
[Unit]
Description=Start VR Astra and its localhost HTTPS endpoint
Requires=docker.service
After=docker.service
ConditionPathExists=/opt/vr/state/installed
ConditionPathExists=!/opt/vr/state/stopped

[Service]
Type=oneshot
WorkingDirectory=/opt/vr
ExecStart=/bin/bash /opt/vr/manage.sh start
TimeoutStartSec=360

[Install]
WantedBy=multi-user.target
UNIT
  if [[ -e $unit || -L $unit ]]; then
    cmp -s state/vr-astra-boot.service "$unit" || fail "Уже существует другая служба $unit"
  else
    install -m 644 state/vr-astra-boot.service "$unit"
  fi
  systemctl daemon-reload
  systemctl enable vr-astra-boot.service
}
setup(){
  local image platform ports
  verify
  if [[ -f state/installed ]]; then start; return; fi
  [[ -x /lib/systemd/systemd-socket-proxyd ]] || fail "Нет systemd-socket-proxyd"
  for cmd in openssl ss curl systemd-socket-activate systemd-run; do command -v "$cmd" >/dev/null || fail "Нет $cmd"; done
  [[ $(df -Pk . | awk 'END{print $4}') -gt 8388608 ]] || fail "Нужно 8 ГиБ"
  ports=$(ss -Hltn 'sport = :8443')
  [[ -z $ports ]] || fail "Порт 8443 занят"
  for i in db app; do docker image load -i "images/$i.tar"; done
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
  run(){ dc run --rm --no-deps "$@"; }
  run provision
  run migrate
  if [[ ! -f state/bootstrapped ]]; then run cli bootstrap; touch state/bootstrapped; fi
  run --entrypoint python cli -m scripts.approve_demo
  run cli reindex-documents
  dc run --rm --no-deps -T --entrypoint python cli - <runtime.py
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
  echo "Если разрешено политикой ВМ, для локального сертификата нажмите «Дополнительно…» → «Принять риск и продолжить»."
  echo "Начальные учётные записи (пароли из state/env, в отчёты не сохраняйте):"
  grep '^BOOTSTRAP_' state/env | sed 's/^/  /'
}
case ${1:-} in
  deploy)
    if [[ ! -f state/installed ]]; then packages; else systemctl start docker; fi
    docker_ready
    setup
    check
    enable_boot
    summary ;;
  install) setup ;;
  start) start ;;
  stop) stop ;;
  check) check ;;
  logs) dc logs --tail 15 ;;
  outbox)
    ready
    shift
    dc run --rm --no-deps cli outbox "$@" ;;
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
  *) fail "verify | packages | deploy | install | start | stop | check | logs | outbox list | outbox retry --event-id UUID | backup FILE | restore FILE CONFIRM" ;;
esac
