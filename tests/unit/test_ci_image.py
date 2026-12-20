"""Проверка допуска образа не требует Docker или доступа к рабочему стенду."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import textwrap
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
    ("missing-sbom", "success"),
    ("wrong-sbom", "success"),
    ("broken-sbom", "success"),
    ("missing", "success"),
    ("broken", "success"),
    ("malformed", "success"),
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
    result = {"Class": "os-pkgs", "Packages": [{"Name": "example"}],
              "Vulnerabilities": [{"Severity": severity, "FixedVersion": "2", "PkgName": "example",
                                   "InstalledVersion": "1", "VulnerabilityID": "test"}]}
    prop = {"name": "aquasecurity:trivy:ImageID", "value": "wrong" if case == "wrong-sbom" else image_id}
    sbom = {"bomFormat": "CycloneDX", "components": [{"name": "example", "type": "library"}],
            "metadata": {"component": {"properties": [prop]}}}
    if case != "missing-sbom":
        (raw / "sbom.json").write_text("{" if case == "broken-sbom" else json.dumps(sbom))
    if case == "malformed":
        del result["Vulnerabilities"][0]["Severity"]
    data = {"Metadata": {"ImageID": image_id}, "Results": [] if case == "empty" else [result]}
    if case != "missing":
        (raw / "trivy.json").write_text("{" if case == "broken" else json.dumps(data))
    env = dict(os.environ, GITHUB_SHA=sha, ARCHIVE_SHA256=expected, RUNNER_TEMP=str(tmp_path),
               GITHUB_OUTPUT=str(tmp_path / "outputs"), PYTHONUTF8="1", IMAGE_ID="index-digest")
    run = subprocess.run([sys.executable, str(CHECK), "trivy"], cwd=tmp_path, env=env, check=False)
    report = json.loads((tmp_path / "reports/trivy-report.json").read_text())
    assert run.returncode == int(case != "clean")
    assert report["blocked"] == (case != "clean")
    if case in {"missing", "broken", "malformed"}:
        assert report["error"]
        return
    assert reason in report["identity"]
    assert (report["threshold"] == "success") == (case not in {"high", "critical", "empty"})
    assert report["with_fix"] == int(case != "empty")


@pytest.mark.parametrize("failed", [
    "", "QUALITY", "SECURITY", "IMAGE", "SCAN", "DB_SCAN", "STAND", "HTTP", "ZAP", "E2E",
    "RUNTIME", "VERIFY", "DB_VERIFY", "APP", "DB", "APP_ID", "DB_ID", "APP_SHA", "DB_SHA",
])
def test_actual_release_gate(tmp_path, failed):
    """Исполняем условие из workflow. Пустое поле имитирует пропущенный этап."""
    workflow = (CHECK.parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    script = textwrap.dedent(workflow[workflow.index("          decision=failure"):].split("      - uses:")[0])
    bash = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else "/bin/bash"
    fields = "QUALITY SECURITY IMAGE SCAN DB_SCAN STAND HTTP ZAP E2E VERIFY DB_VERIFY RUNTIME APP DB APP_ID DB_ID APP_SHA DB_SHA"
    # Скрипту проверки не передаём секреты и настройки старта оболочки.
    env = {"GITHUB_STEP_SUMMARY": "summary", "GITHUB_SHA": "test", "PATH": os.defpath}
    if os.name == "nt":
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    env.update(dict.fromkeys(fields.split(), "success"))
    if failed:
        env[failed] = "failure" if failed in fields.split()[:12] else ""
    gate = tmp_path / "gate.sh"
    gate.write_bytes(script.encode("utf-8"))
    rc = subprocess.run([bash, "-e", "gate.sh"], cwd=tmp_path, env=env, check=False).returncode
    assert rc == int(bool(failed))
    assert "**Quality Gate**" in (tmp_path / "summary.md").read_text(encoding="utf-8")
