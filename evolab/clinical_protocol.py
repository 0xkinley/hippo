"""Locked chart protocol fields, dates and eligibility shared by both runtimes."""

from datetime import date, datetime, timezone


GROUP_LABEL_FIELDS = {"exposed_label": "Exposure group label", "comparison_label": "Comparison group label"}
FIELDS = {
    "inclusion": "Inclusion criteria",
    "exclusion": "Exclusion criteria",
    "study_start": "Study start",
    "study_end": "Study end",
    "exposure": "Exposure definition",
    "comparison": "Comparison group",
    **GROUP_LABEL_FIELDS,
    "outcome": "Primary outcome definition",
    "outcome_window": "Outcome measurement window",
    "confounders": "Confounders",
    "primary_analysis": "Primary analysis",
    "secondary_analyses": "Secondary analyses",
    "missing_data": "Missing-data plan",
    "ethics_status": "Ethics status",
    "ethics_approval": "Approval or waiver reference",
    "ethics_committee": "Reviewing ethics committee",
    "ethics_date": "Approval or waiver date",
    "consent_status": "Consent status",
    "consent_waiver": "Consent waiver reference or details",
}


def _dated(value, label):
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"Enter {label.lower()} as a valid date.") from error
    if parsed.isoformat() != value:
        raise ValueError(f"Enter {label.lower()} in year-month-day format.")
    return parsed


def observed_allowed(locked):
    """Eligibility is based solely on the study's immutable protocol version."""
    protocol = locked.get("protocol") if isinstance(locked, dict) else None
    if not isinstance(protocol, dict):
        return False
    status = protocol.get("ethics_status")
    required = ("ethics_date", "ethics_approval", "ethics_committee") if status == "approved" else ("ethics_date", "ethics_approval")
    if status not in ("approved", "waiver") or not all(isinstance(protocol.get(key), str) and protocol[key].strip() for key in required):
        return False
    try:
        day = _dated(protocol["ethics_date"], FIELDS["ethics_date"])
    except ValueError:
        return False
    return day <= datetime.now(timezone.utc).date()
