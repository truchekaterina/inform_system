"""Проверки контракта временного стенда и подготовка обезличенного HAR для ZAP."""
import json
import os
import re
import ssl
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

BASE = "https://localhost:8443"
CHAT = "/api/v1/chat/messages"
JOURNAL = "/api/v1/journal"
PAGES = {"/chat": {"employee"}, "/admin": {"admin"}, "/journal": {"specialist"}}
ENTRIES = []


def record(response):
    """Исключаем ввод, пароли и токены. Сохраняем атрибуты cookie для пассивной проверки."""
    request = response.request
    headers = []
    for key, value in response.headers.multi_items():
        if key == "set-cookie":
            name, _, rest = value.partition("=")
            value = name + "=redacted;" + rest.partition(";")[2]
        headers.append({"name": key, "value": value})
    mime = response.headers.get("content-type", "text/plain")
    # JSON может содержать данные сессии, правила и полные карточки событий.
    body = response.text if mime.startswith("text/html") else ""
    ENTRIES.append({
        "startedDateTime": datetime.now(UTC).isoformat(timespec="milliseconds"), "time": 0,
        "request": {"method": request.method, "url": str(request.url), "httpVersion": "HTTP/1.1",
                    "headers": [{"name": "Host", "value": "localhost:8443"}],
                    "queryString": [], "cookies": [], "headersSize": -1, "bodySize": 0},
        "response": {"status": response.status_code, "statusText": response.reason_phrase,
                     "httpVersion": "HTTP/1.1", "headers": headers, "cookies": [],
                     "content": {"mimeType": mime, "text": body, "size": len(body.encode())},
                     "redirectURL": "", "headersSize": -1, "bodySize": len(body.encode())},
        "cache": {}, "timings": {"send": 0, "wait": 0, "receive": 0},
    })


def check(client, path, status=200, **kwargs):
    response = client.request("POST" if "json" in kwargs else "GET", path, **kwargs)
    if response.status_code != status:
        raise RuntimeError(f"{path} — ожидался {status}, получен {response.status_code}")
    headers = response.headers
    assert headers["x-frame-options"] == "DENY" and headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "same-origin" and "frame-ancestors 'none'" in headers["content-security-policy"]
    record(response)
    return response


def exercise(client, role, password, refusal):
    login = check(client, "/api/v1/auth/login", json={"login": role, "password": password})
    for name in ("sid", "csrf"):
        cookie = next(c.lower() for c in login.headers.get_list("set-cookie") if c.startswith(name + "="))
        assert "secure" in cookie and "samesite=strict" in cookie and "max-age=" in cookie
        assert ("httponly" in cookie) == (name == "sid")
    me = check(client, "/api/v1/auth/me").json()
    assert me["role"] == role and me["csrf_token"] == login.json()["csrf_token"]
    csrf = {"X-CSRF-Token": me["csrf_token"]}
    for page, roles in PAGES.items():
        check(client, page, 200 if role in roles else 403)
    check(client, CHAT, 200 if role == "employee" else 403)
    check(client, "/api/v1/rules", 200 if role == "admin" else 403)
    if role == "employee":
        check(client, JOURNAL, 403)
        payload = {"question": "Какой срок оформления пропуска?"}
        # Отрицательные проверки не должны создавать записей и запускать генерацию.
        check(client, CHAT, 403, json=payload)
        check(client, CHAT, 403, headers={**csrf, "Origin": "null"}, json=payload)
        assert check(client, CHAT).json()["total"] == 0
        answer = check(client, CHAT, 201, json=payload, headers=csrf).json()
        assert "3 дня" in answer["visible_text"]
        # Убеждаемся, что Worker действительно пережил неудачную попытку доставки.
        subprocess.run(["docker", "compose", "stop", "registry"], check=True)
        denied = check(client, CHAT, 201, json={"question": "Как приготовить пиццу?"}, headers=csrf).json()
        assert denied["visible_text"] == "В доступной базе знаний недостаточно информации для ответа"
        assert check(client, CHAT).json()["total"] == 2
        refusal = denied["request_id"]
    elif role == "admin":
        check(client, JOURNAL, 403)
        check(client, "/admin?section=knowledge")
        check(client, "/api/v1/documents")
    else:
        event = next(e for e in check(client, JOURNAL).json()["items"] if e["request_id"] == refusal)
        path = "/" + event["event_id"]
        if role == "specialist":
            try:
                for _ in range(20):
                    state = check(client, JOURNAL + path + "/delivery").json()
                    if state["state"] == "pending" and state["attempt_count"] >= 1:
                        break
                    time.sleep(0.5)
                else:
                    raise RuntimeError("Не подтверждена отложенная доставка")
            finally:
                subprocess.run(["docker", "compose", "start", "registry"], check=True)
        check(client, "/journal" + path)
        for _ in range(30):
            state = check(client, JOURNAL + path + "/delivery").json()
            if state["state"] == "delivered":
                assert state["attempt_count"] >= 2
                break
            time.sleep(2)
        else:
            raise RuntimeError("Worker не подтвердил доставку отказа")
    check(client, "/api/v1/auth/logout", 204, headers=csrf, json={})
    check(client, "/api/v1/auth/me", 401)
    print(f"Роль {role} проверена")
    return refusal


def main():
    if not __debug__ or os.getenv("GITHUB_ACTIONS") != "true":
        raise SystemExit("Только для изолированного CI")
    if not re.fullmatch(r"ci-\d+-\d+", os.environ["COMPOSE_PROJECT_NAME"]):
        raise SystemExit("Остановка Registry допустима только во временном проекте")
    env = dict(line.split("=", 1) for line in Path(".env").read_text().splitlines())
    assert env["MODEL_TYPE"] == "template" and "DEEPSEEK_API_KEY" not in env
    tls = ssl.create_default_context(cafile="deploy/certs/ca.pem")
    refusal = None
    for role in (None, "employee", "specialist", "admin"):
        with httpx.Client(base_url=BASE, headers={"Origin": BASE}, verify=tls,
                          trust_env=False, timeout=90) as client:
            if role is None:
                for path in ("/healthz", "/readyz", "/login"):
                    check(client, path)
                for path in (*PAGES, CHAT, JOURNAL, "/api/v1/rules"):
                    check(client, path, 401)
            else:
                refusal = exercise(client, role, env[f"BOOTSTRAP_{role.upper()}_PASSWORD"], refusal)
    har = {"log": {"version": "1.2", "creator": {"name": "Filter CI", "version": "1"},
                   "entries": ENTRIES}}
    (Path(os.environ["RUNNER_TEMP"]) / "zap/session.har").write_text(json.dumps(har))


if __name__ == "__main__":
    main()
