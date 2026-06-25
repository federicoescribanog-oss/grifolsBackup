import re
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "function_app"))

from onelake_backup.engine import OneLakeBackupEngine
from onelake_backup.models import BackupJobConfig


class EngineHelperTests(unittest.TestCase):
    def _workspace_job(self):
        return BackupJobConfig.from_dict(
            {
                "id": "dc-logicalis-daily",
                "enabled": True,
                "schedule": "0 2 * * *",
                "source": {
                    "workspace": "DC Logicalis",
                    "path": "",
                    "excludePatterns": ["(^|/)tmp/"],
                },
                "destination": {
                    "container": "backups",
                    "prefix": "fabric-workspaces/{workspace}/{yyyy}/{MM}/{dd}/{run_id}",
                },
            }
        )

    def _item_job(self):
        return BackupJobConfig.from_dict(
            {
                "id": "finance-daily",
                "enabled": True,
                "schedule": "0 2 * * *",
                "source": {
                    "workspace": "Finance Workspace",
                    "item": "FinanceLakehouse",
                    "itemType": "Lakehouse",
                    "path": "Files/Curated",
                    "excludePatterns": ["(^|/)tmp/"],
                },
                "destination": {
                    "container": "backups",
                    "prefix": "fabric/{workspace}/{item}/{yyyy}/{MM}/{dd}/{run_id}",
                },
            }
        )

    def test_relative_path_for_workspace_root_preserves_top_level_folder(self):
        relative_path = OneLakeBackupEngine._relative_path(
            "",
            "AdventureWorksLakehouse.Lakehouse/Files/Sales/part-0001.parquet",
        )

        self.assertEqual("AdventureWorksLakehouse.Lakehouse/Files/Sales/part-0001.parquet", relative_path)

    def test_relative_path_uses_configured_item_source_root(self):
        relative_path = OneLakeBackupEngine._relative_path(
            "FinanceLakehouse.Lakehouse/Files/Curated",
            "FinanceLakehouse.Lakehouse/Files/Curated/Sales/part-0001.parquet",
        )

        self.assertEqual("Sales/part-0001.parquet", relative_path)

    def test_filters_include_and_exclude_relative_paths(self):
        include = []
        exclude = [re.compile("(^|/)tmp/")]

        self.assertTrue(OneLakeBackupEngine._matches_filters("Lakehouse.Lakehouse/Files/file.parquet", include, exclude))
        self.assertFalse(OneLakeBackupEngine._matches_filters("Lakehouse.Lakehouse/Files/tmp/file.parquet", include, exclude))

    def test_workspace_destination_prefix_placeholders(self):
        prefix = OneLakeBackupEngine._format_destination_prefix(
            self._workspace_job(),
            datetime(2026, 6, 4, 2, 3, 0, tzinfo=timezone.utc),
        )

        self.assertEqual(
            "fabric-workspaces/DC Logicalis/2026/06/04/20260604T020300Z",
            prefix,
        )

    def test_item_destination_prefix_placeholders_still_work(self):
        prefix = OneLakeBackupEngine._format_destination_prefix(
            self._item_job(),
            datetime(2026, 6, 4, 2, 3, 0, tzinfo=timezone.utc),
        )

        self.assertEqual(
            "fabric/Finance Workspace/FinanceLakehouse/2026/06/04/20260604T020300Z",
            prefix,
        )


if __name__ == "__main__":
    unittest.main()
