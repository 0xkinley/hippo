"""Verified account metadata and portable exports for a single signed workspace."""

import os
import re
import shutil
import stat
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from . import storage


def touch(profile, email, *, consent=False):
    """The caller supplies only the verified Access email. Concurrent visits preserve the first consent."""
    with storage.file_lock(profile.with_suffix(".lock"), blocking=True):
        now = storage.utc_now()
        record = storage.read_json(profile) if profile.exists() else {
            "email": email, "first_seen": now, "last_seen": None, "lab_consent_at": None}
        if record["last_seen"] != now or (consent and not record["lab_consent_at"]):
            record["last_seen"] = now
            if consent and not record["lab_consent_at"]:
                record["lab_consent_at"] = now
            storage.write_json(profile, record)
        return record


def _files(root):
    """Account files only. Do not cross directory/file links or open devices or sockets."""
    for directory, folders, names in os.walk(root, followlinks=False):
        parent = Path(directory)
        folders[:] = sorted(d for d in folders if d not in {".hosting", ".git", "clinical-data", "clinical-analysis"}
                            and not (parent / d).is_symlink() and "\\" not in d and all(ord(ch) >= 32 for ch in d))
        for name in sorted(names):
            path = parent / name
            if (name.endswith(".lock") or name == ".env" or name.startswith(".env.") or
                    "\\" in name or any(ord(ch) < 32 for ch in name)):
                continue
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                yield path


_README = """EvoLab account export

account.json contains your signed-in email, first and last visits, and lab upload consent time.
workspace/ contains the saved files in your private EvoLab workspace, including project
notebooks, lab measurements, result packages, drafts, AI activity and feedback, where present.
For lab imports EvoLab saves confirmed measurements, column mappings and file metadata.
Keep the original CSV/XLSX files yourself. The ZIP contains the data EvoLab actually stored.
Each project's allocation-downloads.json contains its investigator download receipts.
Run-kit allocation files and seeds are investigator only. Store this archive privately.
Exact clinical results and chart rows stay with the browser and are unavailable in this export.
"""


def export(store, profile, destination):
    """The caller holds the account's exclusive lease and has confirmed investigator-only access."""
    from . import project_agent, run_kit

    kits = set()
    for path in _files(store.root):
        if path.name in run_kit.UNBLINDING_FILES:
            match = re.fullmatch(r"research/([0-9a-f]{12})/run-kit/([0-9a-f]{16})/files",
                                 path.parent.relative_to(store.root).as_posix())
            if match:
                kits.add(match.groups())
    for project_id, kit_id in sorted(kits):
        project_agent.record_allocation_download(store, project_id, kit_id, account_export=True)
    with ZipFile(destination, "w", ZIP_DEFLATED, compresslevel=3) as archive:
        archive.writestr("README.txt", _README)
        archive.write(profile, "account.json")
        # A download can create a new notebook. Include its receipt in this snapshot.
        for path in _files(store.root):
            name = "workspace/" + path.relative_to(store.root).as_posix()
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
                info = os.fstat(source.fileno())
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    with archive.open(name, "w", force_zip64=True) as output:
                        shutil.copyfileobj(source, output, 1024 * 1024)
    destination.seek(0)
