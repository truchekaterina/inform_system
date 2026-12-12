# Project instructions

## Project

ИС «Вывод → Реестр».

Учебная информационная система контроля безопасности RAG.

Основные требования: `ТЗ_Вывод_Реестр_v5.md`.

## Resource efficiency

- Read only task-relevant files.
- Prefer targeted rg searches and limited file reads.
- Do not repeatedly scan the repository.
- Do not read historical reports unless required.
- Do not inspect generated files, caches, virtual environments, backups or secrets.
- Do not spawn additional agents.
- Do not perform unrelated research.
- Avoid verbose plans, explanations and reports.
- Group related changes.
- Run targeted tests during development.
- Run the full test suite at the end of a related task group.
- Do not repeatedly rebuild Docker images.
- Reuse existing project utilities.
- Avoid unnecessary dependencies and tooling.
- Update docs/FIX_PROGRESS.md briefly after major task groups.

## Architecture

Preserve the existing stack:

Python, FastAPI, Pydantic, PostgreSQL, Psycopg, RDFLib, Jinja2, HTML/CSS/JS, HTTPX, pytest, Docker Compose.

Four containers:

filter, worker, registry, postgres.

Two databases:

filter_db, registry_db.

Do not introduce additional services or architectural layers.

## Code quality

Prefer simple, explicit, readable code.

Use understandable names and small functions.

Avoid:

- unnecessary abstractions;
- wrappers without responsibility;
- duplicated business logic;
- complex one-line expressions;
- unnecessary classes;
- massive file renaming;
- unrelated formatting.

Reuse existing domain functions and repositories.

Do not rewrite working components.

Comments should explain non-obvious decisions in concise Russian.

## Security

Never weaken security checks to simplify code or pass tests.

Preserve:

- RBAC;
- CSRF;
- session security;
- TLS;
- parameterized SQL;
- database permissions;
- transactional outbox;
- idempotency;
- fail-closed behavior;
- immutable security events;
- audit;
- versioned policy and trusted data.

Employee must never read security-event cards.

Admin must never read the security journal.

Only specialist and auditor may read incident cards.

Only employee may use chat.

## Data preservation

Never delete existing databases or volumes.

Never run docker compose down -v.

Use new migrations for schema changes.

Do not rewrite applied migrations.

Do not rewrite Git history.

Do not push automatically.

Do not revert unrelated user changes.

## Working method

Implement actual code changes.

Do not stop after producing a plan.

Fix root causes rather than symptoms.

Add targeted regression tests.

Report actual results only.

Prefer the simplest correct and secure solution.