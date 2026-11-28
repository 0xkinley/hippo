import base64
import csv
import io
import tempfile
import unittest
from unittest.mock import patch

from evolab import (clinical_design, clinical_power, design_workflow, experiment_design, journey, journey_changes,
                    journey_paper, know_job, lab_workflow, lifecycle, manuscript, manuscript_text,
                    openai_review, review_plan, screening, server, study_types)
from evolab.storage import Store, read_json, write_json
from test_clinical_design import PROTOCOL
from test_clinical_power import PAPER, PASSAGE, PRECISION


def ask(store, project):
    fields = dict.fromkeys(lifecycle.FIELDS, "")
    fields.update(population="Adults" if project["study_type"] == study_types.CLINICAL else "Mice",
                  exposure="Admission marker", outcomes="Critical care transfer")
    return lifecycle.confirm(store, project["id"], {"fields": fields, "query": "admission marker AND transfer"})


def complete_search(store, project):
    review = store.root / "review-plans" / project["review_id"]
    chronicle = lifecycle.evidence_dir(store, project)
    records, extractions, decisions = [], [], {}
    for pmid, visit, outcome in (("10", "Day 14", "Recall score"), ("20", "Day 28", "Attention score")):
        quote = f"In mice the group receiving light exposure had a higher {outcome.lower()}."
        paper = {"pmid": pmid, "digest": pmid + "-fixture", "title": "Synthetic study " + pmid,
                 "author": "Fixture", "journal": "Fixture", "date": "2020", "abstract": [quote]}
        records.append(paper)
        decisions[pmid] = {"status": "included", "reason": "Matches the fixture criteria.",
                           "digest": paper["digest"], "by": openai_review.by("fixture"),
                           "producer": "EvoLab screening", "version": screening.VERSION, "design": "animal study"}
        finding = {"species": "mouse", "cell_system": "", "endpoint": outcome, "intervention": "Light exposure",
                   "comparator": "Control", "time_point": visit, "direction": "increase", "quote": quote}
        extractions.append({**paper, "species": "mouse", "findings": [finding], "confidence": "high",
                            "status": "extracted", "producer": "EvoLab extraction", "by": openai_review.by("fixture")})
    write_json(review / "pubmed.json", {"query": project["query"], "searched_at": "2020-01-01",
                                       "translation": project["query"], "records": records})
    write_json(review / "screening.json", {"query": project["query"], "decisions": decisions})
    write_json(chronicle / "evidence.json", {"rows": extractions})
    write_json(chronicle / "know-job.json", {**know_job.IDLE, "status": "done", "step": "Complete", "total": 2,
                                            "screening_version": screening.VERSION, "review_id": project["review_id"]})
    return lifecycle.update_stage(store, project["id"], "know", {"status": "done", "summary": "Evidence ready."})


def locked_lab(store, project, *, forecast=False):
    folder, rows = design_workflow.current_evidence(store, project)
    matrix = design_workflow.design_context(folder, rows)
    plan = next(cell["review"]["plan_id"] for row in matrix["rows"] for cell in row["cells"]
                if cell.get("review", {}).get("plan_id") and cell["count"] == 0)
    with patch.object(experiment_design, "DESIGN_SEND", side_effect=OSError("Fixture provider unavailable")):
        state = experiment_design.propose(store, project["id"], {"revision": 0, "plan_id": plan}, matrix, rows)
    power = None
    if forecast:
        power = design_workflow.design_power(store, project, {"design": state["draft"], "power_inputs": {
            "mode": "manual", "means": [0., 0.5], "sds": [1., 1.], "source": "Test inputs",
            "target_power": 0.8, "attrition": 0, "unpowered_n": 8}})
        power["inputs"]["mode"] = "forecast"
    state = experiment_design.lock(store, project["id"], {"revision": state["revision"], "design": state["draft"]},
                                   matrix, rows, power_result=power)
    return lifecycle.load(store, project["id"]), state["versions"][-1]


def locked_clinical(store, project):
    state = clinical_design.state(store, project)
    context = {key: state[key] for key in ("revision", "review_id", "question_fingerprint")}
    state = clinical_design.save(store, project["id"], {**context, "protocol": PROTOCOL}, locking=True)
    return lifecycle.load(store, project["id"]), state["versions"][-1]


def analyse_lab(store, project, version, kind):
    design = version["design"]
    content = io.StringIO(newline="")
    writer = csv.writer(content)
    writer.writerow(["animal_id", "group", "time_point", design["primary_outcome"], "unit", "data_kind"])
    for number, arm in enumerate(design["arms"]):
        for subject, score in enumerate((4, 5, 5, 6, 4, 7, 5, 6)):
            for visit in design["time_points"]:
                writer.writerow([f"A{number}-{subject}", arm["name"], visit, score + number, "score", kind])
    options = {"fingerprint": version["fingerprint"], "data_kind": kind, "files": [
        {"filename": "fixture.csv", "kind": "continuous", "data": base64.b64encode(content.getvalue().encode()).decode()}
    ]}
    preview = lab_workflow.inspect(store, project, options)
    dataset = lab_workflow.confirm(store, project, {**options, "digest": preview["digest"],
        "acknowledged": [issue["id"] for issue in preview["issues"] if issue["severity"] == "warning"]})
    return lab_workflow.run(store, lifecycle.load(store, project["id"]), {"fingerprint": version["fingerprint"],
                            "dataset_id": dataset["id"]})


class JourneyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        for target in ("evolab.ai_gateway._transport", "evolab.egress.open"):
            guard = patch(target, side_effect=AssertionError("Unexpected external call"))
            self.addCleanup(guard.stop)
            transport = guard.start()
            self.addCleanup(transport.assert_not_called)

    def create(self, kind=study_types.DEFAULT):
        return lifecycle.create(self.store, "Does the admission marker predict transfer?", kind)

    def view(self, project):
        return lifecycle.present(self.store, lifecycle.load(self.store, project["id"]))

    def test_handoff_waits_for_saved_outputs_and_paper_reads_builder_text(self):
        project = self.create()
        self.assertTrue(all(not item["ready"] for item in self.view(project)["journey"]["handoffs"].values()))
        project = ask(self.store, project)
        handoffs = self.view(project)["journey"]["handoffs"]
        self.assertEqual((handoffs["ask"]["ready"], handoffs["ask"]["next_stage"]), (True, "know"))
        self.assertFalse(handoffs["know"]["ready"])
        project = complete_search(self.store, project)
        result = self.view(project)["journey"]
        self.assertTrue(result["handoffs"]["know"]["ready"])
        self.assertEqual(result["handoffs"]["know"]["next_stage"], "frame")
        self.assertFalse(result["handoffs"]["frame"]["ready"])
        self.assertEqual(result["paper"]["ready"], 2)
        self.assertEqual(journey_paper.preview(self.store, project, "ask")["sections"][0]["paragraphs"][0]["text"], project["question"])
        records = manuscript_text.sources(self.store, project)
        rows = manuscript._evidence_rows(self.store, project, records)
        expected = manuscript_text.introduction(list(manuscript_text._paper_findings(rows, records)))
        self.assertEqual([part["text"] for part in journey_paper.preview(self.store, project, "know")["sections"][0]["paragraphs"]],
                         expected)
        project, version = locked_lab(self.store, project)
        handoffs = self.view(project)["journey"]["handoffs"]
        self.assertEqual((handoffs["design"]["ready"], handoffs["design"]["next_stage"]), (True, "simulate"))
        self.assertFalse(handoffs["simulate"]["ready"])
        self.assertFalse(handoffs["analyse"]["ready"])
        self.assertFalse(handoffs["write"]["ready"])
        expected = manuscript_text._methods(version, None, [version], manuscript._software(), {})
        self.assertEqual([part["text"] for part in journey_paper.preview(self.store, project, "design")["sections"][0]["paragraphs"]],
                         expected)

    def test_frame_rejects_unverified_lock_metadata(self):
        project = complete_search(self.store, ask(self.store, self.create()))
        source = self.view(project)["journey"]["artifacts"]["know"]["fingerprint"]
        brief = {"n": 1, "brief": {"title": "Fixture brief"}, "locked_at": "2026-11-01", "by": "Researcher"}
        for basis, fingerprint in (([source], "unverified"), ([], None)):
            unsigned = {**brief, "based_on": basis}
            project["study_brief"] = {"versions": [{**unsigned, "fingerprint": fingerprint or experiment_design._hash(unsigned)}]}
            self.assertFalse(journey.handoff(self.store, project, "frame")["ready"])
        unsigned = {**brief, "based_on": [source]}
        project["study_brief"] = {"versions": [{**unsigned, "fingerprint": experiment_design._hash(unsigned)}]}
        self.assertTrue(journey.handoff(self.store, project, "frame")["ready"])

    def test_legacy_frame_status_never_creates_locked_brief(self):
        for kind, lock in ((study_types.DEFAULT, locked_lab), (study_types.CLINICAL, locked_clinical)):
            with self.subTest(kind=kind):
                project = ask(self.store, self.create(kind))
                path = lifecycle.project_dir(self.store, project["id"]) / "project.json"
                project["stages"].pop("frame")
                write_json(path, project)
                self.assertEqual(self.view(project)["stages"]["frame"]["status"], "not started")
                project, version = lock(self.store, complete_search(self.store, lifecycle.load(self.store, project["id"])))
                project["stages"].pop("frame")
                write_json(path, project)
                shown = self.view(project)
                self.assertEqual(shown["stages"]["frame"], {"status": "done", "summary": "Designed before Frame existed"})
                self.assertNotIn("frame", shown["journey"]["artifacts"])
                self.assertNotIn("study_brief", read_json(path))
                updated = journey_changes.apply(self.store, project["id"], {"stage": "frame", "action": "legacy_brief",
                                                "fingerprint": version["fingerprint"]})
                self.assertTrue(updated["study_brief"]["draft"])
                self.assertFalse(updated["study_brief"]["versions"])
                self.assertEqual(journey.design_versions(updated), [version])
                self.assertFalse(self.view(project)["journey"]["handoffs"]["frame"]["ready"])

    def test_reconfirming_before_the_search_saves_an_immutable_ask_version(self):
        project = ask(self.store, self.create())
        before = journey.artifacts(self.store, project)["ask"]
        updated = lifecycle.confirm(self.store, project["id"], {"fields": project["question_structured"],
                                    "query": "changed terms", "review_id": project["review_id"]})
        after = self.view(updated)["journey"]
        self.assertEqual(after["artifacts"]["ask"]["version"], 2)
        self.assertNotEqual(after["artifacts"]["ask"]["fingerprint"], before["fingerprint"])
        self.assertEqual(after["history"]["ask"][-1]["fingerprint"], before["fingerprint"])
        self.assertEqual(review_plan.load(self.store, project["review_id"])["terms"], project["query"])

    def test_ask_to_know_to_design_staleness_keeps_the_old_version(self):
        project, version = locked_lab(self.store, complete_search(self.store, ask(self.store, self.create())))
        old = lifecycle.evidence_dir(self.store, project)
        snapshot = (old / "evidence.json").read_bytes()
        with patch.object(know_job, "_collect", side_effect=AssertionError("Fixture must not start a search")):
            updated = lifecycle.save_search(self.store, project, {"fields": project["question_structured"],
                        "query": "new terms", "review_id": project["review_id"]}, rerun=True)
        shown = self.view(updated)
        self.assertEqual(shown["stages"]["know"]["status"], "needs attention")
        self.assertEqual(shown["stages"]["design"]["status"], "needs attention")
        self.assertFalse(shown["journey"]["handoffs"]["design"]["ready"])
        self.assertEqual(journey.design_versions(updated), [version])
        self.assertEqual((old / "evidence.json").read_bytes(), snapshot)

    def test_design_amendment_guard_and_downstream_fingerprint_staleness(self):
        project, version = locked_lab(self.store, complete_search(self.store, ask(self.store, self.create())))
        self.assertFalse(journey_changes.guard(project)["required"])
        saved = design_workflow.simulate(self.store, project, {"fingerprint": version["fingerprint"],
            "endpoint": version["design"]["primary_outcome"], "day": 14, "n": 4, "seed": 21})
        self.assertTrue(self.view(project)["journey"]["handoffs"]["simulate"]["ready"])
        self.assertIn("no supported power estimate", journey_paper.preview(self.store, project, "simulate")["reason"])
        result = analyse_lab(self.store, project, version, "real")
        self.assertTrue(self.view(project)["journey"]["handoffs"]["analyse"]["ready"])
        current = lifecycle.load(self.store, project["id"])
        self.assertTrue(journey_changes.guard(current)["required"])
        draft = manuscript.generate(self.store, current, {"run_id": result["id"]})["draft"]
        discussion = next(item for item in draft["sections"] if item["id"] == "discussion")
        source = openai_review.by("fixture-model")
        discussion["paragraphs"][0].update(kind="ai-edited", by=source)
        write_json(manuscript._location(self.store, project) / (draft["id"] + ".json"), draft)
        preview = journey_paper.preview(self.store, current, "write")
        self.assertEqual(preview["sections"][0]["paragraphs"][0]["by"], source)
        self.assertFalse(self.view(project)["journey"]["handoffs"]["write"]["ready"])
        for key, _ in manuscript_text.LAYOUT:
            draft = manuscript.accept(self.store, current, {"section": key, "revision": draft["revision"],
                                       "acknowledge_originality": True})["draft"]
        self.assertTrue(self.view(project)["journey"]["handoffs"]["write"]["ready"])
        folder, rows = design_workflow.current_evidence(self.store, project)
        matrix = design_workflow.design_context(folder, rows)
        edit = {**version["design"], "title": "Amended study design"}
        revision = project["experiment_design"]["revision"]
        payload = {"revision": revision, "design": edit}
        with self.assertRaisesRegex(ValueError, "HARKing"):
            experiment_design.save(self.store, project["id"], payload, matrix, rows)
        self.assertEqual(journey.design_versions(lifecycle.load(self.store, project["id"])), [version])
        amended = experiment_design.lock(self.store, project["id"], {**payload, "reason": "Clarified the working title."},
                                         matrix, rows)
        self.assertEqual(amended["versions"][0], version)
        after = self.view(project)
        for stage in ("simulate", "analyse", "write"):
            self.assertEqual(after["stages"][stage]["status"], "needs attention")
            self.assertFalse(after["journey"]["handoffs"][stage]["ready"])
        self.assertEqual(after["journey"]["artifacts"]["simulate"]["id"], saved["id"])
        self.assertEqual(after["journey"]["artifacts"]["analyse"]["id"], result["id"])

    def test_rebinding_lab_design_drops_old_forecast_estimate(self):
        project, version = locked_lab(self.store, complete_search(self.store, ask(self.store, self.create())), forecast=True)
        changed = lifecycle.save_search(self.store, project, {"fields": project["question_structured"],
                    "query": "updated recall search", "review_id": project["review_id"]}, rerun=True)
        changed = complete_search(self.store, changed)
        folder, rows = design_workflow.current_evidence(self.store, changed)
        matrix = design_workflow.design_context(folder, rows)
        result = experiment_design.lock(self.store, project["id"], {"revision": changed["experiment_design"]["revision"],
                    "design": version["design"], "reason": "Reopen the comparison with the new evidence."}, matrix, rows)
        self.assertEqual(result["versions"][0], version)
        self.assertIsNotNone(version["design"]["power"])
        self.assertIsNone(result["versions"][1]["design"]["power"])

    def test_keep_update_and_restart_preserve_prior_artifacts(self):
        project, version = locked_lab(self.store, complete_search(self.store, ask(self.store, self.create())))
        updated = lifecycle.save_search(self.store, project, {"fields": project["question_structured"],
                    "query": "updated recall search", "review_id": project["review_id"]}, rerun=True)
        complete_search(self.store, updated)
        before = self.view(project)["journey"]["staleness"]["design"]
        self.assertTrue(before["stale"])
        common = {"stage": "design", "fingerprint": version["fingerprint"], "upstream_fingerprint": before["new_fingerprint"]}
        path = lifecycle.project_dir(self.store, project["id"]) / "project.json"
        saved = path.read_bytes()
        for wrong in ({"fingerprint": "old"}, {"upstream_fingerprint": "changed"}):
            with self.assertRaisesRegex(ValueError, "changed"):
                journey_changes.apply(self.store, project["id"], {**common, **wrong, "action": "update"})
        self.assertEqual(path.read_bytes(), saved)
        with self.assertRaisesRegex(ValueError, "reason"):
            journey_changes.apply(self.store, project["id"], {**common, "action": "keep"})
        journey_changes.apply(self.store, project["id"], {**common, "action": "keep", "reason": "Keep the planned comparison."})
        kept = self.view(project)["journey"]
        self.assertEqual(kept["staleness"]["design"]["decision"]["action"], "keep")
        self.assertEqual(next(part["state"] for part in kept["paper"]["parts"] if part["stage"] == "design"), "stale")
        draft = journey_changes.apply(self.store, project["id"], {**common, "action": "update"})["experiment_design"]
        self.assertEqual(draft["draft"]["title"], version["design"]["title"])
        saved = path.read_bytes()
        retried = journey_changes.apply(self.store, project["id"], {**common, "action": "update"})["experiment_design"]
        self.assertEqual(retried["revision"], draft["revision"])
        self.assertEqual(path.read_bytes(), saved)
        fresh = journey_changes.apply(self.store, project["id"], {**common, "action": "restart"})["experiment_design"]
        self.assertEqual(fresh["versions"], [version])
        self.assertEqual(fresh["draft_history"][-1]["draft"], draft["draft"])

    def test_clinical_power_rechecks_partial_evidence_and_rebinding(self):
        project = ask(self.store, self.create(study_types.CLINICAL))
        receipt = {"kind": "know", "pmid": PAPER["pmid"], "digest": PAPER["digest"], "passage": PASSAGE,
                   "events": 12, "total": 60, "applicability": "This is the intended comparison group."}
        state = clinical_design.state(self.store, project)
        context = {name: state[name] for name in ("revision", "question_fingerprint", "review_id")}
        with patch.object(clinical_power, "sources", return_value=[PAPER]):
            state = clinical_design.save(self.store, project["id"], {**context, "protocol": PROTOCOL,
                                        "power_inputs": {**PRECISION, "source_a": receipt}}, locking=True)
            self.assertTrue(self.view(project)["journey"]["handoffs"]["design"]["ready"])
        version, = state["versions"]
        with patch.object(clinical_power, "sources", return_value=[]):
            stale = self.view(project)["journey"]["staleness"]["design"]
            self.assertTrue(stale["stale"])
            self.assertIn("published rate", stale["because"])
            with self.assertRaisesRegex(ValueError, "current published rate"):
                clinical_design.save(self.store, project["id"], {**context, "revision": state["revision"],
                                     "protocol": version["protocol"], "power_inputs": version["power_inputs"]}, locking=True)
        path = lifecycle.project_dir(self.store, project["id"]) / "project.json"
        persisted = read_json(path)
        legacy = {key: value for key, value in version.items() if key not in {"journey_source", "journey_based_on", "fingerprint"}}
        legacy["fingerprint"] = experiment_design._hash(legacy)
        persisted["clinical_design"]["versions"] = [legacy]
        write_json(path, persisted)
        updated = lifecycle.confirm(self.store, project["id"], {"fields": project["question_structured"],
                                    "query": "new query", "review_id": project["review_id"]})
        state = clinical_design.state(self.store, updated)
        context = {name: state[name] for name in ("revision", "question_fingerprint", "review_id")}
        with patch.object(clinical_power, "sources", return_value=[{**PAPER, "digest": "revised"}]):
            data = {**context, "protocol": legacy["protocol"], "reason": "Reconfirm the protocol after the new literature search."}
            with self.assertRaisesRegex(ValueError, "current published rate"):
                clinical_design.save(self.store, project["id"], {**data, "power_inputs": legacy["power_inputs"]}, locking=True)
            fresh = clinical_design.save(self.store, project["id"], {**data, "power_inputs": {**PRECISION,
                                         "source_a": {**receipt, "digest": "revised"}}}, locking=True)
            self.assertEqual(fresh["versions"][0], legacy)
            self.assertEqual(fresh["versions"][1]["power"]["refs"]["a"]["digest"], "revised")

    def test_server_journey_preview_and_mutation_use_project_origin(self):
        from test_lifecycle import LifecycleTests

        project, version = locked_clinical(self.store, ask(self.store, self.create(study_types.CLINICAL)))
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765)
        self.handler = http.call_args.args[1]
        base = "/" + project["id"] + "/journey"
        request = LifecycleTests.request
        self.assertEqual(request(self, base + "/preview/ask")[1]["sections"][0]["paragraphs"][0]["text"], project["question"])
        payload = {"action": "legacy_brief", "stage": "frame", "fingerprint": version["fingerprint"]}
        self.assertEqual(request(self, base, payload, "https://example.invalid")[0], 400)
        self.assertEqual(request(self, base, payload)[0], 200)
