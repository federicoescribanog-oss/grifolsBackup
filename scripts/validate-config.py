#!/usr/bin/env python3
import json
import sys
from pathlib import Path

REQUIRED_JOB_FIELDS = {"id", "enabled", "schedule", "source", "destination", "copy"}


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def validate(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("jobs"):
        fail("configuration must include jobs")
    ids = set()
    for idx, job in enumerate(data["jobs"]):
        missing = REQUIRED_JOB_FIELDS - set(job)
        if missing:
            fail(f"job[{idx}] missing fields: {sorted(missing)}")
        if job["id"] in ids:
            fail(f"duplicated job id: {job['id']}")
        ids.add(job["id"])
        source = job["source"]
        if not (source.get("workspace") or source.get("workspaceReference")):
            fail(f"job {job['id']} requires source.workspace or source.workspaceReference")
        destination = job["destination"]
        if not destination.get("pathTemplate"):
            fail(f"job {job['id']} requires destination.pathTemplate")
        if not str(destination["pathTemplate"]).startswith("abfss://"):
            fail(f"job {job['id']} destination.pathTemplate must be an abfss:// ADLS path")
        schedule_type = str(job["schedule"].get("type", "")).lower()
        if schedule_type not in {"manual", "daily", "weekly", "hourly"}:
            fail(f"job {job['id']} has unsupported schedule type: {schedule_type}")
    print(f"OK: {path} contains {len(data['jobs'])} jobs")


if __name__ == "__main__":
    validate(Path(sys.argv[1] if len(sys.argv) > 1 else "config/onelake-backup-config.sample.json"))
