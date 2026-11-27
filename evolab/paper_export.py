"""Local manuscript files and an explicit, unpublished Zenodo handoff."""

from html import escape
import json
import os
import re
from urllib.parse import urlsplit

from . import egress, figures, lifecycle, manuscript, publish, study_types
from .run_kit_artifacts import _archive, _docx
from .storage import file_lock, read_json, utc_now, write_json

MIMES = {"md": "text/markdown; charset=utf-8",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "zip": "application/zip"}


def _assets(draft, analysis):
    if draft["data_kind"] != "real" or analysis.get("data_kind") != "real":
        return []
    assets = []
    for number, spec in enumerate(draft["figures"], 1):
        raw = _render(draft, analysis, spec, number)
        assets.append({**raw, "title": spec["title"], "legend": raw["legend"].decode()})
    return assets


def preview(store, project, identifier, revision):
    draft, spec, analysis = manuscript.for_figure(store, project, identifier, revision)
    if draft["data_kind"] != "real" or analysis.get("data_kind") != "real":
        raise FileNotFoundError("Observed manuscript figure")
    number = next(index for index, row in enumerate(draft["figures"], 1) if row["id"] == spec["id"])
    return _render(draft, analysis, spec, number)["png"]


def _render(draft, analysis, spec, number):
    if draft.get("study_type") == study_types.CLINICAL:
        from . import clinical_figures

        return clinical_figures.render(analysis, spec["id"], figure_number=number)
    return figures.render(analysis, spec["outcomes"], figure_number=number)


def _sections(draft):
    return [(section["title"], [manuscript.render_text(draft, part["text"]) for part in section["paragraphs"]])
            for section in draft["sections"]]


def _checklist(draft):
    key = "strobe" if draft.get("study_type") == study_types.CLINICAL else "arrive"
    return key, [f"{item['item']} — {item['status'].replace('_', ' ')}. {item.get('detail', '')}".rstrip()
                 for item in draft.get(key, ())]


def _status(draft):
    if draft["data_kind"] != "real":
        return "SYNTHETIC — practice manuscript. Observed Results and figures are pending."
    if all(section["status"] == "accepted" for section in draft["sections"]):
        return "Manuscript draft. All sections have been accepted in hippo."
    return "Manuscript draft. Some sections are waiting for author review."


def _markdown(draft, sections, assets):
    lines = [f"# {draft['title']}", _status(draft)]
    for heading, text in sections:
        lines.append(f"## {heading}")
        if heading == "Figures":
            for number, asset in enumerate(assets, 1):
                lines.extend((f"![Figure {number}](figures/figure-{number}.png)", asset["legend"].strip()))
        lines.extend(text)
    key, checklist = _checklist(draft)
    lines.extend(("## AI-use disclosure", draft["ai_disclosure"], f"## {key.upper()} checklist", *checklist))
    return "\n\n".join(lines) + "\n"


def _word(draft, sections, assets):
    key, checklist = _checklist(draft)
    return _docx(draft["title"], [("", [_status(draft)]), *sections,
                                ("AI-use disclosure", [draft["ai_disclosure"]]), (f"{key.upper()} checklist", checklist)],
                 figures=assets, manuscript=True)


def _files(draft, analysis, *, include_figures=True):
    sections = _sections(draft)
    assets = _assets(draft, analysis) if include_figures else []
    if not include_figures:
        sections = [(title, text) for title, text in sections if title != "Figures"]
    key, checklist = _checklist(draft)
    files = [("paper.md", _markdown(draft, sections, assets).encode()),
             ("paper.docx", _word(draft, sections, assets)),
             (f"{key}-checklist.md", (f"# {key.upper()} checklist\n\n" + "\n".join("- " + item for item in checklist) + "\n").encode())]
    for number, asset in enumerate(assets, 1):
        for extension in ("png", "svg", "pdf"):
            files.append((f"figures/figure-{number}.{extension}", asset[extension]))
        files.append((f"figures/figure-{number}-legend.txt", asset["legend"].encode()))
    return files


def export(store, project, format, revision, *, acknowledge_originality=False):
    if format not in MIMES:
        raise FileNotFoundError("Manuscript format")
    draft, analysis = manuscript.for_export(store, project, revision, acknowledge_originality=acknowledge_originality)
    if format == "zip":
        return _archive(_files(draft, analysis)), MIMES[format]
    sections, assets = _sections(draft), _assets(draft, analysis)
    raw = _word(draft, sections, assets) if format == "docx" else _markdown(draft, sections, assets).encode()
    return raw, MIMES[format]


def _publication_inputs(store, project, payload):
    revision = payload.get("revision")
    if type(revision) is not int:
        raise ValueError("Reopen the manuscript before preparing publication files.")
    draft, analysis = manuscript.for_export(store, project, revision, acknowledge_originality=payload.get("acknowledge_originality") is True)
    if draft["data_kind"] != "real" or analysis.get("data_kind") != "real" or not draft.get("publication_ready"):
        raise ValueError("Publication packages require an accepted manuscript based on observed results and a cleared review.")
    authors = publish.clean_authors(payload.get("authors"))
    license_id = payload.get("license", "cc-by-4.0")
    if not isinstance(license_id, str) or license_id not in publish.LICENSES:
        raise ValueError("Choose CC BY 4.0, CC0 or MIT.")
    abstract = next((" ".join(parts) for heading, parts in _sections(draft) if heading == "Abstract"), "")
    return draft, analysis, authors, license_id, abstract


def _metadata(title, authors, license_id, abstract):
    return {"title": title, "upload_type": "publication", "publication_type": "article",
            "description": f"<p>{escape(abstract)}</p>", "license": license_id, "prereserve_doi": True,
            "creators": [{key: value for key, value in author.items() if key in {"name", "affiliation", "orcid"}}
                         for author in authors]}


def package(store, project, payload):
    draft, analysis, authors, license_id, abstract = _publication_inputs(store, project, payload)
    files = _files(draft, analysis)
    return _archive([*files, ("CITATION.cff", publish.citation_document(draft["title"], authors, license_id, abstract)),
                     ("zenodo.json", json.dumps(_metadata(draft["title"], authors, license_id, abstract), ensure_ascii=False, indent=2))])


def _zenodo_link(value, base, prefix):
    if not isinstance(value, str):
        raise ValueError("Zenodo did not return a verified deposit link.")
    url = urlsplit(value)
    if (url.scheme != "https" or url.netloc != urlsplit(base).netloc or not url.path.startswith(prefix)
            or url.query or url.fragment or any(part in (".", "..") for part in url.path.split("/"))):
        raise ValueError("Zenodo did not return a verified deposit link.")
    return value.rstrip("/")


def zenodo_draft(store, project, payload, *, env=None, send=None):
    """Deposit the accepted text, checklist and citation. Author figures can show individual measurements."""
    if lifecycle.load(store, project["id"]).get("study_type") == study_types.CLINICAL:
        raise ValueError("Chart-review manuscripts can be downloaded for local author review.")
    if payload.get("confirm_release") is not True:
        raise ValueError("Confirm that you want to send the accepted manuscript package to Zenodo.")
    env, send = os.environ if env is None else env, send or publish.zenodo_request
    token = env.get("ZENODO_TOKEN")
    base = env.get("ZENODO_URL", publish.SANDBOX).rstrip("/")
    if not token or base not in (publish.SANDBOX, "https://zenodo.org"):
        raise ValueError("Configure a Zenodo credential and an allowed Zenodo server before creating a draft.")
    draft, analysis, authors, license_id, abstract = _publication_inputs(store, project, payload)
    folder = lifecycle.project_dir(store, project["id"]) / "write"
    path = folder / f"zenodo-{draft['id']}-{draft['revision']}.json"
    metadata = _metadata(draft["title"], authors, license_id, abstract)
    files = _archive(_files(draft, analysis, include_figures=False))
    with file_lock(folder / "write-zenodo.lock"), egress.confirmed_publication(base):
        if path.is_file():
            saved = read_json(path)
            if saved.get("package_format") != "text-only-v1":
                raise ValueError("An earlier Zenodo draft for this revision may contain individual measurement figures. Review its files on Zenodo before publishing.")
            if saved["metadata"] != metadata or saved["server"] != base:
                raise ValueError("This revision already has a Zenodo draft with different metadata.")
            if saved.get("uploaded"):
                return saved["record"]
        else:
            deposit = send("POST", f"{base}/api/deposit/depositions", token,
                           json.dumps({"metadata": metadata}, ensure_ascii=False).encode())
            links = deposit.get("links", {})
            bucket = _zenodo_link(links.get("bucket"), base, "/api/files/")
            url = _zenodo_link(links.get("html"), base, "/deposit")
            doi = (deposit.get("metadata", {}).get("prereserve_doi") or {}).get("doi")
            if not isinstance(doi, str) or not re.fullmatch(r"10\.\d+/[^\s]{1,150}", doi):
                doi = None
            saved = {"package_format": "text-only-v1", "server": base, "bucket": bucket, "metadata": metadata, "uploaded": False,
                     "record": {"draft_url": url, "doi": doi, "published": False, "created": utc_now()}}
            write_json(path, saved)
        cff = publish.citation_document(draft["title"], authors, license_id, abstract, saved["record"]["doi"]).encode()
        for name, raw in (("manuscript.zip", files), ("CITATION.cff", cff)):
            send("PUT", f"{saved['bucket']}/{name}", token, raw, "application/octet-stream")
        saved["uploaded"] = True
        write_json(path, saved)
        return saved["record"]
