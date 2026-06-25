from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient
from azure.storage.filedatalake import DataLakeServiceClient

from onelake_backup.models import BackupJobConfig, CopyStats, normalize_path


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class SourceFile:
    path: str
    relative_path: str
    size: int
    last_modified: datetime | None


class BackupJobFailed(RuntimeError):
    def __init__(self, message: str, stats: CopyStats) -> None:
        super().__init__(message)
        self.stats = stats


class OneLakeBackupEngine:
    def __init__(
        self,
        credential: DefaultAzureCredential,
        onelake_account_url: str,
        default_target_blob_account_url: str,
    ) -> None:
        self._credential = credential
        self._onelake = DataLakeServiceClient(account_url=onelake_account_url, credential=credential)
        self._default_target_blob_account_url = default_target_blob_account_url

    def run_job(self, job: BackupJobConfig, run_started_at: datetime) -> CopyStats:
        source_fs = self._onelake.get_file_system_client(file_system=job.source.workspace)
        target_service = BlobServiceClient(
            account_url=job.destination.storage_account_url or self._default_target_blob_account_url,
            credential=self._credential,
        )
        target_container = target_service.get_container_client(job.destination.container)
        try:
            target_container.create_container()
        except ResourceExistsError:
            pass

        destination_prefix = self._format_destination_prefix(job, run_started_at)
        include_patterns = [re.compile(pattern) for pattern in job.source.include_patterns]
        exclude_patterns = [re.compile(pattern) for pattern in job.source.exclude_patterns]

        stats = CopyStats()
        source_files = list(self._iter_source_files(source_fs, job, include_patterns, exclude_patterns))
        stats.files_discovered = len(source_files)

        if job.options.dry_run:
            stats.skipped = stats.files_discovered
            LOGGER.info("Job %s is dry-run. Files discovered: %s", job.id, stats.files_discovered)
            return stats

        with ThreadPoolExecutor(max_workers=job.options.max_workers) as executor:
            futures = [
                executor.submit(
                    self._copy_one_file,
                    source_fs,
                    target_container,
                    source_file,
                    destination_prefix,
                    job,
                )
                for source_file in source_files
            ]
            for future in as_completed(futures):
                try:
                    outcome, bytes_copied = future.result()
                    if outcome == "copied":
                        stats.copied += 1
                        stats.bytes_copied += bytes_copied
                    elif outcome == "skipped":
                        stats.skipped += 1
                except Exception:
                    stats.failed += 1
                    LOGGER.exception("File copy failed for job %s", job.id)

        if stats.failed:
            raise BackupJobFailed(f"Job {job.id} finished with {stats.failed} failed files", stats)
        return stats

    def _iter_source_files(
        self,
        source_fs: Any,
        job: BackupJobConfig,
        include_patterns: list[re.Pattern[str]],
        exclude_patterns: list[re.Pattern[str]],
    ):
        source_root = job.source.onelake_path
        paths = (
            source_fs.get_paths(path=source_root, recursive=job.source.recursive)
            if source_root
            else source_fs.get_paths(recursive=job.source.recursive)
        )
        for path_properties in paths:
            is_directory = bool(getattr(path_properties, "is_directory", False))
            if is_directory:
                continue

            source_path = normalize_path(path_properties.name)
            relative_path = self._relative_path(source_root, source_path)
            if not relative_path:
                continue
            if not self._matches_filters(relative_path, include_patterns, exclude_patterns):
                continue

            yield SourceFile(
                path=source_path,
                relative_path=relative_path,
                size=int(getattr(path_properties, "content_length", 0) or getattr(path_properties, "size", 0) or 0),
                last_modified=getattr(path_properties, "last_modified", None),
            )

    @staticmethod
    def _relative_path(source_root: str, source_path: str) -> str:
        source_root = normalize_path(source_root)
        source_path = normalize_path(source_path)
        if not source_root:
            return source_path
        if source_path == source_root:
            return source_path.split("/")[-1]
        prefix = f"{source_root}/"
        if source_path.startswith(prefix):
            return source_path[len(prefix) :]
        return source_path

    @staticmethod
    def _matches_filters(
        relative_path: str,
        include_patterns: list[re.Pattern[str]],
        exclude_patterns: list[re.Pattern[str]],
    ) -> bool:
        if include_patterns and not any(pattern.search(relative_path) for pattern in include_patterns):
            return False
        return not any(pattern.search(relative_path) for pattern in exclude_patterns)

    def _copy_one_file(
        self,
        source_fs: Any,
        target_container: Any,
        source_file: SourceFile,
        destination_prefix: str,
        job: BackupJobConfig,
    ) -> tuple[str, int]:
        destination_blob_name = normalize_path(f"{destination_prefix}/{source_file.relative_path}")
        blob_client = target_container.get_blob_client(destination_blob_name)

        if self._should_skip(blob_client, source_file, job):
            LOGGER.info("Skipping unchanged file %s", source_file.path)
            return "skipped", 0

        source_client = source_fs.get_file_client(source_file.path)
        downloader = source_client.download_file()
        metadata = {
            "backup_job_id": quote(job.id, safe=""),
            "onelake_workspace": quote(job.source.workspace, safe=""),
            "onelake_item": quote(job.source.item or "", safe=""),
            "onelake_scope": quote(job.source.scope_label, safe=""),
            "onelake_path": quote(source_file.path, safe=""),
            "onelake_size": str(source_file.size),
            "onelake_last_modified_utc": self._metadata_datetime(source_file.last_modified),
        }
        try:
            blob_client.upload_blob(
                data=downloader.chunks(),
                overwrite=job.options.overwrite,
                metadata=metadata,
            )
        except ResourceExistsError:
            return "skipped", 0

        LOGGER.info("Copied OneLake file %s to blob %s", source_file.path, destination_blob_name)
        return "copied", source_file.size

    @staticmethod
    def _should_skip(blob_client: Any, source_file: SourceFile, job: BackupJobConfig) -> bool:
        try:
            properties = blob_client.get_blob_properties()
        except ResourceNotFoundError:
            return False

        if not job.options.overwrite:
            return True
        if not job.options.skip_unchanged:
            return False

        metadata = properties.metadata or {}
        return (
            int(properties.size or 0) == source_file.size
            and metadata.get("onelake_size") == str(source_file.size)
            and metadata.get("onelake_last_modified_utc") == OneLakeBackupEngine._metadata_datetime(source_file.last_modified)
        )

    @staticmethod
    def _metadata_datetime(value: datetime | None) -> str:
        if value is None:
            return "unknown"
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    @staticmethod
    def _format_destination_prefix(job: BackupJobConfig, run_started_at: datetime) -> str:
        run_started_at = run_started_at.astimezone(timezone.utc)
        values = {
            "workspace": job.source.workspace,
            "item": job.source.item or "",
            "item_type": job.source.item_type or "",
            "job_id": job.id,
            "yyyy": run_started_at.strftime("%Y"),
            "MM": run_started_at.strftime("%m"),
            "dd": run_started_at.strftime("%d"),
            "HH": run_started_at.strftime("%H"),
            "mm": run_started_at.strftime("%M"),
            "run_id": run_started_at.strftime("%Y%m%dT%H%M%SZ"),
        }
        return normalize_path(job.destination.prefix.format_map(_SafeFormat(values)))


class _SafeFormat(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"
