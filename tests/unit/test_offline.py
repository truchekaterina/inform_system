from types import SimpleNamespace

import pytest
from src.common.config import ConfigError, Settings
from src.filter.adapters import e5, qwen


def test_offline(monkeypatch, tmp_path):
    monkeypatch.setenv("ASTRA_OFFLINE", "1")
    monkeypatch.delenv("MODEL_TYPE", raising=False)
    assert Settings.from_env().model_type == "qwen"
    monkeypatch.setenv("MODEL_TYPE", "template")
    with pytest.raises(ConfigError, match="Автономный"):
        Settings.from_env()
    monkeypatch.setenv("MODEL_TYPE", "deepseek")
    with pytest.raises(ConfigError, match="Автономный"):
        Settings.from_env()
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
