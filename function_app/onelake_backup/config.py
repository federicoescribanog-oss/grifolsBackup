from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from azure.identity import DefaultAzureCredential
from azure.storage.blob import BlobServiceClient

from onelake_backup.models import BackupConfig


class Settings:
    def __init__(self) -> None:
        self.config_source = os.getenv("CONFIG_SOURCE", "blob").lower()
        self.config_file_path = os.getenv("CONFIG_FILE_PATH", "config/backup-config.json")
        self.config_blob_account_url = os.getenv("CONFIG_BLOB_ACCOUNT_URL", "")
        self.config_container_name = os.getenv("CONFIG_CONTAINER_NAME", "onelake-backup-config")
        self.config_blob_name = os.getenv("CONFIG_BLOB_NAME", "backup-config.json")
        self.target_blob_account_url = os.getenv("TARGET_BLOB_ACCOUNT_URL", "")
        self.state_table_account_url = os.getenv("STATE_TABLE_ACCOUNT_URL", "")
        self.state_table_name = os.getenv("STATE_TABLE_NAME", "OneLakeBackupState")
        self.onelake_account_url = os.getenv("ONELAKE_ACCOUNT_URL", "https://onelake.dfs.fabric.microsoft.com")
        self.log_level = os.getenv("LOG_LEVEL", "INFO").upper()

    def validate_runtime(self) -> None:
        if self.config_source == "blob" and not self.config_blob_account_url:
            raise ValueError("CONFIG_BLOB_ACCOUNT_URL is required when CONFIG_SOURCE=blob")
        if not self.target_blob_account_url:
            raise ValueError("TARGET_BLOB_ACCOUNT_URL is required")
        if not self.state_table_account_url:
            raise ValueError("STATE_TABLE_ACCOUNT_URL is required")


class ConfigLoader:
    def __init__(self, settings: Settings, credential: DefaultAzureCredential) -> None:
        self._settings = settings
        self._credential = credential

    def load(self) -> BackupConfig:
        if self._settings.config_source == "file":
            raw_config = self._load_from_file(self._settings.config_file_path)
        elif self._settings.config_source == "blob":
            raw_config = self._load_from_blob()
        else:
            raise ValueError("CONFIG_SOURCE must be either 'file' or 'blob'")

        return BackupConfig.from_dict(raw_config)

    @staticmethod
    def _load_from_file(path: str) -> dict[str, Any]:
        config_path = Path(path)
        if not config_path.is_absolute():
            config_path = Path.cwd() / config_path
        with config_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def _load_from_blob(self) -> dict[str, Any]:
        service_client = BlobServiceClient(
            account_url=self._settings.config_blob_account_url,
            credential=self._credential,
        )
        blob_client = service_client.get_blob_client(
            container=self._settings.config_container_name,
            blob=self._settings.config_blob_name,
        )
        data = blob_client.download_blob().readall()
        return json.loads(data.decode("utf-8"))
