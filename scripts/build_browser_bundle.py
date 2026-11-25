"""Build the reproducible, storage-free Python package imported by the chart worker."""
import argparse
import ast
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "evolab/ui/py"
BLOCKED = {"storage", "lifecycle", "server", "socket", "urllib", "subprocess", "pathlib", "os", "shutil", "tempfile"}


def module_sources():
    """Walk application imports so a server-only dependency cannot slip into the worker."""
    sources = {"evolab/__init__.py": b""}
    queue = ["clinical_browser"]
    while queue:
        module = queue.pop()
        filename = "evolab/" + module + ".py"
        if filename in sources:
            continue
        data = (ROOT / filename).read_bytes()
        sources[filename] = data
        for item in ast.walk(ast.parse(data)):
            if isinstance(item, ast.ImportFrom):
                names = [item.module] if item.module else [alias.name for alias in item.names]
                if item.level:
                    queue.extend(names)
            elif isinstance(item, ast.Import):
                names = [alias.name for alias in item.names]
            else:
                continue
            if any(name.split(".")[0] in BLOCKED for name in names):
                raise ValueError(f"Server or operating-system dependency in {filename} at line {item.lineno}")
    return sources


def build(destination):
    raw = io.BytesIO()
    with ZipFile(raw, "w") as archive:
        for name, contents in sorted(module_sources().items()):
            info = ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.external_attr = 0o644 << 16
            archive.writestr(info, contents, compress_type=ZIP_DEFLATED, compresslevel=9)
    data = raw.getvalue()
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "evolab_clinical.zip").write_bytes(data)
    manifest = {"filename": "evolab_clinical.zip", "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    build(parser.parse_args().output)
