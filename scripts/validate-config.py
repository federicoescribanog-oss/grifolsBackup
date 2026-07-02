#!/usr/bin/env python3
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = ROOT / "scripts" / "run_onelake_azcopy_backup.py"
spec = importlib.util.spec_from_file_location("azcopy_runner", RUNNER_PATH)
runner = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = runner
assert spec.loader is not None
spec.loader.exec_module(runner)


def validate(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    runner.validate_config(data)
    for job in data["jobs"]:
        source = runner.build_onelake_url(job)
        destination = runner.format_destination_url(job, runner.utc_now(), "VALIDATION")
        if not source.startswith("https://onelake.dfs.fabric.microsoft.com/"):
            raise SystemExit(f"ERROR: job {job['id']} source is not a OneLake DFS URL: {source}")
        if not destination.startswith("https://") or ".dfs.core.windows.net/" not in destination:
            raise SystemExit(f"ERROR: job {job['id']} destination is not an ADLS Gen2 DFS URL: {destination}")
    print(f"OK: {path} contains {len(data['jobs'])} AzCopy jobs")


if __name__ == "__main__":
    validate(Path(sys.argv[1] if len(sys.argv) > 1 else "config/onelake-azcopy-config.sample.json"))
