import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "function_app"))

from onelake_backup.engine import OneLakeBackupEngine
from onelake_backup.models import BackupJobConfig


class EngineHelperTests(unittest.TestCase):
    def _job(self):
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

    def test_relative_path_uses_configured_source_root(self):
        relative_path = OneLakeBackupEngine._relative_path(
            "FinanceLakehouse.Lakehouse/Files/Curated",
            "FinanceLakehouse.Lakehouse/Files/Curated/Sales/part-0001.parquet",
        )

        self.assertEqual("Sales/part-0001.parquet", relative_path)

    def test_filters_include_and_exclude_relative_paths(self):
        include = []
        exclude = [__import__("re").compile("(^|/)tmp/")]

        self.assertTrue(OneLakeBackupEngine._matches_filters("sales/file.parquet", include, exclude))
        self.assertFalse(OneLakeBackupEngine._matches_filters("sales/tmp/file.parquet", include, exclude))

    def test_destination_prefix_placeholders(self):
        prefix = OneLakeBackupEngine._format_destination_prefix(
            self._job(),
            datetime(2026, 6, 4, 2, 3, 0, tzinfo=timezone.utc),
        )

        self.assertEqual(
            "fabric/Finance Workspace/FinanceLakehouse/2026/06/04/20260604T020300Z",
            prefix,
        )


if __name__ == "__main__":
    unittest.main()
