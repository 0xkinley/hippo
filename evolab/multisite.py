"""Confirm a previously selected binary classifier on separate and held-out sources."""
import hashlib
import json
import math
import re
import time
from pathlib import Path

import numpy as np

from . import harmonize, tabular
from .research import event
from .storage import read_json, sha256, utc_now, write_bytes, write_json

MODES = {"repeat", "pool", "both"}
FOLDS = 5
METHOD = "Five stratified folds within each source. Pooling leaves one entire source out per fit. Both designs score each labelled row once. The original train/test split is an additional check for the separate fits."
UNCERTAINTY = "Intervals use 500 paired, outcome-stratified bootstrap draws per hospital, conditional on the fitted predictions. The pooled mean weights hospitals equally. Its interval describes these hospitals and excludes variability from refitting or sampling new hospitals."
META = "Separate-site gains use inverse-variance random effects with Paule–Mandel between-site variance and a modified Knapp–Hartung 95% interval. I² estimates the share of observed variation attributable to differences between sites."
REFERENCE = "https://pubmed.ncbi.nlm.nih.gov/26573817/"


def fingerprint(plan):
    return hashlib.sha256(json.dumps({k: v for k, v in plan.items() if k != "fingerprint"}, sort_keys=True).encode()).hexdigest()


def parent_lock(store, parent):
    state = store.load(parent)
    folder = store.project_dir(parent)
    if state.get("kind") != "research" or state["status"] != "completed":
        raise ValueError("Choose a completed tabular research study.")
    hashes = read_json(folder / "manifest.json")["artifacts"]
    used = {}

    def locked(name):
        if hashes.get(name) != sha256(folder / name):
            raise ValueError(f"The parent evidence changed: {name}.")
        used[name] = hashes[name]
        return read_json(folder / name)

    plan = locked("plan.json")
    verification = locked("verification.json")
    winner = verification.get("winner") or ""
    if plan["metric"] != "auroc" or not verification.get("replayed") or not re.fullmatch(r"exp-\d+", winner):
        raise ValueError("Choose a binary AUROC study with a selected, exactly replayed winner.")
    configs = {role: locked(f"trials/{trial}.json")["config"] for role, trial in
               (("candidate", winner), ("baseline", "baseline"))}
    feature_code = {}
    for config in configs.values():
        for key in config.get("features", []):
            if not re.fullmatch(r"[\w-]+", key):
                raise ValueError("Invalid parent feature ID.")
            name = f"features/{key}.py"
            if hashes.get(name) != sha256(folder / name):
                raise ValueError("The parent feature code changed.")
            used[name] = hashes[name]
            feature_code[key] = (folder / name).read_text()
    return plan, {"parent": parent, "winner": winner, "configs": configs, "feature_code": feature_code,
                  "parent_hashes": used}


def protocol(store, payload):
    parent, lock = parent_lock(store, str(payload.get("parent", "")))
    mode = payload.get("mode")
    if mode not in MODES:
        raise ValueError("Choose repeat and combine, pool, or compare both.")
    features = parent["features"]["columns"]
    spec = payload.get("basket") or {}
    basket = harmonize.inspect(store, {**spec, "target": parent["target"], "use_ai": False,
                                      "exclude": parent["excluded"]}, confirm=True)
    if basket["development"] != parent["dataset"] or set(features) - set(basket["common"]):
        raise ValueError("Keep the original reference source and map every locked predictor.")
    if set(basket["mapping"][0]["labels"].values()) != set(parent["classes"]):
        raise ValueError("The shared outcome must match the locked outcome classes.")
    prior = {m["dataset"]: m for m in parent.get("basket", {}).get("mapping", [])}
    for mapping in basket["mapping"]:
        original = prior.get(mapping["dataset"])
        if original and (original["labels"] != mapping["labels"] or
                         any(mapping["columns"][k] != original["columns"][k] for k in [*features, parent["target"]])):
            raise ValueError("The mapping of a previously studied source changed from its locked plan.")
        if mode != "repeat" and any(w.split(" / ")[0] in features for w in mapping["warnings"]):
            raise ValueError("Resolve the range or unit warning for the locked predictors before pooling.")
    if mode != "repeat" and any(re.search(r"\b(site|hospital|centre|center|source)\b", f.replace("_", " "), re.I) for f in features):
        raise ValueError("A source or hospital identifier cannot be a pooled model predictor.")
    plan = {**lock, "question": parent["question"], "target": parent["target"], "features": features,
            "classes": parent["classes"], "positive": parent["positive"], "metric": "auroc", "mode": mode,
            "seconds": parent["seconds"], "original_budget": parent["candidates"], "basket": basket,
            "folds": FOLDS, "seed": tabular.SPLIT_SEED, "draws": tabular.BOOTSTRAP,
            "methods": [METHOD, UNCERTAINTY, META], "source_check": "Permute held-out scores within hospital 500 times to measure ranking retained by hospital membership.",
            "success": "An across-source advantage requires positive lower 95% limits for each hospital in every requested design and its summary, plus exact replay."}
    plan["fingerprint"] = fingerprint(plan)
    return plan


def create(store, payload):
    plan = protocol(store, payload)
    if plan["fingerprint"] != payload.get("fingerprint"):
        raise ValueError("Review the current protocol and mappings before running.")
    if type(payload.get("personal_data")) is not bool:
        raise ValueError("Say whether the data describes people.")
    n = len(plan["basket"]["sources"])
    source = plan["basket"]["sources"][0].get("source") or {}
    title = f"Heart disease across {n} hospitals" if source.get("id") in (194, 231, 1512, 1513) else f"Cross-source validation · {plan['target']} · {n} sources"
    state = store.create(title, plan["question"], 0, plan["seconds"], "local", False, [], False)
    state.update(kind="multisite", plan=plan, personal_data=payload["personal_data"])
    write_json(store.project_dir(state["id"]) / "plan.json", plan)
    event(store, state, f"Locked {plan['winner']} and its baseline, mappings, folds and success rule.")
    return state


def fold_ids(labels, seed):
    rng = np.random.default_rng(seed)
    folds = np.full(len(labels), -1, int)
    for group in np.unique(labels):
        members = rng.permutation(np.flatnonzero(labels == group))
        if len(members) < FOLDS:
            raise ValueError(f"Separate fitting needs at least {FOLDS} cases of each outcome per source.")
        folds[members] = np.arange(len(members)) % FOLDS
    return folds


def fit_pair(plan, header, train, test, folder, deadline):
    x, y, classes, names, fields, desc = tabular.encode(header, train, plan["target"], [], positive=plan["positive"])
    if classes != plan["classes"]:
        raise ValueError("Training data do not contain both locked outcome classes.")
    external, truth = harmonize.external_matrix(header, test, plan["target"], classes, names, fields, desc)
    worker = tabular.Worker(folder, x, y, classes, np.isnan(x).mean(axis=0), deadline, names)
    worker.feature_code = plan["feature_code"]
    margins = {}
    for role, config in plan["configs"].items():
        def fit():
            return worker.scores(config, np.arange(len(y)), external_x=external)
        first, second = fit(), fit()
        if (first.shape != (len(test), 2) or not np.isfinite(first).all()
                or tabular.digest(first) != tabular.digest(second)):
            raise ValueError(f"{role.capitalize()} predictions failed exact fresh-worker replay.")
        margins[role] = first[:, 1] - first[:, 0]
    return truth, margins


def effect(labels, scores):
    candidate = tabular.auroc(labels, scores["candidate"])
    baseline = tabular.auroc(labels, scores["baseline"])
    return {"candidate": candidate, "baseline": baseline, "gain": candidate - baseline}


def paired_draws(labels, scores, seed, count):
    rng = np.random.default_rng(seed)
    groups = [np.flatnonzero(labels == v) for v in (0, 1)]
    gains = []
    for _ in range(count):
        ix = np.concatenate([rng.choice(group, size=len(group)) for group in groups])
        gains.append(effect(labels[ix], {k: v[ix] for k, v in scores.items()})["gain"])
    return np.array(gains)


def t975(df):
    # Integrating the Student density with x=sqrt(df)*tan(theta) gives cos(theta)^(df-1).
    def integral(angle):
        even, odd = angle, math.sin(angle)
        for power in range(2, df):
            value = (math.sin(angle)*math.cos(angle)**(power-1) + (power-1)*(even if power%2 == 0 else odd))/power
            if power%2 == 0:
                even = value
            else:
                odd = value
        return even if df%2 == 1 else odd
    lo, hi = 0., math.pi/2
    target = .95*integral(hi)
    for _ in range(52):
        mid = (lo+hi)/2
        if integral(mid) < target:
            lo = mid
        else:
            hi = mid
    return math.sqrt(df)*math.tan((lo+hi)/2)


def combine(gains, variances):
    gains, variances = np.asarray(gains), np.asarray(variances)
    if len(gains) < 2 or not np.all(np.isfinite(variances) & (variances > 0)):
        return {"reason": "The all-source inverse-variance estimate is unavailable because a paired gain has no estimable sampling variance."}
    df = len(gains)-1

    def estimate(tau2):
        weights = 1/(variances + tau2)
        mean = np.average(gains, weights=weights)
        return mean, np.sum(weights*(gains-mean)**2), weights.sum()
    _, q0, _ = estimate(0.)
    tau2 = 0.
    if q0 > df:
        lo, hi = 0., float(np.ptp(gains)**2 * len(gains))
        for _ in range(60):
            mid = (lo+hi)/2
            if estimate(mid)[1] > df:
                lo = mid
            else:
                hi = mid
        tau2 = (lo+hi)/2
    mean, q, weight = estimate(tau2)
    half = t975(df)*math.sqrt(max(1., q/df)/weight)
    return {"gain": mean, "interval": [mean-half, mean+half], "tau2": tau2, "q": q0,
            "i2": max(0., (1-df/q0)*100) if q0 else 0.}


def source_check(labels, margins, seed, draws):
    rng = np.random.default_rng(seed)
    truth = np.concatenate(labels)
    observed = tabular.auroc(truth, np.concatenate(margins))
    shuffled = [tabular.auroc(truth, np.concatenate([rng.permutation(s) for s in margins])) for _ in range(draws)]
    p = (1 + np.count_nonzero(np.array(shuffled) >= observed))/(1 + draws)
    return {"overall": observed, "within_site_shuffled": float(np.mean(shuffled)), "p": p,
            "message": ("The candidate ranks patients within hospitals better than hospital membership alone explains."
                        if p < .05 else "Hospital membership could explain the apparent ranking. The within-hospital shuffle did not establish additional discrimination.")}


def run(store, project_id):
    state = store.load(project_id)
    try:
        _run(store, state)
    except Exception as exc:
        state.update(status="failed", stage="stopped")
        event(store, state, str(exc), "error")


def _run(store, state):
    plan = state["plan"]
    folder = store.project_dir(state["id"])
    if plan["fingerprint"] != fingerprint(plan) or read_json(folder / "plan.json") != plan:
        raise ValueError("The locked protocol changed.")
    state.update(status="running", stage="separate" if plan["mode"] != "pool" else "pooled")
    event(store, state, "Verifying source hashes and applying the confirmed outcome and predictor mappings.")
    basket = plan["basket"]
    cohorts, labels = [], []
    for i, source in enumerate(basket["sources"]):
        header, raw, meta = tabular.load_table(store, source["dataset"])
        if meta["sha256"] != source["sha256"]:
            raise ValueError("A source changed after protocol lock.")
        header, rows = harmonize.aligned(header, raw, basket, i)
        keep = [k for k in header if k in plan["features"] or k == plan["target"]]
        ix = [header.index(k) for k in keep]
        cohorts.append([[row[j] for j in ix] for row in rows])
        labels.append(np.array([plan["classes"].index(row[-1]) for row in rows]))
        if len(np.unique(labels[-1])) != 2:
            raise ValueError(f"Both outcome classes must be present in {source['name']}.")
    deadline = time.time()+plan["seconds"]
    modes = ["repeat", "pool"] if plan["mode"] == "both" else [plan["mode"]]
    sites = [{"name": s["name"], "id": s["dataset"], "n": len(y), "positive": int(y.sum())} for s,y in zip(basket["sources"], labels)]
    observations = [{"source": site["id"], "labelled_row": j+1, "outcome": int(val)}
                    for site, y in zip(sites, labels) for j, val in enumerate(y)]
    offsets = np.cumsum([0]+[len(y) for y in labels])
    draws = {mode: [] for mode in modes}
    pooled_margins = []
    for mode in modes:
        state["stage"] = "separate" if mode == "repeat" else "pooled"
        for i, (rows, y, site) in enumerate(zip(cohorts, labels, sites)):
            separate = mode == "repeat"
            event(store, state, ("Fitting five local folds at " if separate else "Holding out the entire source ") + site["name"] + ".")
            ids = fold_ids(y, plan["seed"]) if separate else np.zeros(len(y), int)
            scores = {key: np.empty(len(y)) for key in plan["configs"]}
            for fold in np.unique(ids):
                test_ix = np.flatnonzero(ids == fold)
                train = ([row for j,row in enumerate(rows) if ids[j] != fold] if separate else
                         [row for h, other in enumerate(cohorts) if h != i for row in other])
                truth, margins = fit_pair(plan, keep, train, [rows[j] for j in test_ix], folder, deadline)
                if not np.array_equal(truth, y[test_ix]):
                    raise ValueError("Outcome order changed during scoring.")
                for key in scores:
                    scores[key][test_ix] = margins[key]
            for j in range(len(y)):
                observations[offsets[i]+j][mode] = {"fold": int(ids[j])+1 if separate else i+1,
                                                     **{k: float(v[j]) for k,v in scores.items()}}
            boot = paired_draws(y, scores, plan["seed"]+i, plan["draws"])
            draws[mode].append(boot)
            site[mode] = {**effect(y, scores), "interval": np.quantile(boot, [.025,.975]).tolist(), "replayed": True}
            if separate:
                parts = tabular.split(y)
                truth, margins = fit_pair(plan, keep, [rows[j] for j in parts["train"]],
                                          [rows[j] for j in parts["test"]], folder, deadline)
                site["original_split"] = {**effect(truth, margins), "test": len(truth), "controls": int((truth==0).sum())}
            else:
                pooled_margins.append(scores["candidate"])
            event(store, state, f"Both models replayed exactly at {site['name']} ({mode}).")
    result = {"sites": sites, "replayed": True, "rows": len(observations)}
    if "repeat" in modes:
        result["repeat"] = combine([s["repeat"]["gain"] for s in sites], [b.var(ddof=1) for b in draws["repeat"]])
    if "pool" in modes:
        result["pool"] = {"gain": float(np.mean([s["pool"]["gain"] for s in sites])),
                          "interval": np.quantile(np.mean(draws["pool"], axis=0), [.025,.975]).tolist()}
        result["source_check"] = source_check(labels, pooled_margins, plan["seed"], plan["draws"])
    if len(modes) == 2:
        result["difference"] = {"gain": float(np.mean([s["pool"]["gain"]-s["repeat"]["gain"] for s in sites])),
                                "interval": np.quantile(np.mean(np.array(draws["pool"])-draws["repeat"], axis=0), [.025,.975]).tolist()}
    clear = all(result[m].get("interval", [0])[0] > 0 and all(s[m]["interval"][0] > 0 for s in sites) for m in modes)
    result.update(status="verified" if clear else "inconclusive",
                  conclusion=("The selected model beat the baseline across the tested sources." if clear else
                              "The selected model did not establish a consistent advantage across hospitals."))
    state.update(verification=result, stage="report")
    event(store, state, result["conclusion"])
    write_json(folder / "predictions.json", observations)
    write_json(folder / "verification.json", result)
    write_bytes(folder / "report.md", report(state).encode())
    artifacts = {k: sha256(folder/k) for k in ["plan.json","predictions.json","verification.json","report.md"]}
    files = {}
    for name in ("multisite.py","tabular.py","harmonize.py","tabular_models.py","tabular_worker.py","feature_sandbox.py"):
        path = folder/"snapshot"/name
        write_bytes(path, Path(__file__).with_name(name).read_bytes())
        files[name] = sha256(path)
    write_json(folder/"manifest.json", {"project":state["id"], "artifacts":artifacts,
               "provenance":{"files":files,"numpy":np.__version__,"plan_fingerprint":plan["fingerprint"]}})
    state.update(status="completed", finished=utc_now())
    event(store, state, "Saved paired scores, split assignments, source checks and the evidence manifest.")


def estimate_text(result):
    if "gain" not in result:
        return result["reason"]
    return f"{result['gain']:+.4f} (95% interval {result['interval'][0]:+.4f} to {result['interval'][1]:+.4f})"


def report(state):
    plan, result = state["plan"], state["verification"]
    lines = [f"# {state['title']}", "", result["conclusion"], "",
             f"Parent study {plan['parent']}, winner {plan['winner']}. {tabular.config_name(plan['configs']['candidate'])} versus {tabular.config_name(plan['configs']['baseline'])}.",
             f"Locked predictors: {', '.join(plan['features'])}. Positive outcome: {plan['positive']}. The parent allowed {plan['original_budget']} candidates. This follow-up fits the two frozen configurations without another search.",
             "", *plan["methods"], "", "## Results", ""]
    for mode, title in (("repeat","Separate fits"), ("pool","Hospital held out")):
        if mode not in result:
            continue
        lines += [f"### {title}", "", "| Hospital | Rows | Positive | Candidate AUROC | Baseline AUROC | Gain and 95% interval |",
                  "|---|---:|---:|---:|---:|---|"]
        for s in result["sites"]:
            v = s[mode]
            lines.append(f"| {s['name']} | {s['n']} | {s['positive']} | {v['candidate']:.4f} | {v['baseline']:.4f} | {estimate_text(v)} |")
        lines += ["", "Combined gain " + estimate_text(result[mode]), ""]
    if "repeat" in result:
        if "i2" in result["repeat"]:
            lines.append(f"Estimated I² {result['repeat']['i2']:.1f}%, tau² {result['repeat']['tau2']:.6f}. Heterogeneity is difficult to estimate with few sites.")
        lines += ["", "### Original split sensitivity", "", "| Hospital | Test rows | Negative outcomes | Gain |", "|---|---:|---:|---:|"]
        for s in result["sites"]:
            v = s["original_split"]
            lines.append(f"| {s['name']} | {v['test']} | {v['controls']} | {v['gain']:+.4f} |")
    if "difference" in result:
        lines += ["", "Equal-hospital mean change in gain from separate to pooled training " + estimate_text(result["difference"])]
    if "source_check" in result:
        diag = result["source_check"]
        lines += ["", "## Hospital membership check", "", diag["message"],
                  f"All held-out candidate scores together gave AUROC {diag['overall']:.4f}. Shuffling scores within each hospital retained {diag['within_site_shuffled']:.4f} on average (permutation p={diag['p']:.4f}). Hospital ID was retained for splitting and auditing and withheld from the predictors."]
    lines += ["", "## Interpretation", "", "This retrospective comparison reuses the model-selection cohort. A small number of cases in either outcome class makes a site's estimate imprecise. The prior study and this follow-up overlap. Clinical utility requires separate evidence.",
              "", "## Sources", "", f"Modified Knapp–Hartung method: {REFERENCE}"]
    for s in plan["basket"]["sources"]:
        meta = s["source"] or {}
        lines.append(f"- {s['name']}. {meta.get('url','Local upload')} · {meta.get('licence','Licence unspecified')}. {meta.get('citation') or ''} SHA-256 {s['sha256']}")
    return "\n".join(lines)+"\n"
