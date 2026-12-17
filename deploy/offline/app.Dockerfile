FROM vr-python:312 AS deps
COPY build/wheels /wheels
COPY source/requirements-runtime.lock /
RUN pip install --no-index --find-links=/wheels --no-deps --only-binary=:all: --target /packages -r /requirements-runtime.lock \
 && PYTHONPATH=/packages pip check
FROM vr-wolf:312
COPY --from=deps /packages /usr/lib/python3.12/site-packages
RUN python -I -c "import ssl, fastapi, httpx, psycopg, pydantic, rdflib, argon2, yaml"
COPY source/requirements-runtime.lock source/pyproject.toml source/README.md ./
COPY source/src ./src
COPY source/ui ./ui
COPY source/sql ./sql
COPY source/fixtures ./fixtures
COPY source/scripts ./scripts
ENV ASTRA_OFFLINE=1
USER 10001:10001
EXPOSE 8443
CMD ["python","-m","uvicorn","src.filter.api.app:create_app","--factory","--host","0.0.0.0","--port","8443"]
