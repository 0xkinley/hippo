"""Install the build-time clinical runtime using the SHA-256 manifest in Git."""
import argparse
import errno
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
from urllib.request import urlopen

VERSION = "0.29.4"
ARCHIVE = "pyodide-" + VERSION + ".tar.bz2"
RELEASE = f"https://github.com/pyodide/pyodide/releases/download/{VERSION}/{ARCHIVE}"
EVOLAB = Path(__file__).resolve().parents[1] / "evolab"
MANIFEST = EVOLAB / f"pyodide-{VERSION}.manifest.json"
DEST = EVOLAB / "ui/vendor/pyodide" / VERSION
CORE = ("pyodide.js", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip")
# These universal wheels are absent from the release's WebAssembly package index.
PURE = {
    "openpyxl": ("3.1.5", "openpyxl-3.1.5-py2.py3-none-any.whl", ["et-xmlfile"]),
    "et-xmlfile": ("2.0.0", "et_xmlfile-2.0.0-py3-none-any.whl", []),
    "defusedxml": ("0.7.1", "defusedxml-0.7.1-py2.py3-none-any.whl", []),
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified(path, expected):
    if path.is_symlink() or not path.is_file() or sha(path) != expected:
        raise ValueError(f"Checksum mismatch for {path.name}")


def document(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def download(url, file):
    with urlopen(url, timeout=90) as response, file.open("wb") as out:
        shutil.copyfileobj(response, out)


def verify_runtime(directory, pinned):
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("Clinical runtime directory is missing or invalid")
    if {p.name for p in directory.iterdir()} != set(pinned["files"]) | {"manifest.json"}:
        raise ValueError("Clinical runtime file set differs from the committed manifest")
    local_manifest = directory / "manifest.json"
    if not local_manifest.is_file() or local_manifest.is_symlink() or local_manifest.read_bytes() != MANIFEST.read_bytes():
        raise ValueError("Installed clinical runtime manifest differs from the committed manifest")
    for name, digest in pinned["files"].items():
        verified(directory / name, digest)


def install(stage, output, pinned):
    # Verify the complete build before publishing even the first file.
    verify_runtime(stage, pinned)
    if output.is_symlink():
        raise ValueError("Choose a runtime destination directory")
    if not output.exists():
        try:
            stage.rename(output)
            return
        except OSError as error:
            if error.errno not in (errno.EEXIST, errno.ENOTEMPTY):
                raise
            # A concurrent build just installed the same version.
    installed = list(output.iterdir())
    expected_names = set(pinned["files"]) | {"manifest.json"}
    if any(path.name not in expected_names or path.is_dir() for path in installed):
        raise ValueError("Runtime destination contains unlisted files. Choose a release directory.")
    for name in (*pinned["files"], "manifest.json"):
        (stage / name).replace(output / name)


def fetch(archive, wheels, output, pinned):
    if output.exists():
        try:
            verify_runtime(output, pinned)
            return
        except ValueError:
            pass  # Rebuild missing or damaged assets from verified inputs.
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        tmp = Path(temporary)
        if archive is None:
            archive = tmp / ARCHIVE
            download(RELEASE, archive)
        verified(archive, pinned["archive_sha256"])
        # Request only explicitly named members. No archive-controlled path is extracted.
        lock = json.loads(subprocess.check_output(["tar", "-xOf", str(archive), "pyodide/pyodide-lock.json"]))
        chosen = {}
        todo = ["statsmodels", "matplotlib"]
        while todo:
            name = todo.pop()
            if name not in chosen:
                chosen[name] = lock["packages"][name]
                todo.extend(chosen[name]["depends"])
        stage = tmp / "assets"
        stage.mkdir()
        expected = {v["file_name"]: v["sha256"] for v in chosen.values()}
        selected = set(expected).union(CORE)
        # Stream the large release once, independently verify the packaged scientific wheels.
        with tarfile.open(archive, "r|bz2") as release:
            for member in release:
                filename = member.name.removeprefix("pyodide/")
                if member.name == "pyodide/" + filename and filename in selected and member.isfile():
                    with (stage / filename).open("wb") as out:
                        shutil.copyfileobj(release.extractfile(member), out)
        if {p.name for p in stage.iterdir()} != selected:
            raise ValueError("Official release is missing a required runtime file")
        for filename, digest in expected.items():
            verified(stage / filename, digest)
        for name, (version, filename, deps) in PURE.items():
            digest = pinned["files"][filename]
            dest = stage / filename
            if wheels is None:
                with urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as response:
                    metadata = json.load(response)
                source = next((item["url"] for item in metadata["urls"]
                               if item["filename"] == filename and item["digests"]["sha256"] == digest), "")
                if not source.startswith("https://files.pythonhosted.org/"):
                    raise ValueError(f"PyPI has no matching pinned distribution for {filename}")
                download(source, dest)
            else:
                shutil.copyfile(wheels / filename, dest)
            verified(dest, digest)
            chosen[name] = {"name":name, "version":version, "imports":[name.replace("-", "_")], "depends":deps,
                            "file_name":filename, "install_dir":"site", "package_type":"package",
                            "unvendored_tests":False, "sha256":digest}
        document(stage / "pyodide-lock.json", {**lock, "packages":chosen})
        source_hashes = {}
        for file in stage.iterdir():
            digest = pinned["files"][file.name]
            verified(file, digest)
            source_hashes[file.name] = digest
        document(stage / "manifest.json", {**pinned, "files": source_hashes})
        subprocess.run(["node", str(Path(__file__).with_name("precompile_clinical_runtime.cjs")), str(stage)], check=True)
        install(stage, output, pinned)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use a local copy of the pinned Pyodide release")
    parser.add_argument("--wheels", type=Path, help="Use locally cached copies of the three pinned universal wheels")
    parser.add_argument("--output", type=Path, default=DEST)
    parser.add_argument("--verify-only", action="store_true", help="Check an existing installation offline")
    args = parser.parse_args()
    pinned = json.loads(MANIFEST.read_text())
    if pinned["version"] != VERSION:
        parser.error("Clinical runtime version differs from the committed manifest")
    try:
        if args.verify_only:
            verify_runtime(args.output, pinned)
        else:
            fetch(args.archive, args.wheels, args.output, pinned)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Clinical runtime verification or installation failed. {error}\n")
    print(f"Verified Pyodide {VERSION} ({len(pinned['files'])} assets).")
