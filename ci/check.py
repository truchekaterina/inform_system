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
TARGET = os.getenv("SCAN_TARGET", "")
RAW = TEMP / "scans" / TARGET
OUT = Path("reports")
OUT.mkdir(exist_ok=True)


def read(name):
    return json.loads((RAW / name).read_text(encoding="utf-8"))


def save(name, results, blocked, **details):
    data = {"sha": os.environ["GITHUB_SHA"], "blocked": blocked, "results": results, **details}
    (OUT / f"{name}-report.json").write_text(json.dumps(data, indent=2))
    print(f"{name} — записей {len(results)}, блокировка {blocked}")
    if blocked:
        sys.exit(1)


def junit():
    from defusedxml import ElementTree as safe_xml
    from defusedxml.common import DefusedXmlException

    # Диагностика исключений может содержать параметры подключений и ответы HTTP.
    try:
        root = safe_xml.parse(TEMP / "pytest.xml", forbid_dtd=True).getroot()
    except (OSError, ET.ParseError, DefusedXmlException):
        # Журнал pytest содержит такие же данные, поэтому в вывод не переносится.
        sys.exit("pytest не сформировал JUnit-отчёт: см. шаг запуска тестов")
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
    minimum = 391
    missing = {"system", "integration", "unit"} - groups
    text = f"pytest — всего {len(cases)}, прошли {passed}, минимум {minimum}, {counts}"
    if missing:
        text += f", отсутствуют группы {', '.join(sorted(missing))}"
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as summary:
        print(text, file=summary)
    print(text)
    if passed < minimum or any(counts.values()) or missing:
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
        try:
            findings = read(mode + ".json") or []
        except FileNotFoundError:
            sys.exit(f"Gitleaks не записал отчёт {mode}.json: сканер не выполнился")
        for finding in findings:
            rows.append({"scan": mode, "rule": finding["RuleID"], "line": finding["StartLine"],
                         "commit": finding.get("Commit", ""), "file": finding["File"]})
    save("gitleaks", rows, bool(rows))


def audit():
    deps = read("audit.json")["dependencies"]
    # При --disable-pip вложенные -r могут быть пропущены без ошибки.
    required = {line.split("==")[0].lower().replace("_", "-")
                for group in ("runtime", "dev")
                for line in Path(f"requirements-{group}.lock").read_text().splitlines()
                if "==" in line and ";" not in line}
    checked = {dep["name"].lower().replace("_", "-") for dep in deps}
    if not deps or not required <= checked or any("skip_reason" in d for d in deps):
        sys.exit("Не все зависимости проверены")
    rows = [{"package": d["name"], "version": d["version"], "id": v["id"],
             "fix": v["fix_versions"], "impact": v.get("description", "")}
            for d in deps for v in d["vulns"]]
    save("pip-audit", rows, bool(rows))


def image_identity(path, expected_checksum, image_id, sha):
    """Сверяем архив и конфигурацию платформы. ID индекса containerd для этого не подходит."""
    try:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected_checksum:
                return "Изменился SHA-256 архива"
        with tarfile.open(path) as archive:
            manifest, = json.load(archive.extractfile("manifest.json"))
            config = archive.extractfile(manifest["Config"]).read()
        if "sha256:" + hashlib.sha256(config).hexdigest() != image_id:
            return "Metadata.ImageID не совпадает с SHA-256 конфигурации платформы"
        if json.loads(config)["config"]["Labels"]["org.opencontainers.image.revision"] != sha:
            return "Метка ревизии не совпадает с Git SHA"
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, tarfile.TarError):
        return "Не удалось прочитать единственную конфигурацию и метку ревизии"
    return "success"


def valid_sbom(image_id):
    """Сверяем компоненты с конфигурацией именно этого архива."""
    try:
        sbom = read("sbom.json")
        props = sbom["metadata"]["component"]["properties"]
        ids = [p["value"] for p in props if p["name"] == "aquasecurity:trivy:ImageID"]
        components = sbom["components"]
        return (sbom["bomFormat"] == "CycloneDX" and ids == [image_id] and bool(image_id)
                and isinstance(components, list) and bool(components)
                and all(c["name"] and c["type"] for c in components))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def trivy():
    prefix = "db-" if TARGET == "db" else ""
    try:
        data = read("trivy.json")
        results = data["Results"]
        if not isinstance(results, list) or not isinstance(data["Metadata"]["ImageID"], str):
            raise ValueError
        for result in results:
            if not isinstance(result, dict) or not isinstance(result.get("Vulnerabilities", []), list):
                raise ValueError
            for v in result.get("Vulnerabilities", []):
                if (not v["PkgName"] or not v["VulnerabilityID"] or not v["InstalledVersion"]
                        or v["Severity"] not in ("UNKNOWN", "LOW", "MEDIUM", "HIGH", "CRITICAL")):
                    raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        save(prefix + "trivy", [], True, error="Отчёт Trivy отсутствует или повреждён")
    image_id = data["Metadata"]["ImageID"]
    sbom_ok = valid_sbom(image_id)
    if sbom_ok:
        (OUT / (prefix + "sbom.json")).write_bytes((RAW / "sbom.json").read_bytes())
    rows = [{key: v.get(key) for key in ("PkgName", "InstalledVersion", "FixedVersion",
                                         "VulnerabilityID", "Severity", "Title")}
            for result in data["Results"] for v in result.get("Vulnerabilities", [])]
    # Даже при несовпадении образа сохраняем счётчики отдельно и не доверяем им для выпуска.
    identity = image_identity(RAW / "image.tar", os.environ["ARCHIVE_SHA256"],
                              data.get("Metadata", {}).get("ImageID"), os.environ["GITHUB_SHA"])
    counts = {level: sum(r["Severity"] == level for r in rows)
              for level in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")}
    fixed = sum(bool(r["FixedVersion"]) for r in rows)
    status = "success"
    if not any(r.get("Class") == "os-pkgs" and isinstance(r.get("Packages"), list)
               and r["Packages"] for r in results):
        status = "Отсутствует результат проверки пакетов ОС"
    elif counts["CRITICAL"] or counts["HIGH"]:
        status = "Превышен порог HIGH или CRITICAL"
    elif TARGET == "app" and not any(r.get("Type") == "python-pkg" and r.get("Packages") for r in results):
        status = "Нет сведений о пакетах Python"
    info = {"identity": identity, "threshold": status, "sbom": "success" if sbom_ok else "failure", **counts,
            "with_fix": fixed, "without_fix": len(rows) - fixed}
    for key, value in info.items():
        print(f"{key} = {value}")
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            levels = "/".join(str(n) for n in counts.values())
            print(f"summary=ID: {identity}, SBOM: {info['sbom']}, {status}, "
                  f"C/H/M/L/U: {levels}, с исправлением/без: {fixed}/{len(rows) - fixed}", file=output)
            for key, value in info.items():
                print(f"{key}={value}", file=output)
    save(prefix + "trivy", rows, identity != "success" or status != "success" or not sbom_ok,
         config_id=image_id, archive_sha256=os.environ["ARCHIVE_SHA256"], **info)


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
