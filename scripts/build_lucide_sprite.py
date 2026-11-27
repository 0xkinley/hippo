"""Build the dashboard sprite from a local copy of the pinned lucide-static npm tarball."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tarfile

UI = Path(__file__).resolve().parents[1] / "evolab/ui"
VERSION = "0.468.0"
ARCHIVE_SHA256 = "d87c47325f0b2ac3ad2d6f056889da32b8f1216eafe4ed6534bc02786effe8cc"
ICON_REFERENCE = re.compile(r"""(?:\buiIcon\(\s*|\bdata-ui-icon=)["']([a-z][a-z0-9-]*)["']""")


def build(archive_path):
    if hashlib.sha256(archive_path.read_bytes()).hexdigest() != ARCHIVE_SHA256:
        raise ValueError(f"Expected the lucide-static@{VERSION} npm tarball")
    with tarfile.open(archive_path, "r:gz") as archive:
        sprite = archive.extractfile("package/sprite.svg").read().decode()
        license_text = archive.extractfile("package/LICENSE").read()

    names = {name for file in UI.iterdir() if file.suffix in {".html", ".js"}
             for name in ICON_REFERENCE.findall(file.read_text())}
    symbols = {match[1]: match[0] for match in
               re.finditer(r'    <symbol id="([^"]+)">.*?</symbol>', sprite, re.DOTALL)}
    missing = names - symbols.keys()
    if missing:
        raise ValueError(f"Unknown Lucide symbols: {sorted(missing)}")
    header, body = sprite.split("  <defs>\n", 1)
    footer = body[body.index("  </defs>"):]
    subset = header + "  <defs>\n" + "\n".join(symbols[name] for name in sorted(names)) + "\n" + footer
    directory = UI / "vendor/lucide"
    directory.mkdir(parents=True, exist_ok=True)
    files = {"lucide.svg": subset.encode(), "LICENSE": license_text}
    for name, data in files.items():
        (directory / name).write_bytes(data)
    manifest = {
        "source": f"https://registry.npmjs.org/lucide-static/-/lucide-static-{VERSION}.tgz",
        "version": VERSION,
        "archive_sha256": ARCHIVE_SHA256,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_path", type=Path)
    build(parser.parse_args().archive_path)
