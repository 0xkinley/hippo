"""Local attachment slots for EvoLab's supported ICU study protocols."""

from . import icu_challenge, icu_cohort, icu_transfer

DATASETS = {
    "eicu": {
        "title": "eICU ventilation pilot", "source": icu_cohort.SOURCE_URL, "directory": "icu-inputs",
        "files": ("SHA256SUMS.txt", *(name + ".csv.gz" for name in icu_cohort.TABLES)),
    },
    "icu-memory": {
        "title": "PhysioNet sepsis memory comparison", "source": icu_challenge.SOURCE,
        "directory": "icu-memory-inputs", "files": icu_transfer.ARCHIVES,
    },
}
MAX_FILE_BYTES = 64 * 1024 * 1024


def status(root):
    result = {}
    for identifier, profile in DATASETS.items():
        folder = root / profile["directory"]
        files = {
            name: (folder / name).stat().st_size if (folder / name).is_file() else None
            for name in profile["files"]
        }
        result[identifier] = {
            "title": profile["title"], "source": profile["source"], "files": files,
            "ready": all(size is not None and size > 0 for size in files.values()),
        }
    return result
