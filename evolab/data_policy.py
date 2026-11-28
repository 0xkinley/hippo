"""The data classes used by hippo's AI, storage, and disclosure controls."""

from collections import Counter
from dataclasses import dataclass
import json
import math
import re
from types import MappingProxyType
import unicodedata


@dataclass(frozen=True)
class Rule:
    description: str
    storage: str
    ai: str
    browser_destination: str


CLASSES = MappingProxyType({
    "public": Rule("Public papers, registries and reference data", "public", "allowed", "allowed"),
    "user_text": Rule("Private research questions, protocols and drafts", "private", "requested feature", "allowed"),
    "lab_rows": Rule("Unpublished measurements and allocation keys", "private encrypted disk", "never", "hippo only"),
    "lab_aggregate": Rule("Group statistics and research figures", "private", "allowed", "allowed"),
    "patient_rows": Rule("Individual chart records, including de-identified records", "never", "never", "never"),
    "patient_aggregate": Rule("Clinical results after small-cell suppression", "private", "after suppression", "after suppression"),
    "account": Rule("Account identity, activity timestamps and feedback", "minimal private", "never", "hippo only"),
    "secret": Rule("API keys, audience tags and signing material", "environment only", "never", "never"),
})


def may_send_to_ai(data_class):
    rule = CLASSES.get(data_class) if isinstance(data_class, str) else None
    return rule is not None and rule.ai != "never"


def may_store(data_class):
    """Whether this class may be written to hippo workspace storage."""
    rule = CLASSES.get(data_class) if isinstance(data_class, str) else None
    return rule is not None and rule.storage not in {"never", "environment only"}


class PolicyViolation(ValueError):
    def __init__(self, rule, message="Hippo protected this information. You can continue without AI."):
        self.rule = rule
        super().__init__(message)


def normalized(text):
    return unicodedata.normalize("NFKC", str(text)).strip().casefold()


_EMAIL = re.compile(r"[\w.!#$%&'*+/=?^_~-]+@[\w.-]+\.[^\W\d_]{2,}", re.I)
_PHONE = re.compile(r"(?<!\w)(?:\+\d[\d ()-]{6,}\d|\(\d{3}\)\s*\d{3}[- .]\d{4}|"
                    r"\d{2,4}[- .]\d{3,4}[- .]\d{4}|\d{5}\s+\d{6})(?!\w)")
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_DAY = r"\d{1,2}(?:st|rd|nd|th)?"
_DATE = re.compile(r"\b(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|"
                   rf"(?:{_DAY}\s+{_MONTH}|{_MONTH}\s+{_DAY}),?\s+\d{{4}})\b", re.I)
_REFERENCE = re.compile(r"\b(?:PMID[\s:#]*\d{1,9}(?!\d)|NCT[\s:#]*\d{8}(?!\d)|(?:doi:\s*)?10\.\d{4,9}/[-._;()/:\w]+)", re.I)
_PUBLIC_TRIAL_REGISTRATION = re.compile(r"(?<![\w-])(?:(?:DRKS|ISRCTN)[0-9]{8}|ACTRN126[0-9]{11})(?![\w-])", re.I)
_SECRET = re.compile(r"\b(?:sk-(?:proj-)?[A-Za-z0-9_-]{16,}|AKIA[A-Z0-9]{16}|Bearer\s+\S+|"
                     r"-----BEGIN [A-Z ]*PRIVATE KEY-----)", re.I)
_ID_KEYS = {"animalid", "recordcode", "patientid", "medicalrecordnumber", "mrn", "nationalid",
            "patientname", "subjectid", "participantid", "sampleid", "patientcode", "chartnumber",
            "allocationkey", "socialsecuritynumber", "dateofbirth", "apikey", "accesstoken", "password"}


def identifier_column(name):
    value = normalized(name)
    return bool(re.search(r"(?:^|[^a-z])(?:id|identifier|code|mrn)(?:$|[^a-z])", value)
                or re.sub(r"[\W_]", "", value) in _ID_KEYS)


def inspect_value(value, data_class, canary_match, *, field="", depth=0):
    """Inspect structured payloads before serialization, including keys and embedded JSON."""
    if depth > 40:
        raise PolicyViolation("input_depth")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise PolicyViolation("invalid_part")
            if normalized(key) in {"patient_rows", "lab_rows"}:
                raise PolicyViolation("forbidden_class")
            if re.sub(r"[\W_]", "", normalized(key)) in _ID_KEYS:
                raise PolicyViolation("identifier_field")
            inspect_value(key, data_class, canary_match, depth=depth + 1)
            inspect_value(item, data_class, canary_match, field=key, depth=depth + 1)
        return
    if isinstance(value, list):
        shapes = Counter(frozenset(row) for row in value if isinstance(row, dict))
        if any(count > 20 for count in shapes.values()):
            raise PolicyViolation("row_shape")
        for item in value:
            inspect_value(item, data_class, canary_match, field=field, depth=depth + 1)
        return
    if value is None or isinstance(value, bool):
        return
    if not isinstance(value, (int, float, str)) or isinstance(value, float) and not math.isfinite(value):
        raise PolicyViolation("invalid_part")
    if isinstance(value, str) and len(value) > 800_000:
        raise PolicyViolation("payload_size")
    raw = normalized(value)
    if rule := canary_match(raw):
        raise PolicyViolation(rule if isinstance(rule, str) else "project_canary")
    if _SECRET.search(raw):
        raise PolicyViolation("credential")
    if _EMAIL.search(raw) and not (data_class == "public" and field in {"author_email", "author_emails"}
                                   and _EMAIL.fullmatch(raw)):
        raise PolicyViolation("email")
    if data_class == "patient_aggregate" and _DATE.search(raw):
        raise PolicyViolation("full_date")
    field = field.lower()
    is_reference = (field in {"pmid", "pmids"} and re.fullmatch(r"\d{1,9}", raw) or
                    field in {"nct", "nct_id"} and re.fullmatch(r"(?:nct)?\d{8}", raw) or
                    data_class == "public" and field in {"source", "pmcid", "reference"}
                    and re.fullmatch(r"(?:pmc|ppr)[1-9]\d{0,8}", raw) or
                    field == "doi" and _REFERENCE.fullmatch(raw))
    remainder = "" if is_reference else _REFERENCE.sub("", raw)
    if data_class == "public":
        remainder = _PUBLIC_TRIAL_REGISTRATION.sub(" ", remainder)
    if _PHONE.search(remainder):
        raise PolicyViolation("phone")
    if re.search(r"\d{7,}", remainder):
        raise PolicyViolation("long_digits")
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(lines) > 5:
        for delimiter in (",", "\t", ";", "|"):
            previous, streak = 0, 0
            for line in lines:
                count = line.count(delimiter)
                streak = streak + 1 if count == previous else 1
                if count >= 2 and streak >= 6:
                    raise PolicyViolation("csv_shape")
                previous = count
    if isinstance(value, str) and ("[" in value or "{" in value):
        decoder = json.JSONDecoder()
        start = 0
        # Prompts assembled by older features can embed a serialized table in prose.
        # Parse recognized containers once instead of rechecking every nested opening bracket.
        for opening in re.finditer(r"\[\s*[\[{\"]|\{\s*\"", value):
            if opening.start() < start:
                continue
            try:
                embedded, start = decoder.raw_decode(value, opening.start())
            except RecursionError:
                raise PolicyViolation("input_depth") from None
            except ValueError:
                continue
            inspect_value(embedded, data_class, canary_match, depth=depth + 1)
