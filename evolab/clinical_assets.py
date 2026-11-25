"""Pinned clinical runtime metadata shared by static serving and manuscript exports."""

from functools import lru_cache
from pathlib import Path

from .storage import read_json

PYODIDE_BASE = "vendor/pyodide/0.29.4"
DIRECTORY = Path(__file__).parent / "ui" / PYODIDE_BASE


@lru_cache(maxsize=1)
def runtime_assets():
    # The pinned, versioned manifest is part of the release, never supplied by the request.
    directory = DIRECTORY
    files = read_json(directory / "manifest.json")["files"]
    media = {".wasm": "application/wasm", ".js": "text/javascript", ".json": "application/json",
             ".zip": "application/zip", ".whl": "application/zip", ".gz": "application/octet-stream"}
    return {"/" + PYODIDE_BASE + "/" + name: (directory / name, media[Path(name).suffix])
            for name in (*files, "manifest.json") if Path(name).name == name and Path(name).suffix in media}


def software(code_version):
    release = read_json(DIRECTORY / "pyodide-lock.json")
    packages = release["packages"]
    return {"EvoLab browser analysis": code_version, "Pyodide": DIRECTORY.name, "Python": release["info"]["python"],
            **{name: packages[name]["version"] for name in ("numpy", "scipy", "statsmodels")}}
