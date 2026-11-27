"""Offline app state for the archive, example dialogs and historical statuses."""
from evolab import icu, review_plan, tabular
from test_memory_publish import digits_study
from test_tabular import synthetic_csv


def seed(store):
    digits = digits_study(store, "dadadadadada", "2025-02-01T10:00:00Z")
    digits["stage"] = "report"
    for trial in digits["trials"]:
        trial["config"] = {"feature": "edges" if trial["id"] == "exp-01" else "pixels",
                           "classifier": "knn" if trial["id"] == "exp-02" else "centroid", "neighbors": 1}
        trial["seeds"] = [1]
        trial["seed_scores"] = [trial["accuracy"]]
    digits["events"] = [
        {"at": digits["created"], "level": "info", "message": "EvoLab completed the experiment."},
        {"at": digits["created"], "level": "error", "message": "AI budget reached (125 input tokens)."},
    ]
    store.save(digits)

    ventilation = icu.create(store)
    transfer = store.create("ICU memory comparison", "Compare two search plans.", 5, 120, "docker", False, [], False)
    transfer.update(kind="icu-memory", status="failed", comparison={
        "source": ventilation["icu"]["source"],
        "memory": {"project": ventilation["id"], "evidence": {"with_labs": {
            "name": "Lab measurements", "gain": .01, "score": .31, "reference_score": .3}}},
    }, events=[{"at": transfer["created"], "level": "error", "message": "Evo stopped after the run limit was reached."}])
    store.save(transfer)

    profile = tabular.upload(store, "practice-cohort.csv", synthetic_csv())
    payload = {"dataset": profile["dataset"], "target": "outcome", "exclude": ["exit_code"],
               "question": "Which baseline measurements predict the outcome?", "seconds": 120, "candidates": 4}
    plan = tabular.draft_plan(store, payload)
    dataset = tabular.create(store, {**payload, "fingerprint": plan["fingerprint"], "personal_data": False})

    cross_site = store.create("Two-site validation", "Check a locked model at another site.", 0, 120, "local", False, [], False)
    result = {"candidate": .65, "baseline": .60, "gain": .05, "interval": [-.10, .20],
              "bootstrap_interval": [-.09, .21], "p": .25, "p_holm": .5}
    sites = [{"name": site, "n": 40, "positive": 14, "repeat": result} for site in ["Practice A", "Practice B"]]
    cross_site.update(kind="multisite", status="completed",
                      plan={"parent": dataset["id"], "features": ["measurement"], "positive": "1", "winner": "exp-01",
                            "methods": ["Held-out validation"], "success": "Check the prespecified interval.",
                            "basket": {"sources": [], "mapping": []},
                            "configs": {"candidate": {"model": "knn", "k": 3}, "baseline": {"model": "logistic"}}},
                      verification={"sites": sites, "rows": 80, "repeat": result, "conclusion": "Synthetic example."},
                      delong={"sites": sites, "bootstrap_draws": 100})
    store.save(cross_site)
    review = review_plan.draft(store, {"question": "Which published studies report retention at follow-up?"})
    return {"digits": digits["id"], "icu": ventilation["id"], "memory": transfer["id"],
            "dataset": dataset["id"], "crossSite": cross_site["id"], "review": review["id"]}
