from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.lower() in {"1", "true", "yes", "y"}
    return bool(value)


def _as_int(value: Any, default: int) -> int:
    if value is None:
        return default
    return int(value)


def normalize_path(path: str | None) -> str:
    if not path:
        return ""
    return "/".join(part for part in path.replace("\\", "/").split("/") if part)


@dataclass(frozen=True)
class SourceConfig:
    workspace: str
    item: str | None = None
    item_type: str | None = None
    path: str = ""
    recursive: bool = True
    include_patterns: tuple[str, ...] = field(default_factory=tuple)
    exclude_patterns: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SourceConfig":
        workspace = str(data.get("workspace", "")).strip()
        if not workspace:
            raise ValueError("source.workspace is required")

        item = str(data.get("item", "")).strip() or None
        item_type = str(data.get("itemType", data.get("item_type", ""))).strip() or None
        if item and item_type is None:
            item_type = "Lakehouse"

        default_path = "Files" if item else ""
        return cls(
            workspace=workspace,
            item=item,
            item_type=item_type,
            path=normalize_path(str(data.get("path", default_path))),
            recursive=_as_bool(data.get("recursive"), True),
            include_patterns=tuple(data.get("includePatterns", data.get("include_patterns", [])) or []),
            exclude_patterns=tuple(data.get("excludePatterns", data.get("exclude_patterns", [])) or []),
        )

    @property
    def is_workspace_scope(self) -> bool:
        return self.item is None

    @property
    def item_root(self) -> str | None:
        if self.item is None:
            return None
        return f"{self.item}.{self.item_type}" if self.item_type else self.item

    @property
    def onelake_path(self) -> str:
        if self.item_root:
            return normalize_path(f"{self.item_root}/{self.path}") if self.path else self.item_root
        return normalize_path(self.path)

    @property
    def scope_label(self) -> str:
        if self.item_root:
            return f"{self.workspace}/{self.item_root}/{self.path}" if self.path else f"{self.workspace}/{self.item_root}"
        return f"{self.workspace}/{self.path}" if self.path else self.workspace


@dataclass(frozen=True)
class DestinationConfig:
    container: str
    prefix: str
    storage_account_url: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DestinationConfig":
        container = str(data.get("container", "")).strip()
        if not container:
            raise ValueError("destination.container is required")
        return cls(
            container=container,
            prefix=normalize_path(str(data.get("prefix", ""))),
            storage_account_url=(str(data.get("storageAccountUrl", data.get("storage_account_url", ""))).strip() or None),
        )


@dataclass(frozen=True)
class BackupOptions:
    overwrite: bool = True
    skip_unchanged: bool = True
    max_workers: int = 8
    dry_run: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "BackupOptions":
        data = data or {}
        return cls(
            overwrite=_as_bool(data.get("overwrite"), True),
            skip_unchanged=_as_bool(data.get("skipUnchanged", data.get("skip_unchanged")), True),
            max_workers=max(1, _as_int(data.get("maxWorkers", data.get("max_workers")), 8)),
            dry_run=_as_bool(data.get("dryRun", data.get("dry_run")), False),
        )


@dataclass(frozen=True)
class BackupJobConfig:
    id: str
    enabled: bool
    schedule: str
    source: SourceConfig
    destination: DestinationConfig
    options: BackupOptions = field(default_factory=BackupOptions)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BackupJobConfig":
        job_id = str(data.get("id", "")).strip()
        if not job_id:
            raise ValueError("job.id is required")
        schedule = str(data.get("schedule", "")).strip()
        if not schedule:
            raise ValueError(f"job {job_id}: schedule is required")
        return cls(
            id=job_id,
            enabled=_as_bool(data.get("enabled"), True),
            schedule=schedule,
            source=SourceConfig.from_dict(data.get("source", {})),
            destination=DestinationConfig.from_dict(data.get("destination", {})),
            options=BackupOptions.from_dict(data.get("options")),
        )


@dataclass(frozen=True)
class BackupConfig:
    jobs: tuple[BackupJobConfig, ...]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BackupConfig":
        jobs = tuple(BackupJobConfig.from_dict(job) for job in data.get("jobs", []))
        if not jobs:
            raise ValueError("At least one backup job must be configured")
        job_ids = [job.id for job in jobs]
        duplicate_ids = {job_id for job_id in job_ids if job_ids.count(job_id) > 1}
        if duplicate_ids:
            raise ValueError(f"Duplicated job ids: {', '.join(sorted(duplicate_ids))}")
        return cls(jobs=jobs)


@dataclass
class BackupJobState:
    job_id: str
    last_success_utc: datetime | None = None
    last_attempt_utc: datetime | None = None
    status: str = "NeverRun"
    last_error: str | None = None

    @staticmethod
    def _parse_datetime(value: Any) -> datetime | None:
        if not value:
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))

    @classmethod
    def from_entity(cls, job_id: str, entity: dict[str, Any] | None) -> "BackupJobState":
        if not entity:
            return cls(job_id=job_id)
        return cls(
            job_id=job_id,
            last_success_utc=cls._parse_datetime(entity.get("last_success_utc")),
            last_attempt_utc=cls._parse_datetime(entity.get("last_attempt_utc")),
            status=str(entity.get("status", "NeverRun")),
            last_error=entity.get("last_error"),
        )


@dataclass
class CopyStats:
    files_discovered: int = 0
    copied: int = 0
    skipped: int = 0
    failed: int = 0
    bytes_copied: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "files_discovered": self.files_discovered,
            "copied": self.copied,
            "skipped": self.skipped,
            "failed": self.failed,
            "bytes_copied": self.bytes_copied,
        }
