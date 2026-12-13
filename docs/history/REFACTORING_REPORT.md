# Отчёт о рефакторинге

Рефакторинг выполнен по ТЗ `ТЗ_Вывод_Реестр_v5.md`. Ниже — что именно было исправлено,
какие файлы изменены, что удалено как дублирование, результаты проверок и оставшиеся
ограничения.

## 1. Исправленные недостатки

### 1.1. Граф знаний (P0)

| Недостаток | Исправление | Файл |
|---|---|---|
| Любое расхождение доверенных значений считалось конфликтом | Конфликт зависит от `functional`: функциональный предикат требует ровно одного значения, нефункциональный допускает несколько | `src/filter/domain/knowledge.py` |
| `functional` не был обязательным | Политика отклоняется, если признак отсутствует или не является `bool` | `src/filter/domain/policy.py` |
| Обязательные утверждения не проверялись | `verify_required_claims()` по `required_for_topics` и теме запроса | `knowledge.py`, `admission.py` |
| Произвольная единица измерения принималась при пустой единице политики | Строгое сравнение `claim.unit != spec.unit` | `knowledge.py` |
| Не было проверки диапазонов | `min_value`/`max_value` для целых предикатов | `knowledge.py`, `policy.py` |
| `True` мог сойти за `1`, `"3"` — за `3` | Нормализация типа: `boolean`/`integer`/`string` различаются | `knowledge.py` |
| Именованные графы представляли область действия, терялось происхождение фактов | Граф — `urn:graph:<graph_version>:document:<document_version_id>`, каждый факт — отдельный узел `urn:fact:<fact_id>` со значением, единицей, источником, версией графа и документа, сроком действия | `knowledge.py` |
| `Fact` не содержал происхождения и сроков | Добавлены `graph_version`, `valid_from`, `valid_to`; SQL-выборка дополнена | `knowledge.py`, `repositories/snapshot.py` |
| Некорректный доверенный факт давал неясную ошибку | `ValueError` построения графа превращается в `technical_error` | `admission.py` |

### 1.2. Текст: поиск и маскирование (P0)

Три независимых механизма (NFC+casefold, `re.IGNORECASE`, регулярка для фрагмента)
заменены одним модулем `src/filter/domain/matcher.py`:

- `folded_with_offsets()` — нормализация и карта координат строится один раз;
- `find_all_matches()` — все буквальные совпадения в координатах исходного текста;
- `find_phrase()` — выбор по правилам «длиннее → раньше → порядок в политике»;
- `redact_markers()` — маскирование по найденным интервалам с объединением пересечений;
- `make_safe_excerpt()` — окно ±24 символа, расширение границы, маскирование, лимит;
- `check_output()` — выходной контроль: пустой ответ и опасный ответ различаются.

Из `admission.py` удалены `redact_markers()`, `excerpt()` и константы маскирования.

### 1.3. Выходной контроль и регистрация отказов (P0)

- `output_blocked` больше не отдельная ветка: используется общий `_record()`.
  Состояние сообщения — `refused`, текст «Ответ отклонён», событие `output_blocked`,
  задача доставки и аудит пишутся одной транзакцией.
- Удалён `ChatRepository.mark_output_blocked()`; `_finish_without_answer()` заменён
  общим `_close_generating()`.
- Повторное обращение возвращает тот же нейтральный отказ без вызова модели.
- Пустой ответ модели — `technical_error` (503), а не предметный отказ.

### 1.4. Зависшие сообщения (P0)

`ChatRepository.recover_interrupted_messages()` вызывается при старте Filter до приёма
запросов: сообщения в состоянии `generating` переводятся в `technical_error`, получают
событие, задачу outbox и время завершения — в одной транзакции.

### 1.5. Единое время и manifest (P0)

- В `TurnSnapshot` добавлено `request_time`; `admit(request_id, snapshot)` использует его
  для документов, фактов, manifest и всех проверок.
- `verified_context()`: лимит количества документов, лимит размера документа, лимит
  контекста, дедупликация до учёта размера, отказ при конфликте версии.
- Безусловная проверка пустого списка утверждений удалена.
- `parse_manifest()` отклоняет дубликаты ключей, недопустимый статус, битый хеш,
  некорректные сроки и пересекающиеся действующие версии одного документа и области.

### 1.6. Темы и политика (P0–P1)

- Неопределённая тема → `other`; тема добавлена в `fixtures/topics.json` и создаётся
  bootstrap; специальная ветка «пустой снимок» удалена.
- `create_policy()` принимает `expected_version_id`, блокирует изменение, сверяет версию
  и отвечает 409; аудит и новая версия — в одной транзакции.
- Одна структура политики `PolicySnapshot.create()` для API, CLI, загрузки и хеша.
- Проверка повторов фраз и маркеров после `folded()`.
- `set_source_active()` заменён операторским `set_source_state()` (новая версия manifest
  и аудит); маршрут и кнопка администрирования удалены.

### 1.7. Безопасность и API (P0–P1)

- Cookie: `HttpOnly`, `Secure`, `SameSite=Strict`; удаление повторяет атрибуты.
- `Origin` обязателен для изменяющих запросов, `null` и чужой origin отклоняются.
- `BodyLimitMiddleware` вынесен в `src/common/middleware.py`: проверка `Content-Length`,
  отказ при некорректном/отрицательном значении, учёт фактических байтов тела, 413.
- Единый формат ошибки `{"error": {"code", "message", "trace_id"}}` в Filter и Registry.
- Отказ входа разделён по клиенту: `POST /login` отдаёт JSON-ошибку, а HTML-страницу —
  только при `Accept: text/html` (`accepts_html()` в `api/security.py`), поэтому
  браузерная форма и API-клиент получают свой контракт.
- Публичный API приведён к разделу 11 ТЗ: `POST /api/v1/chat/messages` (201),
  `GET /api/v1/chat/messages`, `GET /api/v1/chat/messages/{id}`, `/api/v1/journal*`,
  `/api/v1/rules*`, `/api/v1/sources`, `/api/v1/documents`, `/api/v1/knowledge/facts`,
  `/api/v1/monitoring/status`. Реестр — `/db/v1/*`.
- `request_id` генерирует сервер; клиент передаёт только `question` (strict + forbid).

### 1.8. Прочее

- Правило C: общий `SERIES_WINDOW_FILTER` для подсчёта и истории.
- Вопрос маскируется до записи в сообщение и карточку; без политики пишется нейтральный
  текст вместо вопроса.
- Worker разделён на `claim_next()`, `send()`, `finish_attempt()`, `process_one()`.
- Справочник причин сверяется с транспортным контрактом `src/common/contracts.py`.
- Добавлены `scripts/backup.ps1`, `scripts/restore_check.ps1`, `scripts/_backup_common.ps1`.
- `sql/filter/0008_bootstrap_policy_grant.sql`: роли `filter_operator` выдано
  `UPDATE (active)` на `policy_versions` — без него `cli bootstrap` под этой ролью падал
  с `InsufficientPrivilege`, а `scripts/start.ps1` не актуализировал политику.
- Время отказа — время записи сообщения: `record_refusal()` возвращает `created_at`,
  полученное через `RETURNING`, поэтому повторный запрос отдаёт тот же момент, что и
  первый ответ, а не время события.
- Кодировка CLI: из строк команд и docstring убраны символы вне cp1251, `stdout`/`stderr`
  переконфигурируются с `errors='replace'` — `python -m src.filter.cli --help` работает
  в русской консоли Windows.
- `backup.ps1`/`restore_check.ps1`: `$ErrorActionPreference = 'Continue'` (docker пишет ход
  в stderr, и `Stop` прерывал скрипт), строка pgpass с хостом `127.0.0.1`, `--no-password`
  у `pg_dump`/`pg_restore`/`psql` вместо интерактивного запроса пароля.

## 2. Устранённые повторы

| Было | Стало |
|---|---|
| Три механизма обработки текста | один `matcher.py` |
| `_window_count()` и `_prior_events()` дублировали SQL-условие | `SERIES_WINDOW_FILTER` |
| `MAX_CONTEXT_BYTES` в `limits.py` и `manifest.py` | только `limits.py` |
| `TOP_K` в репозитории, `MAX_CHUNKS` в manifest | `limits.TOP_K`, `limits.MAX_CONTEXT_DOCUMENTS` |
| Две записи отказа (выходной и предгенерационный) | один `record_refusal()` |
| Три схемы политики (API, CLI, bootstrap) | один `PolicySnapshot.create()` |
| Списки причин в `contracts.py` и `refusal_rules.py` | `refusal_rules` проверяет совпадение с контрактом |
| Обёртки HTTP в JS для каждого действия | один `apiRequest()` |
| Ограничение тела запроса только в Filter | общий middleware для Filter и Registry |

## 3. Изменённые файлы

- Домен: `knowledge.py`, `matcher.py`, `manifest.py`, `admission.py`, `topics.py`,
  `limits.py`, `policy.py` (новый), `refusal_rules.py`.
- Репозитории: `turns.py`, `snapshot.py`, `admin.py`, `journal.py`.
- Сервисы и адаптеры: `services/chat.py`, `adapters/model.py`.
- API: `api/app.py`, `api/security.py`, `api/routes_chat.py`, `api/routes_journal.py`,
  `api/routes_admin.py`.
- Общее: `common/middleware.py` (новый), `common/errors.py`, `common/contracts.py`,
  `common/delivery.py`, `registry/app.py`.
- Обслуживание: `filter/cli.py`, `filter/worker.py`, `scripts/bootstrap.py`,
  `fixtures/policy.json`, `fixtures/topics.json`.
- Интерфейс: `ui/templates/chat.html`, `ui/templates/admin.html`, `ui/static/app.js`.
- Скрипты: `scripts/backup.ps1`, `scripts/restore_check.ps1`,
  `scripts/_backup_common.ps1`.
- Миграции: `sql/filter/0008_bootstrap_policy_grant.sql`.
- Тесты: `tests/integration/test_grants.py`, `tests/unit/test_policy.py`,
  `tests/unit/test_cli.py` (новые), остальные наборы дополнены регрессиями.
- Документы: `docs/history/REFACTORING_REPORT.md`, `docs/CODE_GUIDE.md`, `README.md`.

## 4. Тестирование

| Проверка | Результат |
|---|---|
| `python -m ruff check .` | без замечаний |
| `python -m pytest tests/unit -q` | **167 passed** |
| Импорт всех модулей и сборка обоих приложений | успешно |
| Рендер шаблонов `chat.html`, `admin.html` | успешно |
| `python -m pytest tests/integration -q` | **34 passed** (PostgreSQL 15, `127.0.0.1:55433`) |
| `python -m pytest tests/system -q` | **37 passed** |
| `scripts/start.ps1` на контуре Compose | четыре службы `healthy`, миграции 0001–0008, `bootstrap` под `filter_operator` |
| `scripts/backup.ps1`, `scripts/restore_check.ps1` | `backups/2026-12-12_200516`: `filter.dump`, `registry.dump`, `backup_manifest.json`; `restore_check.json` — 18 сверок, расхождений нет |

Добавлены регрессионные тесты FIX-01…FIX-25: функциональность предикатов, обязательные
утверждения, единицы и диапазоны, Unicode-маскирование, пересечения маркеров и границы
фрагмента, выходной отказ и его повтор, пустой ответ, восстановление после перезапуска,
единое время снимка, дедупликация и размер документа, противоречивый manifest,
запасная тема, контроль версии политики, повторы фраз, `SameSite=Strict`,
обязательный `Origin`, ограничение фактического тела, лишние поля чата, чужая история,
права ролей на уровне колонок (FIX-25: `UPDATE (active)` для `filter_operator` и запрет
записи в `security_events`), формат ошибки входа для браузера и API, сохранение времени
первого ответа при повторе, фактический прогон резервного копирования и сверки
восстановления (FIX-24).

## 5. Объём кода

| Часть | До | После |
|---|---|---|
| `src/**/*.py` | ≈3 620 строк | 3 628 строк |
| `turns.py` | 300 | 296 |
| `admission.py` | 138 | 85 |
| `knowledge.py` | 139 | 193 |
| `manifest.py` | 115 | 103 |
| `security.py` | 106 | 74 |
| `chat.py` | 133 | 126 |
| `snapshot.py` | 181 | 193 |
| `policy.py` / `middleware.py` | — | 116 / 71 |
| `tests/**/*.py` | 1 176 строк | 2 161 строка |

Общий объём почти не изменился: код не сокращался механически, устранены дубли и
добавлены обязательные проверки, восстановление, новый API и регрессионные тесты.

## 6. Оставшиеся ограничения

1. Интеграционные и системные тесты выполнены на локальном кластере PostgreSQL 15
   (`127.0.0.1:55433`, базы `filter_test`/`registry_test`): 34 и 37 тестов пройдено,
   `ruff check .` без замечаний. Для повторного прогона кластер поднимается временным
   скриптом (`pg_ctl`/`pg_isready`), затем `python -m pytest tests/integration tests/system -q`.
2. Резервное копирование проверено фактически на контуре Compose (FIX-24):
   `scripts/backup.ps1` создал `backups/2026-12-12_200516` (`filter.dump` 55 359 Б,
   `registry.dump` 9 549 Б, `backup_manifest.json`), `scripts/restore_check.ps1`
   восстановил базы в `filter_restore_check`/`registry_restore_check` и сверил
   18 показателей — расхождений нет (`restore_check.json`, `passed = true`). Прогон на
   объёме целевой системы и на Postgres Pro Certified не выполнялся.
3. Кеш графа не вводился: для учебного корпуса построение среза на запрос допустимо.
4. Квоты частоты обращений по-прежнему в памяти процесса: для нескольких экземпляров
   нужен общий счётчик.
5. Повтор запроса с тем же `request_id` и вопросом, содержащим маркеры, после
   маскирования сравнение вопросов даёт конфликт: публичный API больше не принимает
   `request_id`, поэтому на практике повтор создаёт новый запрос.

