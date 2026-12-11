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
| Уровни L3/L4 и справочники причин | `src/filter/domain/{levels,reasons}.py` | `tests/unit/test_rules.py` | passed |
| Карточка DTO v2 и конверт | `src/filter/domain/card.py` | `tests/unit/test_card.py` | passed |
| ACK, идемпотентность, классификация ошибок | `src/common/delivery.py` | `tests/unit/test_delivery.py` | passed |
| Пароли, сессии, CSRF | `src/filter/services/auth.py` | `tests/unit/test_auth.py` | passed |
| Конвейер чата: тема, серия L3→L4, идемпотентность | `src/filter/services/chat.py`, `repositories/turns.py` | `tests/integration/test_chat_repository.py` | подготовлено, нужен `.env.test` |
| Worker: доставка, fencing, восстановление lease | `src/filter/worker.py` | `tests/integration/test_worker.py` | подготовлено, нужен `.env.test` |
| HTTP: вход, CSRF, заголовки, отсутствие утечки причины | `src/filter/api/*` | `tests/system/test_http_flow.py` | подготовлено, нужен `.env.test` |
| Реестр: приём DTO v2, replay, конфликт, CSV | `src/registry/app.py` | `tests/system/test_registry.py` | подготовлено, нужен `.env.test` |

`python -m pytest tests/unit -q` — 122 теста пройдено. Интеграционные и системные тесты
в текущей среде не выполнялись: отсутствует `.env.test` с параметрами тестовых БД.
Порядок запуска: `scripts/setup_local_test.ps1`, затем
`python -m pytest tests/integration tests/system -q`. Без `.env.test` наборы помечаются
как пропущенные, а не как успешные.

## Что проверено только статически

- Docker Compose (`docker compose config`), провижининг `deploy/init/provision.sql`,
  миграции `sql/filter/0001–0006`, `sql/registry/0001`;
- TLS-конфигурация Filter/Registry, mTLS и проверка сертификатов на реальном контуре;
- права ролей БД (`filter_api`, `filter_worker`, `filter_operator`, `registry_service`).

## Незавершённые работы

Репликация PostgreSQL, fencing СУБД, PITR, независимый WORM-архив и мониторинг на стенде
не развёрнуты. Квоты частоты обращений хранятся в памяти процесса. Реальная LLM не
подключена: используется детерминированная имитация на синтетических данных.
Полная матрица Т-1–Т-33 и Т-Д1 остаётся открытой; часть требований закрыта кодом и
модульными тестами, но не испытаниями на целевой платформе.

