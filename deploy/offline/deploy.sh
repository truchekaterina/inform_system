#!/usr/bin/env bash
# Внешний установщик автономного комплекта «Вывод → Реестр» для Astra Linux SE 1.8.1.
# В ZIP подкаталог delivery содержит inform-system-astra-smoke.tar и inform-system-astra-smoke.tar.sha256.
# Запуск из каталога с файлами: sudo bash deploy.sh
set -euo pipefail
fail(){ echo "ОШИБКА: $*" >&2; exit 1; }
step(){ echo; echo "== $* =="; }

[[ $EUID == 0 ]] || fail "Запустите с правами root: sudo bash deploy.sh"
[[ $(uname -m) == x86_64 && -r /etc/astra_version ]] &&
  grep -Eq '^1\.8\.1(\.[0-9]+)*[[:space:]]*$' /etc/astra_version ||
  fail "Ожидается Astra Linux SE 1.8.1 x86_64, обнаружено $(uname -m), версия $(cat /etc/astra_version 2>/dev/null || echo неизвестна)"

cd "$(dirname "$(readlink -f -- "$0")")"
[[ ! -d delivery ]] || cd delivery
archive=inform-system-astra-smoke.tar
target=/opt/vr
[[ -f $archive && -f $archive.sha256 ]] ||
  fail "Рядом со скриптом ($PWD) нужны $archive и $archive.sha256"
for cmd in sha256sum tar df awk stat cmp; do command -v "$cmd" >/dev/null || fail "Нет команды $cmd"; done

[[ -d /run/systemd/system ]] || fail "Требуется systemd"
[[ $(awk '/^MemTotal:/ {print $2}' /proc/meminfo) -ge 7300000 ]] || fail "Требуется ВМ с 8 ГиБ ОЗУ"
[[ -r /sys/fs/cgroup/cgroup.controllers ]] && grep -qw memory /sys/fs/cgroup/cgroup.controllers ||
  fail "Для лимитов памяти требуется cgroup v2 с контроллером memory. Политики ОС не изменены."
step "Проверка контрольной суммы архива"
sha256sum --strict --quiet -c "$archive.sha256" ||
  fail "Сумма архива не совпала — восстановите архив из доверенной копии и повторите запуск"
echo "Сумма совпала."

step "Подготовка каталога $target"
if [[ -L $target || ( -e $target && ! -d $target ) ]]; then
  fail "$target существует и не является каталогом"
fi
if [[ -d $target && $(stat -c %u "$target") != 0 ]]; then fail "Каталог $target не принадлежит root"; fi
if [[ -f $target/VERSION && -f $target/SHA256SUMS ]]; then
  built=$(tar -xOf "$archive" ./VERSION 2>/dev/null || exit 1)
  installed=$(cat "$target/VERSION" 2>/dev/null || exit 1)
  [[ -n $built && $built == "$installed" ]] ||
    fail "В $target установлена другая ревизия комплекта — вернитесь к снимку ВМ или освободите $target"
  echo "Комплект этой ревизии уже распакован: распаковка пропускается, выполняется запуск и проверка."
else
  if [[ -d $target ]]; then
    [[ -z $(ls -A -- "$target") ]] ||
    fail "$target не пуст — распаковка поверх запрещена; вернитесь к снимку ВМ или освободите каталог"
  fi
  tar_kb=$(( ($(stat -c %s -- "$archive") + 1023) / 1024 ))
  free_kb=$(df -Pk /opt | awk 'END{print $4}')
  (( free_kb > tar_kb + 8388608 )) ||
    fail "Мало места на /opt: нужно не менее $(( (tar_kb + 8388608) / 1048576 + 1 )) ГиБ свободно, доступно $(( free_kb / 1048576 )) ГиБ"
  mkdir -p -m 755 -- "$target"
  tar --no-same-owner -xf "$archive" -C "$target"
  echo "Архив распакован в $target."
fi
cd "$target"
[[ -f manage.sh && -f compose.yaml && -f SHA256SUMS ]] ||
  fail "В $target нет manage.sh — распаковка неполная, вернитесь к снимку ВМ"

tar -xOf "$OLDPWD/$archive" ./SHA256SUMS | cmp -s - SHA256SUMS || fail "Манифест не совпадает с архивом"
sha256sum --strict --quiet -c SHA256SUMS
step "Установка и проверка стенда: manage.sh deploy (verify → packages → install → check)"
exec bash "$target/manage.sh" deploy
