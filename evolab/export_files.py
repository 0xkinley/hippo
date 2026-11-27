"""Build researcher-facing copies while keeping the original records and hashes on disk."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat

from . import ai_display, ai_gateway


# This optional development adapter configures a provider. Verification and numerical replay
# use the original worker, estimator and analysis source, which are included byte for byte.
ADAPTER = "snapshot/evolab/evoscientist.py"


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def read_regular(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Choose a regular study artifact.")
        return stream.read()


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
        return raw
    if path.name == "ai-log.jsonl":
        lines = []
        for line in source.splitlines():
            try:
                entry = ai_gateway.activity_entry(json.loads(line))
            except (ValueError, TypeError):
                # Historical truncated records may contain pieces of a provider payload.
                entry = {"status": "incomplete audit entry"}
            lines.append(json.dumps(entry, ensure_ascii=False))
        return ("\n".join(lines) + ("\n" if lines else "")).encode()
    if path.suffix == ".json":
        try:
            value = json.loads(source)
        except ValueError:
            return ai_display.text(source, identities=identities).encode()
        if path.parent.name == ".ai-pending":
            current = ai_gateway.activity_entry(value) if isinstance(value, dict) else {"status": "incomplete audit entry"}
        elif path.name == "workspace.json" and path.parent.name == ".ai-usage" and isinstance(value, dict):
            current = {"days": {day: {k: row[k] for k in ("calls", "nano_usd") if k in row}
                                for day, row in value.get("days", {}).items()}}
        else:
            if path.parent.name == "manuscripts" and isinstance(value, dict) and "ai_disclosure" in value and "sections" in value:
                # Older saved drafts embedded model names in their generated declaration.
                from . import manuscript
                regenerated = dict(value)
                manuscript._disclosure(regenerated, all(s["status"] == "accepted" for s in value["sections"]))
            else:
                regenerated = value
            current = ai_display.project(regenerated, identities=identities)
        return raw if value == current else json_bytes(current)
    return ai_display.text(source, identities=identities).encode()


class StudyExport:
    def __init__(self, project):
        self.project = Path(project).resolve()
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
        if Path(name).is_absolute() or path.resolve() != path or not path.is_relative_to(self.project):
            raise ValueError("The manifest contains an invalid artifact path.")
        return read_regular(path)

    def member(self, name, raw):
        if name == "state.json" and b"evolab/evoscientist.py" in raw:
            try:
                value = json.loads(raw)
            except ValueError:
                return visible_file(name, raw, identities=self.identities)
            files = value.get("provenance", {}).get("files")
            if isinstance(files, dict) and "evolab/evoscientist.py" in files:
                del files["evolab/evoscientist.py"]
                raw = json_bytes(value)
        return visible_file(name, raw, identities=self.identities)

    def manifest(self):
        if self._manifest is None:
            original = self.original("manifest.json")
            value = json.loads(original)
            projected = ai_display.project(value, identities=self.identities)
            files = projected["provenance"]["files"]
            if isinstance(files, dict):
                files.pop("evolab/evoscientist.py", None)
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
