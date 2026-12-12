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
- Выходной контроль (Т-21): ответ модели не выдаётся, сообщение переводится в
  `technical_error`, пишутся событие `output_blocked` и задача доставки, в аудит —
  действие `output_blocked`; предметная карточка L3/L4 не создаётся.
- Ответ не выдаётся, если его не удалось зафиксировать: отменённая генерация даёт 503.
- Сообщение, событие и задача очереди пишутся одной транзакцией; Worker меняет outbox
  только при совпадении `lease_token`, просроченные lease восстанавливаются, а журнал
  попыток закрывается только из состояния `started`.
- Worker захватывает одну задачу за цикл: lease 15 с, пауза 1 с, тайм-аут попытки 2 с,
  не более двух попыток на цикл (ТЗ §11).
- Повтор `request_id` возвращает сохранённый результат; тот же `request_id` с другим
  вопросом или чужим обращением отклоняется с 409.

## Структура

```text
src/common/     конфигурация, БД, контракты DTO, доставка, криптография, часы
src/filter/     api, services, domain, repositories, adapters, worker, cli
src/registry/   app.py (HTTP и ключи), repository.py (SQL реестра)
sql/            миграции filter_db и registry_db
scripts/        провижининг, миграции, bootstrap, сертификаты, проверки
tests/          unit, integration, system
ui/             шаблоны и статические ресурсы
docs/           decisions.md, traceability.md
```

Числовые границы предметной области собраны в `src/filter/domain/limits.py`, справочник
причин и правило серии — в `src/filter/domain/refusal_rules.py`; те же значения
продублированы CHECK-ограничениями PostgreSQL.

## Ограничения стенда

- Модель и поиск — детерминированная имитация на синтетических документах; реальная LLM
  не вызывается. Стенд принимает только синтетические данные.
- Квоты частоты обращений хранятся в памяти процесса: при нескольких экземплярах API
  нужен общий счётчик.
- WORM-архив, репликация и fencing СУБД на стенде не развёрнуты; это указано в
  `docs/traceability.md`.

