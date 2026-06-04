import logging
from datetime import timezone

import azure.functions as func
from azure.identity import DefaultAzureCredential

from onelake_backup.config import ConfigLoader, Settings
from onelake_backup.engine import BackupJobFailed, OneLakeBackupEngine
from onelake_backup.scheduler import is_job_due
from onelake_backup.state import StateStore, utc_now


app = func.FunctionApp()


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
    failed_jobs: list[str] = []
    for job in config.jobs:
        if not job.enabled:
            logging.info("Skipping disabled backup job %s", job.id)
            continue

        state = state_store.get_job_state(job.id)
        if not is_job_due(job.schedule, state, now):
            logging.info("Backup job %s is not due. Last success: %s", job.id, state.last_success_utc)
            continue

        started_at = utc_now()
        state_store.mark_started(job.id, started_at)
        try:
            stats = engine.run_job(job, started_at.astimezone(timezone.utc))
            state_store.mark_succeeded(job.id, utc_now(), stats)
            logging.info("Backup job %s succeeded: %s", job.id, stats.as_dict())
        except BackupJobFailed as exc:
            state_store.mark_failed(job.id, utc_now(), exc, exc.stats)
            failed_jobs.append(job.id)
            logging.exception("Backup job %s failed with partial stats: %s", job.id, exc.stats.as_dict())
        except Exception as exc:
            state_store.mark_failed(job.id, utc_now(), exc)
            failed_jobs.append(job.id)
            logging.exception("Backup job %s failed", job.id)

    if failed_jobs:
        raise RuntimeError(f"OneLake backup failed for jobs: {', '.join(failed_jobs)}")
