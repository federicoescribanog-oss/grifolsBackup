import json
import unittest
from pathlib import Path


class AzCopyConfigSchemaTests(unittest.TestCase):
    def setUp(self):
        self.config_path = Path(__file__).resolve().parents[1] / "config" / "onelake-azcopy-config.sample.json"
        self.config = json.loads(self.config_path.read_text(encoding="utf-8"))

    def test_config_has_workspace_level_jobs(self):
        self.assertEqual("3.0", self.config["version"])
        first_job = self.config["jobs"][0]
        self.assertEqual("DC Logicalis", first_job["source"]["workspace"])
        self.assertEqual("", first_job["source"]["path"])
        self.assertNotIn("item", first_job["source"])

    def test_destination_paths_are_https_dfs_templates_for_azcopy(self):
        for job in self.config["jobs"]:
            destination = job["destination"]["urlTemplate"]
            self.assertTrue(destination.startswith("https://"), job["id"])
            self.assertIn(".dfs.core.windows.net/", destination)

    def test_job_ids_are_unique(self):
        job_ids = [job["id"] for job in self.config["jobs"]]
        self.assertEqual(len(job_ids), len(set(job_ids)))

    def test_supported_schedule_types(self):
        supported = {"daily", "weekly", "hourly", "manual"}
        for job in self.config["jobs"]:
            self.assertIn(job["schedule"]["type"], supported)

    def test_sample_jobs_do_not_filter_workspace_contents(self):
        for job in self.config["jobs"]:
            copy_config = job["copy"]
            self.assertNotIn("includePatterns", copy_config)
            self.assertNotIn("excludePatterns", copy_config)
            self.assertNotIn("includeRegex", copy_config)
            self.assertNotIn("excludeRegex", copy_config)


if __name__ == "__main__":
    unittest.main()
