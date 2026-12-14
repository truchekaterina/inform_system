"""Сохраняет только разрешённые поля отчётов. Сырые результаты остаются на runner."""
import hashlib
import html
import json
import os
import sys
import tarfile
from pathlib import Path
from xml.etree import ElementTree as ET

TEMP = Path(os.environ["RUNNER_TEMP"])
RAW = TEMP / "scans"
OUT = Path("reports")
OUT.mkdir(exist_ok=True)


def read(name):
    return json.loads((RAW / name).read_text(encoding="utf-8"))


def save(name, results, blocked):
    data = {"sha": os.environ["GITHUB_SHA"], "blocked": blocked, "results": results}
    (OUT / f"{name}-report.json").write_text(json.dumps(data, indent=2))
    print(f"{name} — записей {len(results)}, блокировка {blocked}")
    if blocked:
        sys.exit(1)


def junit():
    # Диагностика исключений может содержать параметры подключений и ответы HTTP.
    root = ET.parse(TEMP / "pytest.xml").getroot()
    for node in root.iter():
        node.text = node.tail = None
        for key in list(node.attrib):
            if key not in {"tests", "errors", "failures", "skipped", "time", "classname", "name"}:
                del node.attrib[key]
        if node.tag == "testcase":
            node.set("name", node.get("name", "").split("[")[0])
    cases = root.findall(".//testcase")
    counts = {tag: len(root.findall(".//" + tag)) for tag in ("error", "failure", "skipped")}
    groups = {c.get("classname", "").split(".")[1] for c in cases
              if c.get("classname", "").startswith("tests.")}
    ET.ElementTree(root).write(OUT / "pytest-report.xml", encoding="utf-8")
    passed = len(cases) - sum(counts.values())
    text = f"pytest — всего {len(cases)}, прошли {passed}, {counts}"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(text, file=summary)
    print(text)
    if passed < 427 or any(counts.values()) or not {"system", "integration", "unit"} <= groups:
        sys.exit(1)


def bandit():
    data = read("bandit.json")
    rows = [{key: item[key] for key in ("filename", "line_number", "test_id",
                                         "issue_severity", "issue_confidence")}
            for item in data["results"]]
    if data["errors"] or not data["metrics"]["_totals"]["loc"]:
        sys.exit("Bandit не завершил проверку файлов")
    save("bandit", rows, any(r["issue_severity"] == "HIGH" for r in rows))


def leaks():
    # Даже с --redact не переносим Match, Secret, автора и текст коммита.
    rows = []
    for mode in ("git", "dir"):
        for finding in read(mode + ".json") or []:
            rows.append({"scan": mode, "rule": finding["RuleID"], "line": finding["StartLine"],
                         "commit": finding.get("Commit", ""), "file": finding["File"]})
    save("gitleaks", rows, bool(rows))


def audit():
    deps = read("audit.json")["dependencies"]
    if not deps or any("skip_reason" in d for d in deps):
        sys.exit("Не все зависимости проверены")
    rows = [{"package": d["name"], "version": d["version"], "id": v["id"],
             "fix": v["fix_versions"], "impact": v.get("description", "")}
            for d in deps for v in d["vulns"]]
    save("pip-audit", rows, bool(rows))


def trivy():
    data = read("trivy.json")
    rows = [{key: v.get(key) for key in ("PkgName", "InstalledVersion", "FixedVersion",
                                         "VulnerabilityID", "Severity", "Title")}
            for result in data["Results"] for v in result.get("Vulnerabilities", [])]
    # Docker с containerd возвращает ID индекса, а Trivy — хеш конфигурации платформы.
    # Читаем конфигурацию из того же архива, без распаковки его содержимого на диск.
    with tarfile.open(RAW / "image.tar") as archive:
        manifest, = json.load(archive.extractfile("manifest.json"))
        config = archive.extractfile(manifest["Config"]).read()
    config_id = "sha256:" + hashlib.sha256(config).hexdigest()
    revision = json.loads(config)["config"]["Labels"]["org.opencontainers.image.revision"]
    if (not data["Results"] or data["Metadata"]["ImageID"] != config_id
            or revision != os.environ["GITHUB_SHA"]):
        sys.exit("Не подтверждён идентификатор проверенного образа")
    save("trivy", rows, any(r["Severity"] in {"CRITICAL", "HIGH"} for r in rows))


def zap():
    data = json.loads((TEMP / "zap/raw.json").read_text())
    # При отсутствии предупреждений site может быть пустым. Обработку HAR проверяет
    # отдельное условие на счётчик пассивного анализатора в zap.yaml.
    # Не переносим запросы, параметры, доказательства, URL и содержимое страниц.
    rows = [{"rule": a["pluginid"], "name": a["name"], "risk": int(a["riskcode"])}
            for site in data["site"] for a in site["alerts"]]
    report = html.escape(json.dumps(rows, indent=2, ensure_ascii=False))
    (OUT / "zap-report.html").write_text(
        '<!doctype html><meta charset="utf-8"><title>ZAP</title>'
        f'<h1>Пассивная проверка ZAP</h1><p>{os.environ["GITHUB_SHA"]}</p><pre>{report}</pre>')
    save("zap", rows, any(r["risk"] >= 3 for r in rows))


if __name__ == "__main__":
    {"pytest": junit, "bandit": bandit, "gitleaks": leaks,
     "audit": audit, "trivy": trivy, "zap": zap}[sys.argv[1]]()
