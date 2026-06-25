import logging
from datetime import datetime, timedelta, timezone

import azure.functions as func
from azure.identity import DefaultAzureCredential

from onelake_backup.config import ConfigLoader, Settings
from onelake_backup.engine import BackupJobFailed, OneLakeBackupEngine
from onelake_backup.models import BackupJobConfig, BackupJobState
from onelake_backup.scheduler import is_job_due
from onelake_backup.state import StateStore, utc_now


app = func.FunctionApp()

# If a job is still marked "Running" and its last attempt started less than
# this long ago, assume another invocation is genuinely still working on it
# and skip it this tick. Past this threshold, treat it as stuck (e.g. the
# host recycled mid-run) and make it eligible again.
STALE_RUNNING_THRESHOLD = timedelta(hours=3)


@app.timer_trigger(
    schedule="%BACKUP_CONTROLLER_CRON%",
    arg_name="timer",
    run_on_startup=False,
    use_monitor=True,
)
def onelake_backup_controller(timer: func.TimerRequest) -> None:
    settings = Settings()
    logging.getLogger().setLevel(settings.log_level)
    settings.validate_runtime()

    credential = DefaultAzureCredential()
    config = ConfigLoader(settings, credential).load()
    state_store = StateStore(settings.state_table_account_url, settings.state_table_name, credential)
    engine = OneLakeBackupEngine(
        credential=credential,
        onelake_account_url=settings.onelake_account_url,
        default_target_blob_account_url=settings.target_blob_account_url,
    )

    now = utc_now()
    if timer.past_due:
        logging.warning("OneLake backup controller is running later than scheduled.")

    logging.info("Starting OneLake backup controller. Configured jobs: %s", len(config.jobs))

    due: list[tuple[BackupJobConfig, BackupJobState]] = []
    for job in config.jobs:
        if not job.enabled:
            logging.info("Skipping disabled backup job %s", job.id)
            continue

        state = state_store.get_job_state(job.id)
        if not is_job_due(job.schedule, state, now):
            logging.info("Backup job %s is not due. Last success: %s", job.id, state.last_success_utc)
            continue

        if (
            state.status == "Running"
            and state.last_attempt_utc is not None
            and now - state.last_attempt_utc < STALE_RUNNING_THRESHOLD
        ):
            logging.info(
                "Backup job %s already started at %s; skipping to avoid a concurrent run.",
                job.id,
                state.last_attempt_utc,
            )
            continue

        due.append((job, state))

    if not due:
        logging.info("No backup jobs due on this tick.")
        return

    # Process only the most overdue job per tick, so a single invocation never
    # has to move an unbounded amount of data. Remaining due jobs are picked
    # up on subsequent ticks.
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    job, _ = min(due, key=lambda item: item[1].last_success_utc or epoch)

    logging.info("Selected backup job %s for this tick (%s due in total)", job.id, len(due))

    started_at = utc_now()
    state_store.mark_started(job.id, started_at)
    try:
        stats = engine.run_job(job, started_at.astimezone(timezone.utc))
        state_store.mark_succeeded(job.id, utc_now(), stats)
        logging.info("Backup job %s succeeded: %s", job.id, stats.as_dict())
    except BackupJobFailed as exc:
        state_store.mark_failed(job.id, utc_now(), exc, exc.stats)
        logging.exception("Backup job %s failed with partial stats: %s", job.id, exc.stats.as_dict())
        raise RuntimeError(f"OneLake backup failed for job: {job.id}") from exc
    except Exception as exc:
        state_store.mark_failed(job.id, utc_now(), exc)
        logging.exception("Backup job %s failed", job.id)
        raise RuntimeError(f"OneLake backup failed for job: {job.id}") from exc
