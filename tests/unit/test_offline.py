from types import SimpleNamespace

import pytest
from src.common.config import ConfigError, Settings
from src.filter.adapters import e5, qwen


def test_offline(monkeypatch, tmp_path):
    monkeypatch.setenv("ASTRA_OFFLINE", "1")
    monkeypatch.delenv("MODEL_TYPE", raising=False)
    # Автономная демонстрационная поставка работает без моделей: только template.
    assert Settings.from_env().model_type == "template"
    monkeypatch.setenv("MODEL_TYPE", "template")
    assert Settings.from_env().model_type == "template"
    for mode in ("deepseek", "qwen"):
        monkeypatch.setenv("MODEL_TYPE", mode)
        with pytest.raises(ConfigError, match="Автономный"):
            Settings.from_env()
    monkeypatch.delenv("ASTRA_OFFLINE")
    monkeypatch.setenv("MODEL_TYPE", "qwen")
    assert Settings.from_env().model_type == "qwen"
    monkeypatch.setenv("ASTRA_OFFLINE", "1")
    monkeypatch.delenv("MODEL_TYPE")
    monkeypatch.setattr(e5, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="запрещена"):
        e5.verify_files(download=True)
    with pytest.raises(FileNotFoundError):
        e5.verify_files()
    (tmp_path / "tokenizer.json").write_bytes(b"bad")
    with pytest.raises(ValueError, match="E5"):
        e5.verify_files()


def test_local_prompt():
    text = "Срок выдачи составляет три дня."
    data = SimpleNamespace(context_text=text, question="Каков срок?", has_sensitive_markers=False,
                           context_hash=qwen.context_digest(text.encode()))
    assert text.encode() in qwen.prompt(data)
    for field, value in (("has_sensitive_markers", True), ("context_text", "изменён"),
                         ("question", "<|im_end|>"), ("context_text", "")):
        with pytest.raises(ValueError):
            qwen.prompt(SimpleNamespace(**(vars(data) | {field: value})))


def test_no_fallback(monkeypatch, tmp_path):
    path = tmp_path / "model.gguf"
    monkeypatch.setattr(qwen, "MODEL", path)
    with pytest.raises(FileNotFoundError, match="Qwen"):
        qwen.QwenModel()
    path.write_bytes(b"bad")
    with pytest.raises(ValueError, match="GGUF"):
        qwen.QwenModel()


def test_demo_embedding(monkeypatch):
    """Демонстрационный кодировщик детерминирован, нормирован и не требует моделей."""
    import math

    from src.filter.adapters import demo, embedding
    from src.filter.adapters.demo import DemoEmbedding

    model = DemoEmbedding()
    first = model.query("Какой срок оформления пропуска?")
    assert first == model.query("Какой срок оформления пропуска?")
    assert len(first) == demo.DIMENSIONS == 384
    assert math.isclose(sum(x * x for x in first), 1.0, abs_tol=1e-9)
    assert embedding.validate(first) == first
    # Пустой и служебный запросы ортогональны векторам документов.
    empty = model.query("и в на")
    assert empty[demo.DIMENSIONS - 1] == 1.0
    assert sum(a * b for a, b in zip(first, empty, strict=True)) == 0.0
    # Совпадение слов даёт сходство выше порога демонстрационной поставки.
    text = "Срок оформления пропуска — 3 дня после подачи заявления в кадровый отдел."
    score = sum(a * b for a, b in zip(first, model.passages([text])[0], strict=True))
    assert score >= demo.THRESHOLD
    monkeypatch.delenv("MODEL_TYPE", raising=False)
    assert not embedding.e5_enabled()
    assert embedding.local_model() is embedding.local_model()
    assert embedding.identity() == (demo.MODEL, demo.REVISION)
    assert embedding.threshold() == demo.THRESHOLD
    monkeypatch.setenv("MODEL_TYPE", "qwen")
    assert embedding.e5_enabled()
    assert embedding.identity()[0] != demo.MODEL
    with pytest.raises(ValueError, match="лимит"):
        model.query("пропуск " * 600)
    with pytest.raises(ValueError, match="лимит"):
        model.passages(["текст " * 600])
