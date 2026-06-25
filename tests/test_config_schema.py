import json
import unittest
from pathlib import Path


class ConfigSchemaTests(unittest.TestCase):
    def setUp(self):
        self.config_path = Path(__file__).resolve().parents[1] / "config" / "onelake-backup-config.sample.json"
        self.config = json.loads(self.config_path.read_text(encoding="utf-8"))

    def test_config_has_workspace_level_jobs(self):
        self.assertEqual("2.0", self.config["version"])
        self.assertGreaterEqual(len(self.config["jobs"]), 1)
        first_job = self.config["jobs"][0]
        self.assertEqual("DC Logicalis", first_job["source"]["workspace"])
        self.assertEqual("", first_job["source"]["path"])
        self.assertNotIn("item", first_job["source"])

    def test_destination_paths_are_adls_abfss_templates(self):
        for job in self.config["jobs"]:
            destination = job["destination"]["pathTemplate"]
            self.assertTrue(destination.startswith("abfss://"), job["id"])
            self.assertIn("{workspace}", destination)

    def test_job_ids_are_unique(self):
        job_ids = [job["id"] for job in self.config["jobs"]]
        self.assertEqual(len(job_ids), len(set(job_ids)))

    def test_supported_schedule_types(self):
        supported = {"daily", "weekly", "hourly", "manual"}
        for job in self.config["jobs"]:
            self.assertIn(job["schedule"]["type"], supported)


if __name__ == "__main__":
    unittest.main()
