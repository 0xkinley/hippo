"""A single worker's in-memory chart-review session."""

from datetime import date, timedelta
import hashlib
import hmac
from itertools import chain
import json
import re

from . import clinical_analysis, clinical_data, clinical_protocol, clinical_results, clinical_schema
from .spreadsheet import MISSING


def dataset_fingerprint(rows, salt):
    # This analysis has no row ordering. Sorting also makes an exported/reordered
    # file recognisable without retaining identifiers or the original spreadsheet.
    encoded = sorted(json.dumps(row, sort_keys=True, separators=(",", ":"), allow_nan=False) for row in rows)
    return hmac.new(bytes.fromhex(salt), ("[" + ",".join(encoded) + "]").encode(), hashlib.sha256).hexdigest()


class Session:
    def __init__(self, locked, salt, min_cell, literature=()):
        if not re.fullmatch("[0-9a-f]{64}", salt):
            raise ValueError("Reopen Analyse to load the current protocol.")
        self.locked = locked
        self.schema = clinical_schema.describe(locked)
        self.lookup = clinical_data._lookup(self.schema)
        self.salt = salt
        self.min_cell = min_cell
        self.literature = literature
        self.kind = None
        self.raw = []
        self.rows = []
        self.review = None
        self.dropped = 0
        self.reimported = False

    def _temporary_code(self, value):
        # Duplicate checking needs equality alone. Keep the keyed token inside
        # this worker and discard the supplied code as soon as it is parsed.
        if value is None or isinstance(value, str) and value.strip().lower() in MISSING:
            return None
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value.strip()):
            return "!"
        return hmac.new(bytes.fromhex(self.salt), value.strip().lower().encode(), hashlib.sha256).hexdigest()

    def _authorize(self, kind, attested):
        if kind not in clinical_data.DATA_KINDS:
            raise ValueError("Choose the source of these records.")
        if kind == "real" and (attested is not True or not clinical_protocol.observed_allowed(self.locked)):
            raise ValueError("Observed records require the locked ethics approval or waiver and your attestation.")

    def _check(self):
        self.rows, issues, counts, _, missing, duplicates = clinical_data._validate(
            self.raw, self.schema, [], self.locked["protocol"])
        notices = []
        if self.dropped:
            notices.append(f"Discarded {self.dropped} unplanned column(s).")
        if self.reimported:
            notices.append("This de-identified CSV contains days from index. Review the original file to check calendar dates or temporary codes.")
        self.review = {"fingerprint": self.locked["fingerprint"], "data_kind": self.kind,
            "issues": issues, "issue_count": sum(counts.values()), "error_count": counts["error"],
            "warning_count": counts["warning"], "warnings_require_ack": bool(counts["warning"]),
            "can_save": bool(self.rows) and not counts["error"], "row_count": len(self.rows), "missing": missing,
            "age_90_plus": sum(row["age_90_plus"] is True for row in self.rows), "notices": notices,
            "dropped_columns": self.dropped, "stamp": clinical_data.DEMO_STAMP if self.kind == "synthetic" else ""}
        self.flow = {"submitted": len(self.raw), "included": len(self.rows),
                     "excluded": len(self.raw) - len(self.rows), "duplicates": duplicates}
        return self.review

    def _csv_columns(self):
        relative = {"followup_date": "followup_days", "event_date": "event_days"}
        return [relative.get(f["key"], f["key"]) for f in self.schema["fields"] if
                f["key"] not in ("record_code", "index_date")]

    def _csv_marker(self):
        return f"hippo_deidentified_v1_{self.kind}_{self.locked['fingerprint']}"

    def _import_records(self, records):
        headers = tuple(records[0][1])
        marker = next((key for key in headers if key.startswith(("hippo_deidentified_v1_", "evolab_deidentified_v1_"))), None)
        if marker is not None:
            expected = self._csv_marker()
            if marker not in (expected, expected.replace("hippo_", "evolab_", 1)) or set(headers) != {marker, *self._csv_columns()}:
                raise ValueError("This de-identified file uses a different protocol or data source. Choose its original protocol and source.")
            self.reimported = True
            # Supply a common origin solely to reuse the existing date-order and interval
            # validation. Original calendar dates cannot be recovered from elapsed days.
            start = date.fromisoformat(self.locked["protocol"]["study_start"])
            for _, record in records:
                del record[marker]
                record["index_date"] = start.isoformat()
                for column, key in (("event_days", "event_date"), ("followup_days", "followup_date")):
                    value = record.pop(column)
                    if value:
                        try:
                            record[key] = (start + timedelta(days=int(value))).isoformat()
                        except (ValueError, OverflowError):
                            raise ValueError("Use whole elapsed days in a de-identified CSV.") from None
        else:
            self.reimported = False
        drop = [key for key in headers if clinical_schema.header_key(key) not in self.lookup]
        self.dropped = 0 if self.reimported else len(drop)
        if not self.reimported:
            codes = [key for key in headers if self.lookup.get(clinical_schema.header_key(key)) == "record_code"]
            for _, record in records:
                for key in drop:
                    record.pop(key, None)
                for key in codes:
                    record[key] = self._temporary_code(record[key])
        return records

    def _validated(self, data):
        if not self.review or not self.review["can_save"]:
            raise ValueError("Fix the listed validation errors before continuing.")
        if self.review["warnings_require_ack"] and data.get("acknowledge_warnings") is not True:
            raise ValueError("Review and acknowledge the validation warnings before continuing.")

    def call(self, action, data, raw_bytes=None):
        if action in ("record", "file", "demo"):
            kind = "synthetic" if action == "demo" else data.get("data_kind")
            self._authorize(kind, data.get("attested"))
            if self.kind and self.kind != kind:
                raise ValueError("Clear the records in this tab before changing their data source.")
            self.kind = kind
            self.review = None
            if action == "file":
                self.raw, self.rows = [], []
                self.raw = self._import_records(clinical_data.file_records(raw_bytes, data.get("format")))
            elif action == "demo":
                self.raw = clinical_data._synthetic(self.schema, self.locked["protocol"]["inclusion"])
                self.dropped, self.reimported = 0, False
            else:
                record = data.get("record")
                if not isinstance(record, dict) or len(self.raw) >= clinical_data.MAX_PATIENTS:
                    raise ValueError("Enter a record within the form and dataset size limits.")
                cleaned = {}
                for key, value in record.items():
                    field = self.lookup.get(clinical_schema.header_key(key))
                    if field:
                        cleaned[key] = self._temporary_code(value) if field == "record_code" else value
                self.dropped += len(record) - len(cleaned)
                self.raw.append((self.raw[-1][0] + 1 if self.raw else 1, cleaned))
            return self._check()
        if action == "fix":
            field, number = data.get("field"), data.get("row")
            if field not in self.lookup.values() or type(number) is not int:
                raise ValueError("Choose a correction from the validation list.")
            record = next((row for line, row in self.raw if line == number), None)
            if record is None:
                raise ValueError("Choose a correction from the validation list.")
            for key in tuple(record):
                if self.lookup.get(clinical_schema.header_key(key)) == field:
                    del record[key]
            record[field] = self._temporary_code(data["value"]) if field == "record_code" else data["value"]
            return self._check()
        self._validated(data)
        if action == "csv":
            fields = self._csv_columns()
            values = ([None, *("90+" if key == "age" and row["age_90_plus"] else row[key] for key in fields)]
                      for row in self.rows)
            return clinical_data._csv(chain([[self._csv_marker(), *fields]], values)).decode()
        if action != "run":
            raise ValueError("Choose a supported chart-review action.")
        self._authorize(self.kind, data.get("attested"))
        fingerprint = dataset_fingerprint(self.rows, self.salt)
        snapshot = {"schema": self.schema, "rows": self.rows, "flow": self.flow,
                    "id": fingerprint[:16], "seal": fingerprint, "data_kind": self.kind}
        exact = clinical_analysis.analyse(self.locked, snapshot, literature=self.literature)
        package = clinical_results.make_package(exact, self.locked, fingerprint, self.min_cell)
        safe = clinical_results.validate_package(package, self.locked, self.min_cell)
        safe["literature"] = clinical_analysis._compare_literature(safe["incidence"], self.literature)
        return {"exact": exact, "safe": safe, "package": package}
