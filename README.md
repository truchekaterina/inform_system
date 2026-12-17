# ИС «Вывод → Реестр»

Учебная информационная система предгенерационного контроля ответов ИИ-помощника. Сотрудник задаёт вопрос; система ищет ответ только в доверенных внутренних документах, проверяет происхождение документа, согласованность с графом фактов и запрещённые фразы до вызова языковой модели, а затем локальная модель (Qwen2.5-0.5B через llama.cpp) формирует ответ. Опасный запрос или ответ сотруднику не выдаётся: событие попадает в журнал и доставляется специалисту ИБ в отдельный реестр (транзакционный outbox).

Ветка `astra-offline` — автономная поставка для Astra Linux SE 1.8.7: без интернета, с локальными моделями E5 и Qwen. Порядок установки, проверки и эксплуатации на Astra — в [deploy/offline/README_FIRST.md](deploy/offline/README_FIRST.md); этот же файл (`README_FIRST.md`) лежит в корне архива поставки как единственная инструкция для преподавателя.

## Роли и разделы

| Раздел | Адрес | Роль | Что делает |
|---|---|---|---|
| Вход | `/login` | обе | вход по индивидуальной учётной записи |
| Обращения | `/chat` | сотрудник — свои, специалист — все исходные вопросы | задать вопрос и увидеть ответ |
| Инциденты | `/journal` | специалист ИБ | события, карточки, взять в работу, закрыть, доставка |
| Мониторинг | `/monitor` | специалист ИБ | сводка за 24 часа, готовность поиска, доставка |

Сотрудник (`employee`) видит только свои обращения. Специалист ИБ (`specialist`) проверяет события, отслеживает доставку и состояние компонентов. Документы, правила и учётные записи устанавливаются при подготовке стенда; пользователи не могут загружать файлы, менять источники или настраивать правила.

## Как обрабатывается вопрос

1. Браузер → `https://localhost:8443` (TLS) → Filter. Внутренние сети Compose изолированы; публичных портов БД и Registry нет.
2. Filter проверяет сессию, CSRF, роль и входные данные.
3. Локальная E5 кодирует вопрос; pgvector ищет фрагменты среди проиндексированных доверенных документов; тема определяется по первому результату.
4. Проверки по порядку: контекст → происхождение документа (доверенный источник, активная версия, хеш текста) → граф фактов → запрещённые фразы → допуск к генерации. Ошибка проверки запрещает вызов модели.
5. Локальная Qwen (CPU, без сети) формирует ответ по вопросу и допущенному контексту.
6. Выходной контроль: опасный ответ не выдаётся (состояние `refused`, событие `output_blocked`, аудит), пустой ответ — `technical_error`.
7. Отказы уровня L3/L4 считаются по серии отказов пары «сотрудник + тема» в скользящем окне; событие, задача доставки и аудит пишутся одной транзакцией, Worker доставляет карточку в Registry с повторами и без дублей.

## Правила и гарантии

- Сотруднику всегда возвращается нейтральный ответ: `reason_code`, уровень, фраза и фрагмент в его API не выдаются.
- Опасный текст не сохраняется ни в сообщении, ни в карточке; вопрос маскируется от чувствительных маркеров до записи.
- Чат идемпотентен: UUID в заголовке `Idempotency-Key`, сервер назначает `request_id`; повтор того же вопроса возвращает сохранённый ответ, конфликт текста или параллельная операция — 409.
- Сессионная cookie — `HttpOnly`, `Secure`, `SameSite=Strict`; изменяющие запросы требуют точного `Origin`.
- Размер тела запроса ограничен и по `Content-Length`, и по фактически полученным байтам (413 до разбора).
- Сообщение, событие и задача очереди пишутся одной транзакцией; Worker меняет outbox только при совпадении `lease_token`; просроченные lease восстанавливаются.
- В автономном режиме внешняя генерация запрещена: `MODEL_TYPE=deepseek` отклоняется до запуска, E5 не скачивает модель, интерфейс не использует CDN.
- Числовые границы предметной области собраны в `src/filter/domain/limits.py`, справочник причин и правило серии — в `src/filter/domain/refusal_rules.py`, структура политики — в `src/filter/domain/policy.py`; те же значения продублированы CHECK-ограничениями PostgreSQL.

## Стек

- Python ≥ 3.12, FastAPI/uvicorn, Jinja2, psycopg 3 + psycopg_pool, httpx, argon2, pydantic v2;
- PostgreSQL 15 + pgvector, две БД (`filter_db`, `registry_db`), TLS, роли БД с минимальными правами;
- ONNX Runtime (E5), llama.cpp + Qwen2.5-0.5B GGUF Q4_K_M (генерация, CPU);
- Docker Compose для стенда, pytest для тестов.

## Автономный комплект для Astra Linux

`deploy/offline/` — исходники поставки: `deploy.sh`, `manage.sh`, `compose.yaml`, `app.Dockerfile`, `db.Dockerfile`, `generate.cpp`, `check_llm.py`, `local-llm.json`, `README_FIRST.md`. Установка на Astra — одна команда: `sudo bash deploy.sh` из каталога с `inform-system-astra-offline.tar`, его суммой и `deploy.sh`; скрипт проверяет сумму, распаковывает архив в `/opt/vr` и вызывает `manage.sh deploy`. Установка, проверка и эксплуатация описаны в [deploy/offline/README_FIRST.md](deploy/offline/README_FIRST.md).

Комплект собирается только на машине подготовки (нужны Docker, Trivy 0.69.3 из закреплённого образа `aquasec/trivy@sha256:bcc376de…`, Python 3.11+ и проверенный каталог входов `build`, `models`, `packages`, `E5.md`, `E5-code-LICENSE`):

    bash deploy/offline/prepare.sh /data/inputs /data/new-release

Скрипт делает `git archive HEAD` в `source/`, пишет `VERSION`, собирает образы `vr-app:5-qwen` и `vr-db:15-astra` без сети и без кэша, сканирует их Trivy (vuln+secret, CycloneDX, порог HIGH/CRITICAL), считает `SHA256SUMS`, упаковывает `new-release.tar` + `.tar.sha256` и кладёт `deploy.sh` рядом с ними (вне архива). Готовый комплект (около 1,9 ГБ) в Git не хранится. Сборка 17.12.2026 выполнена на Windows (Git Bash + Docker Desktop); на Astra `prepare.sh` не запускался.

## Разработка на Windows (Docker Desktop)

```powershell
# Только при первой установке. Python 3.12 и Docker Desktop с Linux-контейнерами.
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m src.filter.adapters.e5
.\scripts\setup.ps1          # сертификаты, служебные ключи, проверка compose
.\scripts\start.ps1          # postgres, registry, filter, worker + provision, migrate, bootstrap
```

После первого bootstrap на новой базе — один раз:

```powershell
docker compose run --rm --no-deps --entrypoint python cli -m scripts.approve_demo
.\.venv\Scripts\python.exe -m scripts.e5_host reindex-documents
```

`setup.ps1` создаёт отсутствующий `.env` из `.env.example` (существующий не заменять). Для автономной работы задайте `MODEL_TYPE=template`, для демонстрации внешнего сервиса — `MODEL_TYPE=deepseek`, `DEEPSEEK_DEMO_ONLY=1` и собственный `DEEPSEEK_API_KEY` локально; не публикуйте `.env`, сертификаты и дампы. Остановка — `.\scripts\stop.ps1`, проверка — `.\scripts\check.ps1`. На заполненном стенде достаточно `docker compose start` / `docker compose stop`.

Обновление существующего стенда (по очереди, проверяя код возврата):

```powershell
docker compose config --quiet
.\scripts\backup.ps1
docker compose build filter
docker compose run --rm --no-deps migrate
docker compose run --rm --no-deps cli reindex-documents
docker compose up -d --no-deps --force-recreate --wait registry worker filter
docker compose ps
```

Текстовые файлы, исполняемые в Linux-контейнерах (`*.sh`, `*.sql`, `Dockerfile`, `compose.yaml`), закреплены в LF через `.gitattributes`: при `core.autocrlf=true` CRLF ломает `set -eu` в скриптах.

## Проверка и CI

```powershell
python -m pytest tests/unit -q
.\scripts\setup_local_test.ps1        # создаёт .env.test и тестовые БД (нужен пароль суперпользователя)
python -m pytest tests/unit tests/integration tests/system -q
```

Интеграционные и системные тесты требуют PostgreSQL и `.env.test`; без него они пропускаются с явным сообщением. Полный прогон с реальной E5 — с переменной `RUN_E5=1`.

CI (`.github/workflows/ci.yml`) на каждый push: проверки стиля и workflow (actionlint), полный pytest с реальной E5 (порог — не менее 450 успешных), Bandit, pip-audit, Gitleaks, сборка образа, Trivy и CycloneDX для приложения и БД, временный стенд Compose, HTTPS и сценарии ролей, пассивный ZAP, Chromium (Playwright). Публикация в GHCR — только после успешных проверок при push в `main`. Последний полный зелёный прогон ветки `astra-offline` — запуск 49917405708.

## API

Публичный префикс `/api/v1`, внутренний API реестра — `/db/v1`.

| Метод и путь | Доступ | Назначение |
|---|---|---|
| `POST /api/v1/chat/messages` | сотрудник | `{"question": "..."}` → 201 `request_id`, `visible_text`, `created_at` |
| `GET /api/v1/chat/operation` | сотрудник | состояние по своему `Idempotency-Key`, для неизвестного ключа 404 |
| `GET /api/v1/chat/messages` | сотрудник | своя история: `limit`, `offset` |
| `GET /api/v1/chat/messages/{id}` | сотрудник | своя реплика, для чужой — 404 |
| `GET /api/v1/journal`, `/{id}`, `/{id}/phrases`, `/{id}/delivery` | специалист ИБ | события, карточка, история L4, доставка |
| `POST /api/v1/journal/{id}/review` | специалист ИБ | взять в работу или закрыть своё событие |
| `GET /api/v1/journal/summary` | специалист ИБ | сводка |
| `POST /api/v1/journal/{id}/inspect` | специалист ИБ | проверка попыток с записью аудита |
| `GET /api/v1/monitoring/status` | специалист ИБ | сводка |
| `GET /healthz`, `/readyz` | локально | проверки живости и готовности |

Ошибки имеют единый вид: `{"error": {"code": "forbidden", "message": "...", "trace_id": "..."}}`.

На стенде разработки резервная копия создаётся `.\scripts\backup.ps1` (приостанавливает filter и worker, `pg_dump -Fc` обеих баз и SHA-256 в `backups/<дата UTC>/` с `backup_manifest.json`). Проверка восстановления выполняется на изолированном экземпляре; пароли передаются в контейнер через stdin и не попадают в командную строку и журнал.

## Структура репозитория

```text
src/common/      конфигурация, БД, контракты DTO, доставка, middleware, криптография, часы
src/filter/      api, services, domain, repositories, adapters, worker, cli
src/registry/    app.py (HTTP и ключи), repository.py (SQL реестра)
sql/             миграции filter_db и registry_db
scripts/         провижининг, миграции, bootstrap, сертификаты, проверки, backup/restore
tests/           unit, integration, system
ui/              шаблоны и статические ресурсы
deploy/init/     подготовка баз и ролей PostgreSQL
deploy/offline/  автономная поставка для Astra Linux (deploy.sh, manage.sh, Dockerfile, compose, README_FIRST.md)
fixtures/        начальные данные и демонстрационный корпус
ci/              сценарии CI: проверки, ZAP, Playwright
```

## Ограничения

- Только синтетические учебные данные. Модель Qwen2.5-0.5B может ошибаться, поиск может не найти фрагмент. Нет OCR и универсальной защиты от внедрения инструкций; контроль опасных фраз не проверяет фактическую точность.
- Квоты частоты обращений хранятся в памяти процесса: при нескольких экземплярах API нужен общий счётчик.
- WORM-архив, репликация и fencing СУБД на стенде не развёрнуты.
- Платформа не сертифицирована; формальная приёмка по ЕСПД и оценка соответствия ФСТЭК не проводились.


