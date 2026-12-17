#!/usr/bin/env bash
# Внешний установщик автономного комплекта «Вывод → Реестр» для Astra Linux SE 1.8.7.
# Лежит рядом с inform-system-astra-smoke.tar и inform-system-astra-smoke.tar.sha256.
# Запуск из каталога с файлами: sudo bash deploy.sh
set -euo pipefail
fail(){ echo "ОШИБКА: $*" >&2; exit 1; }
step(){ echo; echo "== $* =="; }

[[ $EUID == 0 ]] || fail "Запустите с правами root: sudo bash deploy.sh"
[[ $(uname -m) == x86_64 && -r /etc/astra_version ]] &&
  { grep -Eq '(^| )1\.8\.7(\.|$)' /etc/astra_version ||
    { [[ -r /etc/astra/build_version ]] && grep -Eq '^1\.8\.7(\.|$)' /etc/astra/build_version; }; } ||
  fail "Ожидается Astra Linux SE 1.8.7 x86_64"
cd "$(dirname "$(readlink -f -- "$0")")"
archive=inform-system-astra-smoke.tar
target=/opt/vr
[[ -f $archive && -f $archive.sha256 ]] ||
  fail "Рядом со скриптом ($PWD) нужны $archive и $archive.sha256"
for cmd in sha256sum tar df awk stat; do command -v "$cmd" >/dev/null || fail "Нет команды $cmd"; done

step "Проверка контрольной суммы архива"
sha256sum --strict --quiet -c "$archive.sha256" ||
  fail "Сумма архива не совпала — восстановите архив из доверенной копии и повторите запуск"
echo "Сумма совпала."

step "Подготовка каталога $target"
if [[ -L $target || ( -e $target && ! -d $target ) ]]; then
  fail "$target существует и не является каталогом"
fi
if [[ -f $target/state/installed ]]; then
  built=$(tar -xOf "$archive" ./VERSION 2>/dev/null || exit 1)
  installed=$(cat "$target/VERSION" 2>/dev/null || exit 1)
  [[ -n $built && $built == "$installed" ]] ||
    fail "В $target установлена другая ревизия комплекта — вернитесь к снимку ВМ или освободите $target"
  echo "Система уже установлена (state/installed): распаковка пропускается, выполняется запуск и проверка."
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

step "Установка и проверка стенда: manage.sh deploy (verify → packages → install → check)"
exec bash "$target/manage.sh" deploy
