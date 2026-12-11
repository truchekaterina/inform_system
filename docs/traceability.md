# Состояние реализации и испытаний

Среда локальной проверки — Windows, Python 3.10.6 и временный экземпляр PostgreSQL 15 с двумя чистыми базами. Проверенные сценарии приведены отдельно от статуса всей системы.

| Участок | Код | Проверка | Статус сценария |
|---|---|---|---|
| Unicode, выбор фразы и границы | src/filter/domain/matcher.py | tests/test_matcher.py | passed |
| Т-32/33, проверка манифеста и синтетического графа | src/filter/domain/knowledge.py | tests/test_knowledge.py | passed |
| Т-21, допуск и выходной контроль | src/filter/services/chat.py | tests/test_chat.py, подставные хранилище и модель | passed |
| Т-16, MAC и свежесть | src/common/delivery.py | tests/test_delivery.py | passed |
| Т-27, проверка кода TOTP и пароля | src/filter/services/identity.py | tests/test_identity.py | passed |
| Т-27, атомарное потребление challenge | sql/filter/004_mfa.sql | миграция применена, конкуренция не испытана | implemented_unverified |
| C/B, серия L3 → L4, снимки и очередь | sql/filter/002_refusal.sql | tests/sql/refusal.sql | passed |
| Захват и завершение доставки, чужой lease | sql/filter/003_delivery.sql | tests/sql/delivery.sql | passed |

Команда python -m unittest discover -s tests выполнила 19 тестов. Обе SQL-проверки выполнены через psql с ON_ERROR_STOP=1. Отдельный кластер остановлен.

## Незавершённые работы

Открыты интеграция FastAPI и Psycopg 3, аутентификация и восстановление MFA, серверная авторизация маршрутов, согласование политик и источников, версионированное хранилище графа, интеграция чата, HTTP-доставка с идемпотентным приёмом, UI, распределённые квоты, цепочка аудита и мониторинг. До их реализации система не готова к эксплуатации. Предстоят проверка зависимостей поставки, испытания mTLS, репликации, изоляции, независимого архива и восстановления на целевой платформе. Полная матрица Т-1–Т-33, Т-Д1 остаётся открытой.
