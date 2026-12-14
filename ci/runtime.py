"""Штатный контейнер CLI после индексации. Работает без pytest и внешней генерации."""
import os
from importlib.util import find_spec

import psycopg
from src.filter.adapters.document_text import read_upload
from src.filter.adapters.e5 import DIMENSIONS, local_model, validate
from src.filter.domain.external_transfer import DEMO_CORPUS
from src.filter.repositories.vectors import nearest

from pdf_fixture import pdf

if not __debug__ or os.getuid() != 10001:
    raise SystemExit("Нужен штатный непривилегированный процесс")
assert all(find_spec(name) is None for name in
           ("pytest", "pytest_cov", "coverage", "pluggy", "iniconfig", "playwright"))
assert len(DEMO_CORPUS) == 40
assert read_upload("guide.pdf", pdf()).strip() == "Policy"
print("PDF успешно обработан в отдельном процессе")
# validate проверяет размерность, конечность всех координат и норму вектора.
vector = validate(local_model().query("Какой срок оформления пропуска?"))
print("E5, число координат", len(vector))
with psycopg.connect(os.environ["DATABASE_URL_OPERATOR"]) as conn:
    assert conn.pgconn.ssl_in_use and 150000 <= conn.info.server_version < 160000
    version, = conn.execute("SELECT extversion FROM pg_extension WHERE extname='vector'").fetchone()
    assert version == "0.8.7"
    # Индекс записан штатной командой reindex-documents. Читаем именно её результат.
    size, = conn.execute("SELECT min(vector_dims(embedding)) FROM document_chunks").fetchone()
    assert size == DIMENSIONS and nearest(conn, vector, 0.8)
    print("PostgreSQL 15, TLS и поиск pgvector", version)
