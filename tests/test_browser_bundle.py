import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from evolab import clinical_assets, server
from scripts import fetch_pyodide


class ClinicalAssetTests(unittest.TestCase):
    def test_bundle_rebuild_includes_only_pure_code_and_matches_shipped_bytes(self):
        with tempfile.TemporaryDirectory() as output:
            subprocess.run([sys.executable, str(server.UI.parents[1] / "scripts/build_browser_bundle.py"),
                            "--output", output], check=True)
            for file in ("manifest.json", "evolab_clinical.zip"):
                self.assertEqual((Path(output) / file).read_bytes(), (server.UI / "py" / file).read_bytes())

    def test_versioned_vendor_files_match_their_checked_in_hashes_and_routes(self):
        folder = server.UI / server.PYODIDE_BASE
        manifest = json.loads(clinical_assets.MANIFEST.read_text())
        self.assertEqual(clinical_assets.MANIFEST.read_bytes(), (folder / "manifest.json").read_bytes(),
                         "Run python3 scripts/fetch_pyodide.py before the dashboard tests.")
        assets = server.runtime_assets()
        for name, expected in manifest["files"].items():
            file, mime = assets["/" + server.PYODIDE_BASE + "/" + name]
            self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), expected, name)
            if name.endswith(".wasm"):
                self.assertEqual(mime, "application/wasm")

    def test_install_rejects_corrupt_build_before_modifying_existing_runtime(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            asset = "clinical-packages.data.gz"
            good = b"fixture runtime"
            pinned = {"files": {asset: hashlib.sha256(good).hexdigest()}}
            manifest = root / "release.json"
            fetch_pyodide.document(manifest, pinned)
            old, stage = root / "installed", root / "build"
            for folder in (old, stage):
                folder.mkdir()
                (folder / asset).write_bytes(good)
                (folder / "manifest.json").write_bytes(manifest.read_bytes())

            (stage / asset).write_bytes(b"changed")
            with patch.object(fetch_pyodide, "MANIFEST", manifest):
                with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                    fetch_pyodide.install(stage, old, pinned)
                forged = {"files": {asset: fetch_pyodide.sha(stage / asset)}}
                fetch_pyodide.document(stage / "manifest.json", forged)
                with self.assertRaisesRegex(ValueError, "committed manifest"):
                    fetch_pyodide.install(stage, old, pinned)
                self.assertEqual((old / asset).read_bytes(), good)

    def test_an_installed_runtime_verifies_offline_and_an_unpinned_file_is_rejected(self):
        pinned = json.loads(clinical_assets.MANIFEST.read_text())
        with patch.object(fetch_pyodide, "urlopen", side_effect=AssertionError("Unexpected download")):
            fetch_pyodide.fetch(None, None, clinical_assets.DIRECTORY, pinned)
        with tempfile.TemporaryDirectory() as scratch:
            extra = Path(scratch) / "unexpected.js"
            extra.write_text("")
            with self.assertRaisesRegex(ValueError, "file set"):
                fetch_pyodide.verify_runtime(extra.parent, pinned)
