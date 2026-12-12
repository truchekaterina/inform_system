"""Идемпотентность выпуска сертификатов: повторный `setup.ps1` не должен падать."""
from __future__ import annotations

from pathlib import Path

import pytest
from scripts.make_certs import ARTIFACTS, generate


def test_complete_set_is_not_regenerated(tmp_path: Path) -> None:
    for name in ARTIFACTS:
        (tmp_path / name).write_bytes(b"stub")
    written = generate(tmp_path)
    assert sorted(path.name for path in written) == sorted(ARTIFACTS)
    assert (tmp_path / "ca.pem").read_bytes() == b"stub"


def test_partial_set_requires_force(tmp_path: Path) -> None:
    (tmp_path / "ca.pem").write_bytes(b"stub")
    with pytest.raises(SystemExit):
        generate(tmp_path)
