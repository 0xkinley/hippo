"""Post-study paired DeLong inference on the prediction pairs saved by multisite."""

import hashlib
import json
import math
from statistics import NormalDist

import numpy as np

from .storage import read_json, write_json


def _placements(positive, negative):
    """Twice each observation's win count, with a tied pair worth one half."""
    controls = np.sort(negative)
    cases = np.sort(positive)
    wins = controls.searchsorted(positive, "left") + controls.searchsorted(positive, "right")
    losses = cases.searchsorted(negative, "left") + cases.searchsorted(negative, "right")
    return wins, 2 * len(cases) - losses


def paired_delong(outcomes, candidate, baseline):
    """Two-sided paired test of candidate minus baseline AUROC (DeLong et al., 1988)."""
    y = np.asarray(outcomes)
    a, b = (np.asarray(scores, dtype=float) for scores in (candidate, baseline))
    if y.ndim != 1 or a.shape != y.shape or b.shape != y.shape:
        raise ValueError("Each outcome needs a paired candidate and baseline score.")
    if not np.isin(y, [0, 1]).all() or not (np.isfinite(a).all() and np.isfinite(b).all()):
        raise ValueError("DeLong requires binary outcomes and finite model scores.")
    pos = y == 1
    m, n = int(pos.sum()), int((~pos).sum())
    if min(m, n) == 0:
        raise ValueError("AUROC requires both outcome classes.")
    a_cases, a_controls = _placements(a[pos], a[~pos])
    b_cases, b_controls = _placements(b[pos], b[~pos])
    case_diff = (a_cases - b_cases) / (2 * n)
    control_diff = (a_controls - b_controls) / (2 * m)
    gain = float(case_diff.mean())
    result = {"candidate": float(a_cases.mean() / (2 * n)), "baseline": float(b_cases.mean() / (2 * n)),
              "gain": gain, "standard_error": None, "interval": None, "p": None}
    if min(m, n) < 2:
        return {**result, "reason": "DeLong needs at least two patients with each outcome to estimate uncertainty."}
    # Subtract placements within each patient to retain the covariance between the scores.
    variance = sum(float(v.var(ddof=1)) / len(v) for v in (case_diff, control_diff) if np.ptp(v) > 0)
    if variance == 0:
        return {**result, "standard_error": 0., "reason": "These paired rankings give zero estimated variance, so a DeLong p-value is unavailable."}
    se = math.sqrt(variance)
    half = NormalDist().inv_cdf(.975) * se
    return {**result, "standard_error": se, "interval": [gain - half, gain + half],
            "p": math.erfc(abs(gain) / (se * math.sqrt(2)))}


def holm_adjust(p_values):
    """Holm adjusted p-values in input order, counting every planned site in the family."""
    adjusted = [None] * len(p_values)
    ordered = sorted((p, i) for i, p in enumerate(p_values) if p is not None)
    previous = 0.
    for rank, (p, index) in enumerate(ordered):
        previous = max(previous, min(1., (len(p_values) - rank) * p))
        adjusted[index] = previous
    return adjusted


def _site_result(rows, site, mode, site_number):
    saved = site[mode]
    pairs = [r[mode] for r in rows]
    if not saved["replayed"] or any(
        p["fold"] != site_number if mode == "pool" else p["fold"] not in range(1, 6) for p in pairs
    ):
        raise ValueError("The saved scores do not match the verified folds.")
    result = paired_delong([r["outcome"] for r in rows], [p["candidate"] for p in pairs], [p["baseline"] for p in pairs])
    if any(not math.isclose(result[k], saved[k], rel_tol=0, abs_tol=1e-12) for k in ("candidate", "baseline", "gain")):
        raise ValueError("The saved predictions do not reproduce the verified AUROCs.")
    return {**result, "bootstrap_interval": saved["interval"]}


def run_saved(store, state):
    if state.get("kind") != "multisite" or state["status"] != "completed":
        raise ValueError("Choose a completed cross-hospital validation study.")
    folder = store.project_dir(state["id"])
    manifest = read_json(folder / "manifest.json")
    if manifest["project"] != state["id"]:
        raise ValueError("The manifest belongs to a different study.")
    inputs, hashes = {}, {}
    for name in ("plan.json", "predictions.json", "verification.json"):
        raw = (folder / name).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != manifest["artifacts"].get(name):
            raise ValueError(f"{name} differs from the verified study artifact.")
        inputs[name], hashes[name] = json.loads(raw), digest
    plan, records, verification = (inputs[k] for k in ("plan.json", "predictions.json", "verification.json"))
    if (plan["metric"] != "auroc" or not verification["replayed"] or
            plan["fingerprint"] != manifest["provenance"]["plan_fingerprint"]):
        raise ValueError("This analysis requires a locked, replay-verified AUROC study.")
    modes = {"pool": ["pool"], "repeat": ["repeat"], "both": ["pool", "repeat"]}[plan["mode"]]
    sites = verification["sites"]
    groups = {s["dataset"]: [] for s in plan["basket"]["sources"]}
    if list(groups) != [s["id"] for s in sites] or len(records) != verification["rows"]:
        raise ValueError("The hospitals or row count differ from verification.")
    for row in records:
        if row["source"] not in groups:
            raise ValueError("A prediction belongs to an unknown hospital.")
        groups[row["source"]].append(row)
    results = []
    for site_number, site in enumerate(sites, start=1):
        rows = groups[site["id"]]
        if (len(rows) != site["n"] or {r["labelled_row"] for r in rows} != set(range(1, site["n"] + 1))
                or sum(r["outcome"] for r in rows) != site["positive"]):
            raise ValueError("Patient identities or outcome counts differ from verification.")
        result = {k: site[k] for k in ("id", "name", "n", "positive")}
        result.update({mode: _site_result(rows, site, mode, site_number) for mode in modes})
        results.append(result)
    for mode in modes:
        for site, p in zip(results, holm_adjust([s[mode]["p"] for s in results])):
            site[mode]["p_holm"] = p
    analysis = {"project": state["id"], "method": "Paired DeLong", "analysis": "post hoc", "alternative": "two-sided",
                "contrast": "candidate AUROC minus baseline AUROC", "confidence": .95,
                "adjustment": "Holm across hospitals within each training design", "bootstrap_draws": plan["draws"],
                "input_sha256": hashes, "reference": "https://pubmed.ncbi.nlm.nih.gov/3203132/", "sites": results}
    write_json(folder / "delong.json", analysis)
    return analysis
