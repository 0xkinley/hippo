"""Verified account metadata and portable exports for a single signed workspace."""

import io
import json
import os
import re
import shutil
import stat
from pathlib import Path
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from . import export_files, storage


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
        folders[:] = sorted(d for d in folders if d not in {".hosting", ".git", ".ai-usage", "clinical-data", "clinical-analysis"}
                            and not (parent / d).is_symlink() and "\\" not in d and all(ord(ch) >= 32 for ch in d))
        for name in sorted(names):
            path = parent / name
            if (name.endswith(".lock") or name == ".env" or name.startswith(".env.") or
                    "\\" in name or any(ord(ch) < 32 for ch in name)):
                continue
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                yield path


_README = """hippo account export

account.json contains your signed-in email, first and last visits, and lab upload consent time.
workspace/ contains the saved files in your private hippo workspace, including project
notebooks, lab measurements, result packages, drafts, AI activity and feedback, where present.
For lab imports hippo saves confirmed measurements, column mappings and file metadata.
Keep the original CSV/XLSX files yourself. AI-generated material uses the same attribution as
the dashboard. Internal model identities, provider configuration and the optional integration
adapter are reserved for the operator. Study package manifests describe the exported files.
Each project's allocation-downloads.json contains its investigator download receipts.
Run-kit allocation files and seeds are investigator only. Store this archive privately.
Exact clinical results and chart rows stay with the browser and are unavailable in this export.
"""


def export(store, profile, destination):
    """The caller holds the account's exclusive lease and has confirmed investigator-only access."""
    from . import project_agent, run_kit
    from .agents.runtime import model_identities

    kits = set()
    agent_names = {}
    for path in _files(store.root):
        relative = path.relative_to(store.root)
        parts = relative.parts
        if (len(parts) == 4 and parts[0] == "research" and parts[2] == "agents"
                and re.fullmatch(r"[a-f0-9]{16}\.json", path.name)):
            try:
                run = json.loads(export_files.read_regular(path))
            except ValueError:
                continue
            if isinstance(run, dict) and isinstance(run.get("steps", []), list):
                agent_names.setdefault(parts[1], set()).update(model_identities(
                    {**run, "steps": [step for step in run.get("steps", []) if isinstance(step, dict)]}))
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
        # Unscoped requests have their own researcher activity log alongside the private ledger.
        activity = store.root / ".ai-usage"
        if activity.is_dir() and not activity.is_symlink():
            for path in _files(activity):
                relative = path.relative_to(activity)
                if relative.parts == ("ai-log.jsonl",) or (
                        relative.parent == Path(".ai-pending") and path.suffix == ".json"):
                    archive.writestr("workspace/ai-activity/" + relative.as_posix(),
                                     export_files.visible_file(relative.as_posix(), export_files.read_regular(path)))
        studies = {}
        # A download can create a new notebook. Include its receipt in this snapshot.
        for path in _files(store.root):
            relative = path.relative_to(store.root)
            name = "workspace/" + relative.as_posix()
            parts = relative.parts
            study_file = (len(parts) > 2 and parts[0] == "projects" and
                          re.fullmatch(r"[a-f0-9]{12}", parts[1]))
            member = Path(*parts[2:]).as_posix() if study_file else None
            if member == export_files.ADAPTER:
                continue
            if study_file:
                name = "/".join(("workspace", *parts[:2], export_files.public_name(member)))
            elif len(parts) == 3 and parts[0] == "research" and path.name == "evo-notebook.json":
                name = "/".join(("workspace", *parts[:2], "hippo-notebook.json"))
            elif len(parts) == 1 and (saved := re.fullmatch(r"(?:evolab|hippo)-([0-9a-f]{12})\.zip", path.name)):
                # The saved download can predate the current project or outlive its deletion.
                filename = f"hippo-{saved[1]}.zip"
                prefix = "workspace/"
                if path.name != filename and path.with_name(filename).is_file():
                    prefix += "previous-downloads/"
                try:
                    with io.BytesIO(export_files.read_regular(path)) as data, ZipFile(data) as previous:
                        package = storage.research_package(previous)
                except (BadZipFile, FileNotFoundError, KeyError, ValueError, TypeError, AttributeError, RuntimeError):
                    archive.writestr(prefix + filename + ".unavailable.txt",
                                     "This saved study package was incomplete or unreadable and could not be exported.\n")
                else:
                    archive.writestr(prefix + filename, package)
                continue
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
                info = os.fstat(source.fileno())
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    with archive.open(name, "w", force_zip64=True) as output:
                        # Preserve investigator-supplied attachments and measurements exactly.
                        original_data = ("attachments" in parts or parts[0] == "research-data" or
                                         len(parts) > 4 and parts[2] == "lab" and parts[4] == "datasets")
                        kit_file = len(parts) == 6 and parts[0] == "research" and parts[2] == "run-kit" and parts[4] == "files"
                        if kit_file:
                            output.write(export_files.kit_download(path.name, source.read()))
                        elif original_data or path.suffix not in {".json", ".jsonl", ".md", ".txt", ".cff", ".py"}:
                            shutil.copyfileobj(source, output, 1024 * 1024)
                        elif study_file:
                            if parts[1] not in studies:
                                studies[parts[1]] = export_files.StudyExport(store.project_dir(parts[1]))
                            study = studies[parts[1]]
                            if member == "manifest.json" or member.startswith("publication/"):
                                try:
                                    projected = study.read(member)
                                except (OSError, ValueError, TypeError, KeyError):
                                    # A broken study must not block export of the researcher's other work.
                                    projected = export_files.visible_file(member, source.read(), identities=study.identities)
                                output.write(projected)
                            else:
                                output.write(study.member(member, source.read()))
                        else:
                            agent_file = (len(parts) > 2 and parts[0] == "research"
                                          and parts[2] in {"agents", "evo-notebook.json"})
                            aliases = agent_names.get(parts[1], ()) if agent_file else ()
                            output.write(export_files.visible_file(relative.as_posix(), source.read(), identities=aliases))
    destination.seek(0)
