#!/usr/bin/env python3
"""Run Microsoft Fabric OneLake workspace backups with AzCopy.

The runner keeps scheduling/state outside AzCopy and delegates the heavy copy to
`azcopy copy`. It is intentionally stdlib-only so it can run from a workstation,
VM, Azure DevOps agent, Container Apps Job, Automation Hybrid Worker, or ADF
custom execution host.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

ONELAKE_DFS_ENDPOINT = "onelake.dfs.fabric.microsoft.com"
DEFAULT_STATE_PATH = "state/onelake-azcopy-state.json"
DEFAULT_AUDIT_PATH = "audit/onelake-azcopy-audit.jsonl"


@dataclass(frozen=True)
class RunContext:
    now: datetime
    run_id: str
    force_run: bool
    job_ids: set[str]
    azcopy_path: str
    execute: bool


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


def normalize_path(value: str | None) -> str:
    if not value:
        return ""
    return "/".join(part for part in value.replace("\\", "/").split("/") if part)


def quote_path(path: str) -> str:
    return "/".join(quote(part, safe="") for part in normalize_path(path).split("/") if part)


def sanitize_segment(value: str) -> str:
    value = value.strip()
    return re.sub(r"[\\/]+", "_", value) or "unknown"


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_state(path: str | Path) -> dict[str, dict[str, Any]]:
    state_path = Path(path)
    if not state_path.exists():
        return {}
    return json.loads(state_path.read_text(encoding="utf-8"))


def write_state(path: str | Path, state: dict[str, dict[str, Any]]) -> None:
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def append_audit(path: str | Path, record: dict[str, Any]) -> None:
    audit_path = Path(path)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    with audit_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def parse_time_utc(value: str) -> tuple[int, int]:
    hour, minute = value.split(":", 1)
    return int(hour), int(minute)


def day_index(value: str | int) -> int:
    if isinstance(value, int):
        return value
    days = {
        "monday": 0,
        "tuesday": 1,
        "wednesday": 2,
        "thursday": 3,
        "friday": 4,
        "saturday": 5,
        "sunday": 6,
        "lunes": 0,
        "martes": 1,
        "miercoles": 2,
        "miércoles": 2,
        "jueves": 3,
        "viernes": 4,
        "sabado": 5,
        "sábado": 5,
        "domingo": 6,
    }
    key = str(value).strip().lower()
    if key not in days:
        raise ValueError(f"Invalid dayOfWeek value: {value}")
    return days[key]


def previous_daily_schedule(now: datetime, time_utc: str) -> datetime:
    hour, minute = parse_time_utc(time_utc)
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return candidate if candidate <= now else candidate - timedelta(days=1)


def previous_weekly_schedule(now: datetime, day_of_week: str | int, time_utc: str) -> datetime:
    target_day = day_index(day_of_week)
    hour, minute = parse_time_utc(time_utc)
    days_back = (now.weekday() - target_day) % 7
    candidate_date = now.date() - timedelta(days=days_back)
    candidate = datetime.combine(candidate_date, datetime.min.time(), tzinfo=timezone.utc).replace(hour=hour, minute=minute)
    return candidate if candidate <= now else candidate - timedelta(days=7)


def previous_hourly_schedule(now: datetime, interval_hours: int) -> datetime:
    if interval_hours <= 0:
        raise ValueError("intervalHours must be greater than zero")
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    elapsed_hours = int((now - epoch).total_seconds() // 3600)
    bucket_hours = elapsed_hours - (elapsed_hours % interval_hours)
    return epoch + timedelta(hours=bucket_hours)


def last_scheduled_run(schedule: dict[str, Any], now: datetime) -> datetime | None:
    schedule_type = str(schedule.get("type", "daily")).lower()
    if schedule_type == "manual":
        return None
    if schedule_type == "daily":
        return previous_daily_schedule(now, str(schedule.get("timeUtc", "02:00")))
    if schedule_type == "weekly":
        return previous_weekly_schedule(now, schedule.get("dayOfWeek", "sunday"), str(schedule.get("timeUtc", "02:00")))
    if schedule_type == "hourly":
        return previous_hourly_schedule(now, int(schedule.get("intervalHours", 1)))
    raise ValueError(f"Unsupported schedule type: {schedule_type}")


def is_due(job: dict[str, Any], state: dict[str, Any], now: datetime, force_run: bool) -> tuple[bool, str]:
    if force_run or parse_bool(job.get("forceRun"), False):
        return True, "forceRun"
    previous_run = last_scheduled_run(job.get("schedule", {"type": "daily", "timeUtc": "02:00"}), now)
    if previous_run is None:
        return False, "manual schedule"
    last_success = parse_datetime(state.get("last_success_utc")) if state else None
    if last_success is None:
        return True, f"never succeeded; due since {iso_utc(previous_run)}"
    if last_success < previous_run:
        return True, f"last success {iso_utc(last_success)} before schedule {iso_utc(previous_run)}"
    return False, f"already succeeded for schedule {iso_utc(previous_run)}"


def build_onelake_url(job: dict[str, Any]) -> str:
    source = job.get("source", {})
    workspace_ref = str(source.get("workspaceReference") or source.get("workspace") or "").strip()
    if not workspace_ref:
        raise ValueError(f"Job {job.get('id')}: source.workspace or source.workspaceReference is required")
    path = normalize_path(str(source.get("path", "")))
    root = f"https://{ONELAKE_DFS_ENDPOINT}/{quote(workspace_ref, safe='')}"
    return f"{root}/{quote_path(path)}" if path else root


class SafeFormat(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def format_destination_url(job: dict[str, Any], now: datetime, run_id: str) -> str:
    destination = job.get("destination", {})
    template = destination.get("urlTemplate") or destination.get("pathTemplate") or destination.get("url")
    if not template:
        raise ValueError(f"Job {job.get('id')}: destination.urlTemplate is required")
    source = job.get("source", {})
    alias = str(source.get("workspaceAlias") or source.get("workspace") or source.get("workspaceReference") or "workspace")
    values = SafeFormat(
        {
            "workspace": sanitize_segment(alias),
            "workspace_url": quote(sanitize_segment(alias), safe=""),
            "workspace_name": sanitize_segment(str(source.get("workspace", alias))),
            "workspace_reference": sanitize_segment(str(source.get("workspaceReference", source.get("workspace", alias)))),
            "job_id": sanitize_segment(str(job.get("id"))),
            "yyyy": now.strftime("%Y"),
            "MM": now.strftime("%m"),
            "dd": now.strftime("%d"),
            "HH": now.strftime("%H"),
            "mm": now.strftime("%M"),
            "run_id": run_id,
        }
    )
    return template.format_map(values).rstrip("/")


def azcopy_bool(value: bool) -> str:
    return "true" if value else "false"


def build_azcopy_command(job: dict[str, Any], source_url: str, destination_url: str, ctx: RunContext) -> list[str]:
    copy = job.get("copy", {})
    overwrite_value = copy.get("overwrite", True)
    if isinstance(overwrite_value, str) and overwrite_value in {"true", "false", "prompt", "ifSourceNewer"}:
        overwrite_arg = overwrite_value
    else:
        overwrite_arg = "true" if parse_bool(overwrite_value, True) else "false"

    command = [
        ctx.azcopy_path,
        "copy",
        source_url,
        destination_url,
        "--recursive=true",
        f"--overwrite={overwrite_arg}",
        "--from-to=BlobFSBlobFS",
    ]

    dry_run = parse_bool(copy.get("dryRun"), False) or not ctx.execute
    if dry_run:
        command.append("--dry-run")

    include_patterns = copy.get("includePatterns") or []
    exclude_patterns = copy.get("excludePatterns") or []
    include_regex = copy.get("includeRegex") or []
    exclude_regex = copy.get("excludeRegex") or []

    if include_patterns:
        command.append(f"--include-pattern={';'.join(include_patterns)}")
    if exclude_patterns:
        command.append(f"--exclude-pattern={';'.join(exclude_patterns)}")
    if include_regex:
        command.append(f"--include-regex={';'.join(include_regex)}")
    if exclude_regex:
        command.append(f"--exclude-regex={';'.join(exclude_regex)}")

    for extra_arg in copy.get("extraArgs", []) or []:
        command.append(str(extra_arg))

    return command


def run_command(command: list[str], execute: bool) -> int:
    printable = " ".join(shlex.quote(part) for part in command)
    print(f"AzCopy command: {printable}")
    if not execute:
        print("Plan-only mode: command not executed. Use --execute to run AzCopy.")
        return 0
    completed = subprocess.run(command, check=False)
    return int(completed.returncode)


def selected_jobs(config: dict[str, Any], job_ids: set[str]) -> list[dict[str, Any]]:
    jobs = []
    for job in config.get("jobs", []):
        if not parse_bool(job.get("enabled"), True):
            continue
        if job_ids and job.get("id") not in job_ids:
            continue
        jobs.append(job)
    return jobs


def validate_config(config: dict[str, Any]) -> None:
    if not config.get("jobs"):
        raise ValueError("Configuration must include jobs")
    ids: set[str] = set()
    for job in config["jobs"]:
        job_id = job.get("id")
        if not job_id:
            raise ValueError("Every job requires id")
        if job_id in ids:
            raise ValueError(f"Duplicated job id: {job_id}")
        ids.add(job_id)
        build_onelake_url(job)
        destination = job.get("destination", {})
        template = destination.get("urlTemplate") or destination.get("pathTemplate") or destination.get("url")
        if not template or not str(template).startswith("https://"):
            raise ValueError(f"Job {job_id}: destination.urlTemplate must be an https:// DFS URL for AzCopy")
        last_scheduled_run(job.get("schedule", {"type": "daily", "timeUtc": "02:00"}), utc_now())


def run_backup(config_path: str, state_path: str, audit_path: str, ctx: RunContext) -> int:
    config = load_json(config_path)
    validate_config(config)
    state = load_state(state_path)
    failures: list[str] = []

    for job in selected_jobs(config, ctx.job_ids):
        job_id = str(job["id"])
        due, reason = is_due(job, state.get(job_id, {}), ctx.now, ctx.force_run)
        print(f"Job {job_id}: due={due}. Reason: {reason}")
        if not due:
            continue

        started = utc_now()
        source_url = build_onelake_url(job)
        destination_url = format_destination_url(job, ctx.now, ctx.run_id)
        command = build_azcopy_command(job, source_url, destination_url, ctx)
        return_code = run_command(command, ctx.execute)
        finished = utc_now()
        dry_run = parse_bool(job.get("copy", {}).get("dryRun"), False) or not ctx.execute
        status = "DryRun" if dry_run and return_code == 0 else "Succeeded" if return_code == 0 else "Failed"
        record = {
            "job_id": job_id,
            "workspace": job.get("source", {}).get("workspace"),
            "source_url": source_url,
            "destination_url": destination_url,
            "status": status,
            "return_code": return_code,
            "run_id": ctx.run_id,
            "started_utc": iso_utc(started),
            "finished_utc": iso_utc(finished),
            "duration_seconds": int((finished - started).total_seconds()),
            "command": " ".join(shlex.quote(part) for part in command),
        }
        append_audit(audit_path, record)
        current_state = state.get(job_id, {})
        state[job_id] = {
            "job_id": job_id,
            "workspace": record["workspace"],
            "status": status,
            "last_attempt_utc": record["finished_utc"],
            "last_success_utc": record["finished_utc"] if status == "Succeeded" else current_state.get("last_success_utc"),
            "last_error": "" if return_code == 0 else f"AzCopy returned {return_code}",
            "destination_url": destination_url,
            "run_id": ctx.run_id,
        }
        write_state(state_path, state)
        if return_code != 0:
            failures.append(job_id)

    if failures:
        print(f"Failed jobs: {', '.join(failures)}", file=sys.stderr)
        return 1
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run OneLake workspace backups with AzCopy")
    parser.add_argument("--config", default="config/onelake-azcopy-config.sample.json", help="Path to JSON configuration")
    parser.add_argument("--state", default=DEFAULT_STATE_PATH, help="Path to local JSON state file")
    parser.add_argument("--audit", default=DEFAULT_AUDIT_PATH, help="Path to JSONL audit file")
    parser.add_argument("--job-ids", default="", help="Optional comma-separated job id allow-list")
    parser.add_argument("--force-run", action="store_true", help="Run selected jobs even if schedule is not due")
    parser.add_argument("--execute", action="store_true", help="Execute AzCopy. Without this flag, only prints commands with --dry-run")
    parser.add_argument("--azcopy-path", default=os.getenv("AZCOPY_PATH", "azcopy"), help="AzCopy executable path")
    parser.add_argument("--run-as-of-utc", default="", help="Optional ISO timestamp for scheduling tests")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    now = parse_datetime(args.run_as_of_utc) if args.run_as_of_utc else utc_now()
    assert now is not None
    ctx = RunContext(
        now=now,
        run_id=now.strftime("%Y%m%dT%H%M%SZ"),
        force_run=args.force_run,
        job_ids={item.strip() for item in args.job_ids.split(",") if item.strip()},
        azcopy_path=args.azcopy_path,
        execute=args.execute,
    )
    return run_backup(args.config, args.state, args.audit, ctx)


if __name__ == "__main__":
    raise SystemExit(main())
