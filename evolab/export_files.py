"""Build researcher-facing copies while keeping the original records and hashes on disk."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from zipfile import Path as ZipPath, ZipFile, is_zipfile

from . import ai_display, ai_gateway


# This optional development adapter configures a provider. Verification and numerical replay
# use the original worker, estimator and analysis source, which are included byte for byte.
ADAPTER = "snapshot/evolab/evoscientist.py"


def public_name(name):
    if name.startswith("snapshot/evolab/"):
        return "snapshot/hippo/" + name.removeprefix("snapshot/evolab/")
    return name


def export_keys(value):
    """Public names for generated archive fields. Clinical values and replay inputs retain their types."""
    if isinstance(value, list):
        return [export_keys(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, item in value.items():
        if key == "evoscientist":
            continue  # The optional development adapter and its connection settings stay private.
        if key == "budget":
            key = "experiment_settings" if isinstance(item, dict) and "candidates" in item else "available_funding"
        elif key.startswith("budget_per_arm"):
            key = key.replace("budget", "experiment_settings", 1)
        elif key == "original_budget":
            key = "original_candidate_count"
        elif key == "costs_usd":
            key = "funding_breakdown_us_dollars"
        elif key == "cost_lookup":
            key = "study_prices"
        elif key.endswith("_usd"):
            key = key[:-4] + "_us_dollars"
        elif key == "evo":
            key = "hippo"
        if isinstance(item, str) and (key in {"agent", "spec", "source"} or key == "name" and "status" in value):
            if item.lower() in {"evo", "evoscientist"}:
                item = "Hippo"
        if key == "tool" and item == "cost_lookup":
            item = "study_prices"
        result[key] = export_keys(item)
    return result


def document_text(source, identities):
    # Project generated paragraphs independently. A historic service notice is a
    # single statement, not a reason to discard the results in the rest of a file.
    opening, marker, body = source.partition("\n## Research protocol\n")
    text = body if marker else source
    text = re.sub(r"(?im)^## Cost of Harness² optimization.*?(?=^## |\Z)", "", text, flags=re.S)
    text = text.replace("Candidate budget:", "Experiment settings:").replace("candidate budget of ", "candidate count of ")
    text = re.sub(r"(?m)^Budget of (\d+) candidate experiments", r"Up to \1 candidate experiments", text)
    text = text.replace(" No model tokens were used.", "")
    text = "\n".join(ai_display.text(line, identities=identities) for line in text.split("\n"))
    return (opening + marker if marker else "") + text


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def read_regular(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Choose a regular study artifact.")
        return stream.read()


def kit_download(name, raw):
    """Update service-authored metadata in saved kits without touching scientific content."""
    suffix = Path(name).suffix
    if suffix == ".ics":
        raw = re.sub(rb"(?mi)^PRODID:-//evolab//", b"PRODID:-//hippo//", raw)
        return re.sub(rb"(?mi)^(UID:[0-9a-f]+)@evolab\.local", rb"\1@hippo.local", raw)
    if suffix == ".pdf":
        # Keep byte offsets stable in signed historical PDFs. Spaces after a
        # PDF literal are whitespace outside the string, not part of the value.
        return re.sub(rb"(/(?:Creator|Producer|Author)\s*)\(evolab\)", rb"\1(hippo) ", raw, flags=re.I)
    if suffix in {".docx", ".xlsx"} and is_zipfile(BytesIO(raw)):
        with ZipFile(BytesIO(raw)) as source:
            changed = {}
            for member in {"docProps/app.xml", "docProps/core.xml"}.intersection(source.namelist()):
                data = source.read(member)
                current = re.sub(rb"(?i)>evolab<", b">hippo<", data)
                if data != current:
                    changed[member] = current
            if changed:
                stream = BytesIO()
                with ZipFile(stream, "w") as archive:
                    for member in source.infolist():
                        archive.writestr(member, changed[member.filename] if member.filename in changed else source.read(member))
                return stream.getvalue()
    if suffix == ".json":
        return visible_file(name, raw)
    return raw


def visible_file(name, raw, *, identities=()):
    path = Path(name)
    if path.suffix == ".py":
        # Only the feature writer's attribution comment is presentation metadata.
        if path.parent.name == "features":
            return re.sub(rb"(?m)^# AI-written by [^;\r\n]+; passed:", b"# Drafted by AI; passed:", raw)
        return raw
    if path.suffix not in {".json", ".jsonl", ".md", ".txt", ".cff"}:
        return raw
    try:
        source = raw.decode()
    except UnicodeDecodeError:
        if path.name != "ai-log.jsonl" and path.parent.name != ".ai-pending":
            return raw
        source = raw.decode(errors="replace")
    if path.suffix == ".jsonl":
        lines = []
        for line in source.splitlines():
            try:
                record = json.loads(line)
                entry = (ai_gateway.activity_entry(record) if path.name == "ai-log.jsonl" else
                         export_keys(ai_display.project(record, identities=identities)))
            except (ValueError, TypeError):
                # Historical truncated records may contain pieces of a provider payload.
                entry = {"status": "incomplete audit entry"}
            lines.append(json.dumps(entry, ensure_ascii=False))
        return ("\n".join(lines) + ("\n" if lines else "")).encode()
    if path.suffix == ".json":
        try:
            value = json.loads(source)
        except ValueError:
            if path.parent.name == ".ai-pending":
                return json_bytes({"status": "incomplete audit entry"})
            return ai_display.text(source, identities=identities).encode()
        if path.parent.name == ".ai-pending":
            current = ai_gateway.activity_entry(value) if isinstance(value, dict) else {"status": "incomplete audit entry"}
        else:
            if path.parent.name == "manuscripts" and isinstance(value, dict) and "ai_disclosure" in value and "sections" in value:
                # Older saved drafts embedded model names in their generated declaration.
                from . import manuscript
                regenerated = dict(value)
                manuscript._disclosure(regenerated, all(s["status"] == "accepted" for s in value["sections"]))
            else:
                regenerated = value
            current = export_keys(ai_display.project(regenerated, identities=identities))
        return raw if value == current else json_bytes(current)
    return document_text(source, identities).encode()


class StudyExport:
    def __init__(self, project):
        self.project = ZipPath(project) if isinstance(project, ZipFile) else Path(project).resolve()
        self._manifest = None
        self.identities = set()
        for filename in ("state.json", "plan.json", "agent-trace.json"):
            if (self.project / filename).is_file():
                try:
                    source = json.loads(self.original(filename))
                except (ValueError, OSError):
                    continue
                self.identities.update(ai_display.identities(source))

    def original(self, name):
        path = self.project / name
        if Path(name).is_absolute() or ".." in Path(name).parts or "\\" in name:
            raise ValueError("The manifest contains an invalid artifact path.")
        if isinstance(path, ZipPath):
            return path.read_bytes()
        if path.resolve() != path or not path.is_relative_to(self.project):
            raise ValueError("The manifest contains an invalid artifact path.")
        return read_regular(path)

    def member(self, name, raw):
        if name == "state.json":
            try:
                value = json.loads(raw)
            except ValueError:
                return visible_file(name, raw, identities=self.identities)
            files = value.get("provenance", {}).get("files")
            if isinstance(files, dict) and any(path.startswith("evolab/") for path in files):
                value["provenance"]["files"] = self.source_files(files)
                raw = json_bytes(value)
        return visible_file(name, raw, identities=self.identities)

    def source_files(self, files):
        copied = {}
        for name, expected in files.items():
            source = "snapshot/" + name
            if source == ADAPTER:
                continue
            # Preserve an integrity failure if a source was altered after it was signed.
            digest = expected
            if name.endswith((".md", ".txt")) and (self.project / source).is_file():
                raw = self.original(source)
                if sha256(raw).hexdigest() == expected:
                    digest = sha256(self.member(source, raw)).hexdigest()
            copied[public_name(source).removeprefix("snapshot/")] = digest
        return copied

    def manifest(self):
        if self._manifest is None:
            original = self.original("manifest.json")
            value = json.loads(original)
            projected = export_keys(ai_display.project(value, identities=self.identities))
            files = value["provenance"]["files"]
            if isinstance(files, dict):
                projected["provenance"]["files"] = self.source_files(files)
            for name, expected in value["artifacts"].items():
                raw = self.original(name)
                # A tampered source must still fail verification in its exported copy.
                if sha256(raw).hexdigest() == expected:
                    projected["artifacts"][name] = sha256(self.member(name, raw)).hexdigest()
            self._manifest = original if value == projected else json_bytes(projected)
        return self._manifest

    def read(self, name):
        if name == "manifest.json":
            return self.manifest()
        raw = self.original(name)
        if name == "publication/publication.json":
            saved = json.loads(raw)
            public = ai_display.project(saved, identities=self.identities)
            if saved["manifest_sha256"] == sha256(self.original("manifest.json")).hexdigest():
                public["manifest_sha256"] = sha256(self.manifest()).hexdigest()
            for filename, expected in saved["files"].items():
                relative = "publication/" + filename
                if sha256(self.original(relative)).hexdigest() == expected:
                    public["files"][filename] = sha256(self.read(relative)).hexdigest()
            return raw if public == saved else json_bytes(public)
        if name == "publication/paper.md":
            signed = sha256(self.original("manifest.json")).hexdigest().encode()
            raw = raw.replace(signed, sha256(self.manifest()).hexdigest().encode())
        return self.member(name, raw)
