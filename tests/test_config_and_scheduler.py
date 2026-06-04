import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "function_app"))

from onelake_backup.models import BackupConfig, BackupJobState
from onelake_backup.scheduler import is_job_due


class ConfigAndSchedulerTests(unittest.TestCase):
    def test_sample_config_is_valid(self):
        config_path = Path(__file__).resolve().parents[1] / "config" / "backup-config.sample.json"
        config = BackupConfig.from_dict(json.loads(config_path.read_text(encoding="utf-8")))

        self.assertEqual(2, len(config.jobs))
        self.assertEqual("Finance Workspace", config.jobs[0].source.workspace)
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
