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
| Конвейер чата: тема, серия L3→L4, идемпотентность | `src/filter/services/chat.py`, `repositories/turns.py` | `tests/integration/test_chat_repository.py` | passed |
| Worker: доставка, fencing, восстановление lease | `src/filter/worker.py` | `tests/integration/test_worker.py` | passed |
| HTTP: вход, CSRF, заголовки, отсутствие утечки причины | `src/filter/api/*` | `tests/system/test_http_flow.py` | passed |
| Реестр: приём DTO v2, replay, конфликт, CSV | `src/registry/app.py` | `tests/system/test_registry.py` | passed |

`python -m pytest tests -q` — 164 теста (122 unit, 19 integration, 23 system) пройдено на
временном кластере PostgreSQL 15 с тестовыми базами `filter_test`/`registry_test`.
Кластер развёрнут без Docker: `initdb` с локальной доверенной аутентификацией, миграции
применены с нуля, `.env.test` создан `scripts/provision_local_test.py`.

## Что проверено только статически

- Docker Compose (`docker compose config`), провижининг `deploy/init/provision.sql`;
- TLS-конфигурация Filter/Registry, mTLS и проверка сертификатов на реальном контуре;
- права ролей БД (`filter_api`, `filter_worker`, `filter_operator`, `registry_service`) —
  проверены на тестовом кластере через группы ролей, но не на целевой СУБД.

## Незавершённые работы

Репликация PostgreSQL, fencing СУБД, PITR, независимый WORM-архив и мониторинг на стенде
не развёрнуты. Квоты частоты обращений хранятся в памяти процесса. Реальная LLM не
подключена: используется детерминированная имитация на синтетических данных.
Полная матрица Т-1–Т-33 и Т-Д1 остаётся открытой; часть требований закрыта кодом и
модульными тестами, но не испытаниями на целевой платформе.

