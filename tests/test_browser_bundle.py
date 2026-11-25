import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from evolab import server


class ClinicalAssetTests(unittest.TestCase):
    def test_bundle_rebuild_includes_only_pure_code_and_matches_shipped_bytes(self):
        with tempfile.TemporaryDirectory() as output:
            subprocess.run([sys.executable, str(server.UI.parents[1] / "scripts/build_browser_bundle.py"),
                            "--output", output], check=True)
            for file in ("manifest.json", "evolab_clinical.zip"):
                self.assertEqual((Path(output) / file).read_bytes(), (server.UI / "py" / file).read_bytes())

    def test_versioned_vendor_files_match_their_checked_in_hashes_and_routes(self):
        folder = server.UI / server.PYODIDE_BASE
        manifest = json.loads((folder / "manifest.json").read_text())
        assets = server.runtime_assets()
        for name, expected in manifest["files"].items():
            file, mime = assets["/" + server.PYODIDE_BASE + "/" + name]
            self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), expected, name)
            if name.endswith(".wasm"):
                self.assertEqual(mime, "application/wasm")
