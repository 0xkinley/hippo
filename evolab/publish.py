"""Citable publication packages for verified studies, with an optional Zenodo draft.

hippo never publishes on its own. It writes a manuscript draft, citation metadata and a
deposit description into ``publication/`` for the authors to review. With a Zenodo token in
the environment it can create an unpublished draft deposit; the authors publish it on Zenodo,
which is the step that mints the public DOI.
"""

import io
import json
import os
import re
import urllib.error
import urllib.request
import zipfile
from datetime import date

from . import egress, harmonize, memory
from .storage import read_json, research_package, sha256, utc_now, write_bytes, write_json

SANDBOX = "https://sandbox.zenodo.org"
PATIENT_DATA = ("icu", "icu-memory")
LICENSES = {"cc-by-4.0": "CC-BY-4.0", "cc0-1.0": "CC0-1.0", "mit": "MIT"}
FILES = ("paper.md", "CITATION.cff", "zenodo.json", "publication.json")


def involves_people(state):
    return state.get("kind") in PATIENT_DATA or bool(state.get("personal_data"))


def eligibility(state):
    """Return None when the study can be packaged, otherwise the reason it cannot."""
    if state["status"] != "completed" or not state.get("verification"):
        return "Only completed studies with a verification record can be published."
    if not memory.replayed(state):
        return "The study's predictions did not replay exactly, so it cannot be published as verified."
    if (state.get("review") or {}).get("verdict") == "reject":
        return "Reviewer 2 rejected this study: " + next((item["message"] for item in state["review"]["rules"]
                                                         if item["severity"] == "blocker"), "see the review.")
    return None


def clean_authors(authors):
    if not isinstance(authors, list) or not 1 <= len(authors) <= 20:
        raise ValueError("Add between 1 and 20 human authors.")
    result = []
    for author in authors:
        if not isinstance(author, dict):
            raise ValueError("Each author needs a name.")
        name = str(author.get("name", "")).strip()
        if not 2 <= len(name) <= 120:
            raise ValueError("Each author name must be between 2 and 120 characters.")
        orcid = str(author.get("orcid", "")).strip()
        if orcid and not re.fullmatch(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", orcid):
            raise ValueError("ORCID iDs look like 0000-0002-1825-0097.")
        affiliation = str(author.get("affiliation", "")).strip()[:200]
        result.append({"name": name, **({"affiliation": affiliation} if affiliation else {}),
                       **({"orcid": orcid} if orcid else {})})
    return result


def study_summary(state):
    kind = state.get("kind", "digits")
    verification = state["verification"]
    if kind == "multisite":
        return verification["conclusion"]
    if kind == "digits":
        if verification.get("gain") is None:
            return (f"No candidate configuration improved on the baseline on validation data. "
                    f"{len(state['trials']) - 1} single-change experiments were recorded.")
        winner = next(row for row in state["trials"] if row["id"] == verification["winner"])
        low, high = verification["interval"]
        return (f"Across {len(state['trials']) - 1} single-change experiments, {winner['name']} was selected on validation "
                f"data and reached {verification['candidate']:.2%} held-out test accuracy, against {verification['baseline']:.2%} "
                f"for the baseline on the same {verification['test_examples']} images (paired difference "
                f"{verification['gain'] * 100:+.2f} percentage points, 95% bootstrap interval {low * 100:+.2f} to {high * 100:+.2f}).")
    if kind == "research":
        plan = state["plan"]
        if verification.get("candidate") is None:
            return (f"On {plan['rows']} rows of {plan['filename']}, none of {len(state['trials']) - 1} single-change ideas beat a "
                    f"logistic-regression baseline for predicting '{plan['target']}' on validation data, so the sealed test split was not used.")
        low, high = verification["interval"] or (float("nan"), float("nan"))
        return (f"On {plan['rows']} rows of {plan['filename']}, the selected model reached {plan['metric_name']} {verification['candidate']:.3f} "
                f"against {verification['baseline']:.3f} for the baseline on {verification['test_examples']} sealed test rows "
                f"(difference {verification['gain']:+.3f}, 95% bootstrap interval {low:+.3f} to {high:+.3f}; outcome: {verification['status']}).")
    gain = verification.get("gain")
    interval = verification.get("interval")
    return (f"The held-out result was {verification['status'].replace('-', ' ')}: average precision change "
            f"{gain * 100:+.2f} points" + (f" (95% interval {interval[0] * 100:+.2f} to {interval[1] * 100:+.2f})" if interval else "")
            + f" on {verification.get('test_examples', '?')} test stays with {verification.get('test_events', '?')} events.")


def trial_table(state):
    if state.get("kind") == "research":
        rows = [f"| Experiment | Configuration | Validation {state['plan']['metric_name']} |", "|---|---|---|"]
        rows += [f"| {row['id']} | {row['name']} | {row['accuracy']:.4f} |" for row in state["trials"]]
    elif state.get("kind", "digits") == "digits":
        rows = ["| Experiment | Configuration | Validation accuracy |", "|---|---|---|"]
        rows += [f"| {row['id']} | {row['name']} | {row['accuracy']:.2%} |" for row in state["trials"] if row.get("accuracy") is not None]
    else:
        rows = ["| Experiment | Configuration | Validation average precision |", "|---|---|---|"]
        rows += [f"| {row['id']} | {row['name']} | {row['average_precision']:.4f} |"
                 for row in state["trials"] if row.get("average_precision") is not None]
    return "\n".join(rows)


def manuscript(store, state, authors, manifest_hash, doi=None):
    findings = memory.study_findings(store, state)
    author_line = "; ".join(author["name"] + (f" ({author['affiliation']})" if author.get("affiliation") else "") for author in authors)
    if state.get("kind") == "multisite":
        from .multisite import report
        return report(state) + f"\nDraft by hippo for review by {author_line}. Evidence manifest SHA-256 {manifest_hash}.\n"
    negatives = [entry["claim"] for entry in findings if entry["type"] in ("negative", "null", "protocol")]
    workflow = (state.get("provenance") or {}).get("workflow_version", "not recorded")
    lines = [
        f"# {state['title']}", "", f"**Authors:** {author_line}", "",
        f"**Status:** Draft prepared by hippo on {date.today().isoformat()} for author review. " + (f"DOI: {doi}" if doi else "No DOI yet."), "",
        "## Abstract", "", f"{state['objective']} {study_summary(state)} The selected configuration was fixed on validation "
        "data before the test partition was evaluated, and its predictions were replayed exactly in a fresh worker.", "",
        "## Methods", "",
        "hippo, an automated research system, proposed single-change experiments, ran each in an isolated worker, and "
        "ranked them by validation performance. The highest-scoring configuration was locked before a single held-out "
        "evaluation. Every trial, including unsuccessful ones, is recorded in the attached evidence package.", "",
        f"- Workflow version: `{workflow}`",
        f"- Experiment settings: {state['budget']['candidates']} candidates, {state['budget']['seconds']} s",
        f"- Executor: {state.get('executor', 'local')}", "",
        "## Results", "", study_summary(state), "", trial_table(state), "",
        *harmonize.report_section(state),
        "## Negative and inconclusive results", "",
        *([f"- {claim}" for claim in negatives] or ["- None recorded."]), "",
        "## Data availability", "",
        (f"Data were obtained from {state['plan']['source']['provider']} ({state['plan']['source']['url']}, licence: "
         f"{state['plan']['source']['licence']}" + (f"; originally {state['plan']['source']['original_url']}" if state['plan']['source'].get('original_url') else "")
         + "). Cite the original data creators as listed on that page." if state.get("kind") == "research" and state["plan"].get("source") else
         "The dataset was provided by the authors and is identified by its SHA-256 hash in the manifest." if state.get("kind") == "research" else
         "See the evidence package and its manifest for the data used."), "",
        "## Limitations", "",
        "This is a retrospective computational study generated by an automated system. Results apply to the recorded "
        + ("source cohorts listed above. Clinical studies in this workspace are not " if state.get("plan", {}).get("basket") else
           "data partitions only and have not been externally validated. Clinical studies in this workspace are not ") +
        "intended to inform patient care.", "",
        "## Reproducibility", "",
        f"The evidence package lists every artifact with its SHA-256 hash. Manifest hash: `{manifest_hash}`. "
        + ("The study plan, including its fingerprint, was fixed before any results; the raw dataset is identified by its "
           "SHA-256 hash and is not included." if state.get("kind") == "research" else
           f"Replay with `python -m hippo audit {state['id']} --replay`."), "",
        *(["## Review", "", f"An automated reviewer (rule checks" + (" and an AI wording review" if state["review"]["ai"].get("used") else "")
           + f") assessed this study as: {state['review']['verdict']}.", "",
           *[f"- {item['message']}" for item in state["review"]["rules"]], ""] if state.get("review") else []),
        "## Use of automated research tools", "",
        "Experiments, analysis and this draft were produced by hippo. The listed human authors are responsible for "
        "checking the work and for the decision to publish it. hippo is not listed as an author.", "",
    ]
    return "\n".join(lines)


def citation_document(title, authors, license_id, abstract, doi=None):
    def q(text):
        return json.dumps(str(text), ensure_ascii=False)

    def cff_author(author):
        parts = author["name"].rsplit(" ", 1)
        block = [f"  - family-names: {q(parts[-1])}"] + ([f"    given-names: {q(parts[0])}"] if len(parts) == 2 else [])
        if author.get("affiliation"):
            block.append(f"    affiliation: {q(author['affiliation'])}")
        if author.get("orcid"):
            block.append(f'    orcid: "https://orcid.org/{author["orcid"]}"')
        return "\n".join(block)

    lines = [
        "cff-version: 1.2.0", 'message: "If you use this research, please cite it as below."', "type: dataset",
        f"title: {q(title)}", "authors:", *map(cff_author, authors),
        f"date-released: {date.today().isoformat()}", f"license: {LICENSES[license_id]}",
        f"abstract: {q(abstract)}", 'keywords: ["automated research", "reproducibility", "hippo"]',
    ]
    if doi:
        lines.append(f"doi: {doi}")
    return "\n".join(lines) + "\n"


def citation(state, authors, license_id, doi=None):
    return citation_document(state["title"], authors, license_id, study_summary(state), doi)


def zenodo_metadata(state, authors, license_id):
    return {
        "title": state["title"], "upload_type": "dataset",
        "description": f"<p>{state['objective']}</p><p>{study_summary(state)}</p><p>Produced with hippo. "
                       "Includes every trial (including unsuccessful ones), the verification record, and SHA-256 manifest.</p>",
        "creators": [{"name": author["name"], **({"affiliation": author["affiliation"]} if author.get("affiliation") else {}),
                      **({"orcid": author["orcid"]} if author.get("orcid") else {})} for author in authors],
        "license": license_id, "keywords": ["automated research", "reproducibility", "hippo"], "prereserve_doi": True,
    }


def build(store, project_id, payload, doi=None):
    state = store.load(project_id)
    reason = eligibility(state)
    if reason:
        raise ValueError(reason)
    authors = clean_authors(payload.get("authors"))
    license_id = payload.get("license", "cc-by-4.0")
    if license_id not in LICENSES:
        raise ValueError("Choose CC BY 4.0, CC0 or MIT.")
    project = store.project_dir(project_id)
    folder = project / "publication"
    manifest_hash = sha256(project / "manifest.json")
    write_bytes(folder / "paper.md", manuscript(store, state, authors, manifest_hash, doi).encode())
    write_bytes(folder / "CITATION.cff", citation(state, authors, license_id, doi).encode())
    write_json(folder / "zenodo.json", zenodo_metadata(state, authors, license_id))
    record = {
        "project": project_id, "prepared": utc_now(), "authors": authors, "license": license_id,
        "manifest_sha256": manifest_hash, "patient_data": involves_people(state), "doi": doi,
        "files": {name: sha256(folder / name) for name in ("paper.md", "CITATION.cff", "zenodo.json")},
    }
    previous = folder / "publication.json"
    if previous.exists():
        record["zenodo"] = read_json(previous).get("zenodo")
    write_json(previous, record)
    return record


def bundle(store, project_id):
    """The evidence package plus the publication files, as one ZIP."""
    from .export_files import StudyExport

    project = store.project_dir(project_id)
    files = StudyExport(project)
    with io.BytesIO() as buffer:
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("evidence.zip", research_package(project, files=files))
            for name in FILES:
                path = project / "publication" / name
                if path.exists():
                    archive.writestr(name, files.read("publication/" + name))
        return buffer.getvalue()


def zenodo_request(method, url, token, body=None, content_type="application/json"):
    request = urllib.request.Request(url, data=body, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": content_type, "User-Agent": "EvoLab",
    })
    try:
        with egress.open(request, purpose="publication", timeout=60) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        raise ValueError(f"Zenodo returned HTTP {error.code}. Check the deposit settings and try again.") from None
    except urllib.error.URLError:
        raise ValueError("Could not reach Zenodo. Try the deposit again.") from None


def zenodo_draft(store, project_id, payload, environ=os.environ, send=zenodo_request):
    """Create an unpublished Zenodo deposit with a reserved DOI. Never calls Zenodo's publish action."""
    token = environ.get("ZENODO_TOKEN")
    if not token:
        raise ValueError("Configure a Zenodo credential and restart hippo to create a draft.")
    base = environ.get("ZENODO_URL", SANDBOX).rstrip("/")
    if base not in (SANDBOX, "https://zenodo.org"):
        raise ValueError("ZENODO_URL must be https://sandbox.zenodo.org or https://zenodo.org.")
    state = store.load(project_id)
    if involves_people(state) or state.get("kind", "digits") != "digits":
        raise ValueError("Uploaded and patient-derived study packages can contain individual predictions. Download yours for author review.")
    if payload.get("confirm_release") is not True:
        raise ValueError("Confirm that you want to send the public benchmark package to Zenodo.")
    folder = store.project_dir(project_id) / "publication"
    if not (folder / "publication.json").exists():
        raise ValueError("Prepare the publication package first.")
    record = read_json(folder / "publication.json")
    from .export_files import StudyExport
    metadata = json.loads(StudyExport(store.project_dir(project_id)).read("publication/zenodo.json"))
    with egress.confirmed_publication(base):
        deposit = send("POST", f"{base}/api/deposit/depositions", token, json.dumps({"metadata": metadata}).encode())
        doi = (deposit.get("metadata", {}).get("prereserve_doi") or {}).get("doi")
        record = build(store, project_id, {"authors": record["authors"], "license": record["license"]}, doi=doi)
        bucket = deposit["links"]["bucket"]
        project = store.project_dir(project_id)
        files = StudyExport(project)
        uploads = {f"hippo-{project_id}-evidence.zip": research_package(project, files=files)}
        uploads.update({name: files.read("publication/" + name) for name in ("paper.md", "CITATION.cff")})
        for name, data in uploads.items():
            send("PUT", f"{bucket}/{name}", token, data, "application/octet-stream")
    record["zenodo"] = {
        "server": base, "deposition": deposit["id"], "doi": doi, "draft_url": deposit["links"].get("html"),
        "created": utc_now(), "published": False,
    }
    write_json(folder / "publication.json", record)
    return record
