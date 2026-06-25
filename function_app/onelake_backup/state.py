from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.data.tables import EdmType, EntityProperty, TableClient, UpdateMode
from azure.identity import DefaultAzureCredential

from onelake_backup.models import BackupJobState, CopyStats


PARTITION_KEY = "BackupJobs"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def row_key_for_job(job_id: str) -> str:
    return quote(job_id, safe="")


class StateStore:
    def __init__(self, table_account_url: str, table_name: str, credential: DefaultAzureCredential) -> None:
        self._client = TableClient(
            endpoint=table_account_url,
            table_name=table_name,
            credential=credential,
        )
        try:
            self._client.create_table()
        except ResourceExistsError:
            pass

    def get_job_state(self, job_id: str) -> BackupJobState:
        try:
            entity = self._client.get_entity(partition_key=PARTITION_KEY, row_key=row_key_for_job(job_id))
        except ResourceNotFoundError:
            return BackupJobState(job_id=job_id)
        return BackupJobState.from_entity(job_id, entity)

    def mark_started(self, job_id: str, started_at: datetime) -> None:
        self._upsert(
            job_id,
            {
                "status": "Running",
                "last_attempt_utc": format_utc(started_at),
                "last_error": "",
            },
        )

    def mark_succeeded(self, job_id: str, finished_at: datetime, stats: CopyStats) -> None:
        self._upsert(
            job_id,
            {
                "status": "Succeeded",
                "last_success_utc": format_utc(finished_at),
                "last_error": "",
                **stats.as_dict(),
            },
        )

    def mark_failed(self, job_id: str, finished_at: datetime, error: Exception, stats: CopyStats | None = None) -> None:
        payload: dict[str, Any] = {
            "status": "Failed",
            "last_error": str(error)[:30000],
            "last_failed_utc": format_utc(finished_at),
        }
        if stats:
            payload.update(stats.as_dict())
        self._upsert(job_id, payload)

    def _upsert(self, job_id: str, values: dict[str, Any]) -> None:
        entity = {
            "PartitionKey": PARTITION_KEY,
            "RowKey": row_key_for_job(job_id),
            "job_id": job_id,
            **values,
        }
        if "bytes_copied" in entity:
            entity["bytes_copied"] = EntityProperty(entity["bytes_copied"], EdmType.INT64)
        self._client.upsert_entity(entity=entity, mode=UpdateMode.MERGE)
