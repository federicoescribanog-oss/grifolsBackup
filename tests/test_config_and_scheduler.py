import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "function_app"))

from onelake_backup.models import BackupConfig, BackupJobState
from onelake_backup.scheduler import is_job_due


class ConfigAndSchedulerTests(unittest.TestCase):
    def test_sample_config_is_valid_and_defaults_to_workspace_scope(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "backup-config.sample.json"
        config = BackupConfig.from_dict(json.loads(config_path.read_text(encoding="utf-8")))

        self.assertEqual(3, len(config.jobs))
        workspace_job = config.jobs[0]
        self.assertEqual("DC Logicalis", workspace_job.source.workspace)
        self.assertTrue(workspace_job.source.is_workspace_scope)
        self.assertEqual("", workspace_job.source.onelake_path)
        self.assertEqual("fabric-workspaces/{workspace}/daily/{yyyy}/{MM}/{dd}", workspace_job.destination.prefix)

    def test_item_scope_still_supports_lakehouse_subfolder(self):
        config = BackupConfig.from_dict(
            {
                "jobs": [
                    {
                        "id": "finance-lakehouse",
                        "enabled": True,
                        "schedule": "0 2 * * *",
                        "source": {
                            "workspace": "Finance Workspace",
                            "item": "FinanceLakehouse",
                            "itemType": "Lakehouse",
                            "path": "Files/Curated",
                        },
                        "destination": {"container": "backups", "prefix": "fabric/{workspace}/{item}"},
                    }
                ]
            }
        )

        self.assertFalse(config.jobs[0].source.is_workspace_scope)
        self.assertEqual("FinanceLakehouse.Lakehouse/Files/Curated", config.jobs[0].source.onelake_path)

    def test_job_without_success_is_due(self):
        state = BackupJobState(job_id="daily")

        self.assertTrue(is_job_due("0 2 * * *", state, datetime(2026, 6, 4, 3, 0, tzinfo=timezone.utc)))

    def test_job_is_not_due_when_current_schedule_already_succeeded(self):
        state = BackupJobState(
            job_id="daily",
            last_success_utc=datetime(2026, 6, 4, 2, 30, tzinfo=timezone.utc),
        )

        self.assertFalse(is_job_due("0 2 * * *", state, datetime(2026, 6, 4, 3, 0, tzinfo=timezone.utc)))

    def test_job_is_due_when_previous_schedule_has_not_succeeded(self):
        state = BackupJobState(
            job_id="daily",
            last_success_utc=datetime(2026, 6, 3, 2, 30, tzinfo=timezone.utc),
        )

        self.assertTrue(is_job_due("0 2 * * *", state, datetime(2026, 6, 4, 3, 0, tzinfo=timezone.utc)))


if __name__ == "__main__":
    unittest.main()
