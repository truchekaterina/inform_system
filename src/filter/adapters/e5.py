"""Локальная векторизация E5 для индекса и вопросов сотрудника.
Закреплённая ревизия и одинаковая нормализация делают представления
сопоставимыми. Решение о допуске остаётся за доменными проверками.
"""
import os
from hashlib import file_digest
from math import isclose, isfinite
from pathlib import Path
from threading import Lock

import httpx

DIMENSIONS = 384
MODEL = "intfloat/multilingual-e5-small"
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
ROOT = Path(__file__).resolve().parents[3] / "models" / "e5"
FILES = {
    "tokenizer.json": "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    "onnx/model.onnx": "ca456c06b3a9505ddfd9131408916dd79290368331e7d76bb621f1cba6bc8665",
}


def verify_files(*, download: bool = False) -> None:
    """Сверяет локальные файлы с закреплёнными хешами. Загрузка требует явного разрешения."""
    if download and os.getenv("ASTRA_OFFLINE") == "1":
        raise ValueError("Загрузка E5 запрещена")
    for remote, digest in FILES.items():
        path = ROOT / Path(remote).name
        if not path.exists() and download:
            ROOT.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".part")
            url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{remote}"
            with httpx.stream("GET", url, follow_redirects=True, timeout=120) as response:
                response.raise_for_status()
                with temp.open("wb") as out:
                    for block in response.iter_bytes():
                        out.write(block)
            with temp.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError("Повреждён файл E5")
            temp.replace(path)
        else:
            with path.open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError("Повреждён файл E5")


def validate(vector: list[float]) -> list[float]:
    """Отклоняет неверную размерность, нечисловые значения и нарушение единичной нормы."""
    if len(vector) != DIMENSIONS or not all(isfinite(x) for x in vector):
        raise ValueError("Некорректный вектор E5")
    if not isclose(sum(x*x for x in vector), 1, abs_tol=1e-5):
        raise ValueError("Вектор E5 не нормирован")
    return vector


class E5:
    """Локальный кодировщик на CPU. Вопросы и тексты кодируются одной моделью с разными префиксами."""
    def __init__(self) -> None:
        import onnxruntime as ort
        from tokenizers import Tokenizer

        verify_files()
        self.tokenizer = Tokenizer.from_file(str(ROOT / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        # На учебном стенде память разделяют поиск, PostgreSQL и сервисы доставки.
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.enable_cpu_mem_arena = False
        options.add_session_config_entry("session.disable_prepacking", "1")
        self.session = ort.InferenceSession(str(ROOT / "model.onnx"), sess_options=options,
                                            providers=["CPUExecutionProvider"])

    def offsets(self, text: str) -> list[tuple[int, int]]:
        """Возвращает границы токенов в исходном тексте для воспроизводимой разбивки."""
        return self.tokenizer.encode(text, add_special_tokens=False).offsets

    def _encode(self, texts: list[str], prefix: str) -> list[list[float]]:
        """Кодирует пакет с префиксом E5 без молчаливого усечения.
        При усреднении учитывает маску заполнения и нормирует векторы перед поиском.
        """
        import numpy as np

        if any(not t.strip() for t in texts):
            raise ValueError("Пустой текст")
        batch = self.tokenizer.encode_batch([prefix + t for t in texts])
        size = max(len(item.ids) for item in batch)
        if size > 512:
            raise ValueError("Превышен лимит E5 в 512 токенов")
        for item in batch:
            item.pad(size, pad_id=1)
        ids = np.asarray([item.ids for item in batch], dtype=np.int64)
        mask = np.asarray([item.attention_mask for item in batch], dtype=np.int64)
        inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        hidden = self.session.run(None, inputs)[0]
        pooled = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms == 0).any():
            raise ValueError("Ошибка векторизации E5")
        return [validate(row.tolist()) for row in pooled / norms]

    def query(self, text: str) -> list[float]:
        """Помечает текст как поисковый запрос и возвращает его вектор."""
        return self._encode([text], "query: ")[0]

    def passages(self, texts: list[str]) -> list[list[float]]:
        """Кодирует фрагменты в порядке поступления для привязки к их координатам."""
        return self._encode(texts, "passage: ")


_model: E5 | None = None
_load_lock = Lock()


def local_model() -> E5:
    """Загружает модель при первом обращении и разделяет экземпляр между потоками процесса."""
    global _model
    with _load_lock:
        if _model is None:
            _model = E5()
        return _model


if __name__ == "__main__":
    verify_files(download=True)
