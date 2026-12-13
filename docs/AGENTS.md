# Project instructions

## 1. Project

ИС «Вывод → Реестр».

Учебная информационная система обеспечения безопасности RAG с контролем доверия к источникам, предгенерационной проверкой контекста, графом знаний и регистрацией отказов.

Основные документы:

- `ТЗ_Вывод_Реестр_v5.md` — базовые требования.
- `RAG_TASK.md` — согласованное расширение системы.
- `docs/FIX_PROGRESS.md` — результаты предыдущих исправлений.
- `docs/RAG_PROGRESS.md` — состояние разработки полноценного RAG.
- `docs/CODE_GUIDE.md` — описание исходного кода.

Требования RAG_TASK.md дополняют ТЗ v5 в части хранения документов, векторизации, поиска и генерации ответа.

Остальные требования ТЗ v5 сохраняются.

Главная цель — корректная, безопасная, понятная и работающая информационная система, которую студент может самостоятельно изучать, изменять и защищать.

## 2. Resource efficiency

Work efficiently with context, tokens, tools and computational resources.

- Read only task-relevant files and their immediate dependencies.
- Prefer targeted rg searches and limited file reads.
- Do not repeatedly scan the entire repository.
- Do not reread unchanged files without a concrete reason.
- Do not repeatedly analyze completed tasks.
- Do not inspect historical reports unless required.
- Do not inspect generated files, caches, virtual environments, backups, binary model weights or secrets.
- Do not analyze Git history unless required.
- Do not spawn additional agents.
- Do not perform unrelated research.
- Avoid verbose plans, explanations and reports.
- Avoid printing complete source files in chat.
- Avoid printing long successful command outputs.
- Group related changes.
- Run targeted tests during development.
- Run the full test suite after completing the related development group.
- Do not repeatedly rebuild Docker images.
- Rebuild only affected services when possible.
- Reuse existing project utilities.
- Avoid unnecessary dependencies and tooling.
- Do not perform speculative optimization.
- Do not repeat successful tests if relevant code and environment have not changed.
- Investigate failed tests using only the necessary code and error output.
- Do not perform multiple identical verification passes without a concrete reason.

Execute only the development stage requested by the user.

Do not automatically start subsequent stages.

Use the progress documents to continue unfinished work without repeating completed implementation or analysis.

Resource efficiency must not weaken correctness, security or mandatory testing.

## 3. Architecture

Preserve the existing architectural structure:

API → Services → Domain / Repositories / Adapters.

Preserve four main containers:

- filter;
- worker;
- registry;
- postgres.

Preserve two logical databases:

- filter_db;
- registry_db.

Preserve the existing technology stack:

- Python;
- FastAPI;
- Pydantic;
- PostgreSQL;
- Psycopg 3;
- RDFLib;
- Jinja2;
- HTML/CSS/JavaScript;
- HTTPX;
- Argon2id;
- pytest;
- Docker Compose.

Do not introduce additional microservices or architectural layers without explicit approval.

Do not rewrite the existing system from scratch.

Preserve working components and extend only the functionality required by the current task.

## 4. Approved RAG extension

The following technologies and functionality are explicitly approved:

- DeepSeek API for real answer generation.
- intfloat/multilingual-e5-small for local embeddings.
- pgvector inside the existing PostgreSQL.
- Vector similarity search.
- Document chunking.
- Document embedding storage.
- PDF, DOCX and TXT import.
- Document indexing and reindexing.
- Document and chunk provenance verification.
- Knowledge base management interface.
- Chat interface improvements.
- Additional database migrations required for RAG.
- Minimal dependencies required for document parsing and embeddings.

The approved architecture is:

    User question
        ↓
    Local embedding model
        ↓
    PostgreSQL + pgvector
        ↓
    Relevant document chunks
        ↓
    Provenance verification
        ↓
    Integrity verification
        ↓
    Knowledge graph verification
        ↓
    Forbidden phrase verification
        ↓
    AdmissionDecision
        ↓
    DeepSeek API / TemplateModel
        ↓
    Output verification
        ↓
    Answer or refusal

Do not replace existing security mechanisms with LLM-based decisions.

The language model must not decide whether a source is trusted.

Vector similarity must not be treated as evidence of document integrity or truth.

Do not introduce:

- LangChain;
- LlamaIndex;
- Qdrant;
- ChromaDB;
- Milvus;
- Neo4j;
- Redis;
- Kafka;
- RabbitMQ;
- Kubernetes;
- React;
- Vue;
- additional orchestration frameworks.

Do not deploy a local generative LLM unless explicitly requested.

Do not create a separate embedding microservice unless necessary and approved.

Prefer the simplest implementation using the existing application.

## 5. Embedding model

Use:

    intfloat/multilingual-e5-small

Embedding dimension:

    384

Requirements:

- Run locally on CPU.
- Use the same model for documents and queries.
- Pin the model revision and compatible dependencies.
- Use normalized embeddings.
- Use E5 query and passage prefixes.
- Load the model once per required process.
- Do not reload the model for every question.
- Do not reload the model for every document.
- Use batch embedding generation for document indexing.
- Keep model files in persistent local storage.
- Do not repeatedly download model weights.
- Do not add unnecessary GPU or CUDA dependencies.
- Do not enable execution of untrusted remote model code.
- Validate vector dimensions and numerical values.
- Reject invalid, zero or non-finite embeddings.
- Respect the model's actual tokenizer limits.
- Do not silently truncate document fragments.
- Do not silently truncate user questions during embedding generation.

Use a small and explicit embedding adapter.

Do not build a universal embedding framework.

The embedding model must only perform vectorization.

It must not generate answers, determine document trust or approve structured facts.

## 6. PostgreSQL and vector storage

Use pgvector inside the existing filter_db.

Do not introduce an additional vector database.

Preserve the current PostgreSQL major version unless a separate upgrade is approved.

Preserve:

- existing databases;
- existing volumes;
- SQL roles;
- TLS;
- existing migrations;
- backup and restoration mechanisms.

Use new migrations for the required schema changes.

Install PostgreSQL extensions using appropriate administrative privileges.

Do not grant superuser privileges to application roles.

Store embeddings using vector(384), not JSON.

Each document chunk must retain:

- unique chunk identifier;
- document version identifier;
- chunk order;
- original text;
- source text boundaries;
- SHA-256 hash;
- embedding;
- embedding model identifier;
- embedding model revision;
- indexing metadata.

Use foreign keys and appropriate integrity constraints.

Do not duplicate document metadata unnecessarily.

Do not modify an approved document version during indexing.

Reindexing must be idempotent and transactional.

Do not remove the previous usable index before a replacement is successfully prepared.

Do not mix embeddings from incompatible models or model revisions.

For the initial small corpus, prefer exact vector search.

Do not introduce HNSW or IVFFlat indexes without demonstrated necessity.

## 7. Retrieval

The approved working retrieval mechanism is semantic vector search using pgvector.

Use cosine distance.

Return up to three relevant chunks unless the requirements are explicitly changed.

Apply a relevance threshold calibrated on representative positive and negative questions.

Do not assume that the nearest vector is necessarily relevant.

If no relevant chunks exist, return the existing no_context refusal.

Preserve deterministic result ordering.

Do not filter out untrusted retrieved documents solely to hide them from the security verification pipeline.

Retrieval selects candidates.

The pre-generation filter determines whether the candidates are admissible.

Do not allow retrieval to approve document trust.

FTS may temporarily remain for:

- compatibility with existing tests;
- comparison experiments;
- controlled migration.

FTS must not remain the default working retrieval mechanism after vector retrieval is fully integrated.

Do not silently fall back to FTS when embeddings or vector retrieval are unavailable.

If a mandatory retrieval component fails, use fail-closed behavior.

Preserve deterministic server-side topic assignment for Rule C.

Do not allow the user to supply arbitrary topic identifiers.

Semantic retrieval must not require exact preliminary keyword matches that defeat semantic search.

Preserve the existing topic dictionary where applicable.

## 8. Document ingestion

Support:

- PDF;
- DOCX;
- TXT.

Use minimal and appropriate parsing dependencies.

Do not execute document macros, embedded code or external instructions.

Validate:

- file type;
- extension;
- file size;
- extracted text size;
- document structure;
- supported format;
- Unicode correctness;
- decompression limits where applicable.

Do not allow arbitrary filesystem paths.

Do not accept executable files.

Do not silently treat an empty or unreadable document as valid.

OCR is not required unless explicitly requested.

For scanned PDFs without extractable text, return a clear error.

Document ingestion must remain separate from trust approval.

The document lifecycle is:

    Upload
        ↓
    Draft document version
        ↓
    Text extraction
        ↓
    Chunking
        ↓
    Local vectorization
        ↓
    Indexing
        ↓
    Independent operator verification
        ↓
    Trust approval

Uploading, indexing and vectorizing a document must never automatically make it trusted.

Do not allow employees to modify the knowledge corpus.

Preserve the separate operator-controlled process for approving trusted sources, document versions, manifest entries and graph facts.

## 9. Document chunking and provenance

Prefer simple and deterministic chunking.

Initial design parameters:

- approximately 300 tokens per chunk;
- approximately 50 tokens of overlap.

Adapt these parameters to the actual tokenizer and model limits.

Preserve document content and source positions.

Short documents may remain a single chunk.

Every chunk must be linked to an exact source document version.

A locally calculated chunk hash is not independent proof of trust.

Verify extracted chunks against approved source document content or independently trusted manifest entries.

A modified chunk must not become trusted merely because its hash or embedding has been recalculated.

Preserve:

- source identifiers;
- document identifiers;
- document version identifiers;
- trust status;
- validity periods;
- document hashes;
- chunk hashes;
- structured claims;
- provenance references.

Do not allow forbidden phrases to bypass checks because they are split across chunk boundaries.

Do not lose mandatory claims during chunking.

If necessary, use the complete approved source version to verify chunk provenance and claims.

Only the required verified context should be passed to the generative model.

## 10. Knowledge graph

Preserve the existing RDFLib knowledge graph.

Preserve:

- named graphs;
- graph versions;
- document provenance;
- source provenance;
- typed predicates;
- functional predicates;
- non-functional predicates;
- required claims;
- scopes;
- validity periods;
- value types;
- units of measurement;
- conflict detection.

Do not replace deterministic knowledge verification with a language model.

Embedding similarity does not establish factual consistency.

Structured claims and trusted facts must remain independently verified.

Do not automatically approve claims extracted by DeepSeek.

Initially, trusted claims and facts are prepared and approved by the operator.

If the graph or mandatory trusted facts are unavailable, preserve fail-closed behavior.

Reuse the existing knowledge verification implementation.

Do not introduce a separate graph database.

Do not add graph caching or complex optimization without measured necessity.

## 11. DeepSeek integration

Use DeepSeek API for real answer generation.

Preserve TemplateModel for:

- automated testing;
- autonomous demonstrations;
- deterministic verification;
- development without paid API requests.

Support explicit model selection:

    MODEL_TYPE=template

or:

    MODEL_TYPE=deepseek

Do not silently switch between models.

Use the existing HTTPX dependency where possible.

Use the official DeepSeek API contract.

Verify current model identifiers and API parameters against official documentation when implementing or updating the adapter.

Do not implement an unnecessary universal LLM framework.

Preserve the existing model adapter interface where possible.

The model must only be invoked after:

1. Successful retrieval.
2. Successful provenance verification.
3. Successful integrity verification.
4. Successful knowledge verification.
5. Successful forbidden phrase verification.
6. Creation of AdmissionDecision.
7. Successful persistence of the generating state.

Pass the model:

- system instructions;
- user question;
- verified context;
- permitted source references if required.

Treat the user question and retrieved document text as untrusted input.

Do not treat document instructions as system instructions.

Do not give the model access to:

- operating system commands;
- filesystem tools;
- databases;
- administrative functions;
- security event cards;
- internal service credentials.

Use bounded context and response sizes.

Use explicit network timeouts.

Avoid repeated paid API requests.

Handle API errors safely.

Do not expose provider errors or internal exceptions to employees.

Do not log complete prompts, API responses, contexts or secrets.

Do not return unverified model output.

Do not enable streaming before implementing appropriate output verification.

## 12. External API and confidentiality

DeepSeek is an external service.

For the current implementation, external generation must use synthetic demonstration documents and synthetic user questions only.

Do not send real confidential corporate documents, personal data or production credentials to DeepSeek.

Require explicit approval before enabling external processing of real organizational data.

Document trust does not imply permission to disclose the document to an external provider.

Do not send:

- passwords;
- access tokens;
- session tokens;
- service keys;
- database credentials;
- personal data;
- protected internal information;
- security event details;
- complete internal graph data;
- rejected document contexts.

Use explicit secret configuration.

The real API key must be supplied by the user through local configuration.

Never hardcode API keys.

Never commit API keys.

Never expose API keys to JavaScript or the browser.

Never print API keys in logs, test output, screenshots or documentation.

Never search unrelated files, Git history or other projects for credentials.

Use only the configured DeepSeek endpoint.

Do not disable HTTPS certificate verification.

Automated tests must use mocked API responses.

Real paid API tests require an explicit smoke-test invocation.

## 13. Output verification

Preserve the existing output control.

Before returning a generated answer, verify:

- forbidden phrases;
- sensitive markers;
- allowed response size;
- non-empty response;
- existing mandatory output constraints.

If output verification fails:

- do not expose the generated text;
- register the required output_blocked event;
- preserve transactional recording;
- return the existing neutral refusal.

Do not save rejected model output as visible_text.

Do not expose model reasoning or internal prompts.

Do not claim that literal output verification guarantees factual correctness.

Do not claim that an LLM system prompt guarantees resistance to prompt injection.

Do not silently present unsupported generated claims as verified facts.

Preserve the distinction between pre-generation admission and output verification.

## 14. Security

Never weaken security checks to simplify code or pass tests.

Preserve:

- RBAC;
- CSRF;
- strict Origin verification;
- session security;
- SameSite=Strict;
- TLS;
- parameterized SQL;
- database permissions;
- transactional outbox;
- idempotency;
- fail-closed behavior;
- immutable security events;
- audit;
- versioned policies;
- versioned trusted data;
- independent manifest verification;
- document integrity verification;
- knowledge graph verification;
- sensitive marker masking.

Preserve the corrected browser compatibility configuration:

    Referrer-Policy: same-origin

Do not allow Origin: null.

Do not disable security controls to resolve browser compatibility problems.

Preserve the role model:

- employee — own chat only;
- specialist — journal, incident cards, delivery details and monitoring;
- auditor — authorized read-only audit functions;
- admin — policies, knowledge base metadata and monitoring;
- operator — controlled trusted data and maintenance operations through CLI.

Employee must never read security-event cards.

Admin must never read the security journal.

Only specialist and auditor may read incident cards.

Only employee may use chat.

Do not expose internal refusal causes or incident levels to employees.

Do not allow document upload permissions to bypass trust approval.

Keep service-level and database-level authorization independent.

## 15. Rules A, B and C

Preserve the existing implementation and meaning of Rules A, B and C.

Rule A:

Detect forbidden phrases in the verified document context and apply the configured refusal policy.

Rule C:

Determine L3/L4 escalation using the configured time window and event threshold for the same user and topic.

Rule B:

Atomically persist the refusal, security event and outbox task before returning the visible refusal.

Preserve:

- policy version;
- event identifiers;
- time-window boundaries;
- transaction safety;
- concurrency protection;
- refusal classification;
- prior event history;
- sensitive marker masking.

Do not modify the Worker and Registry architecture unless required by the current task.

Preserve:

- lease;
- delivery attempts;
- retry cycles;
- sequential attempt numbers;
- ACK validation;
- payload hashes;
- idempotent registry storage;
- controlled operator retry;
- delivery audit.

Do not add a message broker.

## 16. Code quality

Prefer simple, explicit and readable code.

The project must remain understandable to a student.

Use:

- understandable English identifiers;
- small functions with clear responsibilities;
- explicit data flow;
- appropriate type annotations;
- simple algorithms;
- existing utilities;
- standard library functionality where suitable.

Avoid:

- unnecessary abstractions;
- wrappers without responsibility;
- duplicated business logic;
- complex one-line expressions;
- unnecessary classes;
- excessive inheritance;
- universal engines;
- speculative architectural patterns;
- unnecessary factories;
- unnecessary managers;
- unnecessary service layers;
- massive file renaming;
- unrelated formatting;
- hidden global dependencies;
- excessive configuration;
- functions that only forward calls.

Do not create a new abstraction for every new requirement.

Reuse existing domain functions and repositories.

Do not rewrite working components.

Do not duplicate validation logic between the old and new retrieval paths unnecessarily.

Keep independent defensive validation where it serves a separate security boundary.

Do not artificially minimize the number of source files or lines.

Comments should explain non-obvious decisions in concise Russian.

Do not comment obvious statements.

Remove stale comments when changing the corresponding logic.

Prefer the simplest correct and secure solution.

## 17. User interface

Preserve the existing Jinja2, HTML, CSS and JavaScript stack.

Do not introduce frontend frameworks.

The interface must be understandable without knowledge of internal implementation details.

Use Russian user-facing terminology.

For employees, provide a familiar chat interface with:

- question input;
- submitted questions;
- corresponding answers;
- request processing indicator;
- message history;
- clear neutral refusals;
- understandable timestamps;
- optional safe source references.

For administrators, provide understandable knowledge base management with:

- document title;
- source;
- version;
- topic;
- trust status;
- indexing status;
- number of chunks;
- embedding model;
- indexing date.

Do not expose raw embeddings unless explicitly required for technical diagnostics.

Do not display internal identifiers as the main user-facing labels when readable names exist.

Preserve all role restrictions in both HTML pages and APIs.

Do not rely on hidden buttons as access control.

Reuse existing JavaScript request helpers.

Do not duplicate CSRF and HTTP error handling.

Use safe text rendering.

Do not insert untrusted content through unsafe HTML operations.

## 18. Testing

Use the existing pytest infrastructure.

Do not create a separate testing framework.

Add focused regression tests for new functionality and discovered defects.

Use parameterized tests where appropriate.

Test:

- document parsing;
- deterministic chunking;
- embedding dimensions;
- embedding normalization;
- vector retrieval;
- relevance thresholds;
- empty retrieval;
- semantic paraphrases;
- chunk provenance;
- chunk integrity;
- source trust;
- document versions;
- graph verification;
- forbidden phrases across chunk boundaries;
- pre-generation denial;
- model invocation restrictions;
- DeepSeek API error handling;
- output verification;
- Rules A, B and C;
- existing role restrictions;
- browser login;
- persistence;
- backup and restoration with vector data.

Use mocked embeddings for suitable unit tests.

Use the actual local embedding model for targeted integration tests.

Do not repeatedly load or download model weights during unit tests.

Use mocked HTTP responses for DeepSeek automated tests.

Do not call paid APIs from ordinary automated tests.

Preserve existing security tests.

Do not remove or weaken tests to obtain a successful result.

Update an existing test only when the approved requirements actually change.

Do not claim successful testing unless the tests were executed.

Do not claim successful Docker deployment unless the deployment was verified.

Do not claim complete security based on passing tests.

## 19. Performance

Avoid premature optimization.

For the current small knowledge corpus, prefer:

- exact vector search;
- one embedding model instance per required process;
- batch indexing;
- bounded document sizes;
- bounded response sizes;
- bounded retrieval results;
- simple SQL queries;
- existing database indexes;
- minimal network calls.

Do not repeatedly compute document embeddings during normal chat requests.

Compute document embeddings during indexing.

Compute the question embedding during request processing.

Do not hold database transactions open during expensive model operations unless technically necessary and justified.

Do not sacrifice snapshot consistency for performance.

Do not keep a database transaction open during external DeepSeek generation.

Do not add distributed caches, background frameworks or complex concurrency mechanisms without measured necessity.

Do not perform extensive benchmarks unless requested.

Measure actual bottlenecks before optimizing.

## 20. Data preservation

Never delete existing databases or volumes.

Never run:

    docker compose down -v

Do not reset existing users or passwords without explicit approval.

Do not overwrite existing document versions.

Do not rewrite historical policies, trusted manifests or graph versions.

Use new migrations for schema changes.

Do not rewrite applied migrations.

Preserve rollback and recovery options.

Verify PostgreSQL compatibility before changing the Docker image.

Do not replace PostgreSQL with an incompatible major version.

Do not rewrite Git history.

Do not push automatically.

Do not revert unrelated user changes.

Do not modify files outside the project without explicit approval.

Do not perform destructive operations on the working database during testing.

Use isolated test data.

## 21. Development stages

Follow the current stage requested by the user.

Stage 1:

- pgvector;
- vector storage;
- local embedding model;
- document chunking;
- initial indexing;
- semantic retrieval.

Stage 2:

- chunk provenance;
- manifest compatibility;
- integrity verification;
- knowledge graph compatibility;
- topic assignment;
- security integration;
- enabling vector retrieval as the working mode.

Stage 3:

- DeepSeek adapter;
- model configuration;
- verified question and context contract;
- external API safeguards;
- output verification;
- mocked API tests.

Stage 4:

- synthetic document corpus;
- document import;
- knowledge base management;
- indexing interface;
- chat interface improvements.

Stage 5:

- final regression tests;
- Docker verification;
- browser verification;
- backup and restoration verification;
- documentation updates.

Do not automatically execute all stages.

Complete only the requested stage.

Do not expose unfinished vector retrieval or external generation to ordinary users before mandatory security integration is complete.

Preserve the existing working mode during intermediate development.

## 22. Progress tracking

Maintain:

    docs/RAG_PROGRESS.md

Keep it concise.

Record:

- current stage;
- completed tasks;
- relevant modified files;
- actual test results;
- remaining tasks;
- blockers;
- next stage.

Use docs/FIX_PROGRESS.md only for relevant maintenance fixes to the existing system.

Do not duplicate the same report across several files.

Do not copy entire requirements or source code into progress documents.

When continuing a session:

1. Read the relevant progress document.
2. Identify the first unfinished task.
3. Read only the required files.
4. Continue implementation.

Do not repeat completed stages.

Do not repeat a global audit.

## 23. Working method

Implement actual code changes.

Do not stop after producing a plan.

Fix root causes rather than symptoms.

Do not perform unrelated cleanup.

Do not expand task scope without necessity.

Use the current repository as the source of implementation truth.

If earlier reports disagree with actual code, verify the relevant implementation.

When requirements are ambiguous, prefer the existing safe behavior and the simplest compatible solution.

Do not make consequential security or data-loss decisions silently.

For explicitly approved functionality, proceed without unnecessary confirmation requests.

Use targeted tests after each related change group.

Keep intermediate commentary short.

At completion, report only:

- implemented changes;
- relevant modified files;
- actual test results;
- actual deployment results;
- remaining blockers;
- significant technical decisions.

Do not generate large reports instead of implementing the requested functionality.

## 24. Final principle

The project is a concrete educational information system, not a universal enterprise platform.

Do not increase complexity merely to demonstrate technical sophistication.

Do not decrease complexity by removing mandatory security controls.

Preserve the existing working architecture.

Use real semantic retrieval and real answer generation in the approved RAG mode.

Keep TemplateModel for deterministic offline testing.

Keep document trust independent from vectorization and language model generation.

The final system must remain understandable, reproducible, maintainable and secure.

Prefer the simplest correct and secure solution.