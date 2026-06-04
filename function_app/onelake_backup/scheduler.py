from __future__ import annotations

from datetime import datetime, timezone

from croniter import croniter

from onelake_backup.models import BackupJobState


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _cron(schedule: str, base: datetime) -> croniter:
    fields = schedule.split()
    if len(fields) == 6:
        return croniter(schedule, base, second_at_beginning=True)
    if len(fields) == 5:
        return croniter(schedule, base)
    raise ValueError(f"Invalid cron expression '{schedule}'. Use 5 fields, or 6 fields with seconds first.")


def validate_schedule(schedule: str) -> None:
    _cron(schedule, datetime.now(timezone.utc))


def is_job_due(schedule: str, state: BackupJobState, now: datetime | None = None) -> bool:
    now = ensure_utc(now or datetime.now(timezone.utc))
    validate_schedule(schedule)
    if state.last_success_utc is None:
        return True

    last_success = ensure_utc(state.last_success_utc)
    previous_scheduled_run = _cron(schedule, now).get_prev(datetime)
    previous_scheduled_run = ensure_utc(previous_scheduled_run)
    return last_success < previous_scheduled_run
