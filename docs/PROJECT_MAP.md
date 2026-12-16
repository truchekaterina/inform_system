# Карта проекта «Вывод → Реестр»

[Запуск](../README.md) · [Роли и операции](USER_GUIDE.md) · [Демонстрация](DEMO_GUIDE.md) · [Алгоритмы](CODE_GUIDE.md)

[Где искать код](#где-искать-код) · [13 сценариев](#сквозные-сценарии) · [Схема базы данных](DATABASE.md)

## Как связаны компоненты

- **Вопрос.** Интерфейс → Filter → локальная E5 → pgvector в `filter_db` → проверка происхождения, хешей, графа и фраз. После допуска и фиксации `generating` вызывается выбранная модель. Для DeepSeek отдельно проверяется разрешение передачи. Ответ проходит выходной контроль.
- **Отказ.** Filter в одной транзакции записывает отказ, событие и задачу outbox. Worker доставляет карточку по HTTPS в Registry, который сохраняет её в `registry_db`. Worker проверяет подтверждение. Обе базы обслуживает один контейнер PostgreSQL.
- **Загрузка.** Администратор через веб-интерфейс или CLI создаёт черновик, проверяет версию и отдельно утверждает её. Векторизация сама по себе доверия не даёт.

## Исходный код

Имена в таблице относятся к [src/filter](../src/filter/). Расширение Python-файлов — `.py`.

| Каталог | Модули и ответственность |
|---|---|
| Корень | `cli` — команды оператора, `worker` — очередь, попытки и подтверждения доставки |
| api | `app` собирает FastAPI, `deps` предоставляет зависимости и проверки ролей, `security` защищает HTTP-запросы |
| api | `routes_auth` — вход и выход, `routes_chat` — чат, `routes_journal` — журнал и мониторинг, `routes_health` — состояние сервиса |
| services | `auth` — аутентификация, `ratelimit` — лимиты запросов, `chat` — обработка вопроса, `monitoring` — готовность фильтра и доступность реестра |
| services | `vector_search` — векторизация и работа с индексом |
| domain | `admission` — допуск, `manifest` — версии, разбор утверждений и происхождение, `knowledge` — сверка с RDF-графом, `external_transfer` — разрешение передачи |
| domain | `topics` — темы, `chunking` — фрагменты, `limits` — ограничения, `policy` — политика, `matcher` — поиск фраз, `refusal_rules` — причины и уровни отказов, `card` — карточка события |
| repositories | `accounts` — сессии, `delivery` — мониторинг доставки, `documents` — чтение версий |
| repositories | `snapshot` — согласованный снимок данных, `vectors` — запись и выборка векторов, `turns` — сообщения, отказы и outbox, `journal` — чтение истории и событий |
| adapters | `e5` — локальные эмбеддинги, `model` — интерфейс модели и TemplateModel, `deepseek` — внешний API |

[Реестр](../src/registry/) разделён на HTTP в `app.py` и хранение карточек в `repository.py`.
В [src/common](../src/common/) находятся `config` (настройки), `db` (соединения и транзакции),
`clock` (время), `canonical` (сериализация и хеши), `crypto` (криптография),
`contracts` (форматы обмена), `delivery` (клиент реестра), `middleware` (HTTP),
`errors` (ошибки) и `logging` (логирование).

## Интерфейс и данные

- [ui/templates](../ui/templates/) — вход, чат, журнал, карточка события и мониторинг. Стили и сценарии находятся в [ui/static](../ui/static/).
- [deploy/init](../deploy/init/) — `provision.sh` и `provision.sql` готовят базы и роли. [sql](../sql/) — нумерованные миграции фильтра и реестра в отдельных каталогах.
- [fixtures](../fixtures/) — JSON начальной настройки (`users`, `topics`, `policy`, `corpus`), демонстрационные документы `demo41`, правила передачи `transfer41` и вопросы `questions41`. Локальная E5 хранится в `models/e5/`.

## Запуск и проверка

- `compose.yaml` описывает четыре контейнера, `Dockerfile` — образ приложения. `deploy/postgres.Dockerfile` объединяет сервер и provision, `deploy/wolfi.lock` фиксирует состав среды приложения. `.env.example` — образец настроек. `requirements.txt` и `requirements.lock` подключают requirements-runtime.lock и requirements-dev.lock, `pyproject.toml` — пакет и настройки pytest и Ruff.
- [scripts](../scripts/) — `setup.ps1`, `start.ps1`, `stop.ps1`, `check.ps1` управляют стендом. `make_certs.py` создаёт сертификаты, `healthcheck.py` проверяет состояние, `migrate.py` применяет миграции, `bootstrap.py` загружает начальные данные, `approve_demo.py` публикует демонабор.
- Там же `backup.ps1` и `_backup_common.ps1` обслуживают резервирование. `restore_check.ps1` предназначен только для выделенного экземпляра. `setup_local_test.ps1` и `provision_local_test.py` готовят тестовые базы, `e5_host.py` связывает хост и контейнер, `smoke_deepseek.py` выполняет отдельную платную проверку.
- [tests](../tests/) — общие фикстуры в `conftest.py`, модульные проверки в `unit`, проверки с PostgreSQL в `integration`, HTTP-сценарии в `system`.

- [ci.yml](../.github/workflows/ci.yml) задаёт порядок проверок и выпуска. В [ci](../ci/) находятся подготовка окружения, отдельный Compose, проверки HTTP, [Chromium](../ci/e2e.cjs), [обезличивание трассировки](../ci/trace.py), анализаторы и обработка отчётов. [Инструкция по CI/CD](CI_CD.md).

## Требования и история

В docs находятся [ТЗ v5](ТЗ_Вывод_Реестр_v5.md), расширение [RAG_TASK.md](RAG_TASK.md) и правила работы [AGENTS.md](AGENTS.md). Файлы `.gitignore`, `.dockerignore` и `.gitattributes` задают исключения и правила обработки файлов. [Журнал исправлений](FIX_PROGRESS.md) ведёт к [архиву исправлений](history/FIX_PROGRESS.md), рядом находятся [предыдущие этапы RAG](history/RAG_PROGRESS.md) и [отчёт по ТЗ](history/REFACTORING_REPORT.md).
В документации — [решения](decisions.md), [трассировка требований](traceability.md),
[испытания](TEST_LOG.md), [текущее состояние](RAG_PROGRESS.md) и [архив разработки](history/).

## Дерево и точки входа

Пути отсчитываются от корня репозитория. Служебные каталоги окружения и кеши опущены.

~~~
.
├── src/
│   ├── common/
│   ├── filter/
│   │   ├── api/
│   │   ├── services/
│   │   ├── domain/
│   │   ├── repositories/
│   │   ├── adapters/
│   │   ├── cli.py
│   │   └── worker.py
│   └── registry/
├── ui/
│   ├── templates/
│   └── static/
├── deploy/
│   ├── init/
│   └── certs/          локальные файлы TLS и служебные ключи
├── sql/
│   ├── filter/
│   └── registry/
├── fixtures/
├── models/e5/          локальные файлы модели
├── scripts/
├── tests/
│   ├── unit/
│   ├── integration/
│   └── system/
├── docs/
│   └── history/
└── backups/            локальные резервные копии
~~~

| Кто запускает | Точка входа | Что происходит |
|---|---|---|
| Compose, сервис filter | [src/filter/api/app.py](../src/filter/api/app.py) · `create_app` | Uvicorn создаёт FastAPI. В `lifespan` открывается пул, `build_core` собирает зависимости, `recover_interrupted` закрывает прерванные обращения. |
| Compose, сервис worker | [src/filter/worker.py](../src/filter/worker.py) · `main → run_forever` | Подключается к filter_db с правами Worker и обрабатывает очередь. |
| Compose, сервис registry | [src/registry/app.py](../src/registry/app.py) · `create_app` | Запускает отдельное API с собственной БД, проверкой служебных ключей и схемой карточки. |
| Оператор | [src/filter/cli.py](../src/filter/cli.py) · `main → build_parser` | Выбирает обработчик подкоманды. Команды используют отдельную роль БД. |
| Пользователь | [ui/templates/base.html](../ui/templates/base.html) и [ui/static/app.js](../ui/static/app.js) | Общий шаблон показывает навигацию по роли, JavaScript вызывает API. |

В Filter слой **api** принимает HTTP-запрос и проверяет сессию и роль. **services** задаёт порядок действий и координирует работу с БД. **domain** проверяет предметные правила по переданным данным. **repositories** выполняет SQL. **adapters** изолирует разбор файлов, локальную модель и внешний HTTP. Для простого чтения страницы маршрут может вызвать репозиторий напрямую. Worker и Registry запускаются отдельными процессами.

## Где искать код

Пути без начального `src/` в таблице относятся к `src/filter/`. Ссылки открывают исходники.

| Вопрос преподавателя | Файл и ключевая операция |
|---|---|
| Где начинается обработка HTTP? | [api/app.py](../src/filter/api/app.py) · `create_app`, [api/deps.py](../src/filter/api/deps.py) · `build_core` |
| Кто проверяет полномочия? | [api/deps.py](../src/filter/api/deps.py) · `Core.require_roles`, [api/security.py](../src/filter/api/security.py) · `require_session`, `require_origin`, `require_csrf` |
| Где обрабатывается вопрос? | [api/routes_chat.py](../src/filter/api/routes_chat.py) · `send_message` → [services/chat.py](../src/filter/services/chat.py) · `ChatService.ask` |
| Где векторизация и поиск? | [adapters/e5.py](../src/filter/adapters/e5.py) · `E5.query`, `E5.passages` → [repositories/vectors.py](../src/filter/repositories/vectors.py) · `retrieve`, `nearest` |
| Где выбирается тема? | [repositories/snapshot.py](../src/filter/repositories/snapshot.py) · `load_snapshot` берёт тему первой найденной версии |
| Где проверяют доверие и происхождение? | [domain/manifest.py](../src/filter/domain/manifest.py) · `verified_context`, `ManifestEntry.is_current`, `verified_fragments` |
| Где рассчитывают хеши? | [src/common/canonical.py](../src/common/canonical.py) · `sha256_hex`, `canonical_hash`, `payload_hash`. За сверку manifest отвечает `parse_manifest`, за сверку текста и фрагментов — `domain/manifest.py` |
| Где находится граф знаний? | [repositories/snapshot.py](../src/filter/repositories/snapshot.py) · `load_graph_version`, `load_facts` → [domain/knowledge.py](../src/filter/domain/knowledge.py) · `build_index`, `verify_required_claims`, `verify_claims` |
| Где правило A? | [domain/admission.py](../src/filter/domain/admission.py) · `admit` → [domain/matcher.py](../src/filter/domain/matcher.py) · `find_phrase` |
| Где правило B? | [repositories/turns.py](../src/filter/repositories/turns.py) · `ChatRepository.record_refusal → _write → _insert_event` |
| Где правило C? | Там же · `_window_count`, `_prior_events` и [domain/refusal_rules.py](../src/filter/domain/refusal_rules.py) · `level_for_count` |
| Кто разрешает внешнюю передачу и вызывает DeepSeek? | [domain/external_transfer.py](../src/filter/domain/external_transfer.py) · `demo_payload` внутри [adapters/deepseek.py](../src/filter/adapters/deepseek.py) · `DeepSeekModel.generate` |
| Кто проверяет ответ? | [domain/matcher.py](../src/filter/domain/matcher.py) · `check_output`, затем `ChatRepository.mark_answer` |
| Как доставляется событие? | [worker.py](../src/filter/worker.py) · `Worker.send` → [src/common/delivery.py](../src/common/delivery.py) · `RegistryClient.send_card` → [src/registry/repository.py](../src/registry/repository.py) · `RegistryRepository.accept` |
| Где таблицы и ограничения? | [sql/filter](../sql/filter/), [sql/registry](../sql/registry/) и [разбор миграций](DATABASE.md). Запросы Filter находятся в [repositories](../src/filter/repositories/), SQL очереди — в `worker.py` и `cli.py` |
| Откуда берутся документы? | [bootstrap](../scripts/bootstrap.py) и [учебный комплект](../scripts/approve_demo.py) |

## Сквозные сценарии

### 1. Вход пользователя

Форма [login.html](../ui/templates/login.html) отправляет `POST /login`. В [routes_auth.py](../src/filter/api/routes_auth.py) функции `login` и `login_api` используют общую `_login`. После проверки Origin [AuthService.login](../src/filter/services/auth.py) ограничивает попытки по логину и клиенту, получает пользователя через [AccountRepository.find_by_login](../src/filter/repositories/accounts.py), проверяет активность и пароль. При ошибке сессия не создаётся.

`create_session` сохраняет в `sessions` хеши двух токенов и срок действия. `set_session_cookies` передаёт значения клиенту. Для формы `_home` выбирает стартовую страницу. При следующем запросе роль снова проверяется по учётной записи сессии.

### 2. Успешный вопрос сотрудника

1. [chat.html](../ui/templates/chat.html) → `setupChat → apiRequest` в `app.js` → `POST /api/v1/chat/messages`. Зависимость `employee_session` требует роль сотрудника. `send_message` проверяет Origin и CSRF, передаёт в `ChatService.submit` учётную запись, ключ и текст. В [миграции 0013](../sql/filter/0013_chat_operations.sql) пара пользователя и ключа уникальна. Только победитель вставки обрабатывает запрос. Для сравнения текста хранится SHA-256 с серверным UUID. Миграция 0019 добавляет время резерва. При повторе или опросе через 300 секунд, а также при запуске Filter незавершённая операция закрывается технической ошибкой без повторной генерации.
2. После ограничения частоты и проверки повтора `local_model().query` кодирует вопрос. `ChatRepository.load` открывает транзакцию чтения `REPEATABLE READ`. Функция `load_snapshot` запрашивает политику, темы, результаты `retrieve`, оригиналы версий, manifest и факты активного графа. Сетевой генерации внутри транзакции нет.
3. `admit` проверяет все найденные версии, фрагменты, утверждения и фразы. В контекст генерации отбираются проверенные фрагменты назначенной темы. В `AdmissionDecision` остаются ссылки на снимок.
4. `mark_generating` фиксирует состояние в `messages`. До генерации проверяется версия политики допуска. Для DeepSeek повторная проверка в HTTPX сверяет ещё и состояние обращения и хеш контекста перед передачей транспорту. Блокировки на время сетевого ожидания нет. Переданные данные отозвать нельзя. После `check_output` метод `mark_answer` завершает только подходящее обращение. Проверка версии и запись ответа используют общую транзакцию с разделяемой блокировкой на ключе публикации политики. Смена версии завершает операцию технической ошибкой, в аудите остаются этап и обе версии. В чат возвращаются идентификатор, видимый текст и время. В истории `own_messages` отбирает строки владельца сессии.

### 3. Отказ до генерации

Например, при пустой выдаче `verified_context` сообщает `no_context`. При отключённом источнике возникает `source_disabled`. Функция `admit` преобразует ошибку происхождения в `DomainDenial`. В `ChatService.ask` обработчик передаёт маскированный вопрос и причину в `_record`. После выполнения правила B сотрудник получает нейтральный ответ. До вызова модели дело не доходит.

Сбой обязательной проверки обрабатывает `_technical`. Если политика недоступна, оригинал вопроса заменяется нейтральным текстом. Техническая ошибка отличается от предметного отказа и не разрешает обход проверки.

### 4. Правило A. Запрещённое выражение

После проверки происхождения и графа `admit` вызывает `find_phrase` для полных текстов версий, объединённого контекста и выбранных фрагментов. Проверка оригинала учитывает фразу даже на границе фрагментов. Для первого текста с совпадениями выбирается самая длинная фраза после NFC и `casefold`, затем учитываются ранняя позиция и порядок правил. Функция `make_safe_excerpt` берёт до 24 символов исходного текста с каждой стороны совпадения и маскирует чувствительные маркеры. В `DomainDenial` передаются причина `danger_phrase`, тема и маскированные сведения. Уровень определяется при регистрации отказа.

### 5. Правило B. Атомарная регистрация

`ChatService._record` создаёт `RefusalRecord`. В `ChatRepository.record_refusal` при необходимости сначала применяется правило C. Затем [build_card](../src/filter/domain/card.py) собирает карточку. Внутри одной транзакции `_write` сохраняет сообщение или завершает соответствующее состояние `generating`, а `_insert_event` записывает `security_events` с хешем и связанную задачу `outbox` в состоянии `pending`. Ошибка отменяет всю группу записей. Сотрудник не ждёт HTTP-подтверждения Registry.

### 6. Правило C. Накопление серии

При `danger_phrase` или `transfer_sensitive` репозиторий берёт блокировку по пользователю и теме. После захвата он читает часы БД. `_window_count` учитывает события `danger_phrase`, `topic_burst`, `transfer_sensitive` и `transfer_burst` с уровнем за интервал `(now − T, now]`. Значения N и T поступают из политики снимка.

`level_for_count(count + 1, N)` учитывает текущий отказ. До порога получается L3. Начиная с порога — L4 и причина `topic_burst` или `transfer_burst` в зависимости от этапа. При N = 3 два подходящих прошлых события и текущее дают L4. `_prior_events` выбирает ограниченную предысторию для карточки. Усечение карточки не уменьшает счётчик. Результат записывается по правилу B до освобождения блокировки.

### 7. Доставка в Registry

`Worker.run_once` восстанавливает просроченные захваты через `recover_expired`, затем `process_one` получает одну задачу через `claim_next`. В `outbox` сохраняются срок, токен и счётчики. `send` читает карточку и открывает запись `delivery_attempts`. Функция `envelope_for` вызывает `build_envelope`. Клиент отправляет конверт на `POST /db/v1/cards`.

В [src/registry/app.py](../src/registry/app.py) обработчик `accept` проверяет право записи через `_authorize`. `RegistryRepository.accept` сверяет хеш, сохраняет `cards` и `deliveries` либо подтверждает согласованный повтор. Клиент `_verify` проверяет подтверждение. Затем `finish_attempt` через `_delivered` или `_fail` обновляет задачу с учётом токена. Временная ошибка допускает повтор, постоянная или исчерпание попыток требуют вмешательства оператора.

### 8. Просмотр инцидента специалистом

`GET /journal` → [routes_journal.journal_page](../src/filter/api/routes_journal.py) → [JournalRepository.events](../src/filter/repositories/journal.py). Фильтры и смещение определяют страницу в [journal.html](../ui/templates/journal.html). Переход на `/journal/{event_id}` вызывает `event_page → _detail → event_detail`. Шаблон [event.html](../ui/templates/event.html) получает карточку, попытки из `calls` и время последнего осмотра.

Отдельная кнопка вызывает `inspect_delivery`. Проверяются роль специалиста, Origin и CSRF. Метод `record_inspection` повторно проверяет активную роль в SQL и добавляет `delivery.inspect` в `audit_events`. Это отметка осмотра, без повторной отправки события.

### 9. Проверка целостности специалистом

`event_detail` пересчитывает SHA-256 канонической карточки Filter. В `event.html` видны результат сравнения и история действий из `audit_events`. Просмотр не создаёт отметку осмотра.

### 10. Мониторинг

`GET /monitor` → [routes_journal.monitor_page](../src/filter/api/routes_journal.py) → [проверки компонентов](../src/filter/services/monitoring.py) и [сводка доставки](../src/filter/repositories/delivery.py).


### 11. Векторизация и индексация

`reindex-documents` → `cmd_vectors → reindex` для действующих доверенных версий. Общий этап подготовки — [prepare_index](../src/filter/services/vector_search.py). По координатам `E5.offsets` функция [spans](../src/filter/domain/chunking.py) строит перекрывающиеся участки. `E5.passages` кодирует пакеты с префиксом `passage:`. Для вопроса используется `query:` той же ревизии.

После вычислений `vectors.replace` проверяет оригинал, рассчитывает хеши и идентификаторы фрагментов, записывает `document_chunks` с координатами и векторами размерности 384. Замена выполняется транзакционно. Штатный запуск удаляет прежние фрагменты черновиков. Диагностический индекс черновика останавливает допуск при попадании в выдачу.

Лимит `TOP_K=3` задан в `domain/limits.py`. В `repositories/vectors.py` порог равен 0,80. Если лидер ниже 0,83 и отрыв от другой версии меньше 0,01, выдача считается неоднозначной. Контрольные примеры перефразировок и посторонних вопросов приведены в `tests/integration/test_vectors.py`, проверка демонстрационного корпуса — в `tests/integration/test_demo41.py`. Значения сохранены без новой калибровки.

### 12. Внешняя генерация DeepSeek

В режиме `deepseek` функция `build_core` выбирает `DeepSeekModel`. После допуска и фиксации `generating` метод `generate` вызывает `demo_payload`. Проверяются демонстрационный режим, признаки чувствительных данных, связь частей с версиями и разрешённые хеши. При запрете сетевого запроса нет. Сервис регистрирует техническое событие со ссылкой `external_transfer_denied` и возвращает отказ.

При разрешении HTTPX передаёт фиксированное задание и разрешённый контекст. Сырой вопрос сотрудника не передаётся. Адаптер проверяет статус, единственность и завершённость ответа. Сервис применяет `check_output`. При блокировке сохраняется событие `output_blocked`, отклонённый текст сотруднику не выдаётся. Только успешный результат проходит `mark_answer`. Проверка фраз и маркеров не доказывает истинность каждого предложения.

## Где проверить сценарии

Путь к файлу в каждой строке начинается с указанного каталога. У всех перечисленных тестов расширение `.py`.

| Каталог | Файлы и предмет проверки |
|---|---|
| `tests/` | `conftest` — подключения, подготовка тестовых баз и общие фикстуры |
| `tests/unit/` | `conftest` — доменные данные, `test_auth` — аутентификация, `test_cli` — интерфейс команд, `test_make_certs` — сертификаты |
| `tests/unit/` | `test_admission` — допуск, `test_manifest` — происхождение, `test_knowledge` — граф, `test_matcher` — фразы и маскирование, `test_policy` — политика, `test_rules` — уровни и причины |
| `tests/unit/` | `test_e5` — векторы и границы фрагментов |
| `tests/unit/` | `test_canonical` — канонизация и хеш, `test_card` — карточка, `test_delivery` — обработка подтверждений |
| `tests/integration/` | `test_chat_repository` — транзакции и серии, `test_grants` — права SQL, `test_worker` — доставка и восстановление, `test_deepseek_chat` — запрет генерации до фиксации допуска |
| `tests/integration/` | `test_vectors` — индекс и поиск, `test_vector_security` — подмена кандидатов, `test_demo41` и `test_demo41_negative` — публикация, индексация и нарушения в корпусе |
| `tests/system/` | `test_http_flow` — работа через HTTP и роли, `test_registry` — приём, повтор и конфликт карточек |

Для показа на защите удобно открыть рядом [тест накопления серии](../tests/integration/test_chat_repository.py), [запись отказа](../src/filter/repositories/turns.py) и [связанные таблицы](../sql/filter/0004_events.sql). В этих трёх файлах видны исходные условия, принятое решение и его сохранение.

### Границы хранения состояния

Окна входа и чата используют монотонное время, до 4096 ключей каждое. При заполнении новый ключ получает 429 до освобождения места. Активные счётчики не вытесняются. Счётчики относятся к одному процессу и обнуляются при перезапуске. Ключи обращений и история остаются в PostgreSQL.

Браузер ждёт 15 секунд для обычных операций и 120 секунд для генерации с поиском E5. Тайм-аут прекращает ожидание в браузере. Сервер может закончить работу позже. Сверка выполняется только чтением по ключу. История отображает маскированный вопрос владельца.

В [transfer41.json](../fixtures/transfer41.json) хранятся 40 разрешений и фиксированные задания. Для изменения списка требуется проверка состава и обновление доверенного хеша в [external_transfer.py](../src/filter/domain/external_transfer.py). Неизвестный документ, повреждение файла или несовпадение хеша блокируют внешнюю передачу.
