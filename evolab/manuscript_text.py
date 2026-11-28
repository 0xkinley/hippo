"""Deterministic manuscript language and integrity checks for the lab workflow."""

from collections import Counter
from decimal import Decimal, InvalidOperation
import math
import re

from . import evidence, know_job, pubmed_review, virtual_mouse
from .storage import read_json

LAYOUT = (
    ("figures", "Figures"), ("results", "Results"), ("methods", "Methods"), ("introduction", "Introduction"),
    ("discussion", "Discussion"), ("abstract", "Abstract"), ("references", "References"),
)
METHOD_FIELDS = {"housing": "Housing and husbandry", "echo": "Echo acquisition", "qpcr": "qPCR procedure",
                 "western": "Western blot procedure"}
PRACTICE_RESULTS = "Results will be drafted after an analysis of observed measurements has been saved."
PRACTICE_FIGURES = "Figures will be built from the saved analysis of observed measurements."
PRACTICE_ABSTRACT = "The abstract will be drafted from the accepted methods and observed results."
ORIGINALITY_NOTE = ("This check compares wording with the saved sources. Rewrite flagged passages in your own words and "
                    "cite the source. It cannot guarantee a score in a journal similarity checker.")
SIMULATION_WORDS = re.compile(r"\b(?:simulat(?:ed|ion)|synthetic|virtual mouse)\b", re.I)
CITATION = re.compile(r"\[PMID\s+(\d+)\]", re.I)
URL = re.compile(r"https?://[^\s)\]>]+", re.I)
OTHER_CITATION = re.compile(
    r"\[\d+(?:\s*[-,]\s*\d+)*\]|\b[Dd][Oo][Ii]\s*:|\bet al\.|"
    r"\b[A-Z][^\W\d_]+\s*\((?:19|20)\d{2}[a-z]?\)|"
    r"[(\[][A-Z][^()\[\]]{0,60}[, ]\s*(?:19|20)\d{2}[a-z]?[)\]]",
)
NUMBER = re.compile(r"(?<![\w.])[-+−]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|"
                    r"\d+(?:\.\d+)?|\.\d+)(?:[Ee][-+]?\d+)?")
P_VALUE = re.compile(r"\bp\s*(?:[<>]=?|[=≤≥])\s*(" + NUMBER.pattern + r")\s*(%)?", re.I)
SAMPLE_SIZE = re.compile(r"\bn\s*=\s*(" + NUMBER.pattern + ")", re.I)
WORDS = re.compile(r"[^\W_]+", re.UNICODE)


def sources(store, project):
    """Load only saved, currently included and screened PubMed records."""
    identifier = project.get("review_id")
    if not identifier:
        return {}
    included = {row["pmid"]: row["digest"] for row in know_job.included_sources(store, project)}
    _, folder, _ = pubmed_review._paths(store, identifier)
    path = folder / "pubmed.json"
    if not path.is_file():
        return {}
    return {record["pmid"]: {key: record.get(key) for key in
                            ("pmid", "title", "date", "journal", "author", "abstract", "digest")}
            for record in read_json(path)["records"] if included.get(record["pmid"]) == record["digest"]}


def citation_ids(text, allowed):
    ids = CITATION.findall(text)
    if set(ids) - allowed.keys():
        raise ValueError("Cite only included papers from this project's evidence review.")
    remainder = CITATION.sub("", text)
    if OTHER_CITATION.search(remainder) or re.search(r"\bpmid\b", remainder, re.I) or URL.search(remainder):
        raise ValueError("Use the project citation form [PMID followed by the paper ID] for sources. References are built automatically.")
    return ids


def _numbers(text):
    return NUMBER.findall(text.replace("−", "-"))


def _normal_number(value):
    try:
        return Decimal(str(value).replace(",", ""))
    except InvalidOperation:
        return None


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _walk_numbers(value):
    if _number(value):
        yield value
    elif isinstance(value, dict):
        for key, member in value.items():
            if key not in {"text", "reason", "message", "by", "label"}:
                yield from _walk_numbers(member)
    elif isinstance(value, (tuple, list)):
        for member in value:
            yield from _walk_numbers(member)


def _format(value):
    return str(value) if isinstance(value, int) else f"{value:.5g}"


def allowed_result_numbers(analysis):
    if analysis["data_kind"] != "real":
        return set()
    outcomes = analysis["outcomes"]
    values = (value for item in outcomes for field in ("group_summaries", "analysis_summaries", "tests")
              for value in _walk_numbers(item.get(field, [])))
    numbers = {_normal_number(variant) for value in values for variant in (value, _format(value))}
    labels = [*analysis["groups"], *analysis["time_points"], *(outcome["outcome"] for outcome in outcomes)]
    return numbers | {_normal_number(value) for label in labels for value in _numbers(label)}


def check_result_numbers(text, analysis):
    """Every number in Results/Abstract must come from the saved analysis."""
    probabilities = {_normal_number(variant) for item in analysis["outcomes"] for test in item.get("tests", [])
                     for field in ("p", "p_adjusted") if _number(value := test.get(field))
                     for variant in (value, _format(value))}
    counts = {row["n"] for item in analysis["outcomes"]
              for field in ("group_summaries", "analysis_summaries") for row in item.get(field, [])}
    check_numbers(text, allowed_result_numbers(analysis), probabilities, counts)


def check_numbers(text, allowed, probabilities, counts):
    plain = CITATION.sub("", text).replace("−", "-")
    for raw, percentage in P_VALUE.findall(plain):
        value = _normal_number(raw)
        if percentage or not 0 <= value <= 1:
            raise ValueError("A p-value must be on the saved analysis scale between zero and one.")
        if value not in probabilities:
            raise ValueError("A p-value could not be traced to the saved analysis.")
    if any(_normal_number(raw) not in counts for raw in SAMPLE_SIZE.findall(plain)):
        raise ValueError("A sample size could not be traced to the saved analysis.")
    if any(_normal_number(value) not in allowed for value in _numbers(plain)):
        raise ValueError("A number in this paragraph could not be traced to the saved analysis. Check the effect, interval, p-value, or sample size.")


def _word_list(text):
    return WORDS.findall(CITATION.sub("", text).casefold())


def _overlap(tokens, source):
    if len(tokens) < 8 or len(source) < 8:
        return False
    phrases = set(zip(*(tokens[i:] for i in range(8))))
    if any(phrase in phrases for phrase in zip(*(source[i:] for i in range(8)))):
        return True
    if len(tokens) < 12:
        return False
    target = Counter(tokens)
    width = len(tokens)
    # Similar wording can survive a few substitutions or a change in word order.
    for start in range(0, max(1, len(source) - width + 1), max(1, width // 5)):
        window = Counter(source[start:start + width])
        shared = sum((window & target).values())
        if shared >= max(12, .88 * width):
            return True
    return False


def originality(paragraphs, saved_sources, project_text):
    checks = []
    source_tokens = [(f"PMID {row['pmid']}", _word_list(" ".join(row.get("abstract") or [])))
                     for row in saved_sources.values()]
    source_tokens.extend((label, _word_list(text)) for label, text in project_text if text)
    for index, paragraph in enumerate(paragraphs, 1):
        tokens = _word_list(paragraph["text"])
        matched = set()
        for label, source in source_tokens:
            if label not in matched and _overlap(tokens, source):
                matched.add(label)
                guidance = ("Check that the wording reflects the protocol you followed."
                            if label == "the locked chart-review protocol" else "Rewrite in your own words and cite.")
                checks.append({"paragraph": index, "source": label,
                               "message": f"Paragraph {index} shares wording with {label}. {guidance}"})
    return checks


def _summary(row, unit):
    if not _number(row.get("mean")):
        return f"{row['group']} (n = {row['n']})"
    value = _format(row["mean"])
    if _number(row.get("sd")):
        value += f" ± {_format(row['sd'])}"
    return f"{row['group']} {value}{' ' + unit if unit else ''} (n = {row['n']})"


def _test(test, unit):
    label, name = test["label"], test["test"]
    text = f"{label} ({name})" if label != name else label
    effect = test.get("effect")
    if _number(effect):
        text += f" estimated a difference of {_format(effect)}{' ' + unit if unit else ''}"
    interval = test.get("interval")
    if interval and all(_number(value) for value in interval):
        adjustment = f"{test['interval_adjustment']} " if test.get("interval_adjustment") else ""
        text += (f" with a {adjustment}{test['confidence_level']}% confidence interval from "
                 f"{_format(interval[0])} to {_format(interval[1])}")
    p_values = []
    if _number(test.get("p")):
        p_values.append(f"p = {test['p']!r}")
    if _number(test.get("p_adjusted")):
        p_values.append(f"adjusted p = {test['p_adjusted']!r}")
    if p_values:
        text += " (" + ", ".join(p_values) + ")."
    else:
        text += ". The locked test could not estimate a p-value with the available data."
    size = test.get("effect_size") or {}
    if _number(size.get("value")):
        text += f" The recorded effect size was {size['name']} {_format(size['value'])}"
        bounds = size.get("interval")
        if bounds and all(_number(value) for value in bounds):
            text += f" with an interval from {_format(bounds[0])} to {_format(bounds[1])}"
        text += "."
    return text


def _results(analysis):
    if analysis["data_kind"] != "real":
        return [PRACTICE_RESULTS]
    output = []
    for outcome in analysis["outcomes"]:
        visit = outcome["assessment_time"]
        summaries = [_summary(row, outcome["plot_unit"]) for row in outcome["group_summaries"]
                     if row["time_point"] == visit]
        lead = f"For {outcome['outcome']} at {visit}, " + (
            "the group summaries were " + ", ".join(summaries) if summaries else "group summaries were unavailable")
        tests = " ".join(_test(test, outcome["effect_unit"]) for test in outcome["tests"])
        paragraph = lead + ". " + (tests or "The locked analysis could not be estimated for this outcome.")
        check_result_numbers(paragraph, analysis)
        output.append(paragraph)
    return output or ["The saved analysis contains no outcome estimates."]


def _abstract(design, analysis):
    if analysis["data_kind"] != "real":
        return [PRACTICE_ABSTRACT]
    primary = next((outcome for outcome in analysis["outcomes"] if outcome["role"] == "primary"), None)
    if not primary:
        return ["The saved analysis contains no primary outcome estimate."]
    question = design["question"].rstrip(".?")
    try:
        check_result_numbers(question, analysis)
    except ValueError:
        question = ""
    if SIMULATION_WORDS.search(question):
        question = ""
    basis = (f"The locked study question was “{question}?” " if question else
             "The study evaluated a prespecified primary outcome. ")
    basis += f"The primary outcome was {primary['outcome']} at {primary['assessment_time']}."
    tests = primary["tests"]
    result = next((test for test in tests if test.get("prespecified")), None) or next(
        (test for test in tests if test["role"] == "primary"), None)
    if result:
        return [basis + " " + _test(result, primary["effect_unit"])]
    return [basis + " The locked analysis could not estimate the primary result."]


def figure_plan(analysis):
    if analysis["data_kind"] != "real":
        return []
    names = []
    for outcome in analysis["outcomes"]:
        present = {row["time_point"] for row in outcome["plot_points"] if _number(row.get("value"))}
        if outcome["assessment_time"] in present or (len(present) > 1 and outcome["assay"] == "continuous"):
            names.append(outcome["outcome"])
    return [{"id": f"figure-{index // 4 + 1}", "title": f"Figure {index // 4 + 1}", "outcomes": names[index:index + 4]}
            for index in range(0, len(names), 4)]


METHOD_REASON = {
    "welch_t": "It compares two independent groups and allows different variances.",
    "welch_anova_games_howell": "It compares multiple independent groups while allowing different variances.",
    "anova_tukey": "It compares multiple independent groups under the locked equal-variance method.",
    "factorial_anova": "It separates the exposure effects and tests whether one depends on the other.",
    "linear_mixed_model": "It accounts for repeated measurements from the same animal.",
    "blocked_linear_model": "It accounts for the independent replication blocks in the design.",
}


def _deviation_reason(value):
    # Reasons are authored by the researcher. Preserve the words without interpreting
    # markup or citation syntax as manuscript evidence.
    plain = " ".join(value.split()).translate(str.maketrans("[]<>()：:", "［］‹›（）∶∶"))
    plain = re.sub(r"\bPMID\b", "PubMed ID", plain, flags=re.I)
    return re.sub(r"\bet al\.", "et al．", plain, flags=re.I).rstrip(". ")


def post_data_disclosures(changes):
    actions = {
        "legacy_brief": "A study brief was drafted from the earlier locked design",
        "update": "A design amendment draft was started from updated study inputs",
        "restart": "A fresh design draft was started",
        "save_design": "A design amendment draft was saved",
        "lock_design": "An amended design was locked",
        "choose_frame": "A research opportunity was selected for future framing",
        "edit_brief": "A study brief draft was edited",
        "reopen_brief": "A locked study brief was reopened",
        "lock_brief": "A study brief was locked",
        "change_frame_gap": "A study brief was parked to frame a different research gap",
    }
    return [f"{actions[item['action']]} after real data from a locked design had been analysed. "
            f"The researcher's stated reason was “{_deviation_reason(item['reason'])}”."
            for item in changes]


def simulation_methods(run):
    if run.get("data_kind") != virtual_mouse.STAMP:
        return []
    power = run.get("power", {})
    probability = power.get("scenario_power")
    if _number(probability) and 0 <= probability <= 1 and power.get("message"):
        return [virtual_mouse.STAMP + ". " + power["message"]]
    return []


def _methods(version, analysis, deviations, software, details, *, post_data_changes=(), simulation=None):
    design = version["design"]
    fields = ("species", "strain", "sex", "age", "experimental_unit")
    animals = ", ".join(f"{key.replace('_', ' ')} {design.get(key) or 'to be confirmed'}" for key in fields)
    description = [f"The locked design specified {animals}."]
    for key, label in (("randomisation", "Randomisation"), ("blinding", "Blinding"),
                       ("humane_endpoints", "Humane endpoints"), ("exclusions", "Inclusion and exclusion rules")):
        description.append(f"The protocol recorded {label.casefold()} as {design[key].rstrip('.')}." if design.get(key)
                           else f"The authors still need to confirm {label.casefold()}.")
    for arm in design["arms"]:
        fields = [arm.get(key) for key in ("intervention", "coexposure", "route", "schedule", "stressor_protocol")]
        for key, label in (("dose_mg_kg", "mg/kg per administration"), ("cumulative_dose_mg_kg", "mg/kg cumulative")):
            if arm.get(key) is not None:
                fields.append(f"{_format(arm[key])} {label}")
        description.append(f"The protocol for {arm['name']} specified " + ", ".join(value for value in fields if value) + "."
                           if any(fields) else f"The protocol did not record an active procedure for {arm['name']}.")
    for row in design["analysis_plan"]:
        reason = METHOD_REASON.get(row.get("method_id"), "The test was prespecified in the locked analysis plan.")
        description.append(f"The plan used {row['test']} for {row['outcome']} at {row['assessment_time']} with alpha "
                           f"{row['alpha']} and {row['multiplicity'].lower()}. {reason}")
        if row.get("longitudinal"):
            description.append(f"The planned secondary trajectory used {row['longitudinal']['test']}.")
    for outcome in analysis["outcomes"] if analysis is not None else ():
        if transformation := outcome["methods"].get("transformation"):
            description.append(transformation)
        if analysis["data_kind"] == "real":
            for exclusion in outcome.get("exclusions", []):
                description.append(f"An observation for {outcome['outcome']} in {exclusion['group']} at "
                                   f"{exclusion['time_point']} was excluded for the recorded reason "
                                   f"“{exclusion['exclude_reason']}”.")
    description.extend(f"Recorded design deviation in version {item['version']} was {_deviation_reason(item['reason'])}."
                       for item in deviations if item.get("reason"))
    description.extend(post_data_disclosures(post_data_changes))
    if simulation:
        description.extend(simulation_methods(simulation))
    if software:
        description.append("The writing workflow recorded these software versions for reproducibility: " +
                           ", ".join(f"{name} {value}" for name, value in software.items()) + ".")
    for key in METHOD_FIELDS:
        description.append(method_details(field=key, value=details.get(key, "")))
    return description


def method_details(*, field, value):
    label = METHOD_FIELDS[field].casefold()
    return (f"The researcher recorded {label} as {value.rstrip('.')}." if value
            else f"The authors still need to confirm {label}.")


def _paper_findings(rows, records):
    for pmid, row in evidence.eligible_publications(rows).items():
        if pmid not in records:
            continue
        for finding in row.get("findings") or []:
            if (finding.get("endpoint") and finding.get("intervention") and
                    not evidence.bundled_endpoint(finding["endpoint"]) and finding.get("direction") in evidence.DIRECTIONS):
                yield pmid, finding


def _evidence_text(pmid, finding):
    temporal = f" at {finding['time_point']}" if finding.get("time_point") else ""
    control = f" compared with {finding['comparator']}" if finding.get("comparator") else ""
    direction = {"increase": "an increase", "decrease": "a decrease", "no clear difference": "no clear difference",
                 "unclear": "an unclear direction"}[finding["direction"]]
    return (f"The included study reported {direction} for {finding['endpoint']} with "
            f"{finding['intervention']}{control}{temporal} [PMID {pmid}].")


def introduction(findings):
    return list(dict.fromkeys(_evidence_text(pmid, finding) for pmid, finding in findings[:5]))


def brief_rationale(version):
    """Use the authored rationale, objective and hypothesis from a locked brief."""
    brief = version["brief"]
    edited = set(version.get("edited_fields", ()))
    field_authors = version.get("field_authors", {})
    return [
        {"text": prefix + _deviation_reason(value) + ".",
         "by": field_authors.get(field) or ("Researcher" if field in edited else version["by"])}
        for field, prefix, value in (
            ("why_this_brief", "The planned study was motivated by the following rationale. ", brief.get("why_this_brief")),
            ("primary_outcome.name", "The locked brief originally proposed assessing ", (brief.get("primary_outcome") or {}).get("name")),
            ("hypothesis", "The locked brief recorded this hypothesis. ", brief.get("hypothesis")),
        ) if value
    ]


def simulation_discussion(analysis, forecast_ids=None):
    if analysis["data_kind"] != "real":
        return []
    return [f"The measured {item['outcome']} effect for {item['group']} was "
            f"{item['position']} the range from the pre-experiment simulation (SIMULATED)."
            for item in analysis.get("comparisons", ())
            if item.get("eligible") and item.get("position") in {"inside", "below", "above"}
            and (forecast_ids is None or item.get("forecast_id") in forecast_ids)]


def _discussion(analysis, findings, translation, design):
    output = []
    observed = analysis["data_kind"] == "real"
    for outcome in analysis["outcomes"]:
        endpoint = virtual_mouse._endpoint(outcome["outcome"])
        matches = [(pmid, row) for pmid, row in findings if virtual_mouse._endpoint(row["endpoint"]) == endpoint]
        if matches:
            exact = [(pmid, row) for pmid, row in matches if _same_evidence_setting(outcome, row, design)]
            pmid, row = (exact or matches)[0]
            picked = [(pmid, row)]
            opposite = {"increase": "decrease", "decrease": "increase"}.get(row["direction"])
            if opposite:
                conflicting = next(((other, finding) for other, finding in exact
                                    if other != pmid and finding["direction"] == opposite), None)
                if conflicting:
                    picked.append(conflicting)
            for paper, finding in picked:
                description = _evidence_text(paper, finding)
                check = _mean_direction(outcome, finding, design) if observed and (paper, finding) in exact else ""
                output.append(description + (" " + check if check else " Compare the groups and timing before interpreting agreement."))
    measured = {row["outcome"] for row in analysis["outcomes"] if not row.get("issues")}
    for item in (translation or {}).get("outcomes", ()):
        if not observed or item["outcome"] not in measured:
            continue
        for record in item["evidence"]:
            if record.get("kind") == "Paper" and record.get("consistency") in {
                "Same observed direction.", "Opposite observed direction.",
            }:
                output.append(f"The human translation check for {item['outcome']} found "
                              f"{record['consistency'].lower().rstrip('.')} [PMID {record['id']}]. "
                              "The direction alone does not establish translation across species.")
    output.extend(simulation_discussion(analysis))
    limitations = [item["message"] for item in analysis["reviewer"].get("findings", ())
                   if item.get("code") != "simulation_only_claim"]
    if observed and limitations:
        output.extend(f"An automated study check identified a limitation. {note}" for note in limitations)
    output.append("Review how the experimental conditions, precision, and study limitations affect the interpretation.")
    return list(dict.fromkeys(output))


def _same_evidence_setting(outcome, finding, design):
    """Use explicit species, assessment, intervention and comparator settings for the first discussion source."""
    from . import orthology

    aliases = {"mice": "mouse", "mus musculus": "mouse", "rats": "rat", "rattus norvegicus": "rat"}
    study_species = virtual_mouse._norm(design.get("species"))
    finding_species = virtual_mouse._norm(finding.get("species"))
    if not study_species or aliases.get(study_species, study_species) != aliases.get(finding_species, finding_species):
        return False
    observed_visit = virtual_mouse._norm(outcome["assessment_time"])
    published_visit = virtual_mouse._norm(finding.get("time_point"))
    day = virtual_mouse._day(observed_visit)
    if not published_visit or (observed_visit != published_visit and (day is None or day != virtual_mouse._day(published_visit))):
        return False
    if virtual_mouse._norm(finding.get("comparator")) != virtual_mouse._norm(design["arms"][0]["name"]):
        return False
    intervention = virtual_mouse._norm(finding.get("intervention"))
    terms = re.split(r"\s+(?:and|plus|with)\s+|\s*\+\s*", intervention)
    return sum(orthology._arm_exposures(arm) in ({intervention}, set(terms)) for arm in design["arms"][1:]) == 1


def _mean_direction(outcome, finding, design):
    from . import orthology

    if outcome.get("issues"):
        return ""
    contrast = orthology._consistency(finding, orthology._mouse_comparisons(outcome, design))
    return (f"The difference between measured group means had the {contrast.split()[0].lower()} direction."
            if contrast.startswith(("Same ", "Opposite ")) else "")


def draft_text(version, analysis, records, rows, translation, deviations, software, details, *, post_data_changes=(), simulation=None):
    design = version["design"]
    relevant = list(_paper_findings(rows, records))
    figures = figure_plan(analysis)
    results = _results(analysis)
    intro = introduction(relevant)
    gap = design.get("gap") or {}
    if gap.get("reason"):
        intro.append("The design recorded the following evidence gap. " + gap["reason"])
    intro.append("The study was designed to address the locked research question. " + design["question"])
    discussion = _discussion(analysis, relevant, translation, design)
    return {
        "figures": ["The figure panels show individual observations and the group summaries prespecified in the design."]
        if figures else [PRACTICE_FIGURES if analysis["data_kind"] != "real" else "No outcome could be plotted from this saved analysis."],
        "results": results,
        "methods": _methods(version, analysis, deviations, software, details, post_data_changes=post_data_changes,
                            simulation=simulation),
        "introduction": intro,
        "discussion": discussion,
        "abstract": _abstract(design, analysis),
        "references": [],
    }


def reference_text(record, style, number):
    author, date = record.get("author") or "", record.get("date") or ""
    title, journal = record["title"].rstrip("."), record.get("journal") or ""
    url = f"https://pubmed.ncbi.nlm.nih.gov/{record['pmid']}/"
    if style == "apa":
        return " ".join(filter(None, (author + "." if author else "", f"({date or 'n.d.'}).", title + ".",
                                       journal + "." if journal else "", url)))
    return f"{number}. " + " ".join(filter(None, (author + "." if author else "", title + ".",
                                                   " ".join(filter(None, (journal, date))), url)))
