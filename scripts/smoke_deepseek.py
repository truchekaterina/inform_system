"""Явная платная проверка через запущенный Filter, с обычными RBAC, CSRF и допуском."""
import argparse
import ssl
import sys
from getpass import getpass

import httpx
from src.common.config import Settings
from src.filter.repositories.turns import DEFAULT_VISIBLE, NO_CONTEXT


def main() -> int:
    """Запускает явно разрешённую проверку через Filter. Внешняя генерация может быть платной."""
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--paid", action="store_true", required=True,
                        help="разрешить один платный запрос к DeepSeek")
    parser.parse_args()
    settings = Settings.from_env()
    if settings.model_type != "deepseek" or not sys.stdin.isatty():
        sys.exit("Требуются MODEL_TYPE=deepseek и интерактивный терминал Filter.")
    tls = ssl.create_default_context(cafile=settings.ca_file)
    with httpx.Client(base_url="https://filter:8443/api/v1/", verify=tls, trust_env=False,
                      timeout=settings.deepseek_timeout_seconds + 60,
                      headers={"Origin": settings.app_origin}) as client:
        login = client.post("auth/login", json={"login": "employee",
                                                "password": getpass("Пароль employee: ")})
        login.raise_for_status()
        client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
        try:
            reply = client.post("chat/messages", json={"question": "Какой срок оформления пропуска?"})
            reply.raise_for_status()
            text = reply.json()["visible_text"]
            if not isinstance(text, str) or not text.strip() or text.strip() in (DEFAULT_VISIBLE, NO_CONTEXT):
                sys.exit("Filter не выдал ответ.")
        finally:
            client.post("auth/logout").raise_for_status()
    print("DeepSeek: ответ получен и прошёл выходной контроль Filter.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
        sys.exit("Проверка не завершена. Проверьте конфигурацию Filter и вход сотрудника.")
