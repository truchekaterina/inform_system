FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY pyproject.toml README.md ./
COPY src ./src
COPY ui ./ui
COPY sql ./sql
COPY fixtures ./fixtures
COPY scripts ./scripts

USER 10001:10001
EXPOSE 8443

CMD ["python", "-m", "uvicorn", "src.filter.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8443"]