# Microsoft Fabric notebook source
# Notebook: 01_onelake_workspace_backup
# Purpose: Backup complete Microsoft Fabric OneLake workspaces to ADLS Gen2.

# %% [markdown]
# # OneLake workspace backup to ADLS Gen2
#
# This notebook is intended to run in Microsoft Fabric Spark and be orchestrated
# by Fabric Data Factory or Azure Data Factory. It reads a JSON configuration,
# decides which workspace-level backup jobs are due, copies OneLake workspace
# contents to ADLS Gen2, and persists state/audit records as Delta files.

# %%
# Pipeline/notebook parameters. Fabric pipelines can override these values.
configPath = "Files/config/onelake-backup-config.json"
statePath = "Files/onelake_backup/state"
auditPath = "Files/onelake_backup/audit"
jobIds = ""  # Optional comma-separated allow-list. Empty means all enabled jobs.
forceRun = False
failOnJobError = True
runAsOfUtc = ""  # Optional ISO timestamp, for replay/testing. Empty means now UTC.

# %%
import json
import re
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

try:
    from notebookutils import mssparkutils  # type: ignore
except Exception:  # pragma: no cover - local editors do not provide Fabric runtime
    try:
        import mssparkutils  # type: ignore
    except Exception:
        mssparkutils = None  # type: ignore

from pyspark.sql import Row
from pyspark.sql.types import BooleanType, LongType, StringType, StructField, StructType

ONELAKE_DFS_ENDPOINT = "onelake.dfs.fabric.microsoft.com"

# %%
def utc_now() -> datetime:
    if runAsOfUtc:
        return datetime.fromisoformat(runAsOfUtc.replace("Z", "+00:00")).astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def iso_utc(value: datetime | None = None) -> str:
    return (value or utc_now()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def normalize_path(value: str | None) -> str:
    if not value:
        return ""
    return "/".join(part for part in value.replace("\\", "/").split("/") if part)


def join_uri(base: str, *parts: str) -> str:
    base = base.rstrip("/")
    suffix = "/".join(normalize_path(part) for part in parts if normalize_path(part))
    return f"{base}/{suffix}" if suffix else base


def sanitize_segment(value: str) -> str:
    return re.sub(r"[\\/]+", "_", value).strip() or "unknown"


def parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y"}
    return bool(value)


def require_fabric_runtime() -> None:
    if mssparkutils is None:
        raise RuntimeError("mssparkutils is not available. Run this notebook in Microsoft Fabric Spark.")

# %%
def read_text(path: str) -> str:
    require_fabric_runtime()
    if path.startswith(("abfss://", "wasbs://")) or path.startswith("Files/"):
        return mssparkutils.fs.head(path, 1024 * 1024 * 20)
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()


def load_config(path: str) -> dict[str, Any]:
    config = json.loads(read_text(path))
    if not config.get("jobs"):
        raise ValueError("Configuration must include at least one job")
    return config

# %%
def parse_time_utc(value: str) -> tuple[int, int]:
    hour, minute = value.split(":", 1)
    return int(hour), int(minute)


def parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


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


def is_due(job: dict[str, Any], state: dict[str, Any], now: datetime) -> tuple[bool, str]:
    if forceRun or parse_bool(job.get("forceRun"), False):
        return True, "forceRun"
    schedule = job.get("schedule", {"type": "daily", "timeUtc": "02:00"})
    previous_run = last_scheduled_run(schedule, now)
    if previous_run is None:
        return False, "manual schedule"
    last_success = parse_datetime(state.get("last_success_utc")) if state else None
    if last_success is None:
        return True, f"never succeeded; due since {iso_utc(previous_run)}"
    if last_success < previous_run:
        return True, f"last success {iso_utc(last_success)} before schedule {iso_utc(previous_run)}"
    return False, f"already succeeded for schedule {iso_utc(previous_run)}"

# %%
STATE_SCHEMA = StructType(
    [
        StructField("job_id", StringType(), False),
        StructField("workspace", StringType(), True),
        StructField("status", StringType(), True),
        StructField("last_attempt_utc", StringType(), True),
        StructField("last_success_utc", StringType(), True),
        StructField("last_error", StringType(), True),
        StructField("destination_path", StringType(), True),
        StructField("files_discovered", LongType(), True),
        StructField("files_copied", LongType(), True),
        StructField("items_copied", LongType(), True),
        StructField("bytes_discovered", LongType(), True),
    ]
)

AUDIT_SCHEMA = StructType(
    STATE_SCHEMA.fields
    + [
        StructField("run_id", StringType(), False),
        StructField("started_utc", StringType(), True),
        StructField("finished_utc", StringType(), True),
        StructField("duration_seconds", LongType(), True),
        StructField("dry_run", BooleanType(), True),
    ]
)


def path_exists(path: str) -> bool:
    require_fabric_runtime()
    try:
        mssparkutils.fs.ls(path)
        return True
    except Exception:
        return False


def read_state(path: str) -> dict[str, dict[str, Any]]:
    try:
        if not path_exists(path):
            return {}
        return {row["job_id"]: row.asDict() for row in spark.read.format("delta").load(path).collect()}
    except Exception:
        return {}


def write_state(path: str, state: dict[str, dict[str, Any]]) -> None:
    rows = [Row(**record) for record in state.values()]
    df = spark.createDataFrame(rows, STATE_SCHEMA) if rows else spark.createDataFrame([], STATE_SCHEMA)
    df.write.format("delta").mode("overwrite").option("overwriteSchema", "true").save(path)


def append_audit(path: str, record: dict[str, Any]) -> None:
    df = spark.createDataFrame([Row(**record)], AUDIT_SCHEMA)
    df.write.format("delta").mode("append").save(path)

# %%
def workspace_alias(job: dict[str, Any]) -> str:
    source = job.get("source", {})
    return sanitize_segment(str(source.get("workspaceAlias") or source.get("workspace") or source.get("workspaceReference")))


def build_onelake_root(job: dict[str, Any]) -> str:
    source = job.get("source", {})
    workspace_ref = str(source.get("workspaceReference") or source.get("workspace") or "").strip()
    if not workspace_ref:
        raise ValueError(f"Job {job.get('id')}: source.workspace or source.workspaceReference is required")
    source_path = normalize_path(str(source.get("path", "")))
    workspace_part = quote(workspace_ref, safe="")
    return join_uri(f"abfss://{workspace_part}@{ONELAKE_DFS_ENDPOINT}", source_path)


def format_destination_path(job: dict[str, Any], now: datetime, run_id: str) -> str:
    destination = job.get("destination", {})
    template = destination.get("pathTemplate") or destination.get("path")
    if not template:
        raise ValueError(f"Job {job.get('id')}: destination.pathTemplate is required")
    source = job.get("source", {})
    values = {
        "workspace": workspace_alias(job),
        "workspace_name": sanitize_segment(str(source.get("workspace", workspace_alias(job)))),
        "workspace_reference": sanitize_segment(str(source.get("workspaceReference", source.get("workspace", "")))),
        "job_id": sanitize_segment(str(job.get("id"))),
        "yyyy": now.strftime("%Y"),
        "MM": now.strftime("%m"),
        "dd": now.strftime("%d"),
        "HH": now.strftime("%H"),
        "mm": now.strftime("%M"),
        "run_id": run_id,
    }
    return template.format_map(_SafeFormat(values)).rstrip("/")


class _SafeFormat(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"

# %%
def file_name_from_path(path: str) -> str:
    return path.rstrip("/").split("/")[-1]


def is_directory(entry: Any) -> bool:
    return bool(getattr(entry, "isDir", False) or getattr(entry, "is_directory", False))


def entry_size(entry: Any) -> int:
    return int(getattr(entry, "size", 0) or getattr(entry, "content_length", 0) or 0)


def list_entries(path: str) -> list[Any]:
    require_fabric_runtime()
    return list(mssparkutils.fs.ls(path))


def iter_files(path: str):
    for entry in list_entries(path):
        entry_path = entry.path
        if is_directory(entry):
            yield from iter_files(entry_path)
        else:
            yield entry


def relative_path(root: str, child: str) -> str:
    root = root.rstrip("/")
    child = child.rstrip("/")
    if child == root:
        return file_name_from_path(child)
    prefix = root + "/"
    return child[len(prefix) :] if child.startswith(prefix) else file_name_from_path(child)


def compile_patterns(patterns: list[str]) -> list[re.Pattern[str]]:
    return [re.compile(pattern) for pattern in patterns or []]


def is_included(rel_path: str, includes: list[re.Pattern[str]], excludes: list[re.Pattern[str]]) -> bool:
    if includes and not any(pattern.search(rel_path) for pattern in includes):
        return False
    return not any(pattern.search(rel_path) for pattern in excludes)

# %%
def copy_file(source_path: str, destination_path: str, overwrite: bool) -> None:
    parent = destination_path.rsplit("/", 1)[0]
    mssparkutils.fs.mkdirs(parent)
    if overwrite and path_exists(destination_path):
        mssparkutils.fs.rm(destination_path, False)
    mssparkutils.fs.cp(source_path, destination_path, False)


def copy_with_filters(source_root: str, destination_root: str, copy_options: dict[str, Any]) -> dict[str, int]:
    includes = compile_patterns(copy_options.get("includePatterns", []))
    excludes = compile_patterns(copy_options.get("excludePatterns", []))
    overwrite = parse_bool(copy_options.get("overwrite"), True)
    dry_run = parse_bool(copy_options.get("dryRun"), False)

    stats = {"files_discovered": 0, "files_copied": 0, "items_copied": 0, "bytes_discovered": 0}
    for entry in iter_files(source_root):
        rel = relative_path(source_root, entry.path)
        if not is_included(rel, includes, excludes):
            continue
        stats["files_discovered"] += 1
        stats["bytes_discovered"] += entry_size(entry)
        if dry_run:
            continue
        copy_file(entry.path, join_uri(destination_root, rel), overwrite)
        stats["files_copied"] += 1
    return stats


def copy_top_level_items(source_root: str, destination_root: str, copy_options: dict[str, Any]) -> dict[str, int]:
    overwrite = parse_bool(copy_options.get("overwrite"), True)
    dry_run = parse_bool(copy_options.get("dryRun"), False)
    collect_stats = parse_bool(copy_options.get("collectStats"), False)

    stats = {"files_discovered": 0, "files_copied": 0, "items_copied": 0, "bytes_discovered": 0}
    mssparkutils.fs.mkdirs(destination_root)
    for entry in list_entries(source_root):
        target = join_uri(destination_root, file_name_from_path(entry.path))
        if collect_stats:
            files = list(iter_files(entry.path)) if is_directory(entry) else [entry]
            stats["files_discovered"] += len(files)
            stats["bytes_discovered"] += sum(entry_size(file_entry) for file_entry in files)
        if dry_run:
            continue
        if overwrite and path_exists(target):
            mssparkutils.fs.rm(target, True)
        mssparkutils.fs.cp(entry.path, target, True)
        stats["items_copied"] += 1
    return stats


def run_backup_job(job: dict[str, Any], now: datetime, run_id: str) -> dict[str, Any]:
    source_root = build_onelake_root(job)
    destination_root = format_destination_path(job, now, run_id)
    copy_options = job.get("copy", {})
    dry_run = parse_bool(copy_options.get("dryRun"), False)
    includes = copy_options.get("includePatterns", []) or []
    excludes = copy_options.get("excludePatterns", []) or []

    print(f"Starting job {job['id']}")
    print(f"  source      : {source_root}")
    print(f"  destination : {destination_root}")
    print(f"  dry_run     : {dry_run}")

    if includes or excludes:
        stats = copy_with_filters(source_root, destination_root, copy_options)
    else:
        stats = copy_top_level_items(source_root, destination_root, copy_options)

    return {
        "job_id": job["id"],
        "workspace": str(job.get("source", {}).get("workspace", job.get("source", {}).get("workspaceReference", ""))),
        "status": "DryRun" if dry_run else "Succeeded",
        "last_attempt_utc": iso_utc(now),
        "last_success_utc": None if dry_run else iso_utc(now),
        "last_error": "",
        "destination_path": destination_root,
        **stats,
    }

# %%
def selected_jobs(config: dict[str, Any]) -> list[dict[str, Any]]:
    selected = {item.strip() for item in jobIds.split(",") if item.strip()}
    jobs = []
    for job in config.get("jobs", []):
        if not parse_bool(job.get("enabled"), True):
            continue
        if selected and job.get("id") not in selected:
            continue
        jobs.append(job)
    return jobs


def main() -> None:
    require_fabric_runtime()
    now = utc_now()
    run_id = now.strftime("%Y%m%dT%H%M%SZ")
    config = load_config(configPath)
    configured_state_path = config.get("settings", {}).get("statePath") or statePath
    configured_audit_path = config.get("settings", {}).get("auditPath") or auditPath
    state = read_state(configured_state_path)
    failures = []

    for job in selected_jobs(config):
        job_id = job["id"]
        due, reason = is_due(job, state.get(job_id, {}), now)
        print(f"Job {job_id}: due={due}. Reason: {reason}")
        if not due:
            continue

        started = utc_now()
        try:
            result = run_backup_job(job, now, run_id)
            result["last_attempt_utc"] = iso_utc(started)
            if result["status"] == "Succeeded":
                result["last_success_utc"] = iso_utc(utc_now())
            state[job_id] = result
        except Exception as exc:
            failures.append(job_id)
            result = {
                "job_id": job_id,
                "workspace": str(job.get("source", {}).get("workspace", "")),
                "status": "Failed",
                "last_attempt_utc": iso_utc(started),
                "last_success_utc": state.get(job_id, {}).get("last_success_utc"),
                "last_error": f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"[:30000],
                "destination_path": "",
                "files_discovered": 0,
                "files_copied": 0,
                "items_copied": 0,
                "bytes_discovered": 0,
            }
            state[job_id] = result
            print(result["last_error"])

        finished = utc_now()
        audit_record = {
            **result,
            "run_id": run_id,
            "started_utc": iso_utc(started),
            "finished_utc": iso_utc(finished),
            "duration_seconds": int((finished - started).total_seconds()),
            "dry_run": result["status"] == "DryRun",
        }
        append_audit(configured_audit_path, audit_record)
        write_state(configured_state_path, state)

    if failures and failOnJobError:
        raise RuntimeError(f"OneLake backup failed for jobs: {', '.join(failures)}")


main()
