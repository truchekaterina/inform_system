"""CLI оператора: справка печатается на консоли Windows с кодовой страницей cp1251."""
from __future__ import annotations

import pytest
from src.filter.cli import build_parser, main


def _fits_console(char: str) -> bool:
    try:
        char.encode("cp1251")
    except UnicodeEncodeError:
        return False
    return True


def test_help_has_no_characters_outside_cp1251() -> None:
    """Иначе `--help` падает с UnicodeEncodeError до вывода первой строки."""
    text = build_parser().format_help()
    assert sorted({char for char in text if not _fits_console(char)}) == []


def test_help_exits_with_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "bootstrap" in out and "outbox" in out


@pytest.mark.parametrize("args, option", [
    (["retry"], "--event-id"),
    (["retry", "--event-id", "abc"], "--event-id"),
    (["list", "--limit", "-1"], "--limit"),
])
def test_outbox_validates_before_connecting(args, option, capsys, monkeypatch):
    monkeypatch.setattr("src.filter.cli._db", lambda: pytest.fail("unexpected connection"))
    assert main(["outbox", *args]) == 2
    assert option in capsys.readouterr().err
