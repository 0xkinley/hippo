import csv
import hashlib
import io
import json
import tempfile
import unittest

import numpy as np

from evolab import memory, publish, reviewer, tabular
from evolab.storage import Store, VIRTUAL_MOUSE_STAMP, write_json


def synthetic_csv(rows=600, seed=3, leak=True):
    rng = np.random.default_rng(seed)
    age = rng.normal(60, 12, rows)
    lactate = np.exp(rng.normal(0.5, 0.7, rows))
    logit = -3 + 0.05 * (age - 60) + 1.6 * np.log(lactate)
    outcome = rng.random(rows) < 1 / (1 + np.exp(-logit))
    lactate[rng.random(rows) < 0.2] = np.nan
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["record_id", "age", "lactate", "ward", *(["exit_code"] if leak else []), "outcome"])
    for index in range(rows):
        writer.writerow([5000 + index, round(age[index], 1), "" if np.isnan(lactate[index]) else round(lactate[index], 2),
                         rng.choice(["a", "b"]), *(["X" if outcome[index] else "Y"] if leak else []), "yes" if outcome[index] else "no"])
    return buffer.getvalue().encode()


class TabularTests(unittest.TestCase):
    def setUp(self):
        self.replies = []
        tabular.AI_SEND = self.fake_model
        tabular.REVIEW_SEND = self.fake_reviewer
        tabular.CODE_SEND = self.fake_coder
        self.review_replies = []
        self.code_replies = []
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(self.directory.name)
        self.profile = tabular.upload(self.store, "cohort.csv", synthetic_csv())
        self.payload = {"question": "Can we predict the outcome?", "dataset": self.profile["dataset"], "target": "outcome",
                        "exclude": ["exit_code"], "candidates": 4, "seconds": 120}

    def tearDown(self):
        tabular.AI_SEND = None
        tabular.AGENT_SEND = None
        tabular.REVIEW_SEND = None
        tabular.CODE_SEND = None
        self.directory.cleanup()

    def fake_coder(self, method, url, body, timeout):
        if not self.code_replies:
            raise OSError("connection refused")
        return {"message": {"content": json.dumps(self.code_replies.pop(0))}}

    def fake_reviewer(self, method, url, body, timeout):
        if not self.review_replies:
            raise OSError("connection refused")
        return {"message": {"content": self.review_replies.pop(0)}}

    def finished_study(self, payload):
        plan = tabular.draft_plan(self.store, payload)
        state = tabular.create(self.store, {**payload, "fingerprint": plan["fingerprint"], "personal_data": True})
        tabular.run(self.store, state["id"])
        return self.store.load(state["id"])

    def test_reviewer_rejects_leakage_and_blocks_memory_and_publishing(self):
        state = self.finished_study({**self.payload, "exclude": [], "candidates": 2})
        review = state["review"]
        self.assertEqual(review["verdict"], "reject")
        self.assertIn("leakage-kept", [item["code"] for item in review["rules"]])
        self.assertFalse([entry for entry in memory.findings(self.store) if entry["type"] in ("result", "null")])
        self.assertIn("Reviewer 2 rejected", publish.eligibility(state))

    def test_renamed_and_mixed_simulated_rows_stay_out_of_real_studies(self):
        body = f"animal_id,data_kind,outcome\nA,real,0\nB,{VIRTUAL_MOUSE_STAMP},1\n".encode()
        digest = hashlib.sha256(body).hexdigest()
        prefix = digest[:12]
        path = tabular.data_dir(self.store) / (prefix + ".csv")
        with self.assertRaisesRegex(ValueError, "Use Simulate"):
            tabular.upload(self.store, "observations.csv", body)
        self.assertFalse(path.exists())
        path.write_bytes(body)
        write_json(path.with_suffix(".json"), {"sha256": digest, "filename": "observations.csv"})
        with self.assertRaisesRegex(ValueError, "Use Simulate"):
            tabular.profile(self.store, prefix)
        observed = body.replace(VIRTUAL_MOUSE_STAMP.encode(), b"real")
        self.assertEqual(tabular.upload(self.store, "observations.csv", observed)["rows"], 2)

    def test_reviewer_rejects_an_analysis_labelled_as_a_simulation(self):
        state = {"plan": {"data_kind": VIRTUAL_MOUSE_STAMP}, "verification": {},
                 "trials": [{"id": "baseline", "accuracy": .5}]}
        findings, _ = reviewer.rule_checks(state)
        self.assertEqual(reviewer.rule_verdict(findings), "reject")
        self.assertEqual(findings[0]["code"], "virtual-mouse-simulation")

    def test_ai_reviewer_can_only_make_the_verdict_stricter(self):
        from evolab import reviewer
        state = self.finished_study({**self.payload, "candidates": 3})
        floor = state["review"]["rule_verdict"]
        lenient = json.dumps({"verdict": "accept", "summary": "Fine.", "concerns": [], "next_study": "More data."})
        strict = json.dumps({"verdict": "reject", "summary": "No.", "concerns": ["c"], "next_study": "x"})
        self.assertEqual(reviewer.review(state, send=lambda *args: {"message": {"content": lenient}})["verdict"],
                         max(floor, "accept", key=reviewer.ORDER.get))
        self.assertEqual(reviewer.review(state, send=lambda *args: {"message": {"content": strict}})["verdict"], "reject")
        self.assertIn("subgroups", [item["code"] for item in state["review"]["rules"]])

    def fake_model(self, method, url, body, timeout):
        if not self.replies:
            raise OSError("connection refused")
        return {"message": {"content": self.replies.pop(0)}}

    def test_ai_plan_is_validated_and_cannot_invent_ideas_or_columns(self):
        ideas = [key for key, *_ in tabular.CHANGES]
        self.replies.append(json.dumps({
            "summary": "Predict who has the outcome.",
            "timing_risks": [{"column": "exit_code", "reason": "Recorded at exit."}, {"column": "made_up", "reason": "x"}],
            "idea_order": [{"id": "log", "why": "Lactate is skewed."}, {"id": "invented", "why": "x"}]
                          + [{"id": key, "why": "ok"} for key in ideas if key != "log"],
            "caveats": ["Single hospital."],
        }))
        plan = tabular.draft_plan(self.store, {**self.payload, "exclude": []})
        self.assertTrue(plan["ai"]["used"])
        self.assertEqual(plan["ideas"][0]["id"], "log")
        self.assertEqual([idea["id"] for idea in plan["ideas"]].count("invented"), 0)
        self.assertEqual(sorted(idea["id"] for idea in plan["ideas"]), sorted(ideas))
        self.assertEqual([risk["column"] for risk in plan["ai"]["timing_risks"]], ["exit_code"])
        self.replies.append("not json")
        fallback = tabular.draft_plan(self.store, self.payload)
        self.assertFalse(fallback["ai"]["used"])
        self.assertIn("rule-based", fallback["ai"]["reason"])
        self.assertEqual([idea["id"] for idea in fallback["ideas"]], ideas)

    def test_approved_plan_is_used_without_asking_the_model_again(self):
        plan = tabular.draft_plan(self.store, self.payload)
        self.replies.append("this would break a second draft")
        state = tabular.create(self.store, {**self.payload, "fingerprint": plan["fingerprint"], "personal_data": False})
        self.assertEqual(state["plan"]["fingerprint"], plan["fingerprint"])

    def test_memory_from_earlier_studies_on_the_same_file_orders_ideas(self):
        plan = tabular.draft_plan(self.store, self.payload)
        first = tabular.create(self.store, {**self.payload, "fingerprint": plan["fingerprint"], "personal_data": False})
        tabular.run(self.store, first["id"])
        earlier = self.store.load(first["id"])
        second = tabular.draft_plan(self.store, self.payload)
        self.assertEqual(second["memory"]["studies"], [first["id"]])
        hurt = second["memory"]["hurt"]
        if hurt:
            self.assertEqual({idea["id"] for idea in second["ideas"][-len(hurt):]}, set(hurt))
        self.assertTrue(second["memory"]["notes"])
        self.assertEqual(earlier["status"], "completed")

    def agent_study(self, moves, candidates=5):
        self.menus = []
        ideas = [key for key, *_ in tabular.CHANGES]
        self.replies.append(json.dumps({"summary": "s", "timing_risks": [], "caveats": [],
                                        "idea_order": [{"id": key, "why": "w"} for key in ideas]}))
        plan = tabular.draft_plan(self.store, {**self.payload, "candidates": candidates})
        self.assertEqual(plan["search"], "agent")
        contexts = []

        def fake_agent(method, url, body, timeout):
            contexts.append(body["messages"][-1]["content"])
            move = moves.pop(0) if moves else "finish"
            if move == "garbage":
                return {"message": {"content": "{not json"}}
            allowed = body["format"]["properties"]["move"]["enum"]
            self.menus.append(allowed)
            self.assertIn("finish", allowed)
            if move == "WRITE":
                move = next((item for item in allowed if item.endswith("+write_feature")), allowed[0])
            return {"message": {"content": json.dumps({"thought": "t", "move": move, "why": "because"})}}

        tabular.AGENT_SEND = fake_agent
        state = tabular.create(self.store, {**self.payload, "candidates": candidates, "fingerprint": plan["fingerprint"],
                                            "personal_data": False})
        tabular.run(self.store, state["id"])
        return self.store.load(state["id"]), contexts

    def test_agent_chooses_experiments_and_guardrails_reject_bad_moves(self):
        state, contexts = self.agent_study(["baseline+log", "exp-99+log", "exp-01+flags", "finish"])
        steps = state["agent"]["steps"]
        self.assertEqual(state["status"], "completed", state["events"][-1])
        self.assertEqual((steps[0]["source"], steps[0]["change"]), ("agent", "log"))
        self.assertIn("not an experiment", steps[1]["rejected"])
        self.assertEqual(steps[1]["source"], "rules")
        self.assertEqual((steps[2]["source"], steps[2]["parent"]), ("agent", "exp-01"))
        self.assertTrue(steps[3]["finished"])
        self.assertEqual(len(state["trials"]) - 1, 3)
        final_exam = state["verification"].get("candidate")
        if final_exam is not None:
            self.assertFalse(any(f"{final_exam:.4f}" in text for text in contexts))

    def feature(self, name, expression):
        return {"name": name, "idea": f"{name} may help.", "code":
                "def make_features(X, columns):\n    age = X[:, columns.index(\"age\")]\n"
                "    lactate = X[:, columns.index(\"lactate\")]\n    return np.column_stack([" + expression + "])"}

    def test_agent_writes_a_feature_that_runs_replays_and_is_recorded(self):
        self.code_replies.append(self.feature("lactate by age", "np.log1p(lactate) * age"))
        state, _ = self.agent_study(["WRITE", "baseline+log", "baseline+flags", "finish"])
        self.assertEqual(state["status"], "completed", state["events"][-1])
        step = state["agent"]["steps"][0]
        self.assertEqual(step["source"], "agent")
        self.assertTrue(step["feature"]["accepted"])
        trial = next(row for row in state["trials"] if row["config"].get("features") == ["ai-1"])
        self.assertIn("+ AI: lactate by age", trial["name"])
        project = self.store.project_dir(state["id"])
        self.assertTrue((project / "features" / "ai-1.py").exists())
        manifest = json.loads((project / "manifest.json").read_text())
        self.assertIn("features/ai-1.py", manifest["artifacts"])
        self.assertTrue(state["verification"]["validation_reproduced"])
        uses_feature = "ai-1" in next(row for row in state["trials"] if row["id"] == state["verification"]["winner"])["config"].get("features", [])
        self.assertEqual(uses_feature, "ai-code" in [item["code"] for item in state["review"]["rules"]])

    def test_row_dependent_feature_code_is_rejected_and_rules_take_over(self):
        self.code_replies.append(self.feature("peeks at other rows", "lactate - np.nanmean(lactate)"))
        state, _ = self.agent_study(["WRITE", "baseline+log", "baseline+flags", "finish"])
        step = state["agent"]["steps"][0]
        self.assertIn("sandbox rejected", step["rejected"])
        self.assertEqual(step["source"], "rules")
        self.assertFalse(step["feature"]["accepted"])
        self.assertEqual([item["name"] for item in state["rejected_features"]], ["peeks at other rows"])
        self.assertFalse(state.get("ai_features"))
        self.assertFalse(any(row["config"].get("features") for row in state["trials"]))

    def test_agent_can_write_at_most_three_features(self):
        self.code_replies += [self.feature(f"feature {n}", f"np.log1p(lactate) + {n} * age") for n in range(1, 5)]
        state, _ = self.agent_study(["WRITE"] * 5, candidates=5)
        self.assertEqual(len(state["ai_features"]), tabular.MAX_AI_FEATURES)
        later = self.menus[tabular.MAX_AI_FEATURES:]
        self.assertTrue(later)
        self.assertFalse(any(item.endswith("+write_feature") for menu in later for item in menu))

    def test_agent_cannot_finish_before_three_experiments(self):
        state, _ = self.agent_study(["finish"])
        self.assertIn("at least 3", state["agent"]["steps"][0]["rejected"])
        self.assertGreaterEqual(len(state["trials"]) - 1, 3)

    def test_agent_that_keeps_failing_hands_over_to_rules(self):
        state, _ = self.agent_study(["garbage", "garbage", "garbage"])
        self.assertEqual(state["status"], "completed")
        self.assertEqual(sum(1 for step in state["agent"]["steps"] if step["rejected"]), 3)
        self.assertEqual(len(state["trials"]) - 1, 5)
        self.assertTrue(any("rules choose the remaining" in event["message"] for event in state["events"]))

    def test_near_perfect_baseline_skips_the_search(self):
        payload = {**self.payload, "exclude": []}
        plan = tabular.draft_plan(self.store, payload)
        state = tabular.create(self.store, {**payload, "fingerprint": plan["fingerprint"], "personal_data": False})
        tabular.run(self.store, state["id"])
        state = self.store.load(state["id"])
        self.assertEqual(len(state["trials"]), 1)
        self.assertEqual(state["verification"]["status"], "no-improvement")
        self.assertTrue(any("near-perfect" in event["message"] for event in state["events"]))

    def test_profile_detects_ids_and_plan_flags_leakage_even_when_excluded(self):
        kinds = {column["name"]: column["kind"] for column in self.profile["columns"]}
        self.assertEqual(kinds["record_id"], "id")
        plan = tabular.draft_plan(self.store, self.payload)
        self.assertEqual([item["column"] for item in plan["leakage"]], ["exit_code"])
        self.assertNotIn("exit_code", plan["features"]["columns"])
        self.assertNotIn("record_id", plan["features"]["columns"])
        self.assertEqual(plan["positive"], "yes")
        self.assertEqual(sum(plan["splits"].values()), plan["rows"])

    def test_small_or_continuous_outcomes_are_refused(self):
        tiny = tabular.upload(self.store, "tiny.csv", synthetic_csv(rows=40, leak=False))
        plan = tabular.draft_plan(self.store, {**self.payload, "dataset": tiny["dataset"], "exclude": []})
        self.assertEqual(plan["feasibility"]["level"], "blocked")
        with self.assertRaisesRegex(ValueError, "continuous"):
            tabular.draft_plan(self.store, {**self.payload, "target": "age"})

    def test_plan_must_be_approved_unchanged(self):
        plan = tabular.draft_plan(self.store, self.payload)
        with self.assertRaisesRegex(ValueError, "plan changed"):
            tabular.create(self.store, {**self.payload, "candidates": 5, "fingerprint": plan["fingerprint"], "personal_data": False})

    def test_study_runs_seals_test_set_replays_and_feeds_memory(self):
        plan = tabular.draft_plan(self.store, self.payload)
        state = tabular.create(self.store, {**self.payload, "fingerprint": plan["fingerprint"], "personal_data": True})
        tabular.run(self.store, state["id"])
        state = self.store.load(state["id"])
        self.assertEqual(state["status"], "completed", state["events"][-1])
        verification = state["verification"]
        self.assertTrue(verification["validation_reproduced"])
        self.assertTrue(memory.replayed(state))
        self.assertIn(verification["status"], {"verified", "inconclusive", "worse", "no-improvement"})
        entries = memory.findings(self.store)
        self.assertTrue(any("leakage" in entry["claim"] for entry in entries))
        self.assertTrue(all(entry["evidence"]["intact"] for entry in entries if entry["evidence"]))
        record = publish.build(self.store, state["id"], {"authors": [{"name": "Grace Hopper"}]})
        self.assertTrue(record["patient_data"])


if __name__ == "__main__":
    unittest.main()
