import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "onelake-azcopy-config.sample.json"
RUNNER = ROOT / "scripts" / "run_onelake_azcopy_backup.sh"
VALIDATOR = ROOT / "scripts" / "validate-config.sh"


class AzCopyShellRunnerTests(unittest.TestCase):
    def test_validate_only_accepts_sample_config(self):
        result = subprocess.run(
            [str(VALIDATOR), str(CONFIG)],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("jobs AzCopy", result.stdout)

    def test_plan_only_generates_dry_run_azcopy_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            audit = Path(tmp) / "audit.jsonl"
            result = subprocess.run(
                [
                    str(RUNNER),
                    "--config",
                    str(CONFIG),
                    "--state",
                    str(state),
                    "--audit",
                    str(audit),
                    "--job-ids",
                    "dc-logicalis-workspace-daily",
                    "--force-run",
                    "--run-as-of-utc",
                    "2026-07-02T10:00:00Z",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("azcopy copy", result.stdout)
        self.assertIn("https://onelake.dfs.fabric.microsoft.com/DC%20Logicalis", result.stdout)
        self.assertIn("fabric-workspaces/DC%20Logicalis/daily/2026/07/02", result.stdout)
        self.assertIn("--recursive=true", result.stdout)
        self.assertIn("--from-to=BlobFSBlobFS", result.stdout)
        self.assertIn("--dry-run", result.stdout)
        self.assertIn("Plan-only mode", result.stdout)


if __name__ == "__main__":
    unittest.main()
