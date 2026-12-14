# Единый образ Python для Filter, Worker, Registry и разовых команд оператора.
FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

# Закреплённая база может отставать от исправлений Debian. Обновляем пакеты до установки Python-зависимостей.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends upgrade && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Создаём отдельного пользователя, чтобы процессы приложения не работали от root.
RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

WORKDIR /app

# Слой зависимостей можно повторно использовать при правках прикладного кода.
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
# Установщик из базового образа нужен только при сборке. Приложение не меняет окружение.
RUN python -m pip check && python -m pip uninstall -y pip

# Копируем код и учебные данные. Модель E5 и секреты подключаются при запуске.
COPY pyproject.toml README.md ./
COPY src ./src
COPY ui ./ui
COPY sql ./sql
COPY fixtures ./fixtures
COPY scripts ./scripts

USER 10001:10001
# Порт по умолчанию относится к Filter. Команды, TLS и публикацию портов задаёт Compose.
EXPOSE 8443

CMD ["python", "-m", "uvicorn", "src.filter.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8443"]