# Состояние реализации и испытаний

Среда разработки: Windows, Python 3.12, локальный PostgreSQL 15 (две БД: `filter_db`,
`registry_db`). Приёмочная платформа по ТЗ — Astra Linux SE и Postgres Pro Certified;
на ней испытания не проводились.

## Выполненные проверки

| Участок | Код | Проверка | Статус |
|---|---|---|---|
| Unicode, выбор фразы, границы | `src/filter/domain/matcher.py` | `tests/unit/test_matcher.py` | passed |
| Проверка манифеста, Т-32/33, граф знаний | `src/filter/domain/{manifest,knowledge}.py` | `tests/unit/test_{manifest,knowledge}.py` | passed |
| Допуск, маскирование, окно excerpt | `src/filter/domain/admission.py` | `tests/unit/test_admission.py` | passed |
| Уровни L3/L4, справочник причин, окно серии | `src/filter/domain/refusal_rules.py` | `tests/unit/test_rules.py` | passed |
| Карточка DTO v2 и конверт | `src/filter/domain/card.py` | `tests/unit/test_card.py` | passed |
| ACK, идемпотентность, классификация ошибок, дедлайн 2 с | `src/common/delivery.py` | `tests/unit/test_delivery.py` | passed |
| Пароли, сессии, CSRF | `src/filter/services/auth.py` | `tests/unit/test_auth.py` | passed |
| Конвейер чата: тема, серия L3→L4, идемпотентность | `src/filter/services/chat.py`, `repositories/turns.py` | `tests/integration/test_chat_repository.py` | passed |
| Выходной контроль Т-21: нет ответа, событие `output_blocked` + очередь, карточки нет | `src/filter/services/chat.py`, `repositories/turns.py` | `test_output_blocked_records_event_without_card` | passed |
| Отмена генерации: незафиксированный ответ не выдаётся (503, не 409) | `src/filter/services/chat.py` | `test_answer_is_not_returned_when_message_cancelled`, `test_cancelled_request_is_not_reported_as_conflict` | passed |
| Зависший `generating`: `technical_error` + событие + очередь | `src/filter/repositories/turns.py` | `test_generating_request_conflicts_until_stale` | passed |
| `request_id` другого сотрудника не перезаписывается | `src/filter/repositories/turns.py` | `test_refusal_cannot_overwrite_foreign_message` | passed |
| Два параллельных отказа с одним `request_id` — одна карточка | `src/filter/repositories/turns.py` | `test_concurrent_same_request_id_keeps_single_event` | passed |
| Worker: доставка, fencing, восстановление lease | `src/filter/worker.py` | `tests/integration/test_worker.py` | passed |
| Worker: одна задача за цикл, поздний ответ не меняет `interrupted` | `src/filter/worker.py` | `test_run_once_processes_single_job`, `test_late_completion_cannot_rewrite_interrupted_attempt` | passed |
| HTTP: вход, CSRF, заголовки, отсутствие утечки причины | `src/filter/api/*` | `tests/system/test_http_flow.py` | passed |
| Реестр: приём DTO v2, replay, конфликт, CSV | `src/registry/app.py`, `src/registry/repository.py` | `tests/system/test_registry.py` | passed |
| Окружение стенда: сертификаты, `.env`, сборка образа | `scripts/{setup,make_certs}.ps1/.py`, `Dockerfile` | `scripts/setup.ps1 -Force`, `tests/unit/test_make_certs.py` | passed |
| Провижининг ролей и БД, миграции, bootstrap | `deploy/init/provision.*`, `scripts/{migrate,bootstrap}.py` | `scripts/start.ps1` | passed |
| Сквозной smoke по HTTPS: вход, сессия, CSRF, чат, идемпотентность | `src/filter/api/*`, `ui/*` | ручной прогон на `https://localhost:8443` | passed |
| Доставка Worker → Registry по TLS с подтверждением | `src/filter/worker.py`, `src/common/delivery.py` | ручной прогон: 3 отказа → 3 карточки, outbox `delivered` | passed |

`python -m pytest tests -q` — 175 тестов (126 unit, 26 integration, 23 system) пройдено на
временном кластере PostgreSQL 15 с тестовыми базами `filter_test`/`registry_test`.
`ruff check .` — без замечаний (конфигурация в `pyproject.toml`).
Кластер развёрнут без Docker: `initdb` с локальной доверенной аутентификацией, миграции
применены с нуля, `.env.test` создан `scripts/provision_local_test.py`.

Контур Docker Compose (Docker Desktop 29.8.0, PostgreSQL 15.10) поднят командами
`scripts/setup.ps1 -Force` и `scripts/start.ps1`: все четыре службы перешли в `healthy`,
провижининг ролей идемпотентен, `migrate` и `bootstrap` выполнились, TLS с проверкой CA
работает между всеми узлами (`sslmode=verify-full`). Smoke по HTTPS: вход `employee`
(303, HttpOnly/Secure/SameSite=Lax), запрос без CSRF — 403, ответ получен (200), повтор
с тем же `request_id` вернул идентичное тело, тот же `request_id` с другим вопросом — 409.
Три отказа по запрещённой фразе дали три карточки в `registry_db` (`cards` = 3,
`deliveries` = 3), в `filter_db.outbox` не осталось необработанных строк.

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

Проверки безопасности распределены по уровням (unit/integration/system): проверка ролей,
CSRF, происхождения запроса, чужих `request_id`, служебных ключей реестра и изоляции
журнала выполняются в соответствующих наборах. Отдельного каталога с маркером `security`
нет: каждый негативный сценарий требует БД или HTTP-клиента.

