"""Reproduce the checked-in clinical runtime from a verified official Pyodide release."""
import argparse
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
RELEASE_SHA = "10a44a5f851396bbd7bce73ebae7168aced12fed004dd9c3f92fa59f8887cfa6"
DEST = Path(__file__).resolve().parents[1] / "evolab/ui/vendor/pyodide" / VERSION
CORE = ("pyodide.js", "pyodide.asm.js", "pyodide.asm.wasm", "python_stdlib.zip")
# These universal wheels are absent from the release's WebAssembly package index.
PURE = {
    "openpyxl": ("3.1.5", "openpyxl-3.1.5-py2.py3-none-any.whl", "5282c12b107bffeef825f4617dc029afaf41d0ea60823bbb665ef3079dc79de2", ["et-xmlfile"]),
    "et-xmlfile": ("2.0.0", "et_xmlfile-2.0.0-py3-none-any.whl", "7a91720bc756843502c3b7504c77b8fe44217c85c537d85037f0f536151b2caa", []),
    "defusedxml": ("0.7.1", "defusedxml-0.7.1-py2.py3-none-any.whl", "a352e7e428770286cc899e2542b6cdaedb2b4953ff269a210103ec58f6198a61", []),
}


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified(path, expected):
    if sha(path) != expected:
        raise ValueError(f"Checksum mismatch for {path.name}")


def document(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")


def download(url, file):
    with urlopen(url, timeout=90) as response, file.open("wb") as out:
        shutil.copyfileobj(response, out)


def fetch(archive, wheels, output):
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        if archive is None:
            archive = tmp / ARCHIVE
            download(RELEASE, archive)
        verified(archive, RELEASE_SHA)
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
        for name, (version, filename, digest, deps) in PURE.items():
            dest = stage / filename
            if wheels is None:
                with urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as response:
                    metadata = json.load(response)
                wheel = next(x for x in metadata["urls"] if x["filename"] == filename and x["digests"]["sha256"] == digest)
                if not wheel["url"].startswith("https://files.pythonhosted.org/"):
                    raise ValueError("Expected a published PyPI distribution")
                download(wheel["url"], dest)
            else:
                shutil.copyfile(wheels / filename, dest)
            verified(dest, digest)
            chosen[name] = {"name":name, "version":version, "imports":[name.replace("-", "_")], "depends":deps,
                            "file_name":filename, "install_dir":"site", "package_type":"package",
                            "unvendored_tests":False, "sha256":digest}
        document(stage / "pyodide-lock.json", {**lock, "packages":chosen})
        document(stage / "manifest.json", {"version":VERSION, "archive_sha256":RELEASE_SHA,
                                           "files":{file.name:sha(file) for file in stage.iterdir()}})
        subprocess.run(["node", str(Path(__file__).with_name("precompile_clinical_runtime.cjs")), str(stage)], check=True)
        output.mkdir(parents=True, exist_ok=True)
        for file in stage.iterdir():
            shutil.copyfile(file, output / file.name)
        if {p.name for p in output.iterdir()} != {p.name for p in stage.iterdir()}:
            raise ValueError("Unlisted files in destination. Rebuild into an empty runtime directory.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use a local copy of the pinned Pyodide release")
    parser.add_argument("--wheels", type=Path, help="Use locally cached copies of the three pinned universal wheels")
    parser.add_argument("--output", type=Path, default=DEST)
    args = parser.parse_args()
    fetch(args.archive, args.wheels, args.output)
