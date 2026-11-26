"""Deterministic made-up chart data and native reference for disclosure tests."""
import hashlib
import hmac
import json

from evolab import clinical_analysis, clinical_results, clinical_schema
from tests.test_clinical_design import PROTOCOL


APPROVED = {**PROTOCOL, "ethics_status": "approved", "ethics_committee": "Fixture review board",
            "ethics_approval": "TEST-IRB", "ethics_date": "2021-12-16"}


def reference(locked, salt, *, kind="synthetic", n=100, events=(35, 20), k=5):
    rows = [{"group": group, "outcome_event": int(i < event_count), "age": 25 + i % 60,
             "age_90_plus": False, "followup_days": 7, "event_days": None}
            for group, event_count in zip(("exposed", "comparison"), events) for i in range(n)]
    fingerprint = hmac.new(bytes.fromhex(salt), json.dumps(rows, sort_keys=True).encode(), hashlib.sha256).hexdigest()
    exact = clinical_analysis.analyse(locked, {"schema": clinical_schema.describe(locked), "rows": rows,
        "data_kind": kind, "id": fingerprint[:16], "seal": fingerprint,
        "flow": {"submitted": len(rows), "excluded": 0, "duplicates": 0}})
    return clinical_results.make_package(exact, locked, fingerprint, k), exact
