# Состояние реализации и испытаний

Среда разработки: Windows, Python 3.12, локальный PostgreSQL 15 (две БД: `filter_db`,
`registry_db`). Приёмочная платформа по ТЗ — Astra Linux SE и Postgres Pro Certified;
на ней испытания не проводились.

## Выполненные проверки

| Участок | Код | Проверка | Статус |
|---|---|---|---|
| Unicode, выбор фразы, границы | `src/filter/domain/matcher.py` | `tests/unit/test_matcher.py` | passed |
| Проверка манифеста, Т-32/33, граф знаний | `src/filter/domain/{manifest,knowledge}.py` | `tests/unit/test_{manifest,knowledge}.py` | passed |
| Допуск: порядок проверок и единый снимок | `src/filter/domain/admission.py` | `tests/unit/test_admission.py` | passed |
| Текст: нормализация, поиск, маскирование, фрагмент, выходной контроль | `src/filter/domain/matcher.py` | `tests/unit/test_matcher.py` | passed |
| Единая структура политики и повторы фраз | `src/filter/domain/policy.py` | `tests/unit/test_policy.py` | passed |
| Уровни L3/L4, справочник причин, окно серии | `src/filter/domain/refusal_rules.py` | `tests/unit/test_rules.py` | passed |
| Карточка DTO v2 и конверт | `src/filter/domain/card.py` | `tests/unit/test_card.py` | passed |
| ACK, идемпотентность, классификация ошибок, дедлайн 2 с | `src/common/delivery.py` | `tests/unit/test_delivery.py` | passed |
| Пароли, сессии, CSRF | `src/filter/services/auth.py` | `tests/unit/test_auth.py` | passed |
| Конвейер чата: тема, серия L3→L4, идемпотентность | `src/filter/services/chat.py`, `repositories/turns.py` | `tests/integration/test_chat_repository.py` | passed |
| Выходной контроль: `refused` + событие `output_blocked` + очередь, карточки L3/L4 нет | `src/filter/services/chat.py`, `repositories/turns.py` | `test_output_blocked_records_refusal_and_outbox`, `test_output_blocked_replay_returns_same_refusal` | passed |
| Отмена генерации: незафиксированный ответ не выдаётся (503, не 409) | `src/filter/services/chat.py` | `test_answer_is_not_returned_when_message_cancelled`, `test_cancelled_request_is_not_reported_as_conflict` | passed |
| Зависший `generating`: `technical_error` + событие + очередь, в том числе при старте | `src/filter/repositories/turns.py`, `src/filter/api/app.py` | `test_generating_request_conflicts_until_stale`, `test_interrupted_messages_are_recovered` | passed |
| `request_id` другого сотрудника не перезаписывается | `src/filter/repositories/turns.py` | `test_refusal_cannot_overwrite_foreign_message` | passed |
| Два параллельных отказа с одним `request_id` — одна карточка | `src/filter/repositories/turns.py` | `test_concurrent_same_request_id_keeps_single_event` | passed |
| Worker: доставка, fencing, восстановление lease | `src/filter/worker.py` | `tests/integration/test_worker.py` | passed |
| Worker: одна задача за цикл, поздний ответ не меняет `interrupted` | `src/filter/worker.py` | `test_run_once_processes_single_job`, `test_late_completion_cannot_rewrite_interrupted_attempt` | passed |
| HTTP: вход, CSRF, обязательный Origin, SameSite=Strict, лимит тела, API `/api/v1` | `src/filter/api/*`, `src/common/middleware.py` | `tests/system/test_http_flow.py` | passed |
| Реестр: приём DTO v2, replay, конфликт, CSV (`/db/v1`) | `src/registry/app.py`, `src/registry/repository.py` | `tests/system/test_registry.py` | passed |
| Окружение стенда: сертификаты, `.env`, сборка образа | `scripts/{setup,make_certs}.ps1/.py`, `Dockerfile` | `scripts/setup.ps1 -Force`, `tests/unit/test_make_certs.py` | passed |
| Провижининг ролей и БД, миграции, bootstrap | `deploy/init/provision.*`, `scripts/{migrate,bootstrap}.py` | `scripts/start.ps1` | passed |
| Сквозной smoke по HTTPS: вход, сессия, CSRF, чат, идемпотентность | `src/filter/api/*`, `ui/*` | ручной прогон на `https://localhost:8443` | passed |
| Доставка Worker → Registry по TLS с подтверждением | `src/filter/worker.py`, `src/common/delivery.py` | ручной прогон: 3 отказа → 3 карточки, outbox `delivered` | passed |
| Права ролей на уровне колонок: `UPDATE (active)`, запрет `content_hash`, нет INSERT в `security_events` | `sql/filter/0008_bootstrap_policy_grant.sql` | `tests/integration/test_grants.py` | passed |
| Формат ошибки входа: JSON для API-клиента, `login.html` для `Accept: text/html` | `src/filter/api/routes_auth.py`, `api/security.py` | `tests/system/test_http_flow.py` | passed |
| Резервное копирование и сверка восстановления (18 показателей) | `scripts/{backup,restore_check,_backup_common}.ps1` | `backups/2026-12-12_200516/restore_check.json` | passed |

`python -m pytest tests/unit -q` — 167 тестов пройдено после рефакторинга; `ruff check .` —
без замечаний (конфигурация в `pyproject.toml`). Полный прогон после рефакторинга:
`tests/unit` — 167, `tests/integration` — 34, `tests/system` — 37; интеграционные и
системные наборы выполнены на временном кластере PostgreSQL 15 (порт 55433, базы
`filter_test`/`registry_test` с ролями `filter_api`, `filter_worker`, `filter_operator`,
`registry_service`), поэтому проверяются и права ролей на уровне колонок
(`tests/integration/test_grants.py`).

Контур Docker Compose (Docker Desktop 29.8.0, PostgreSQL 15.10) поднят командами
`scripts/setup.ps1 -Force` и `scripts/start.ps1`: все четыре службы перешли в `healthy`,
провижининг ролей идемпотентен, `migrate` и `bootstrap` выполнились, TLS с проверкой CA
работает между всеми узлами (`sslmode=verify-full`). Smoke по HTTPS: вход `employee`
(303, HttpOnly/Secure/SameSite=Strict), запрос без CSRF или без Origin — 403, ответ
получен (201), `request_id` выдаёт сервер.
Три отказа по запрещённой фразе дали три карточки в `registry_db` (`cards` = 3,
`deliveries` = 3), в `filter_db.outbox` не осталось необработанных строк.
После миграции `0008` роль `filter_operator` имеет `UPDATE (active)` на `policy_versions`,
поэтому `cli bootstrap` под этой ролью проходит; запрет на `content_hash` и на запись
в `security_events` закреплён тестами `tests/integration/test_grants.py`.

## Что проверено только статически

- права ролей БД (`filter_api`, `filter_worker`, `filter_operator`, `registry_service`) —
  проверены на тестовом кластере через группы ролей и на контуре Compose, но не на
  целевой СУБД Postgres Pro Certified;
- поведение на Astra Linux SE и mTLS-взаимодействие с внешними потребителями Registry.

## Незавершённые работы

Репликация PostgreSQL, fencing СУБД, PITR, независимый WORM-архив и мониторинг на стенде
не развёрнуты. Квоты частоты обращений хранятся в памяти процесса. Реальная LLM не
подключена: используется детерминированная имитация на синтетических данных.
Полная матрица Т-1–Т-33 и Т-Д1 остаётся открытой; часть требований закрыта кодом и
модульными тестами, но не испытаниями на целевой платформе.

Резервное копирование и проверка восстановления (FIX-24) выполнены на контуре Compose:
`scripts/backup.ps1` создал `backups/2026-12-12_200516` (`filter.dump` 55 359 Б,
`registry.dump` 9 549 Б, `backup_manifest.json` с размерами и SHA-256), затем
`scripts/restore_check.ps1` восстановил базы в `filter_restore_check`/`registry_restore_check`
и сверил 18 показателей — расхождений нет (`restore_check.json`, `passed = true`).
На объёме целевой системы и на Postgres Pro Certified прогон не выполнялся.

Проверки безопасности распределены по уровням (unit/integration/system): проверка ролей,
CSRF, происхождения запроса, чужих `request_id`, служебных ключей реестра и изоляции
журнала выполняются в соответствующих наборах. Отдельного каталога с маркером `security`
нет: каждый негативный сценарий требует БД или HTTP-клиента.

