import importlib.util
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = ROOT / "scripts" / "run_onelake_azcopy_backup.py"
spec = importlib.util.spec_from_file_location("azcopy_runner", RUNNER_PATH)
runner = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = runner
assert spec.loader is not None
spec.loader.exec_module(runner)


class AzCopyRunnerTests(unittest.TestCase):
    def setUp(self):
        self.config = json.loads((ROOT / "config" / "onelake-azcopy-config.sample.json").read_text(encoding="utf-8"))
        self.job = self.config["jobs"][0]
        self.now = datetime(2026, 7, 2, 10, 0, tzinfo=timezone.utc)

    def test_build_onelake_url_encodes_workspace_and_uses_workspace_root(self):
        url = runner.build_onelake_url(self.job)
        self.assertEqual("https://onelake.dfs.fabric.microsoft.com/DC%20Logicalis", url)

    def test_destination_url_formats_workspace_and_date(self):
        url = runner.format_destination_url(self.job, self.now, "20260702T100000Z")
        self.assertIn("https://<storage-account>.dfs.core.windows.net/fabric-onelake-backups", url)
        self.assertIn("fabric-workspaces/DC%20Logicalis/daily/2026/07/02", url)

    def test_due_when_no_previous_success(self):
        due, reason = runner.is_due(self.job, {}, self.now, False)
        self.assertTrue(due)
        self.assertIn("never succeeded", reason)

    def test_not_due_after_current_schedule_success(self):
        state = {"last_success_utc": "2026-07-02T02:05:00Z"}
        due, _ = runner.is_due(self.job, state, self.now, False)
        self.assertFalse(due)

    def test_azcopy_command_defaults_to_dry_run_without_execute(self):
        ctx = runner.RunContext(
            now=self.now,
            run_id="20260702T100000Z",
            force_run=True,
            job_ids=set(),
            azcopy_path="azcopy",
            execute=False,
        )
        command = runner.build_azcopy_command(
            self.job,
            "https://onelake.dfs.fabric.microsoft.com/DC%20Logicalis",
            "https://account.dfs.core.windows.net/container/prefix",
            ctx,
        )
        self.assertEqual(["azcopy", "copy"], command[:2])
        self.assertIn("--recursive=true", command)
        self.assertIn("--dry-run", command)
        self.assertIn("--from-to=BlobFSBlobFS", command)


if __name__ == "__main__":
    unittest.main()
