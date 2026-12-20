# Собираем зависимости под CPython 3.12 и glibc. Переносим зависимости из lock вместе с транзитивными.
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS dependencies
WORKDIR /build
COPY requirements-runtime.lock ./
RUN python -m pip install --no-cache-dir --no-deps --only-binary=:all: --target /packages -r requirements-runtime.lock \
 && PYTHONPATH=/packages python -m pip check

# Минимальная среда с glibc. Сохраняем базу пакетов для проверки Trivy.
FROM cgr.dev/chainguard/wolfi-base@sha256:bfabb3bc945076de490603cd5bd0592c5cc1ae32b5f98450816754a08bd0ab3b
COPY deploy/wolfi.lock /tmp/wolfi.lock
# Выход за проверенный состав требует явного обновления списка.
RUN apk upgrade --no-cache \
 && apk add --no-cache glibc-2.44=2.44-r38 glibc-2.44-locale-posix=2.44-r38 ld-linux-2.44=2.44-r38 libcrypt1-2.44=2.44-r38 ncurses=6.6.20261219-r0 ncurses-terminfo-base=6.6.20261219-r0 python-3.12=3.12.16-r3 libstdc++ libgcc ca-certificates-bundle \
 && apk info -v | LC_ALL=C sort > /tmp/installed \
 && diff -u /tmp/wolfi.lock /tmp/installed \
 && rm /tmp/installed /tmp/wolfi.lock \
 && ln -sf /usr/bin/python3.12 /usr/bin/python \
 && addgroup -g 10001 app \
 && adduser -D -H -u 10001 -G app app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
# Разбор документов запускается без переменных окружения, поэтому не полагаемся на PYTHONPATH.
COPY --from=dependencies /packages /usr/lib/python3.12/site-packages
RUN python -I -c "import ssl, fastapi, httpx, psycopg, pydantic, rdflib, argon2, yaml"
COPY requirements-runtime.lock ./

# Копируем код и учебные данные. Внешние модели и секреты не входят в образ.
COPY pyproject.toml README.md ./
COPY src ./src
COPY ui ./ui
COPY sql ./sql
COPY fixtures ./fixtures
COPY scripts ./scripts

USER 10001:10001
# Порт по умолчанию относится к Filter. Команды, TLS и публикацию портов задаёт Compose.
EXPOSE 8443

CMD ["python", "-m", "uvicorn", "src.filter.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8443"]