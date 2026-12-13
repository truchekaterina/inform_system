# Как устроена система: краткий путеводитель

Документ для того, кто впервые открыл проект. Простыми словами: где логика, как
проходит вопрос, что означают правила A, B и C и что менять для настройки.

```mermaid
flowchart TD
 UI[Чат, журнал, управление] -->|HTTPS| F[Filter]
 F --> E[E5 CPU] --> D[(PostgreSQL filter_db + pgvector)]
 D --> V[Проверка manifest, SHA-256, RDFLib, правила A]
 V -->|Допуск и запись generating| G{Выбранный адаптер}
 G --> T[TemplateModel]
 G -->|Разрешённый контекст и фиксированная задача| L[DeepSeek]
 T --> O[Контроль ответа]
 L --> O
 O -->|Ответ| UI
 V -->|Отказ| B[Правила C и B]
 O -->|Блокировка| B
 B --> Q[Outbox в filter_db] --> W[Worker] -->|HTTPS| R[Registry] --> RD[(PostgreSQL registry_db)]
```

Обе базы работают в одном PostgreSQL. Отказ, событие и задача фиксируются вместе.
Точный косинусный поиск выбирает до трёх фрагментов E5 (384, порог 0,80).
Проверяются все кандидаты, в генерацию попадают проверенные части ведущей темы.
Административный каталог читает сводку 0011. Worker обновляет таблицу 0012
после успешного цикла примерно каждые 10 с. CLI работает от отдельной роли БД.

## 1. Карта кода

```text
src/filter/api/          HTTP: страницы и JSON-маршруты (/api/v1/...)
src/filter/services/     сценарий обработки вопроса (chat.py)
src/filter/domain/       предметные правила без БД и HTTP
src/filter/repositories/ SQL: снимок, сообщения, события, очередь, политика
src/filter/adapters/     E5, DeepSeek, TemplateModel и извлечение текста
src/filter/worker.py     доставка карточек в реестр
src/registry/            приём карточек (/db/v1/cards) и выгрузка
src/common/              конфигурация, БД, ошибки, контракты, middleware
ui/                      шаблоны Jinja2 и локальные CSS и JavaScript
```

Главное правило чтения: HTTP-слой ничего не решает, он только проверяет сессию, CSRF и
`Origin` и передаёт вопрос в `ChatService.ask()`.

## 2. Как проходит вопрос

`POST /api/v1/chat/messages` → `routes_chat.send_message()` → `ChatService.ask()`:

1. `RateWindow.hit()` — не больше 30 обращений в минуту на сотрудника.
2. E5 векторизует вопрос локально. `ChatRepository.load(query)` — один снимок в транзакции `REPEATABLE READ`:
   активная политика, темы, найденные документы, manifest источников, факты графа.
   Время запроса (`request_time`) фиксируется один раз в PostgreSQL.
3. `PolicySnapshot.redact(question)` — маркеры из вопроса заменяются на `[СКРЫТО]`
   до любой записи в БД.
4. `admit(request_id, snapshot)` — предгенерационная проверка (см. §3).
5. `mark_generating()` — сообщение переходит в состояние `generating`.
6. `model.generate(decision)` — ответ строится только из доверенного контекста.
7. `check_output(text, policy)` — пустой ответ → `technical_error`,
   опасная фраза или маркер → `output_blocked`.
8. `mark_answer()` — сообщение переходит в `pass`, сотруднику выдаётся текст.

Любой отказ проходит один путь: `ChatService._record()` → `ChatRepository.record_refusal()`
→ сообщение + событие ИБ + задача очереди в одной транзакции.

## 3. Правила A, B и C

**Правило A — что вообще можно показать.** Проверки идут строго по порядку
(`domain/admission.py`):

1. контекст: есть ли найденные документы (`no_context`);
2. происхождение: источник известен и активен, версия действует, хеш и утверждения
   совпадают с manifest (`source_*`);
3. знания: обязательные утверждения темы и сверка с графом (`knowledge_*`);
4. опасная фраза в тексте (`danger_phrase`) — с маскированным фрагментом;
5. выходной контроль ответа модели (`output_blocked`).

**Правило B — кто и что фиксируется.** Каждый отказ создаёт событие ИБ и задачу
доставки; чужое обращение или уже завершённое не перезаписывается
(`ON CONFLICT ... WHERE decision = 'generating'`), повтор возвращает сохранённый ответ.

**Правило C — серия.** Для пары «сотрудник + тема» считаются только события
`danger_phrase`/`topic_burst` с уровнем за окно `(t−T, t]`. Достижение порога `N`
превращает отказ в `topic_burst` уровня `L4` и добавляет до 1000 предыдущих снимков.
Подсчёт не усекается, история — усекается.

## 4. Как проверяется граф знаний

`domain/knowledge.py`:

- `build_index(facts)` строит RDF-срез: именованный граф
  `urn:graph:<graph_version>:document:<document_version_id>`, внутри — узел
  `urn:fact:<fact_id>` со свойствами `subject`, `predicate`, `scope`, `value`, `datatype`,
  `unit`, `source`, `document_version`, `graph_version`, `valid_from`, `valid_to`;
- `verify_required_claims(claims, specs, topic_id)` проверяет, что документ содержит все
  предикаты, обязательные для темы;
- `verify_claims(claims, index, specs)` сравнивает утверждение документа с доверенными
  значениями: тип и единица измерения должны совпадать строго, значение — попадать в
  диапазон `min_value`/`max_value`;
- для функционального предиката (`functional: true`) допускается ровно одно доверенное
  значение, для нефункционального — любое из набора.

Правила предикатов задаются политикой (`fixtures/policy.json`), поэтому новая тема или
новый предикат не требуют изменения кода.

## 5. Карточка отказа

`domain/card.py` собирает DTO v2: стадия, причина, уровень, вопрос, фраза, фрагмент,
ссылки на доказательства, история серии. `payload_hash` считается по каноническому JSON
(`common/canonical.py`), поэтому реестр может проверить целостность карточки.
Запрещённый ответ модели и полный опасный контекст в карточку не попадают.

## 6. Как работает Worker

`worker.run_once()` — один цикл:

1. `recover_expired()` — возвращает в очередь задачи с истёкшим lease
   (`FOR UPDATE SKIP LOCKED`), попытку закрывает как `interrupted`;
2. `process_one()` — `claim_next()` берёт одну задачу, `send()` отправляет карточку в
   реестр, `finish_attempt()` фиксирует результат.

Доставка идёт вне транзакции PostgreSQL; состояние outbox меняется только при совпадении
`lease_token` (fencing). До двух попыток на цикл. После `failed` операторский
`retry` открывает новый цикл с продолжением нумерации и записью в аудит.
Повторный `POST /db/v1/cards` с тем же `payload_hash` возвращает прежний ACK, конфликт
нагрузки — 409.

В `api/deps.py` права разделены между `employee_session` (чат), `journal_session`
(специалист и аудитор), `admin_session` и `monitoring_session`. Вход через
`/api/v1/auth/login` и HTML использует один сервис.

`repositories/snapshot.py` проверяет SHA-256 всего manifest. Для исторического
`archived` оператор сохраняет исходную запись и уточняет причину. В новой версии
manifest указывают `superseded` при замене или `revoked` при отзыве.

## 7. Где SQL

| Что | Файл |
|---|---|
| Снимок: политика, темы, поиск, manifest, факты | `repositories/snapshot.py` |
| Сообщения, события, очередь, правило C, восстановление | `repositories/turns.py` |
| Политика, источники, документы, факты, outbox | `repositories/admin.py` |
| Журнал и собственная история | `repositories/journal.py` |
| Пользователи, сессии | `repositories/accounts.py` |
| Приём карточек в реестре | `registry/repository.py` |

Схемы БД — `sql/filter/*.sql` и `sql/registry/*.sql`. Ограничения PostgreSQL дублируют
предельные значения предметной области осознанно: база защищает данные независимо от кода.

## 8. Что менять для настройки

| Задача | Где менять |
|---|---|
| Опасные фразы, маркеры, N/T | версия политики через `PUT /api/v1/rules` или `python -m src.filter.cli policy apply --file fixtures/policy.json` |
| Правила предикатов (`functional`, единица, диапазон, темы) | там же, в `predicate_specs` |
| Темы и ключевые слова | `fixtures/topics.json`, затем `python -m src.filter.cli bootstrap` |
| Документы и доверенный manifest | `fixtures/corpus.json`, затем bootstrap (или операторский импорт) |
| Включить/отключить источник | `python -m src.filter.cli sources disable hr` |
| Числовые лимиты | `src/filter/domain/limits.py` и соответствующие CHECK в `sql/` |
| Пользователи | `python -m src.filter.cli users create|password|disable` |
| Повторная доставка | `python -m src.filter.cli outbox retry --event-id <uuid>` |
| Резервная копия и проверка | `scripts/backup.ps1`, затем `scripts/restore_check.ps1` |

После изменения политики или фикстур перезапуск Filter не нужен: снимок читается на
каждый запрос, а версия политики сохраняется в сообщении и карточке.

