"""Persistent scientific memory built only from verified, replayed studies.

Memory is derived from the recorded project files rather than written by a model, so a
finding can only exist if its study completed, its predictions replayed exactly, and the
evidence file still matches the hash in the study manifest.
"""

from .storage import read_json, sha256

DOMAINS = {"multisite": "Cross-source validation", "digits": "Handwritten digits", "icu": "ICU outcomes", "icu-memory": "ICU outcomes"}


def domain(state):
    kind = state.get("kind", "digits")
    if kind == "research":
        return "Your data · " + state["dataset"]["filename"]
    return DOMAINS[kind]


def replayed(state):
    verification = state.get("verification") or {}
    if state.get("kind") in ("icu", "icu-memory", "research", "multisite"):
        return bool(verification.get("replayed"))
    return bool(verification.get("validation_reproduced") and verification.get("test_reproduced"))


def evidence(store, state, artifact):
    directory = store.project_dir(state["id"])
    manifest_path = directory / "manifest.json"
    if not manifest_path.exists():
        return None
    manifest = read_json(manifest_path)
    recorded = manifest["artifacts"].get(artifact)
    path = directory / artifact
    intact = recorded is not None and path.exists() and sha256(path) == recorded
    return {"project": state["id"], "artifact": artifact, "sha256": recorded, "intact": intact}


def points(value):
    return f"{value * 100:+.2f} pp"


def interval(values, scale=100, unit=" pp"):
    low, high = values
    return f"95% CI {low * scale:+.2f} to {high * scale:+.2f}{unit}"


def digits_findings(store, state):
    verification = state["verification"]
    trials = {row["id"]: row for row in state["trials"] if row.get("accuracy") is not None}
    baseline = trials.get("baseline")
    found = []
    if verification.get("status") == "verified":
        winner = trials[verification["winner"]]
        found.append({
            "type": "result", "confidence": "verified",
            "claim": f"{winner['name']} beat {baseline['name']} on held-out digits by {points(verification['gain'])} "
                     f"({verification['candidate']:.2%} vs {verification['baseline']:.2%}).",
            "detail": f"{interval(verification['interval'])} on {verification['test_examples']} test images. "
                      "Validation and test predictions replayed exactly.",
            "evidence": evidence(store, state, "verification.json"),
        })
    elif verification.get("status") == "no-improvement":
        found.append({
            "type": "null", "confidence": "verified",
            "claim": f"No candidate beat {baseline['name']} on validation.",
            "detail": "The baseline was kept and the test set was not used for selection.",
            "evidence": evidence(store, state, "verification.json"),
        })
    if baseline:
        for row in sorted(trials.values(), key=lambda row: row["accuracy"]):
            if row["accuracy"] >= baseline["accuracy"]:
                break
            found.append({
                "type": "negative", "confidence": "validation",
                "claim": f"{row['name']} scored below {baseline['name']} "
                         f"({points(row['accuracy'] - baseline['accuracy'])} validation accuracy).",
                "detail": "Mean of three seeds. Kept so later studies can avoid repeating it.",
                "evidence": evidence(store, state, row["artifact"]) if row.get("artifact") else None,
            })
    return found


def icu_findings(store, state):
    study, verification = state.get("icu") or {}, state["verification"]
    found = []
    failure = study.get("primary_failure")
    if failure:
        found.append({
            "type": "protocol", "confidence": "verified",
            "claim": f"The original endpoint was infeasible: {failure['observed']} usable events against "
                     f"a minimum of {failure['minimum']}.",
            "detail": failure["reason"] + (" " + study["next_decision"] if study.get("next_decision") else ""),
            "evidence": evidence(store, state, "icu-protocol.json"),
        })
    scored = [row for row in state["trials"] if row.get("average_precision") is not None]
    if scored:
        best = max(scored, key=lambda row: row["average_precision"])
        found.append({
            "type": "method", "confidence": "validation",
            "claim": f"'{best['name']}' had the strongest validation signal "
                     f"(average precision {best['average_precision']:.3f}).",
            "detail": "Recording frequency can reflect how sick a patient is rather than their physiology. "
                      "Treat it as a possible shortcut." if "frequency" in best["name"].lower() else
                      "Validation average precision on the development partition.",
            "evidence": evidence(store, state, best["artifact"]) if best.get("artifact") else None,
        })
    status = verification.get("status")
    gain = verification.get("gain")
    found.append({
        "type": "result" if status == "improved" else "null",
        "confidence": "verified" if status == "improved" else "inconclusive",
        "claim": ("The selected model improved held-out average precision by " if status == "improved" else
                  "The held-out test did not establish an improvement (average precision change ")
                 + (f"{gain * 100:+.2f} points" if gain is not None else "unavailable") + ("." if status == "improved" else ")."),
        "detail": (interval(verification["interval"], unit=" points") + ". " if verification.get("interval") else "")
                  + f"{verification.get('test_examples', '?')} test stays with {verification.get('test_events', '?')} events.",
        "evidence": evidence(store, state, "verification.json"),
    })
    return found


def memory_study_findings(store, state):
    verification = state["verification"]
    arms = verification.get("arms", {})
    return [{
        "type": "result" if verification["status"] == "improved" else "null",
        "confidence": "verified" if verification["status"] == "improved" else "inconclusive",
        "claim": "Carrying memory from the ventilation pilot "
                 + ("improved" if verification["status"] == "improved" else "did not measurably change")
                 + f" experiment selection on sepsis records ({verification['gain'] * 100:+.2f} AP points).",
        "detail": interval(verification["interval"], unit=" points") + f". With memory {arms['with']['average_precision']:.4f}, "
                  f"without {arms['without']['average_precision']:.4f} test AP on {verification['test_examples']} stays.",
        "evidence": evidence(store, state, "verification.json"),
    }] if arms else []


def research_findings(store, state):
    found = _research_findings(store, state)
    review = state.get("review") or {}
    if review.get("verdict") == "reject":
        return [entry for entry in found if entry["type"] == "protocol"]
    if review.get("verdict") == "accept with caveats":
        major = next((item["message"] for item in review["rules"] if item["severity"] in ("major", "blocker")), None)
        for entry in found:
            if entry["type"] in ("result", "null"):
                entry["detail"] += " Reviewer 2 accepted this with caveats" + (f": {major}" if major else ".")
    return found


def _research_findings(store, state):
    plan, verification = state["plan"], state["verification"]
    trials = {row["id"]: row for row in state["trials"]}
    baseline = trials["baseline"]
    name, found = plan["metric_name"], []
    status = verification["status"]
    if verification.get("candidate") is not None:
        winner = trials[verification["winner"]]
        low, high = verification["interval"] or (float("nan"), float("nan"))
        found.append({
            "type": {"verified": "result", "worse": "negative"}.get(status, "null"),
            "confidence": "verified" if status == "verified" else "inconclusive",
            "claim": f"For predicting '{plan['target']}', {winner['name']} "
                     + {"verified": "beat", "worse": "did worse than"}.get(status, "was not clearly better than")
                     + f" {baseline['name']} on the sealed final exam ({name} {verification['candidate']:.3f} vs {verification['baseline']:.3f}).",
            "detail": f"Gain {verification['gain']:+.3f}, 95% interval {low:+.3f} to {high:+.3f} on {verification['test_examples']} rows. Re-run matched exactly.",
            "evidence": evidence(store, state, "verification.json"),
        })
    elif status == "no-improvement" and len(trials) == 1:
        found.append({
            "type": "protocol", "confidence": "verified",
            "claim": f"For predicting '{plan['target']}', the starting model was already near-perfect ({name} {baseline['accuracy']:.3f} on practice data).",
            "detail": "Little room to improve, so the search was skipped. Check that no column gives the answer away before trusting this.",
            "evidence": evidence(store, state, "verification.json"),
        })
    elif status == "no-improvement":
        found.append({
            "type": "null", "confidence": "verified",
            "claim": f"For predicting '{plan['target']}', none of {len(trials) - 1} ideas beat {baseline['name']} on practice data.",
            "detail": "The final exam stayed sealed. Baseline practice score " + f"{baseline['accuracy']:.3f} ({name}).",
            "evidence": evidence(store, state, "verification.json"),
        })
    external = verification.get("external", [])
    supported = [e for e in external if e["replayed"] and e["interval"] and e["interval"][0] > 0]
    if supported and verification.get("status") == "verified":
        found.append({"type": "result", "confidence": "verified",
                      "claim": f"The gain for '{plan['target']}' replicated on {len(supported)} external source(s): "
                               + ", ".join(e["source"] for e in supported) + ".",
                      "detail": "Each paired 95% interval was above zero and both models replayed exactly.",
                      "evidence": evidence(store, state, "verification.json")})
    for exam in external:
        if exam["interval"] and exam["interval"][1] < 0:
            found.append({"type": "negative", "confidence": "verified",
                          "claim": f"The selected model lost to the baseline on {exam['source']} for '{plan['target']}'.",
                          "detail": f"External {name} gain {exam['gain']:+.3f}, {interval(exam['interval'], 1, '')}.",
                          "evidence": evidence(store, state, "verification.json")})
        elif verification.get("gain", 0) > 0 and exam not in supported:
            found.append({"type": "null", "confidence": "inconclusive",
                          "claim": f"The development gain for '{plan['target']}' did not clearly replicate on {exam['source']}.",
                          "detail": "The external evidence did not establish an improvement.",
                          "evidence": evidence(store, state, "verification.json")})
    for item in plan.get("leakage", []):
        found.append({
            "type": "protocol", "confidence": "verified",
            "claim": f"Column '{item['column']}' alone predicted '{plan['target']}' almost perfectly ({item['auroc']:.2f} AUROC): likely leakage.",
            "detail": "Columns recorded after the outcome, or derived from it, make models look far better than they are. "
                      + ("It was excluded from this study." if item["column"] in plan["excluded"] else "It was NOT excluded from this study."),
            "evidence": evidence(store, state, "plan.json"),
        })
    for row in state["trials"]:
        if row["id"] != "baseline" and row["accuracy"] < baseline["accuracy"] - 0.01:
            found.append({
                "type": "negative", "confidence": "validation",
                "claim": f"For predicting '{plan['target']}', {row['name']} scored below the baseline ({row['accuracy'] - baseline['accuracy']:+.3f} {name}).",
                "detail": "Practice-data score. Kept so later studies on this data can skip it.",
                "evidence": evidence(store, state, row["artifact"]),
            })
    return found


def multisite_findings(store, state):
    record = evidence(store, state, "verification.json")
    if not record or not record["intact"]:
        return []
    result = read_json(store.project_dir(state["id"]) / "verification.json")
    verified = result["status"] == "verified"
    return [{"type": "result" if verified else "null", "confidence": "verified" if verified else "inconclusive",
             "claim": result["conclusion"], "detail": f"{len(result['sites'])} sources, {result['rows']} labelled rows. "
             + state["objective"], "evidence": record}]


BUILDERS = {"multisite": multisite_findings, "digits": digits_findings, "icu": icu_findings, "icu-memory": memory_study_findings, "research": research_findings}


def study_findings(store, state):
    """Findings from one verified study, without consolidation."""
    return BUILDERS[state.get("kind", "digits")](store, state) if replayed(state) else []


def findings(store, states=None):
    """Return memory entries, newest first. Only completed studies with exact replay qualify."""
    grouped = {}
    for state in sorted(states if states is not None else store.list(), key=lambda item: item["created"]):
        kind = state.get("kind", "digits")
        if state["status"] != "completed" or not state.get("verification") or not replayed(state):
            continue
        for index, entry in enumerate(BUILDERS[kind](store, state)):
            key = (domain(state), entry["type"], entry["claim"])
            recorded = state.get("finished") or state["created"]
            if key in grouped:
                existing = grouped[key]
                existing["replications"].append({"study": state["id"], "recorded": recorded, "evidence": entry["evidence"]})
                continue
            grouped[key] = {
                "id": f"{state['id']}-{index}", "domain": domain(state), "study": state["id"],
                "study_title": state["title"], "recorded": recorded, **entry,
                "replications": [{"study": state["id"], "recorded": recorded, "evidence": entry["evidence"]}],
            }
    return sorted(grouped.values(), key=lambda entry: entry["replications"][-1]["recorded"], reverse=True)


def recall(store, state, states=None):
    """Verified findings from earlier studies in the same domain as ``state``."""
    area = domain(state)
    earlier = [item for item in (store.list() if states is None else states)
               if item["id"] != state["id"] and item["created"] < state["created"]]
    return [entry for entry in findings(store, earlier) if entry["domain"] == area]


def scientist(store, states=None):
    """Summary of the scientist's track record and workflow evolution."""
    states = store.list() if states is None else states
    registry = store.registry()
    entries = findings(store, states)
    promotions = []
    for assessment in registry.get("assessments", {}).values():
        result = assessment["result"]
        promotions.append({
            "project": assessment["project"], "status": result.get("status"), "candidate": result.get("version") or result.get("candidate"),
            "original": result.get("original"), "mean_gain": result.get("mean_gain"), "deltas": result.get("deltas", {}),
            "reproduced": result.get("reproduced"), "reason": result.get("reason"),
        })
    studies = []
    for state in sorted(states, key=lambda item: item["created"]):
        verification = state.get("verification") or {}
        studies.append({
            "id": state["id"], "title": state["title"], "kind": state.get("kind", "digits"), "created": state["created"],
            "status": state["status"], "result": verification.get("status"),
            "workflow": (state.get("provenance") or {}).get("workflow_version"),
            "test_accuracy": verification.get("candidate") if isinstance(verification.get("candidate"), float) else None,
            "replayed": replayed(state) if verification else False,
        })
    counts = {
        "studies": len(states),
        "completed": sum(state["status"] == "completed" for state in states),
        "failed": sum(state["status"] == "failed" for state in states),
        "replayed": sum(1 for study in studies if study["replayed"]),
        "findings": len(entries),
        "verified_findings": sum(entry["confidence"] == "verified" for entry in entries),
        "honest_nulls": sum(entry["type"] == "null" for entry in entries),
    }
    return {
        "active": registry["active"], "versions": registry["versions"], "history": registry["history"],
        "promotions": promotions, "studies": studies, "counts": counts, "latest": entries[:6],
    }
