"""Reviewer 2: an independent check of a finished study before it can enter memory or be published.

Two layers:
1. Rule checks that always run and can't be talked out of anything: leakage left in,
   suspiciously perfect scores, too few cases in the final exam, a big drop from practice to
   the final exam, a verdict that doesn't match its interval, a failed replay, heavy
   missingness, rare outcomes, and studies about people with no subgroup check.
2. A local AI reviewer that reads the study summary and the rule findings, writes the critique
   a sceptical peer reviewer would, and proposes the next study. It can make the verdict
   stricter but never more lenient than the rules allow.

Verdicts: "accept", "accept with caveats", "reject". A rejected study's results stay out of
memory and can't be published.
"""

import json

from . import ai_planner
from .storage import VIRTUAL_MOUSE_STAMP

ORDER = {"accept": 0, "accept with caveats": 1, "reject": 2}
SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(ORDER)},
        "summary": {"type": "string"},
        "concerns": {"type": "array", "items": {"type": "string"}},
        "next_study": {"type": "string"},
    },
    "required": ["verdict", "summary", "concerns", "next_study"],
}


def rule_checks(state):
    plan, verification = state["plan"], state["verification"]
    trials = {row["id"]: row for row in state["trials"]}
    baseline = trials["baseline"]["accuracy"]
    findings = []

    def add(severity, code, message):
        findings.append({"severity": severity, "code": code, "message": message})

    if VIRTUAL_MOUSE_STAMP in (state.get("data_kind"), plan.get("data_kind"), verification.get("data_kind")):
        add("blocker", "virtual-mouse-simulation", "The study uses virtual-mouse simulations. "
            "Conclusions about observed animals require independently measured data.")
    flagged = {item["column"] for item in plan.get("leakage", [])} | {item["column"] for item in plan.get("timing_names", [])}
    flagged |= {item["column"] for item in (plan.get("ai") or {}).get("timing_risks", [])}
    kept = sorted(flagged - set(plan.get("excluded", [])))
    if kept:
        add("blocker", "leakage-kept", f"Flagged column(s) {', '.join(kept)} were still used. If any was recorded after the outcome, "
                                       "every result here is inflated.")
    if verification.get("validation_reproduced") is False or verification.get("test_reproduced") is False:
        add("blocker", "replay", "The winner gave different predictions when re-run, so the result can't be trusted.")
    best = max(row["accuracy"] for row in trials.values())
    if best >= 0.98:
        add("major", "too-good", f"Practice score {best:.3f} is close to perfect. Real clinical prediction rarely is; check for leakage or an "
                                 "outcome that's trivially defined by a predictor.")
    counts = plan.get("counts", {})
    if counts:
        rarest = min(counts.values())
        share = rarest / max(sum(counts.values()), 1)
        exam_rare = plan.get("final_exam_rarest", round(rarest / 5))
        if exam_rare < 20:
            add("major", "underpowered", f"Only about {exam_rare} cases of the rarer outcome reached the final exam. Any difference "
                                         "smaller than a few points could be chance.")
        if share < 0.1:
            add("minor", "imbalance", f"The rarer outcome is only {share:.0%} of rows. AUROC can look good while the model still misses most cases; "
                                      "report precision and recall too.")
    candidate = verification.get("candidate")
    if candidate is not None:
        winner_practice = trials[verification["winner"]]["accuracy"]
        drop = winner_practice - candidate
        if drop > 0.05:
            add("major", "practice-gap", f"The winner scored {winner_practice:.3f} in practice but {candidate:.3f} on the final exam. "
                                         "Picking the best of many ideas on a small practice set overstates how good it is.")
        interval = verification.get("interval")
        if interval:
            clear = interval[0] > 0 or interval[1] < 0
            if verification["status"] == "verified" and not clear:
                add("blocker", "verdict-mismatch", "The study says 'verified' but its interval includes zero.")
            if verification["status"] == "verified" and interval[0] < 0.01:
                add("minor", "small-gain", f"The gain could be as small as {interval[0]:+.3f}, which may not matter in practice.")
    if verification.get("winner") in trials:
        used = trials[verification["winner"]].get("config", {}).get("features", [])
        names = {item["id"]: item["name"] for item in state.get("ai_features", [])}
        if used:
            add("minor", "ai-code", "The winner relies on AI-written feature code (" + ", ".join(names.get(key, key) for key in used) +
                "). It passed the sandbox checks, but read the code in the evidence before trusting the result.")
    external = verification.get("external", [])
    if len(external) == 1:
        add("minor", "few-sources", "Only one external source tested transfer. Results may differ elsewhere.")
    for exam in external:
        ci = exam["interval"]
        if verification.get("gain", 0) > 0 and ci and ci[1] < 0:
            add("major", "source-disagreement", f"The winner improved on development but lost to the baseline on {exam['source']}, with its whole interval below zero.")
        if candidate is not None and candidate - exam["candidate"] >= 0.10:
            add("minor", "weak-transfer", f"The selected model scored at least 0.10 lower on {exam['source']} than on the development final exam.")
        if not exam["replayed"]:
            add("blocker", "external-replay", f"Predictions failed exact replay on {exam['source']}.")
    tried = len(trials) - 1
    if tried >= 10 and plan["splits"]["validation"] < 200:
        add("minor", "many-tries", f"{tried} ideas were compared on {plan['splits']['validation']} practice rows; some apparent gains "
                                   "will be luck. The sealed final exam guards against this, but treat small gains with care.")
    sparse = [name for name, share in plan.get("missing", {}).items() if share > 0.4]
    if sparse:
        add("minor", "missingness", f"Columns with over 40% missing values ({', '.join(sparse[:4])}) were filled with medians. "
                                    "Missing values in clinical data often aren't random.")
    if state.get("personal_data"):
        add("minor", "subgroups", "This data describes people, but performance wasn't checked separately for groups such as sex or age. "
                                  "A model can work well on average and badly for a subgroup.")
    source = plan.get("source")
    if source and source.get("licence", "").lower() in ("", "unknown"):
        add("minor", "licence", "The dataset's licence is unclear; check it before sharing results.")
    return findings, baseline


def rule_verdict(findings):
    if any(item["severity"] == "blocker" for item in findings):
        return "reject"
    if any(item["severity"] == "major" for item in findings):
        return "accept with caveats"
    return "accept"


def prompt(state, findings):
    plan = state["plan"]
    external = state["verification"].get("external", [])
    external_design = ("Completed, after locking the winner: " + ", ".join(f"{e['source']} ({e['rows']} labelled rows)" for e in external)
                       if external else "No external cohort was evaluated.")
    trials = "\n".join(f"- {row['id']} ({row['name']}): practice {row['accuracy']:.3f}" for row in state["trials"])
    checks = "\n".join(f"- [{item['severity']}] {item['code']}" for item in findings) or "- none"
    return f"""You are Reviewer 2: a sceptical, fair peer reviewer of a retrospective prediction study. Judge only what is shown.

Question: {plan['question']}
Outcome: {plan['target']} {json.dumps(plan.get('counts', {}))}
Data: {plan['rows']} rows, predictors: {', '.join(plan['features']['columns'])}
Excluded by the authors: {', '.join(plan.get('excluded', [])) or 'none'}
Split: {json.dumps(plan['splits'])} (final exam sealed until the end)
Experiments on practice data:
{trials}
Practice metric: {plan['metric_name']}. Practice scores apply only to development.
External validation design: {external_design}
The verifier withholds held-out scores from this review. Describe study design and limitations only.
Do not infer held-out performance or call a practice AUROC the percentage of correct predictions.
AI-written feature code used in this study:
{chr(10).join(f"--- {item['name']} ({item['id']}): {item['idea']}{chr(10)}{item['code']}" for item in state.get('ai_features', [])) or 'none'}

Automatic checks already found:
{checks}

Write: verdict ("accept", "accept with caveats" or "reject"); a 2-sentence summary a clinician understands; up to 4 concerns
that are specific to this study (do not repeat the automatic checks word for word); and one concrete next study that would
most reduce the remaining doubt. Reply with JSON only."""


def review(state, use_ai=True, send=None):
    findings, _ = rule_checks(state)
    floor = rule_verdict(findings)
    record = {"rules": findings, "rule_verdict": floor, "verdict": floor, "ai": {"used": False}}
    if use_ai:
        target = ai_planner.connection()
        try:
            response = (send or ai_planner._request)("POST", target["url"] + "/api/chat", {
                "model": target["model"], "stream": False, "think": False, "format": SCHEMA,
                "options": {"temperature": 0, "seed": 13}, "messages": [{"role": "user", "content": prompt(state, findings)}]}, 60)
            data = json.loads(response["message"]["content"])
            verdict = data.get("verdict") if data.get("verdict") in ORDER else floor
            record["ai"] = {
                "used": True, "model": target["model"], "verdict": verdict,
                "summary": str(data.get("summary", "")).strip()[:500],
                "concerns": [str(item).strip()[:300] for item in data.get("concerns", []) if str(item).strip()][:4],
                "next_study": str(data.get("next_study", "")).strip()[:300],
            }
            record["verdict"] = max(floor, verdict, key=ORDER.get)
        except (OSError, ValueError, KeyError, TypeError) as error:
            record["ai"] = {"used": False, "reason": f"AI reviewer unavailable, rule checks only: {error}"}
    return record
