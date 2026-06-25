import json
import py_compile
import unittest
from pathlib import Path


class NotebookArtifactTests(unittest.TestCase):
    def test_notebook_sources_compile(self):
        root = Path(__file__).resolve().parents[1]
        for source in [
            root / "notebooks" / "01_onelake_workspace_backup.py",
            root / "notebooks" / "02_validate_onelake_workspace_access.py",
        ]:
            py_compile.compile(str(source), doraise=True)

    def test_ipynb_artifacts_are_valid_notebooks(self):
        root = Path(__file__).resolve().parents[1]
        for notebook in [
            root / "notebooks" / "01_onelake_workspace_backup.ipynb",
            root / "notebooks" / "02_validate_onelake_workspace_access.ipynb",
        ]:
            data = json.loads(notebook.read_text(encoding="utf-8"))
            self.assertEqual(4, data["nbformat"])
            self.assertGreater(len(data["cells"]), 1)
            self.assertTrue(any(cell["cell_type"] == "code" for cell in data["cells"]))


if __name__ == "__main__":
    unittest.main()
