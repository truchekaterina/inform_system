# ИС «Вывод → Реестр»

**До обновления существующего стенда** прочитайте [порядок переноса PostgreSQL](docs/CI_CD.md#ручная-установка-и-возврат).
Для перехода с Debian на Alpine с pgvector 0.8.7 нужен отдельный том для восстановления данных.

Учебная информационная система предгенерационного контроля RAG-ответов: фильтр проверяет
происхождение документов, согласованность с графом знаний и запрещённые фразы до вызова
модели, а отклонённые события доставляются в отдельный реестр через транзакционный outbox.

Требования — [ТЗ](docs/ТЗ_Вывод_Реестр_v5.md) (редакция 5.0). Принятые решения и
ограничения — `docs/decisions.md`, состояние испытаний — `docs/traceability.md`.

## Состав системы

| Компонент | Точка входа | Назначение |
|---|---|---|
| Filter API | `python -m src.filter.api.app` | FastAPI: вход, чат, журнал, администрирование |
| Worker | `python -m src.filter.worker` | Доставка событий из outbox в реестр (lease + fencing) |
| Registry | `python -m src.registry.app` | Приём DTO v2, идемпотентность, выгрузка CSV |
| CLI | `python -m src.filter.cli` | Операторские операции: retry, пользователи, политика |
| UI | `ui/templates`, `ui/static` | Серверные шаблоны Jinja2, CSP, CSRF-токен |

Рабочая среда — Windows, Docker Desktop и WSL. Filter использует локальную E5 на CPU
(ONNX Runtime), точный поиск pgvector и граф RDFLib. Для генерации доступны
TemplateModel и DeepSeek. [Карта проекта и 13 сценариев](docs/PROJECT_MAP.md) · [Базы данных и миграции](docs/DATABASE.md). Схема и алгоритмы в [путеводителе](docs/CODE_GUIDE.md).
[Инструкция для трёх ролей](docs/USER_GUIDE.md) · [Защита](docs/DEMO_GUIDE.md) ·
[Журнал испытаний](docs/TEST_LOG.md) · [Трассировка](docs/traceability.md).

[CI/CD и безопасность выпуска](docs/CI_CD.md) — автоматические тесты с реальной E5, проверка секретов,
кода, зависимостей и образа, временный стенд и пассивный ZAP. Ручной запуск доступен в GitHub Actions
после добавления workflow в основную ветку. Публикация в GHCR разрешена только после успешных проверок
при push в main. Локальный стенд обновляется вручную.

## Стек

- Python ≥ 3.12, FastAPI/uvicorn, Jinja2, psycopg 3 + psycopg_pool, httpx, argon2, pydantic v2;
- PostgreSQL 15+ на стенде, две БД (`filter_db`, `registry_db`), TLS и роли БД с минимальными правами;
- Docker Compose для стенда, pytest для тестов.

## Быстрый старт (Docker)

```powershell
# Только при первой установке. Python 3.12 и Docker Desktop с Linux-контейнерами.
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m src.filter.adapters.e5
.\scripts\setup.ps1          # сертификаты, служебные ключи, проверка compose
.\scripts\start.ps1          # postgres, registry, filter, worker + provision, migrate, bootstrap
```

После первого bootstrap на новой базе выполнить один раз:
```powershell
docker compose run --rm --no-deps --entrypoint python cli -m scripts.approve_demo
.\.venv\Scripts\python.exe -m scripts.e5_host reindex-documents
```

На заполненном стенде достаточно `docker compose start`, остановка — `docker compose stop`.
При обновлении выполнять по очереди, проверяя код возврата и читаемость обоих архивов до миграции:

```powershell
docker compose config --quiet
.\scripts\backup.ps1
docker compose build filter
docker compose run --rm --no-deps migrate
docker compose up -d --no-deps --force-recreate --wait registry worker filter
docker compose ps
```

`setup.ps1` создаёт отсутствующий .env из .env.example. Существующий не заменять.
Для автономной работы задать MODEL_TYPE=template. Для демонстрации внешнего сервиса
задать MODEL_TYPE=deepseek, DEEPSEEK_DEMO_ONLY=1 и собственный DEEPSEEK_API_KEY
локально. Применить через пересоздание Filter. Не публиковать .env, сертификаты и дампы.

[Вход](https://localhost:8443/login) · [Чат](https://localhost:8443/chat) ·
[Журнал](https://localhost:8443/journal) · [Управление](https://localhost:8443/admin).
Администратор загружает PDF/DOCX/TXT в «Базе знаний», проверяет, утверждает и индексирует версию.
Сотрудник задаёт вопрос, специалист проверяет доставку отказа, хеш и историю,
администратор просматривает каталог и меняет политику.

Интерфейс — https://localhost:8443. Демонстрационные учётные записи создаёт
`scripts/bootstrap.py`; пароли берутся из `BOOTSTRAP_<LOGIN>_PASSWORD`. Остановка —
`.\scripts\stop.ps1`.

Текстовые файлы, которые исполняются внутри Linux-контейнеров (`*.sh`, `*.sql`,
`Dockerfile`, `compose.yaml`), закреплены в LF через `.gitattributes`: при
`core.autocrlf=true` CRLF ломает `set -eu` в `deploy/init/provision.sh`.

## Проверка

```powershell
python -m pip install -r requirements.txt
python -m pytest tests/unit -q
.\scripts\setup_local_test.ps1        # создаёт .env.test и тестовые БД (нужен пароль суперпользователя)
python -m pytest tests/unit tests/integration tests/system -q
```

Интеграционные и системные тесты требуют PostgreSQL и `.env.test`; без него они
пропускаются с явным сообщением. `scripts/check.ps1` показывает состояние служб и
опрашивает `/readyz` и `/healthz` по HTTPS с проверкой CA.

## Ключевые правила

- Порядок проверок: контекст → происхождение → граф знаний → запрещённая фраза → выходной контроль.
- L3/L4 считаются по отказам `danger_phrase`, `topic_burst`, `transfer_sensitive` и `transfer_burst` пары «сотрудник + тема»
  в окне `(t−T, t]`; технические причины серию не увеличивают.
- Достижение порога N даёт L4 (`topic_burst` или `transfer_burst`) со снимками до 1000 предыдущих событий и
  `prior_truncated`; подсчёт при этом не усекается.
- Сотруднику возвращается нейтральный ответ: `reason_code`, уровень, фраза и фрагмент
  в пользовательском API не выдаются.
- Выходной контроль: опасный ответ модели не выдаётся, сообщение получает состояние
  `refused`, пишутся событие `output_blocked`, задача доставки и аудит; запрещённый текст
  не сохраняется ни в сообщении, ни в карточке. Пустой ответ модели — `technical_error`.
- Чат отправляет UUID в заголовке `Idempotency-Key`. Сервер назначает `request_id`.
  Повтор с тем же ключом и текстом возвращает сохранённый ответ. Если операция ещё
  выполняется или текст отличается, сервер возвращает 409. Без ключа каждый POST
  создаёт новое обращение. Перед обновлением Filter нужна штатная миграция 0013.
- После потери ответа чат сверяет ключ и сохраняет неподтверждённый ввод. Повторный
  POST возможен только по действию сотрудника. Ключ хранится в памяти вкладки до
  подтверждения, замены вопроса или перезагрузки. Перед новой отправкой проверьте историю.
- Вопрос маскируется от чувствительных маркеров до записи в сообщение и карточку; при
  недоступной политике сохраняется нейтральный текст вместо вопроса.
- Тему определяет сервер по первому результату E5. При пустой выдаче тема other. Чувствительный вопрос блокируется даже без результатов поиска.
- Сообщения, оставшиеся в `generating` после остановки процесса, закрываются при старте
  Filter событием `technical_error` и задачей очереди.
- Изменение политики требует `expected_version_id`: устаревшая форма получает 409.
  При утверждении документа создаётся новая версия manifest и запись аудита.
- Сессионная cookie — `HttpOnly`, `Secure`, `SameSite=Strict`; изменяющие запросы
  требуют точного `Origin`, отсутствие заголовка и `Origin: null` отклоняются.
- Размер тела запроса ограничивается и по `Content-Length`, и по фактически полученным
  байтам (413 до разбора).
- Сообщение, событие и задача очереди пишутся одной транзакцией; Worker меняет outbox
  только при совпадении `lease_token`, просроченные lease восстанавливаются, а журнал
  попыток закрывается только из состояния `started`.
- Worker захватывает одну задачу за цикл: lease 15 с, пауза 1 с, тайм-аут попытки 2 с,
  не более двух попыток на цикл (ТЗ §11).

## API

Публичный префикс `/api/v1` (раздел 11 ТЗ), внутренний API реестра — `/db/v1`.

| Метод и путь | Доступ | Назначение |
|---|---|---|
| `POST /api/v1/chat/messages` | сотрудник | `{"question": "..."}` → 201 `request_id`, `visible_text`, `created_at` |
| `GET /api/v1/chat/operation` | сотрудник | Состояние по своему `Idempotency-Key`, для неизвестного ключа 404 |
| `GET /api/v1/chat/messages` | сотрудник | своя история: `limit`, `offset` |
| `GET /api/v1/chat/messages/{id}` | сотрудник | своя реплика, для чужой — 404 |
| `GET /api/v1/journal`, `/{id}`, `/{id}/phrases`, `/{id}/delivery` | специалист ИБ | события, карточка, история L4, доставка |
| `POST /api/v1/journal/{id}/review` | специалист ИБ | взять в работу или закрыть своё событие |
| `GET /api/v1/journal/summary` | специалист | сводка |
| `POST /api/v1/journal/{id}/inspect` | специалист | проверка попыток с записью аудита |
| `GET /api/v1/monitoring/status` | специалист, админ | сводка |
| `GET/PUT /api/v1/rules`, `GET /api/v1/rules/versions[/{id}]` | админ | активная политика и версии |
| `GET /api/v1/sources`, `/documents`, `/knowledge/facts` | админ | доверенные данные без текстов |
| `GET /healthz`, `/readyz` | локально | проверки живости и готовности |

Ошибки имеют единый вид: `{"error": {"code": "forbidden", "message": "...", "trace_id": "..."}}`.

## Резервное копирование

```powershell
.\scripts\backup.ps1          # приостановить filter и worker, pg_dump -Fc обеих баз, SHA-256
# Проверку восстановления выполнять на изолированном экземпляре по docs/TEST_LOG.md
```

Копия сохраняется в `backups/<дата UTC>/` вместе с `backup_manifest.json`; результат
сверки при использовании старого restore_check.ps1 — `restore_check.json`. Этот скрипт пересоздаёт базы *_restore_check и допустим только на специально выделенном стенде,
Worker для восстановленных данных не запускается. Пароли передаются в контейнер через
stdin и не попадают в командную строку и журнал.


## Структура

```text
src/common/     конфигурация, БД, контракты DTO, доставка, middleware, криптография, часы
src/filter/     api, services, domain, repositories, adapters, worker, cli
src/registry/   app.py (HTTP и ключи), repository.py (SQL реестра)
sql/            миграции filter_db и registry_db
scripts/        провижининг, миграции, bootstrap, сертификаты, проверки, backup/restore
tests/          unit, integration, system
ui/             шаблоны и статические ресурсы
deploy/init/    подготовка баз и ролей PostgreSQL
fixtures/       начальные данные и демонстрационный корпус
docs/           руководства, карта проекта, решения и журнал испытаний
docs/history/   завершённые этапы разработки и отчёты
```

Числовые границы предметной области собраны в `src/filter/domain/limits.py`, справочник
причин и правило серии — в `src/filter/domain/refusal_rules.py`, структура политики —
в `src/filter/domain/policy.py`; те же значения продублированы CHECK-ограничениями
PostgreSQL. Краткое объяснение алгоритмов для защиты работы — `docs/CODE_GUIDE.md`.

## Ограничения стенда

- Только синтетика. DeepSeek зависит от доступности API и получает фиксированное задание
  без исходного вопроса. Поиск может ошибаться. Нет OCR и универсальной защиты от внедрения инструкций.
- Платформа не сертифицирована. Испытания и порядок восстановления описаны в docs/TEST_LOG.md.
- Квоты частоты обращений хранятся в памяти процесса: при нескольких экземплярах API
  нужен общий счётчик.
- WORM-архив, репликация и fencing СУБД на стенде не развёрнуты; это указано в
  `docs/traceability.md`.

