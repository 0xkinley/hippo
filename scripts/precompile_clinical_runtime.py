"""Build-time only. Runs inside the pinned Pyodide interpreter via the adjacent Node script."""
import gzip
import hashlib
import importlib._bootstrap_external as bytecode
import importlib.util
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_STORED

assets = Path("/assets")
lock = json.loads((assets / "pyodide-lock.json").read_bytes())
manifest = json.loads((assets / "manifest.json").read_bytes())


def compiled(source, path):
    code = compile(source, path, "exec", dont_inherit=True, optimize=0)
    return bytecode._code_to_hash_pyc(code, importlib.util.source_hash(source), checked=False)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compress(name, contents):
    file = assets / (name + ".gz")
    file.write_bytes(gzip.compress(contents, compresslevel=6, mtime=0))
    manifest["files"][file.name] = sha(file.read_bytes())
    return sha(contents)


# zipimport reads compiled siblings directly. Keep sources for inspect and resources.
stdlib = assets / "python_stdlib.zip"
assert sha(stdlib.read_bytes()) == manifest["files"][stdlib.name]
from io import BytesIO
built = BytesIO()
with ZipFile(stdlib) as original, ZipFile(built, "w", compression=ZIP_STORED) as target:
    for name in sorted(original.namelist()):
        data = original.read(name)
        target.writestr(ZipInfo(name), data)
        if name.endswith(".py"):
            target.writestr(ZipInfo(name + "c"), compiled(data, name))
stdlib_hash = compress("clinical-stdlib.zip", built.getvalue())

# The layout is the same filename/start/end table used by Emscripten's file packager.
# Mounting a verified, precompiled tree avoids unpacking 3,000 wheel members on each tab open.
names = set()
todo = ["statsmodels", "openpyxl", "defusedxml"]
while todo:
    key = todo.pop()
    if key not in names:
        names.add(key)
        todo.extend(lock["packages"][key]["depends"])
packed = bytearray()
files = []


def append(name, data):
    start = len(packed)
    packed.extend(data)
    files.append({"filename": name, "start": start, "end": len(packed)})


for key in sorted(names):
    wheel = lock["packages"][key]
    file = assets / wheel["file_name"]
    assert sha(file.read_bytes()) == wheel["sha256"]
    with ZipFile(file) as source:
        for name in sorted(source.namelist()):
            parts = name.split("/")
            if name.endswith("/") or {"tests", "__pycache__"}.intersection(parts):
                continue
            if name.startswith("/") or ".." in parts:
                raise ValueError("Invalid wheel path")
            data = source.read(name)
            append(name, data)
            if name.endswith(".py"):
                append(importlib.util.cache_from_source(name), compiled(data, name))

package_hash = compress("clinical-packages.data", packed)
index = assets / "clinical-packages.json"
index.write_text(json.dumps({"files": files, "bytes": len(packed), "sha256": package_hash,
                            "stdlib_sha256": stdlib_hash}, separators=(",", ":")) + "\n")
manifest["files"][index.name] = sha(index.read_bytes())
(assets / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
