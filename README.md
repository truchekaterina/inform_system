# ИС «Вывод → Реестр»

Учебная информационная система предгенерационного контроля RAG-ответов: фильтр проверяет
происхождение документов, согласованность с графом знаний и запрещённые фразы до вызова
модели, а отклонённые события доставляются в отдельный реестр через транзакционный outbox.

Требования — `ТЗ_Вывод_Реестр_v5.md` (редакция 5.0). Принятые решения и
ограничения — `docs/decisions.md`, состояние испытаний — `docs/traceability.md`.

## Состав системы

| Компонент | Точка входа | Назначение |
|---|---|---|
| Filter API | `python -m src.filter.api.app` | FastAPI: вход, чат, журнал, администрирование |
| Worker | `python -m src.filter.worker` | Доставка событий из outbox в реестр (lease + fencing) |
| Registry | `python -m src.registry.app` | Приём DTO v2, идемпотентность, выгрузка CSV |
| CLI | `python -m src.filter.cli` | Операторские операции: retry, пользователи, политика |
| UI | `ui/templates`, `ui/static` | Серверные шаблоны Jinja2, CSP, CSRF-токен |

Слои фильтра: `api` → `services` → `domain`, доступ к PostgreSQL — только в `repositories`,
внешняя модель — адаптер `src/filter/adapters/model.py` (имитация на синтетических данных).

## Стек

- Python ≥ 3.12, FastAPI/uvicorn, Jinja2, psycopg 3 + psycopg_pool, httpx, argon2, pydantic v2;
- PostgreSQL 15+ на стенде, две БД (`filter_db`, `registry_db`), TLS и роли БД с минимальными правами;
- Docker Compose для стенда, pytest для тестов.

## Быстрый старт (Docker)

```powershell
Copy-Item .env.example .env   # заполнить пароли и пути секретов
.\scripts\setup.ps1          # сертификаты, служебные ключи, проверка compose
.\scripts\start.ps1          # postgres, registry, filter, worker + provision, migrate, bootstrap
```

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
- L3/L4 считаются только по отказам `danger_phrase`/`topic_burst` пары «сотрудник + тема»
  в окне `(t−T, t]`; технические причины серию не увеличивают.
- Достижение порога N даёт `L4/topic_burst` со снимками до 1000 предыдущих событий и
  `prior_truncated`; подсчёт при этом не усекается.
- Сотруднику возвращается нейтральный ответ: `reason_code`, уровень, фраза и фрагмент
  в пользовательском API не выдаются.
- Выходной контроль: опасный ответ модели не выдаётся, сообщение получает состояние
  `refused`, пишутся событие `output_blocked`, задача доставки и аудит; запрещённый текст
  не сохраняется ни в сообщении, ни в карточке. Пустой ответ модели — `technical_error`.
- Повторное обращение с тем же `request_id` возвращает сохранённый нейтральный ответ и не
  вызывает модель повторно. Публичный API генерирует `request_id` на сервере: клиент
  передаёт только вопрос.
- Вопрос маскируется от чувствительных маркеров до записи в сообщение и карточку; при
  недоступной политике сохраняется нейтральный текст вместо вопроса.
- Тема без совпадений ключевых слов получает запасную тему `other`, поиск идёт обычным
  образом, а отсутствие документов даёт `no_context`.
- Сообщения, оставшиеся в `generating` после остановки процесса, закрываются при старте
  Filter событием `technical_error` и задачей очереди.
- Изменение политики требует `expected_version_id`: устаревшая форма получает 409.
  Доверенные источники меняет только операторский CLI (новая версия manifest и аудит).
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
| `GET /api/v1/chat/messages` | сотрудник | своя история: `limit`, `offset` |
| `GET /api/v1/chat/messages/{id}` | сотрудник | своя реплика, для чужой — 404 |
| `GET /api/v1/journal`, `/{id}`, `/{id}/phrases`, `/{id}/delivery` | проверяющий | события, карточка, история L4, доставка |
| `GET /api/v1/journal/summary`, `/api/v1/monitoring/status` | проверяющий, админ | сводка |
| `GET/PUT /api/v1/rules`, `GET /api/v1/rules/versions[/{id}]` | админ | активная политика и версии |
| `GET /api/v1/sources`, `/documents`, `/knowledge/facts` | админ | доверенные данные без текстов |
| `GET /healthz`, `/readyz` | локально | проверки живости и готовности |

Ошибки имеют единый вид: `{"error": {"code": "forbidden", "message": "...", "trace_id": "..."}}`.

## Резервное копирование

```powershell
.\scripts\backup.ps1          # приостановить filter и worker, pg_dump -Fc обеих баз, SHA-256
.\scripts\restore_check.ps1   # проверить суммы и восстановить копию в отдельные тестовые базы
```

Копия сохраняется в `backups/<дата UTC>/` вместе с `backup_manifest.json`; результат
сверки — `restore_check.json` рядом с копией. Рабочие базы при проверке не затрагиваются,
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
docs/           decisions.md, traceability.md, REFACTORING_REPORT.md, CODE_GUIDE.md
```

Числовые границы предметной области собраны в `src/filter/domain/limits.py`, справочник
причин и правило серии — в `src/filter/domain/refusal_rules.py`, структура политики —
в `src/filter/domain/policy.py`; те же значения продублированы CHECK-ограничениями
PostgreSQL. Краткое объяснение алгоритмов для защиты работы — `docs/CODE_GUIDE.md`.

## Ограничения стенда

- Модель и поиск — детерминированная имитация на синтетических документах; реальная LLM
  не вызывается. Стенд принимает только синтетические данные.
- Квоты частоты обращений хранятся в памяти процесса: при нескольких экземплярах API
  нужен общий счётчик.
- WORM-архив, репликация и fencing СУБД на стенде не развёрнуты; это указано в
  `docs/traceability.md`.

