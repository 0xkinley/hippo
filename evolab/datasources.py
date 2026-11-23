"""Find and fetch open datasets for a research question.

Finding is local: a curated catalog of well-known open tabular datasets is matched to the
question by keywords and, when available, by the local AI model. Nothing about the
question leaves the computer.

Fetching only happens after the user approves a specific dataset. EvoLab then contacts
OpenML (and only OpenML), checks that the dataset is active and has a stated licence,
downloads its CSV with a size cap, and records the source, licence and citation so they
travel with every result, report and publication.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request

from . import ai_planner
from .storage import read_json, utc_now, write_json

OPENML = "https://www.openml.org"
ALLOWED_HOSTS = {"www.openml.org", "openml.org", "api.openml.org"}
MAX_BYTES = 64 * 1024 * 1024
TIMEOUT = 60

# Active OpenML releases checked against the actual downloadable CSVs.
HEART_SITES = {
    194: {"name": "UCI heart disease · Cleveland", "rows": 303, "outcome": "num", "coded": False},
    231: {"name": "UCI heart disease · Hungary", "rows": 294, "outcome": "num", "coded": False},
    1513: {"name": "UCI heart disease · Switzerland", "rows": 123, "outcome": "Class", "coded": True},
    1512: {"name": "UCI heart disease · Long Beach VA", "rows": 200, "outcome": "Class", "coded": True},
}
HEART_CITATION = "Janosi, Steinbrunn, Pfisterer and Detrano. Heart Disease. UCI Machine Learning Repository. DOI 10.24432/C52P4X."

CATALOG = [
    *[{"id": identifier, **site, "domain": "health", "about": "A separate hospital cohort for coronary disease prediction. "
       + ("This release uses numbered columns and outcome codes 1–5." if site["coded"] else "Named clinical predictors and an angiographic outcome."),
       "keywords": "heart disease cardiac hospital coronary cleveland hungary switzerland long beach external validation"}
      for identifier, site in HEART_SITES.items()],
    {"id": 37, "name": "Diabetes (Pima)", "domain": "health", "rows": 768, "outcome": "class",
     "about": "Predict diabetes in Pima women from 8 measurements such as glucose, blood pressure, BMI and age.",
     "keywords": "diabetes glucose insulin bmi blood sugar women endocrine metabolic"},
    {"id": 1510, "name": "Breast cancer diagnosis (WDBC)", "domain": "health", "rows": 569, "outcome": "Class",
     "about": "Predict whether a breast mass is malignant from 30 measurements of cell nuclei in a biopsy image.",
     "keywords": "breast cancer tumour tumor malignant benign biopsy oncology diagnosis"},
    {"id": 15, "name": "Breast tumour (Wisconsin original)", "domain": "health", "rows": 699, "outcome": "Class",
     "about": "Predict benign vs malignant breast tumours from 9 cytology scores.",
     "keywords": "breast cancer tumour tumor malignant benign cytology oncology"},
    {"id": 53, "name": "Heart disease (Statlog)", "domain": "health", "rows": 270, "outcome": "class",
     "about": "Predict presence of heart disease from 13 clinical measurements such as chest pain type, cholesterol and ECG.",
     "keywords": "heart disease cardiac cardiology cholesterol chest pain ecg coronary"},
    {"id": 1480, "name": "Indian liver patients (ILPD)", "domain": "health", "rows": 583, "outcome": "Class",
     "about": "Predict liver disease from blood tests (bilirubin, enzymes, proteins), age and sex.",
     "keywords": "liver hepatic bilirubin enzymes blood test hepatology"},
    {"id": 55, "name": "Hepatitis survival", "domain": "health", "rows": 155, "outcome": "Class",
     "about": "Predict whether hepatitis patients survive from 19 clinical and lab findings. Small: results will be noisy.",
     "keywords": "hepatitis liver survival death mortality"},
    {"id": 43, "name": "Breast cancer surgery survival (Haberman)", "domain": "health", "rows": 306, "outcome": "Survival_status",
     "about": "Predict 5-year survival after breast cancer surgery from age, operation year and positive lymph nodes.",
     "keywords": "survival surgery breast cancer mortality death lymph nodes"},
    {"id": 38, "name": "Thyroid sickness", "domain": "health", "rows": 3772, "outcome": "Class",
     "about": "Predict sick euthyroid syndrome from thyroid hormone tests and patient history.",
     "keywords": "thyroid hormone tsh endocrine hospital"},
    {"id": 42972, "name": "Chronic kidney disease", "domain": "health", "rows": 400, "outcome": "classification",
     "about": "Predict chronic kidney disease from 24 measurements including blood pressure, urine tests and blood counts.",
     "keywords": "kidney renal ckd nephrology urine creatinine blood pressure"},
    {"id": 1464, "name": "Blood donors returning", "domain": "health", "rows": 748, "outcome": "Class",
     "about": "Predict whether a blood donor donates again from their donation history.",
     "keywords": "blood donation donor transfusion return"},
    {"id": 31, "name": "Credit risk (German credit)", "domain": "finance", "rows": 1000, "outcome": "class",
     "about": "Predict whether a loan applicant is a good or bad credit risk from 20 attributes.",
     "keywords": "credit loan risk default bank finance"},
    {"id": 1461, "name": "Bank marketing", "domain": "business", "rows": 45211, "outcome": "Class",
     "about": "Predict whether a client subscribes to a term deposit after a phone marketing campaign.",
     "keywords": "bank marketing campaign customer subscription sales"},
    {"id": 1590, "name": "Adult income (census)", "domain": "society", "rows": 48842, "outcome": "class",
     "about": "Predict whether a person earns over $50K a year from census attributes. Contains sensitive attributes; check fairness.",
     "keywords": "income salary census employment education society"},
]
BY_ID = {entry["id"]: entry for entry in CATALOG}


def keyword_scores(question):
    generic = {"from", "with", "what", "which", "whether", "patients", "patient", "predict", "predicts",
               "using", "about", "disease", "open", "data", "dataset", "clinical", "study", "measurements",
               "risk", "high", "small", "will", "blood", "people", "test", "hospital", "outcome", "results",
               "chronic", "acute"}
    words = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if len(w) >= 3} - generic - {"the", "and", "can", "for", "how"}
    scores = []
    for entry in CATALOG:
        vocabulary = set(re.findall(r"[a-z0-9]+", (entry["keywords"] + " " + entry["name"]).lower()))
        overlap = len(words & vocabulary)
        scores.append((overlap, entry))
    return [entry for score, entry in sorted(scores, key=lambda item: -item[0]) if score > 0]


def suggest(question, use_ai=True, send=None):
    """Return up to three catalog matches for the question, with reasons."""
    question = str(question).strip()
    if not 5 <= len(question) <= 500:
        raise ValueError("Write your research question first (5 to 500 characters).")
    matches = keyword_scores(question)
    picks, chooser = [], "keyword match"
    if use_ai and matches:
        try:
            picks = ai_suggest(question, send, candidates=matches)
            chooser = "local AI"
        except (OSError, ValueError, KeyError, TypeError):
            picks = []
    if chooser == "keyword match":
        picks = [{"id": entry["id"], "why": "Shares key words with your question."} for entry in matches[:3]]
    results = [{**BY_ID[pick["id"]], "why": BY_ID[pick["id"]]["about"]} for pick in picks][:3]
    related = []
    if re.search(r"\bsepsis\b|\bseptic\b", question, re.I):
        related.append({"name": "PhysioNet · early prediction of sepsis", "type": "Related open patient dataset",
                        "url": "https://physionet.org/content/challenge-2019/1.0.0/",
                        "about": "Hourly ICU measurements and sepsis labels support sepsis prediction. The listed variables don't record which treatments patients received."})
    return {"chooser": chooser, "matches": results, "related": related,
            "note": None if results or related else "No verified local match yet. Search public dataset repositories for this topic."}


def ai_suggest(question, send=None, candidates=None):
    target = ai_planner.connection()
    candidates = CATALOG if candidates is None else candidates
    ids = [entry["id"] for entry in candidates]
    listing = "\n".join(f"- {entry['id']}: {entry['name']} ({entry['rows']} rows). {entry['about']}" for entry in candidates)
    schema = {"type": "object", "properties": {"picks": {"type": "array", "items": {"type": "object", "properties": {
        "id": {"type": "integer", "enum": ids}, "why": {"type": "string"}},
        "required": ["id", "why"]}}}, "required": ["picks"]}
    prompt = (f"A researcher asks: {question}\n\nWhich of these open datasets could help answer it? Pick up to 3, best first, "
              f"and say in one short sentence why. Pick none if nothing fits.\n\n{listing}\n\nReply with JSON only.")
    response = (send or ai_planner._request)("POST", target["url"] + "/api/chat", {
        "model": target["model"], "stream": False, "think": False, "format": schema, "options": {"temperature": 0, "seed": 5},
        "messages": [{"role": "user", "content": prompt}]}, 60)
    data = json.loads(response["message"]["content"])
    seen, picks = set(), []
    for item in data.get("picks", []):
        identifier = item.get("id") if isinstance(item, dict) else None
        if identifier in ids and identifier not in seen:
            seen.add(identifier)
            picks.append({"id": identifier, "why": str(item.get("why", "")).strip()[:200]})
    return picks


def _get(url, limit=MAX_BYTES):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_HOSTS:
        raise ValueError("EvoLab only downloads from openml.org.")
    request = urllib.request.Request(url, headers={"User-Agent": "EvoLab"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            final = urllib.parse.urlsplit(response.geturl())
            if final.scheme != "https" or final.hostname not in ALLOWED_HOSTS:
                raise ValueError("The download was redirected away from openml.org, so it was stopped.")
            data = response.read(limit + 1)
    except urllib.error.HTTPError as error:
        raise ValueError(f"OpenML answered {error.code} for this dataset.") from None
    except urllib.error.URLError as error:
        raise ValueError(f"Couldn't reach OpenML: {error.reason}. Check the internet connection, or upload a CSV instead.") from None
    if len(data) > limit:
        raise ValueError("This dataset is larger than 64 MiB.")
    return data


def fetch(store, dataset_id, get=_get):
    """Download one approved OpenML dataset and register it like an uploaded CSV."""
    from . import tabular

    if type(dataset_id) is not int or not 1 <= dataset_id <= 10_000_000:
        raise ValueError("Enter a numeric OpenML dataset ID.")
    description = json.loads(get(f"{OPENML}/api/v1/json/data/{dataset_id}", 2 * 1024 * 1024))["data_set_description"]
    if description.get("status") != "active":
        raise ValueError("OpenML marks this dataset as not active (deactivated or still being processed).")
    licence = str(description.get("licence") or "").strip()
    if not licence:
        raise ValueError("This dataset has no stated licence, so EvoLab won't use it.")
    if description.get("visibility", "public") != "public":
        raise ValueError("This dataset isn't public.")
    data = get(f"{OPENML}/data/get_csv/{description['file_id']}/")
    name = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(description.get("name", "dataset")))[:60]
    profile = tabular.upload(store, f"openml-{dataset_id}-{name}.csv", data)
    source = {
        "provider": "OpenML", "id": dataset_id, "name": description.get("name"), "version": description.get("version"),
        "url": f"{OPENML}/d/{dataset_id}", "licence": licence, "citation": description.get("citation"),
        "original_url": description.get("original_data_url"), "default_target": description.get("default_target_attribute"),
        "fetched": utc_now(), "sha256": profile["sha256"],
    }
    if dataset_id in HEART_SITES:
        source.update(name=HEART_SITES[dataset_id]["name"], citation=description.get("citation") or HEART_CITATION,
                      original_url="https://archive.ics.uci.edu/dataset/45/heart+disease")
    meta_path = tabular.data_dir(store) / f"{profile['dataset']}.json"
    write_json(meta_path, {**read_json(meta_path), "source": source})
    return {**profile, "source": source, "about": BY_ID.get(dataset_id, {}).get("about")}
