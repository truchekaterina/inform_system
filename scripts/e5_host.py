"""Запуск E5 на хосте при ограниченной памяти Docker Desktop."""
import json
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

from src.filter.adapters.e5 import MODEL, REVISION
from src.filter.cli import build_parser, cmd_vectors


class HostModel:
    """Контейнер CLI обменивается данными только с родительским процессом."""

    def _request(self, method: str, data: str | list[str]) -> list:
        """Передаёт метод и данные хосту по стандартным потокам процесса."""
        print(json.dumps([MODEL, REVISION, method, data]), file=sys.__stdout__, flush=True)
        return json.loads(input())

    def offsets(self, text: str) -> list[tuple[int, int]]:
        """Получает координаты токенов для разбивки без загрузки модели в контейнер."""
        return self._request("offsets", text)

    def passages(self, texts: list[str]) -> list[list[float]]:
        """Запрашивает пакет векторов фрагментов у локального процесса."""
        return self._request("passages", texts)

    def query(self, text: str) -> list[float]:
        """Получает вектор поискового запроса через тот же канал."""
        return self._request("query", text)


def in_container() -> None:
    """Выполняет операторскую часть команды с передачей вычислений E5 на хост."""
    args = build_parser().parse_args(sys.argv[2:])
    if args.func is not cmd_vectors:
        sys.exit("Команда не поддерживается")
    with redirect_stdout(sys.stderr):
        cmd_vectors(args, HostModel())


def main() -> int:
    """Связывает контейнер с локальной моделью и проверяет совпадение её ревизии."""
    from src.filter.adapters.e5 import local_model

    if sys.argv[1:2] not in (["reindex-documents"], ["vector-search"]):
        sys.exit("python -m scripts.e5_host {reindex-documents | vector-search ВОПРОС}")
    model = local_model()
    methods = {"offsets": model.offsets, "query": model.query, "passages": model.passages}
    script = Path(__file__).resolve()
    cmd = ["docker", "compose", "run", "--rm", "--no-deps", "-T", "--entrypoint", "python",
           "cli", "-m", "scripts.e5_host", "--container", *sys.argv[1:]]
    with subprocess.Popen(cmd, cwd=script.parents[1], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf-8") as process:
        for line in process.stdout:
            name, revision, op, data = json.loads(line)
            if (name, revision) != (MODEL, REVISION):
                raise ValueError("Разные версии E5 на хосте и в CLI")
            print(json.dumps(methods[op](data)), file=process.stdin, flush=True)
        return process.wait()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--container"]:
        in_container()
    else:
        sys.exit(main())
