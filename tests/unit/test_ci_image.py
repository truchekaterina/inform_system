"""Проверка допуска образа не требует Docker или доступа к рабочему стенду."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

CHECK = Path(__file__).resolve().parents[2] / "ci/check.py"


@pytest.mark.parametrize(("case", "reason"), [
    ("clean", "success"),
    ("high", "success"),
    ("critical", "success"),
    ("archive", "SHA-256 архива"),
    ("config", "Metadata.ImageID"),
    ("revision", "Метка ревизии"),
    ("empty", "success"),
])
def test_release_check(tmp_path, case, reason):
    """Отдельно проверяем подмену, пустой анализ и отказ при верном идентификаторе."""
    raw = tmp_path / "scans"
    raw.mkdir()
    path = raw / "image.tar"
    sha = "a" * 40
    labels = {"org.opencontainers.image.revision": "b" * 40 if case == "revision" else sha}
    config = json.dumps({"config": {"Labels": labels}}).encode()
    digest = hashlib.sha256(config).hexdigest()
    filename = "blobs/sha256/" + digest
    with tarfile.open(path, "w") as archive:
        for name, body in [(filename, config), ("manifest.json", json.dumps([{"Config": filename}]).encode())]:
            header = tarfile.TarInfo(name)
            header.size = len(body)
            archive.addfile(header, io.BytesIO(body))
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    if case == "archive":
        # Конфигурация и Git SHA прежние, но содержимое архива уже изменено.
        with path.open("ab") as stream:
            stream.write(b"changed")
    image_id = "sha256:" + ("0" * 64 if case == "config" else digest)
    severity = case.upper() if case in {"high", "critical"} else "LOW"
    result = {"Class": "os-pkgs", "Vulnerabilities": [{"Severity": severity, "FixedVersion": "2"}]}
    data = {"Metadata": {"ImageID": image_id}, "Results": [] if case == "empty" else [result]}
    (raw / "trivy.json").write_text(json.dumps(data))
    env = dict(os.environ, GITHUB_SHA=sha, ARCHIVE_SHA256=expected, RUNNER_TEMP=str(tmp_path),
               GITHUB_OUTPUT=str(tmp_path / "outputs"), PYTHONUTF8="1", IMAGE_ID="index-digest")
    run = subprocess.run([sys.executable, str(CHECK), "trivy"], cwd=tmp_path, env=env, check=False)
    report = json.loads((tmp_path / "reports/trivy-report.json").read_text())
    assert run.returncode == int(case != "clean")
    assert report["blocked"] == (case != "clean")
    assert reason in report["identity"]
    assert (report["threshold"] == "success") == (case not in {"high", "critical", "empty"})
    assert report["with_fix"] == int(case != "empty")
