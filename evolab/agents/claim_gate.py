"""Section acceptance and human dismissals for claims in the current manuscript."""
from .. import ai_gateway, experiment_design, lifecycle, manuscript
from ..storage import file_lock, read_json, utc_now, write_json
from . import claims, design_gate, runtime, writing_target

BLOCKING = {"unsupported", "contradicted", "citation_mismatch"}


def _decisions(folder):
    path = folder / "claim-dismissals.json"
    return read_json(path) if path.is_file() else {}


def _as_reviewed(draft, launch, selected):
    """Resolve original paragraph anchors even after another section has been edited."""
    if launch.get("draft_signature") == writing_target.signature(draft):
        return draft, set(selected)
    sections = []
    for section in draft["sections"]:
        if section["id"] not in selected:
            continue
        reviewed = launch.get("section_signatures", {}).get(section["id"])
        for version in [section, *reversed(section["history"])]:
            old = {**section, "paragraphs":version["paragraphs"]}
            if writing_target.signature({**draft,"sections":[old]},section["id"]) == reviewed:
                sections.append(old)
                break
    return {**draft, "sections":sections}, {s["id"] for s in sections}


def _review_state(parent, checks, available):
    if any(c["status"] == "done" for c in checks):
        return "ready"
    if parent["status"] == "running":
        return "reviewing"
    if not available:
        return "unavailable"
    if any(r["status"] in {"stopped","interrupted"} for r in [parent,*checks]):
        return "retry"
    # Evo wraps every failed delegation in the same "specialist did not finish"
    # message. Inspect the checker's own terminal state before allowing fallback.
    source = checks[0] if checks else parent
    if source["reason"] == "The AI provider is unavailable. Retry when it is available.":
        return "unavailable"
    limits = {ai_gateway.DAILY_MESSAGE, ai_gateway.MONTHLY_MESSAGE, ai_gateway.TASK_CAP_MESSAGE,
              ai_gateway.CAP_DISABLED_MESSAGE, ai_gateway.RUN_CAP_MESSAGE,
              "Evo has used today's AI budget. Everything else still works. The budget resets at midnight UTC.",
              "Evo has used this month's AI budget. Everything else still works. It resets on the first of the month at midnight UTC.",
              "Time limit reached.", "Run budget reached.", "Step limit reached.", "Tool-call limit reached.",
              "AI budget or call limit reached.", "AI is unavailable or the run reached its budget. The free next step is available."}
    if source["status"] == "incomplete" and source["reason"] in limits:
        return "incomplete"
    return "retry"


def status(store, project, draft):
    from . import evo
    folder = manuscript._location(store,project)
    available = design_gate.available()
    states = {s["id"]:{"status":"unreviewed" if available else "unavailable", "run_id":None, "claims":[]} for s in draft["sections"]}
    directory = folder.parent / "agents"
    if not directory.is_dir():
        return states
    decisions = _decisions(folder)
    current = {s["id"]:writing_target.signature(draft,s["id"]) for s in draft["sections"]}
    active = {}
    for claim in claims.entries(draft):
        active.setdefault(claim["text"], []).append((claim["section_id"], claim["paragraph_id"]))
    seen = set()
    with file_lock(directory / "launch.lock", blocking=True):
        for parent in evo._runs(directory):
            launch = parent["launch"]
            if launch.get("draft_id") != draft["id"]:
                continue
            children = [runtime.load_run(store,project["id"],cid) for cid in parent["children"]]
            checks = [c for c in reversed(children) if c["name"] == claims.NAME]
            requested = [n for n,_ in launch.get("required_reviews",())]
            if claims.NAME not in requested and not checks:
                continue
            parent = evo._recover(store,project["id"],parent)
            sections = [launch["section_id"]] if launch.get("section_id") else list(states)
            valid = {s for s in sections if launch["section_signatures"].get(s) == current[s]}
            state = _review_state(parent,checks,available)
            for s in valid:
                group = states[s]
                if group["run_id"]:
                    continue
                group.update(run_id=parent["id"], status=state)
            if not checks:
                continue
            original, restored = _as_reviewed(draft,launch,sections)
            findings = ((check["id"],d) for check in checks for d in claims.decisions(check,original,restored,include_known=True))
            for run_id, decision in findings:
                target = decision["section_id"], decision["paragraph_id"]
                for section, paragraph in active.get(decision["text"], ()):
                    if (section,paragraph) != target or section not in valid:
                        if decision["label"] not in BLOCKING:
                            continue
                    # Retain an unchanged flagged sentence when moved into a new paragraph.
                    identifier = experiment_design._hash([draft["id"],section,paragraph,decision["text"],decision["label"]])
                    if identifier in seen:
                        continue
                    seen.add(identifier)
                    states[section]["claims"].append({**decision, "section_id":section, "paragraph_id":paragraph,
                                                      "id":identifier, "run_id":run_id, "dismissal":decisions.get(identifier)})
    for group in states.values():
        if any(c["label"] in BLOCKING and not c["dismissal"] for c in group["claims"]):
            group["status"] = "needs_decision"
    return states


def apply_status(draft, states):
    for section in draft["sections"]:
        if states[section["id"]]["status"] == "needs_decision":
            section["status"] = "draft"
            section.pop("accepted_at",None)
            draft["publication_ready"] = False


def enforce(store,project,draft,section):
    result = status(store,project,draft)[section["id"]]
    if result["status"] == "needs_decision":
        raise ValueError("Edit each flagged claim or dismiss it with a reason before accepting the section.")
    if result["status"] == "reviewing":
        raise ValueError("The claim check is running. Review its findings before accepting this section.")
    if result["status"] not in ("ready","unavailable","incomplete"):
        raise ValueError("Check the saved section’s claims before accepting it.")


def dismiss(store,project,payload):
    if not isinstance(payload,dict) or set(payload) != {"draft_id","revision","section","claim_id","reason"}:
        raise ValueError("Choose a flagged claim and give a reason for dismissing it.")
    reason = lifecycle.text_field(payload["reason"],"Reason for dismissing this claim",800,1)
    folder = manuscript._location(store,project)
    with file_lock(folder.parent / "project.lock",blocking=True), file_lock(folder / "state.lock",blocking=True):
        project = lifecycle.load(store,project["id"])
        draft = manuscript._current(folder)
        manuscript._require_revision(draft,payload["revision"])
        if draft["id"] != payload["draft_id"]:
            raise ValueError("The manuscript changed. Review its current claims.")
        manuscript._pinned(store,project,draft)
        section = manuscript._section(draft,payload["section"])
        result = status(store,project,draft)[section["id"]]
        issue = next((c for c in result["claims"] if c["id"] == payload["claim_id"] and c["label"] in BLOCKING),None)
        if not issue:
            raise ValueError("Choose an unresolved claim from this manuscript section.")
        previous = issue["dismissal"]
        if previous and previous["reason"] != reason:
            raise ValueError("This claim already has a recorded dismissal.")
        if not previous:
            decisions = _decisions(folder)
            decisions[issue["id"]] = {"reason":reason,"at":utc_now(),"run_id":issue["run_id"]}
            write_json(folder / "claim-dismissals.json", decisions)
    return manuscript.state(store,project)
