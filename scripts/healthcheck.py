"""Проверка готовности сервиса для healthcheck контейнера."""
from __future__ import annotations

import ssl
import sys
import urllib.error
import urllib.request

TIMEOUT = 5


def main(argv: list[str]) -> int:
    """Проверяет HTTPS-адрес готовности и сообщает результат Docker кодом завершения."""
    if len(argv) < 2:
        print("usage: healthcheck.py URL [CA_FILE]")
        return 2
    url = argv[1]
    if not url.lower().startswith("https://"):
        # Проверка TLS обязательна (ТЗ §11): http:// и file:// не поддерживаются.
        print("usage: healthcheck.py требует https:// URL")
        return 2
    ca_file = argv[2] if len(argv) > 2 else None
    context = ssl.create_default_context(cafile=ca_file) if ca_file else ssl.create_default_context()
    request = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(  # nosec B310
                request, timeout=TIMEOUT, context=context) as response:
            body = response.read(200).decode("utf-8", "replace")
            print(response.status, body)
            return 0 if response.status == 200 else 1
    except urllib.error.HTTPError as exc:
        print("http_error", exc.code)
        return 1
    except Exception as exc:  # noqa: BLE001 - healthcheck сообщает только код
        print("unavailable", exc.__class__.__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
