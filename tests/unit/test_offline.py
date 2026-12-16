import pytest

from src.common.config import ConfigError, Settings
from src.filter.adapters import e5


def test_offline(monkeypatch, tmp_path):
    monkeypatch.setenv("ASTRA_OFFLINE", "1")
    monkeypatch.setenv("MODEL_TYPE", "template")
    assert Settings.from_env().model_type == "template"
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
