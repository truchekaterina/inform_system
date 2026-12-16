"""Run in the offline app image with --network none and swap disabled."""
import resource
import subprocess
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

from src.filter.adapters import qwen

CGROUP = Path("/sys/fs/cgroup")


def read(name):
    return (CGROUP / name).read_text().strip()


def main():
    if read("memory.swap.max") != "0":
        raise RuntimeError("Для испытания отключите swap контейнера")
    start = monotonic()
    qwen.QwenModel()
    print(f"Проверка SHA-256: {monotonic() - start:.3f} с")
    for value, expected in (("три", "3"), ("восемь", "8")):
        text = f"Срок выдачи пропуска составляет {value} дня." if expected == "3" else (
            f"Срок выдачи пропуска составляет {value} дней.")
        decision = SimpleNamespace(context_text=text, context_hash=qwen.context_digest(text.encode()),
                                   question="Сколько дней нужно для выдачи пропуска?", has_sensitive_markers=False)
        start = monotonic()
        result = subprocess.run(["/usr/local/bin/vr-generate"], input=qwen.prompt(decision),
                                capture_output=True, env={}, check=True, timeout=60)
        answer = result.stdout.decode().strip()
        print(f"{monotonic() - start:.3f} с, {answer}")
        for line in result.stderr.decode(errors="replace").splitlines():
            if "load time ms" in line or "model params" in line:
                print(line)
        if value not in answer.lower() and expected not in answer:
            raise RuntimeError("Проверьте соответствие ответа документу")
    print("RSS KiB", resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
    for name in ("memory.max", "memory.peak", "memory.swap.max", "memory.swap.current", "memory.events"):
        print(name, read(name))


if __name__ == "__main__":
    main()
