"""Сохраняет хронологию Playwright без входных данных, снимков DOM и HTTP."""
import json
import os
from pathlib import Path
from zipfile import ZipFile

source = Path(os.environ["RUNNER_TEMP"]) / "raw-trace.zip"
if source.is_file():
    keys = {"type", "version", "origin", "browserName", "platform", "wallTime", "monotonicTime",
            "callId", "class", "method", "startTime", "endTime", "pageId", "parentId"}
    events = []
    with ZipFile(source) as archive:
        for line in archive.read("trace.trace").splitlines():
            item = json.loads(line)
            if item["type"] not in {"context-options", "before", "after"}:
                continue
            data = {k: v for k, v in item.items() if k in keys}
            if item["type"] == "before":
                data["params"] = {}
            if item.get("error"):
                data["error"] = {"name": "Error", "message": "Action failed"}
            events.append(json.dumps(data))
    with ZipFile("reports/e2e-trace.zip", "w") as archive:
        archive.writestr("trace.trace", "\n".join(events) + "\n")
        archive.writestr("trace.network", "")
    source.unlink()
