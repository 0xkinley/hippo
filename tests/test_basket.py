import copy
import json
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from evolab import harmonize, tabular, publish, reviewer, memory
from evolab.storage import Store, read_json, sha256


class BasketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(self.tmp.name)
        self.ids = []
        for i, (header, scale) in enumerate([("x,body_mass,outcome", 1), ("x,BodyMass,diagnosis", 100),
                                                ("x,BODY_MASS,diagnosis", 1)]):
            rng = np.random.default_rng(220 + i)
            data = [header]
            for _ in range(240):
                x, mass = rng.normal(size=2)
                label = int((x * mass > 0) != (rng.random() < .08))
                data.append(f"{x},{(mass + 4) * scale},{['absent','present'][label] if i else label}")
            self.ids.append(tabular.upload(self.store, f"site-{i}.csv", "\n".join(data).encode())["dataset"])

    def basket(self, count=3):
        proposal = harmonize.inspect(self.store, {"datasets": self.ids[:count], "target": "outcome"})
        edits = [{k: entry[k] for k in ("dataset", "columns", "labels")} for entry in proposal["mapping"]]
        for edit in edits[1:]:
            edit["columns"]["outcome"] = "diagnosis"
            edit["labels"] = {"absent": "0", "present": "1"}
        return {"datasets": self.ids[:count], "target": "outcome", "mapping": edits, "confirmed": True}

    def payload(self, **extra):
        return {"dataset": self.ids[0], "target": "outcome", "use_ai": False, "question": "Does the relationship transfer?",
                "candidates": 4, "seconds": 60, "exclude": [], "basket": self.basket(), **extra}

    def test_match_confirm_and_range_warnings(self):
        b = self.basket()
        locked = harmonize.inspect(self.store, b, confirm=True)
        self.assertEqual(locked["common"], ["x", "body_mass"])
        self.assertEqual(locked["mapping"][1]["columns"]["body_mass"], "BodyMass")
        self.assertEqual(locked["mapping"][1]["columns"]["x"], "x")
        self.assertIn("Check units", locked["mapping"][1]["warnings"][0])
        b["mapping"][1]["labels"]["present"] = "unknown"
        with self.assertRaisesRegex(ValueError, "classes do not align"):
            harmonize.inspect(self.store, b, confirm=True)
        with self.assertRaisesRegex(ValueError, "confirm"):
            harmonize.inspect(self.store, {**b, "confirmed": False}, confirm=True)

    def test_optional_ai_matches_only_available_names(self):
        def send(method, url, payload, timeout):
            self.assertNotIn("site-0.csv", payload["messages"][-1]["content"])
            return {"message": {"content": json.dumps({"pairs": [
                {"primary": "outcome", "source": "unknown"}, {"primary": "outcome", "source": "diagnosis"},
                {"primary": "outcome", "source": "x"}, {"primary": "fake", "source": "x"}]})}}
        p = harmonize.inspect(self.store, {"datasets": self.ids[:2], "target": "outcome", "use_ai": True}, send=send)
        self.assertEqual(p["mapping"][1]["columns"], {"x": "x", "body_mass": "BodyMass", "outcome": "diagnosis"})

    def test_anonymous_headers_cannot_be_guessed_by_position(self):
        def schema(names):
            return {"source": None, "fields": dict.fromkeys(names)}
        with patch.object(harmonize, "_suggest_ai", wraps=harmonize._suggest_ai) as suggest:
            matched = harmonize.matches(schema(["V1", "V2", "Class"]), schema(["V1", "age", "Class"]), "Class", True)
        self.assertEqual(matched, {"Class": "Class"})
        self.assertEqual(suggest.call_args.args[0], [])

    def test_known_distinct_outcomes_can_never_be_joined_by_label_recoding(self):
        from evolab.storage import write_json
        datasets = []
        for name, identifier, values in (("liver", 1480, ["1", "2"]), ("hepatitis", 55, ["DIE", "LIVE"])):
            raw = ("V1,Class\n" + "\n".join(f"{i},{values[i%2]}" for i in range(60))).encode()
            profile = tabular.upload(self.store, name + ".csv", raw)
            path = tabular.data_dir(self.store) / (profile["dataset"] + ".json")
            write_json(path, {**read_json(path), "source": {"id": identifier, "name": name}})
            datasets.append(profile["dataset"])
        opts = {"datasets": datasets, "target": "Class"}
        plan = harmonize.inspect(self.store, opts)
        self.assertNotIn("Class", plan["mapping"][1]["columns"])
        plan["mapping"][1].update(columns={"V1":"V1", "Class":"Class"}, labels={"DIE":"1", "LIVE":"2"})
        with self.assertRaisesRegex(ValueError, "survival with hepatitis"):
            harmonize.inspect(self.store, {**opts, "mapping":plan["mapping"], "confirmed":True}, confirm=True)

    def test_approval_checks_every_file_and_confirmed_edits(self):
        for index in (0, 1, 2):
            payload = self.payload()
            plan = tabular.draft_plan(self.store, payload)
            request = {**payload, "fingerprint": plan["fingerprint"], "personal_data": False}
            changed = copy.deepcopy(request)
            changed["basket"]["mapping"][1]["labels"] = {}
            with self.assertRaisesRegex(ValueError, "basket changed"):
                tabular.create(self.store, changed)
            path = tabular.data_dir(self.store) / (self.ids[index] + ".csv")
            original = path.read_bytes()
            path.write_bytes(original + b"\n")
            with self.assertRaisesRegex(ValueError, "dataset changed"):
                tabular.create(self.store, request)
            path.write_bytes(original)

    def test_development_encoding_is_used_for_unseen_external_categories(self):
        matrix, y = harmonize.external_matrix(["ward","outcome"], [["Z","yes"],["A","no"],["?","no"]],
                      "outcome", ["no","yes"], ["ward = A","ward = B"], ["ward","ward"], {"ward":{"kind":"category"}})
        np.testing.assert_equal(matrix, [[0,0],[1,0],[np.nan,np.nan]])
        np.testing.assert_equal(y, [1,0,0])

    def test_external_scores_replay_and_stay_out_of_model_context(self):
        calls = []
        def model(method, url, request, timeout):
            calls.append(request["messages"][-1]["content"])
            if "pairs" in request["format"]["properties"]:
                data = {"pairs":[]}
            elif "move" in request["format"]["properties"]:
                moves = request["format"]["properties"]["move"]["enum"]
                preferred = ["baseline+model:knn15", "baseline+log", "baseline+flags"]
                data = {"thought":"Use practice data.", "why":"Compare neighbours.", "move":next((v for v in preferred if v in moves), "finish")}
            elif "summary" in request["format"]["properties"] and "idea_order" in request["format"]["properties"]:
                data = {"summary":"Check the shared outcome.", "timing_risks":[], "caveats":[], "idea_order":[{"id":k,"why":"compare"} for k,*_ in tabular.CHANGES]}
            else:
                data = {"summary":"Check transfer.", "concerns":[], "verdict":"accept", "next_study":"More sources."}
            return {"message":{"content":json.dumps(data)}}
        req = self.payload(use_ai=True, ai_code=False)
        with patch.multiple(tabular, AI_SEND=model, AGENT_SEND=model, REVIEW_SEND=model):
            plan = tabular.draft_plan(self.store, req)
            state = tabular.create(self.store, {**req, "fingerprint":plan["fingerprint"], "personal_data":False})
            tabular.run(self.store, state["id"])
            state = self.store.load(state["id"])
            self.assertEqual(state["status"], "completed", state["events"][-1])
            ext = state["verification"]["external"]
            self.assertEqual([r["rows"] for r in ext], [240,240])
            self.assertNotEqual(state["verification"]["winner"], "baseline")
            self.assertTrue(all(all(r["replays"].values()) and len(r["interval"]) == 2 for r in ext))
            self.assertTrue(any("Moves you can make" in prompt for prompt in calls))
            self.assertLess(next(i for i,e in enumerate(state["events"]) if e["message"].startswith("Locked ")),
                            next(i for i,e in enumerate(state["events"]) if "Opening the external exam" in e["message"]))
            # Make held-out values unambiguous in the review and subsequent planning prompts.
            state["verification"].update(candidate=.98765432, baseline=.12345678)
            state["verification"]["external"][0].update(candidate=.87654321, baseline=.23456789)
            self.store.save(state)
            reviewer.review(state, send=model)
            tabular.draft_plan(self.store, req)
        for prompt in calls:
            for value in ("0.987", "0.12346", "0.87654", "0.23457"):
                self.assertNotIn(value,prompt)
        project = self.store.project_dir(state["id"])
        manifest = read_json(project / "manifest.json")
        self.assertEqual(sha256(project / "verification.json"), manifest["artifacts"]["verification.json"])
        self.assertIn("External validation", (project / "report.md").read_text())
        self.assertIn("site-2.csv", publish.manuscript(self.store, state, [{"name":"Test author"}], "test"))

        state["verification"].update(gain=.02, status="verified", interval=[.001,.04])
        state["verification"]["external"] = [{**ext[0], "candidate":.4, "gain":-.1, "interval":[-.16,-.04]}]
        checks, _ = reviewer.rule_checks(state)
        self.assertTrue({"source-disagreement","weak-transfer","few-sources"} <= {v["code"] for v in checks})
        self.assertTrue(any(e["type"] == "negative" and "lost" in e["claim"] for e in memory.research_findings(self.store,state)))
        state["verification"]["external"][0].update(gain=.1,interval=[.01,.2])
        self.assertTrue(any("replicated on 1 external" in e["claim"] for e in memory.research_findings(self.store,state)))
