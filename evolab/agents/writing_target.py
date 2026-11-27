"""Pin writing reviews to the researcher's saved manuscript and screen excerpts locally."""
from itertools import combinations
import re

from .. import ai_gateway, clinical_manuscript, data_policy, experiment_design, lifecycle, manuscript
from .. import manuscript_text, study_types
from . import runtime, validation


# Flags for identifying details in free-text clinical narratives, including written dates and IDs.
_INDIVIDUAL_RECORD = re.compile(
    r"\b(?:mrn|dob|medical record number|date of birth|birth ?date|born (?:on|in|at)|"
    r"patient(?:['’]s)? (?:name|initials|address|telephone|phone|email|identifier|id|code|record number)|"
    r"(?:chart|hospital|record|national) (?:number|identifier|id|code)|home address|next of kin|"
    r"social security|(?:patient|participant|subject) (?:was )?(?:named|called)|(?:mr|mrs|ms)\.?\s+\w+|"
    r"(?:patient|participant|subject) (?:[\w’'-]+ ){1,2}(?:was born|was admitted|presented|underwent)|"
    r"(?:the patient|this patient|he|she) (?:was admitted|was discharged|presented|lived|resided|was born))\b", re.I)
_CLINICAL_NAME = re.compile(
    r"\b(?:(?i:patient|participant|subject|pt\.)\s*[:=]\s*\w+|"
    r"(?i:patient|participant|subject|pt\.)\s+[A-Z][a-z]+\b|"
    r"[A-Z][a-z]+\s+[A-Z][a-z]+\s+(?i:was admitted|was discharged|was seen|presented|underwent|was born))\b")
_VERBAL_QUANTITY = re.compile(
    r"\b(?:half|halves|quarters?|thirds|fourths|fifths|dozen|twice|thrice|a (?:third|fourth|fifth)|"
    r"(?:single|sole|both) (?:events?|patients?|cases?|participants?))\b", re.I)

LENSES = ("methods_reviewer", "domain_reviewer", "relevance_reviewer")
SPECIALISTS = ("claim_checker", *LENSES, "journal_matcher")
TRIGGERS = {"before_export": ("claim_checker", *LENSES), "check_claims": ("claim_checker",),
            "review_panel": LENSES, "match_journals": ("journal_matcher",)}


def signature(draft, section_id=None):
    sections = [manuscript._section(draft, section_id)] if section_id else draft["sections"]
    return experiment_design._hash({
        "draft": draft["id"], "analysis": draft["analysis_digest"], "design": draft["fingerprint"],
        "evidence": draft["evidence_digest"], "sources": draft["source_records"], "title": draft["title"],
        "figures": draft["figures"], "sections": [(s["id"], [(p["id"], p["text"]) for p in s["paragraphs"]]) for s in sections],
    })


def binding(draft, section=None):
    return {"draft_id":draft["id"], "draft_revision":draft["revision"], "draft_signature":signature(draft), "section_id":section,
            "section_signature":signature(draft, section) if section else None,
            "section_signatures":{s["id"]:signature(draft,s["id"]) for s in draft["sections"]}}


def selected(ctx):
    """The production HTTP path requires an explicit Write action in the parent launch."""
    project = lifecycle.load(ctx.store, ctx.project["id"])
    draft = manuscript._current(manuscript._location(ctx.store, project))
    if not draft:
        raise ValueError("Create a saved manuscript in Write before requesting a writing review.")
    section = None
    if ctx.run_id:
        run = runtime.load_run(ctx.store, project["id"], ctx.run_id)
        parent = runtime.load_run(ctx.store, project["id"], run["parent_run"]) if run.get("parent_run") else run
        launch = parent.get("launch")
        if launch is not None:
            section = launch.get("section_id")
            if (launch.get("page") != "write" or run["name"] not in TRIGGERS.get(launch.get("trigger"), ())
                    or launch.get("draft_id") != draft["id"] or launch.get("draft_signature") != signature(draft)):
                raise ValueError("Start a writing review of the current saved manuscript.")
    versions, analysis, records, rows = manuscript._pinned(ctx.store, project, draft)
    # Local screening data stays within this tool invocation.
    if project["study_type"] == study_types.CLINICAL:
        from . import claims
        canonical = clinical_manuscript.draft_text(versions[-1],analysis,records,rows,versions,draft["software"])
        references = (manuscript_text.reference_text(records[c["pmid"]],draft["citation_style"],c["number"])
                      for c in draft["citations"])
        # Compare complete passages regenerated from the signed aggregates and locked design.
        # A coincidentally equal value under a different endpoint, group or estimator is unsafe.
        approved = set(references)
        for passages in canonical.values():
            for passage in passages:
                approved.add(passage)
                approved.update(sentence for sentence,_ in claims._split(passage))
        draft["_clinical_passages"] = approved
        protocol = versions[-1]["protocol"]
        draft["_ethics_fields"] = [data_policy.normalized(protocol[k]) for k in
            ("ethics_approval","ethics_committee","consent_waiver","ethics_date") if protocol.get(k)]
    else:
        draft["_excluded_reasons"] = tuple(
            data_policy.normalized(reason) for row in analysis.get("outcomes", ()) for exclusion in row.get("exclusions", ())
            if (reason := exclusion.get("exclude_reason", "").strip())
        )
        try:
            draft["_lab_matcher"] = ai_gateway.lab_identifier_matcher(ctx.store.root, project["id"], analysis["dataset_id"])
        except ai_gateway.GatewayRefused:
            # An older upload can predate saved indexes. Do not open its raw table inside an agent tool.
            draft["_lab_matcher"] = None
    return draft, section


def safe_text(ctx, draft, text):
    """Screen the exact candidate excerpt. Refused text stays out of tool results and transcripts."""
    clinical = ctx.project["study_type"] == study_types.CLINICAL
    try:
        ai_gateway.check_agent_data([{"class":"patient_aggregate" if clinical else "user_text", "text":text}])
    except ai_gateway.GatewayRefused:
        return False
    candidate = data_policy.normalized(text)
    if not clinical:
        try:
            match = draft.get("_lab_matcher")
            return bool(match and not match(candidate) and "excluded for the recorded reason" not in candidate
                        and not any(reason in candidate for reason in draft["_excluded_reasons"]))
        except ai_gateway.GatewayRefused:
            return False
    if ("researcher attestation" in candidate or "author to complete in local copy" in candidate or
            _INDIVIDUAL_RECORD.search(candidate) or _CLINICAL_NAME.search(text) or
            any(value in candidate for value in draft["_ethics_fields"])):
        return False
    content = data_policy.normalized(manuscript_text.CITATION.sub("", text))
    quantitative = re.search(r"\d",content) or validation._SPOKEN_NUMBER.search(content) or _VERBAL_QUANTITY.search(content)
    return not quantitative or text in draft["_clinical_passages"]


def _writing_children(receipts):
    return {key: r["value"] for key, r in receipts.items() if r["tool"] == "call_subagent"
            and r["value"]["status"] == "done" and r["value"]["name"] in SPECIALISTS}


def parent_evidence(receipts):
    """Expose the exact attributed statements and pairs of differing recommendations to the final writer."""
    children = _writing_children(receipts)
    findings = [{"text": c["output"]["headline"], "agent": c["name"], "receipts": [ref]}
                for ref, c in children.items()]
    reviewers = [(ref, c) for ref, c in children.items() if c["name"] in LENSES]
    conflicts = [{"text": "The reviewers differ on the recommendation.",
                  "receipts": [first_ref, second_ref], "agents": [first["name"], second["name"]]}
                 for (first_ref, first), (second_ref, second) in combinations(reviewers, 2)
                 if first["output"]["recommendation"] != second["output"]["recommendation"]]
    return {"findings": findings, "conflicts": conflicts,
            "recommendations": {ref: c["output"]["recommendation"] for ref, c in reviewers}}


def parent_schema(schema, receipts):
    children = _writing_children(receipts)
    if not children:
        return schema
    fields = schema["properties"]
    fields["headline"] = {"type": "string", "enum": ["Manuscript review"]}
    fields["next_action"] = {"type": "string", "enum": ["Review the findings and receipts in Write."]}
    fields["findings"].update(minItems=len(children), maxItems=len(children))
    finding = fields["findings"]["items"]["properties"]
    options = [c["output"][key] for c in children.values() for key in ("headline", "recommendation")
               if c["output"].get(key)]
    finding["text"] = {"type": "string", "enum": list(dict.fromkeys(options))}
    finding["agent"] = {"type": "string", "enum": list(dict.fromkeys(c["name"] for c in children.values()))}
    finding["receipts"]["items"] = {"type": "string", "enum": list(children)}
    finding["receipts"]["maxItems"] = 1
    conflicts = parent_evidence(receipts)["conflicts"]
    fields["conflicts"]["maxItems"] = len(conflicts)
    conflict = fields["conflicts"]["items"]["properties"]
    conflict["text"] = {"type": "string", "enum": ["The reviewers differ on the recommendation."]}
    if conflicts:
        fields["conflicts"]["minItems"] = 1
        conflict["agents"]["items"] = {"type": "string", "enum": sorted({name for pair in conflicts for name in pair["agents"]})}
        conflict["receipts"]["items"] = {"type": "string", "enum": sorted({ref for pair in conflicts for ref in pair["receipts"]})}
        conflict["receipts"]["maxItems"] = 2
    return schema


def validate_parent(report, receipts):
    from . import analysis_target

    children = {k:r["value"] for k,r in receipts.items() if r["tool"] == "call_subagent"}
    reviewed = {child["name"] for child in children.values()} & set(SPECIALISTS)
    if not reviewed:
        return analysis_target.validate_summary(report,receipts)
    problems = []
    if report["headline"] != "Manuscript review":
        problems.append("headline: use 'Manuscript review'.")
    if report["next_action"] != "Review the findings and receipts in Write.":
        problems.append("next_action: use 'Review the findings and receipts in Write.'.")
    found = set()
    for index, finding in enumerate(report["findings"], 1):
        refs = finding["receipts"]
        child = children.get(refs[0]) if len(refs) == 1 else None
        if (not child or child["status"] != "done" or child["name"] != finding["agent"] or
                finding["text"] not in {child["output"].get("headline"), child["output"].get("recommendation")}):
            problems.append(f"finding {index}: quote the actual specialist's headline or recommendation.")
        if finding["agent"] in found:
            problems.append(f"finding {index}: include only one finding per specialist.")
        found.add(finding["agent"])
    for name in sorted(reviewed - found):
        problems.append(f"findings: cite the completed {name} review.")
    recommendations = {c["name"]:c["output"]["recommendation"] for c in children.values() if c["name"] in LENSES}
    disagreements = set()
    for index, conflict in enumerate(report["conflicts"], 1):
        authors = conflict["agents"]
        refs = conflict["receipts"]
        if (len(authors) != 2 or len(refs) != 2 or {children[k]["name"] for k in refs if k in children} != set(authors)
                or not all(a in recommendations for a in authors) or recommendations[authors[0]] == recommendations[authors[1]]
                or conflict["text"] != "The reviewers differ on the recommendation."):
            problems.append(f"conflict {index}: cite reviewers with differing recommendations and use 'The reviewers differ on the recommendation.'.")
            continue
        disagreements.update(recommendations[a] for a in authors)
    if len(set(recommendations.values())) > 1 and disagreements != set(recommendations.values()):
        problems.append("conflicts: include reviewers with differing recommendations.")
    if problems:
        raise validation.ReportProblems(problems)
