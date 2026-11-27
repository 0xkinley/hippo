import hashlib
import json
from pathlib import Path
import re
import unittest

from evolab.server import STATIC
from scripts import build_ui_fonts


UI = Path(__file__).resolve().parents[1] / "evolab" / "ui"


class UIFontsTest(unittest.TestCase):
    def test_woff2s_and_licenses_match_pins_and_static_routes(self):
        manifest = json.loads((UI / "fonts" / "manifest.json").read_text())
        self.assertEqual(manifest["upstream"], build_ui_fonts.BASE)
        self.assertRegex(build_ui_fonts.REVISION, r"^[0-9a-f]{40}$")
        self.assertEqual({item["source"]: item["source_sha256"] for item in manifest["files"].values()},
                         build_ui_fonts.SOURCE_HASHES)
        self.assertEqual(set(manifest["files"]), {p.name for p in (UI / "fonts").iterdir()} - {"manifest.json"})
        for filename, entry in manifest["files"].items():
            with self.subTest(filename=filename):
                resource, mime = STATIC[f"/fonts/{filename}"]
                data = (UI / resource).read_bytes()
                self.assertEqual(len(data), entry["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), entry["sha256"])
                if filename.endswith(".woff2"):
                    self.assertEqual(data[:4], b"wOF2")
                    self.assertEqual(mime, "font/woff2")
                else:
                    self.assertIn(b"SIL OPEN FONT LICENSE", data)
                    self.assertEqual(mime, "text/plain")
                    self.assertEqual(entry["sha256"], entry["source_sha256"])

    def test_all_web_faces_have_local_sources_and_swap(self):
        css = (UI / "styles.css").read_text()
        faces = re.findall(r"@font-face\s*\{([^}]+)\}", css)
        fonts = {f"/fonts/{name}" for name, _ in build_ui_fonts.BUILDS.values()}
        urls = set()
        for face in faces:
            if "url(" in face:
                self.assertIn("font-display: swap", face)
                urls.update(re.findall(r'url\("([^"]+)"\)', face))
            else:
                for descriptor in ("local(", "size-adjust:", "ascent-override:", "descent-override:", "line-gap-override:"):
                    self.assertIn(descriptor, face)
        self.assertEqual(urls, fonts)
        for page in ("index", "terms", "privacy"):
            html = (UI / f"{page}.html").read_text()
            preloads = re.findall(r'<link\b[^>]+rel="preload"[^>]*>', html)
            self.assertEqual({re.search(r'href="([^"]+)"', tag)[1] for tag in preloads},
                             {"/fonts/bricolage-grotesque.woff2", "/fonts/figtree.woff2"})
            for tag in preloads:
                self.assertIn('as="font"', tag)
                self.assertIn('type="font/woff2"', tag)
                self.assertIn("crossorigin", tag)


if __name__ == "__main__":
    unittest.main()
