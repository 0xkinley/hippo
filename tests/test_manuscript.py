import json
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from evolab import journey_changes, lab_workflow, lifecycle, manuscript, manuscript_text, project_agent
from evolab.storage import Store, read_json, write_json
from lab_demo import GROUPS, OUTCOME, files, prepare


def section(state, name):
    return next(item for item in state["draft"]["sections"] if item["id"] == name)


class ManuscriptTests(unittest.TestCase):
    @classmethod
    def saved_analysis(cls, store, project, version, kind):
        options = {"fingerprint": version["fingerprint"], "data_kind": kind, "files": files(data_kind=kind)}
        preview = lab_workflow.inspect(store, project, options)
        options.update(digest=preview["digest"],
                       acknowledged=[issue["id"] for issue in preview["issues"] if issue["severity"] == "warning"])
        dataset = lab_workflow.confirm(store, project, options)
        project = lifecycle.load(store, project["id"])
        return lab_workflow.run(store, project, {
            "fingerprint": version["fingerprint"], "dataset_id": dataset["id"],
        })

    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.addCleanup(self.workspace.cleanup)
        self.store = Store(self.workspace.name)
        self.project, self.version = prepare(self.store)

    def start(self, kind="real"):
        self.analysis = self.saved_analysis(self.store, self.project, self.version, kind)
        return manuscript.generate(self.store, self.project, {"run_id": self.analysis["id"]})

    def edit(self, state, key, **options):
        return manuscript.save(self.store, self.project, {"revision": state["draft"]["revision"], "section": key, **options})

    def test_post_data_disclosure_survives_methods_edits_and_invalidates_an_earlier_draft(self):
        original = self.start()
        project_id = self.project["id"]
        payload = {"action": "legacy_brief", "stage": "frame", "fingerprint": self.version["fingerprint"]}
        with self.assertRaisesRegex(ValueError, "HARKing"):
            journey_changes.apply(self.store, project_id, payload)
        self.assertEqual(manuscript.state(self.store, self.project)["draft"]["id"], original["draft"]["id"])

        reason = "Check PMID 123 (https://example.invalid/source) when recording the eligibility definitions."
        project = journey_changes.apply(self.store, project_id, {**payload, "reason": reason})
        self.assertEqual(project_agent.notebook(self.store, project)[0]["result"], reason)
        self.assertFalse(manuscript.state(self.store, project)["draft"]["current"])
        with self.assertRaisesRegex(ValueError, "changed after real data"):
            manuscript.for_export(self.store, project)

        regenerated = manuscript.generate(self.store, project, {
            "run_id": self.analysis["id"], "revision": original["draft"]["revision"],
        })
        self.assertNotEqual(regenerated["draft"]["id"], original["draft"]["id"])
        disclosure, = manuscript_text.post_data_disclosures(journey_changes.post_data_changes(project))
        self.assertIn(disclosure, [row["text"] for row in section(regenerated, "methods")["paragraphs"]])
        edited = self.edit(regenerated, "methods", text="The authors checked the locked protocol.")
        self.assertIn(disclosure, [row["text"] for row in section(edited, "methods")["paragraphs"]])

    def test_evo_write_guidance_follows_the_first_unaccepted_section(self):
        def guidance():
            return project_agent.suggest(self.store, lifecycle.load(self.store, self.project["id"]), "write")

        self.assertEqual(guidance()["stage"], "analyse")
        analysis = self.saved_analysis(self.store, self.project, self.version, "synthetic")
        self.assertEqual((guidance()["stage"], guidance()["section"]), ("write", "start"))
        state = manuscript.generate(self.store, self.project, {"run_id": analysis["id"]})
        for key, title in manuscript_text.LAYOUT:
            step = guidance()
            self.assertEqual((step["stage"], step["section"], step["label"]), ("write", key, f"Review {title}"))
            state = manuscript.accept(self.store, self.project, {"section": key, "revision": state["draft"]["revision"],
                                                                 "acknowledge_originality": True})
        self.assertEqual((guidance()["stage"], guidance()["section"]), ("write", "downloads"))

    def test_observed_draft_pins_analysis_and_accepts_versions_individually(self):
        draft = self.start()
        self.assertEqual([row["id"] for row in draft["draft"]["sections"]],
                         [key for key, _ in manuscript_text.LAYOUT])
        result = section(draft, "results")["paragraphs"][0]
        self.assertIn(OUTCOME, result["text"])
        self.assertIn("n = 8", result["text"])
        self.assertIn("effect size was Partial", result["text"])
        self.assertTrue(all(group in result["text"] for group in GROUPS))
        abstract = section(draft, "abstract")["paragraphs"][0]["text"]
        self.assertIn("prespecified primary outcome", abstract)
        self.assertLess(len(abstract), len(result["text"]))
        self.assertEqual(draft["draft"]["figures"][0]["outcomes"][0], OUTCOME)
        self.assertTrue(draft["draft"]["arrive"])
        self.assertEqual(section(draft, "discussion")["mode"], "outline")

        revision = draft["draft"]["revision"]
        with self.assertRaisesRegex(ValueError, "could not be traced"):
            self.edit(draft, "results", text="The estimated difference was 98765.")
        with self.assertRaisesRegex(ValueError, "could not be traced"):
            self.edit(draft, "results", text="The estimated difference was 99999ms.")
        with self.assertRaisesRegex(ValueError, "between zero and one"):
            self.edit(draft, "results", text="The result had p = 8.")
        with self.assertRaisesRegex(ValueError, "sample size could not be traced"):
            self.edit(draft, "results", text="The result included n = 999animals.")
        edited = self.edit(draft, "results", text=result["text"].replace("the group summaries were", "the study recorded"))
        paragraph = section(edited, "results")["paragraphs"][0]
        self.assertEqual(paragraph["id"], result["id"])
        self.assertEqual(paragraph["kind"], "researcher")
        self.assertEqual(section(edited, "results")["history"][0]["paragraphs"][0], result)
        with self.assertRaisesRegex(ValueError, "draft changed"):
            manuscript.accept(self.store, self.project, {"section": "results", "revision": revision})
        for key, _ in manuscript_text.LAYOUT:
            edited = manuscript.accept(self.store, self.project, {
                "section": key, "revision": edited["draft"]["revision"], "acknowledge_originality": True,
            })
        self.assertTrue(edited["draft"]["publication_ready"])
        self.assertIn("accepted each section", edited["draft"]["ai_disclosure"])
        exported, raw = manuscript.for_export(self.store, self.project, edited["draft"]["revision"])
        self.assertEqual(exported["run_id"], raw["id"])

        source = lab_workflow._path(self.store, self.project, "real", "runs", raw["id"])
        write_json(source, {**read_json(source), "reviewer": {**raw["reviewer"], "verdict": "reject"}})
        with self.assertRaisesRegex(ValueError, "saved analysis changed"):
            manuscript.for_export(self.store, self.project)

    def test_practice_can_export_a_watermarked_draft_without_results_or_figures(self):
        prepared = self.start("synthetic")
        self.assertEqual(prepared["draft"]["data_kind"], "synthetic")
        self.assertFalse(prepared["draft"]["publication_ready"])
        self.assertEqual(prepared["draft"]["figures"], [])
        self.assertEqual(section(prepared, "results")["paragraphs"][0]["text"], manuscript_text.PRACTICE_RESULTS)
        self.assertTrue(section(prepared, "results")["read_only"])
        with self.assertRaisesRegex(ValueError, "generated from"):
            self.edit(prepared, "results", text="The practice experiment showed a large effect.")
        with self.assertRaises(FileNotFoundError):
            manuscript.for_figure(self.store, self.project, "figure-1")
        exported, data = manuscript.for_export(self.store, self.project, acknowledge_originality=True)
        self.assertEqual(exported["data_kind"], data["data_kind"])
        self.assertNotIn(OUTCOME, section({"draft": exported}, "results")["paragraphs"][0]["text"])

    def test_citations_numbering_originality_and_reusable_methods(self):
        passage = "A deliberately long test phrase repeats wording that should be flagged before the manuscript is exported."
        records = {pmid: {"pmid": pmid, "title": title, "author": title.split()[0], "date": "2020", "journal": "Fixture Journal",
                          "abstract": [passage] if pmid == "103" else [], "digest": "digest-" + pmid}
                   for pmid, title in (("103", "Kelly evidence"), ("104", "Ramos evidence"))}
        with patch.object(manuscript_text, "sources", return_value=records):
            prepared = self.start("synthetic")
            for bad_citation in ("[PMID 99999]", "[2]", "Unlisted (2021)", "(Unlisted, 2020)", "https://doi.org/10.1/guard"):
                with self.subTest(citation=bad_citation), self.assertRaisesRegex(ValueError, "cite|Cite|citation"):
                    self.edit(prepared, "introduction", text="Unknown source " + bad_citation)
            edited = self.edit(prepared, "introduction", text="A cited result [PMID 104].\n\n" + passage + " [PMID 103]")
            self.assertEqual([row["pmid"] for row in edited["draft"]["citations"]], ["104", "103"])
            self.assertEqual(manuscript.render_text(edited["draft"], "A cited result [PMID 104]."), "A cited result [1].")
            self.assertIn("PMID 103", section(edited, "introduction")["warnings"][0]["source"])
            with self.assertRaisesRegex(ValueError, "flagged wording"):
                manuscript.for_export(self.store, self.project)
            with self.assertRaisesRegex(ValueError, "flagged source"):
                manuscript.accept(self.store, self.project, {
                    "revision": edited["draft"]["revision"], "section": "introduction",
                })
            edited = manuscript.accept(self.store, self.project, {
                "revision": edited["draft"]["revision"], "section": "introduction", "acknowledge_originality": True,
            })
            edited = self.edit(edited, "references", citation_style="apa")
            self.assertEqual(manuscript.render_text(edited["draft"], "A cited result [PMID 104]."), "A cited result (Ramos, 2020).")
            self.assertTrue(section(edited, "references")["paragraphs"][1]["text"].startswith("Kelly. (2020)."))
            edited = self.edit(edited, "methods", methods_details={"housing": "Recorded room conditions and daily care"})
            self.assertEqual(edited["housing"]["housing"], "Recorded room conditions and daily care")
            self.assertTrue(any("Recorded room" in paragraph["text"] for paragraph in section(edited, "methods")["paragraphs"]))
            with patch.object(manuscript_text, "sources", return_value={"104": records["104"]}):
                with self.assertRaisesRegex(ValueError, "included source changed"):
                    manuscript.for_export(self.store, self.project, acknowledge_originality=True)

    def test_local_edit_checks_schema_numbers_direction_and_saved_provenance(self):
        prepared = self.start()
        options = {"section": "results", "revision": prepared["draft"]["revision"],
                   "paragraph_id": section(prepared, "results")["paragraphs"][0]["id"]}
        original = section(prepared, "results")["paragraphs"][0]["text"]
        sent = threading.Event()

        def model(candidate):
            def fake(method, url, request, timeout):
                self.assertEqual(request["format"], manuscript.SCHEMA)
                self.assertFalse(request["stream"])
                sent.set()
                return {"response": json.dumps({"text": candidate})}
            return fake

        with patch.dict("os.environ", EVOLAB_OPENAI_MODEL="fixture-model"):
            for rejected in (original + " Sample size increased to 99999.", original.replace("difference", "increase"),
                             original.replace("p =", "p >", 1), original.replace("±", "", 1)):
                manuscript.polish(self.store, self.project, options, send=model(rejected))
                self.assertTrue(sent.wait(1))
                unchanged = self.finished()
                self.assertEqual(unchanged["job"]["status"], "fallback")
                self.assertEqual(section(unchanged, "results")["paragraphs"][0]["text"], original)
            manuscript.polish(self.store, self.project, options, send=model(original.replace(", the group", ". The group")))
            accepted = self.finished()
            self.assertEqual(accepted["job"]["status"], "done")
            self.assertEqual(section(accepted, "results")["paragraphs"][0]["kind"], "ai-edited")
            self.assertIn("AI writing assistance in hippo", accepted["draft"]["ai_disclosure"])
            self.assertNotIn("fixture-model", accepted["draft"]["ai_disclosure"])
            draft = accepted["draft"]
            details = manuscript.disclosure_details(self.store, self.project, draft["id"], draft["revision"])
            self.assertEqual([tool["model"] for tool in details["tools"]], ["fixture-model"])
            with self.assertRaisesRegex(ValueError, "current manuscript"):
                manuscript.disclosure_details(self.store, self.project, draft["id"], draft["revision"] - 1)

    def test_results_text_reports_adjusted_only_posthoc_p_values(self):
        sentence = manuscript_text._test({"label": "Drug versus vehicle", "test": "Tukey HSD",
                                          "p": None, "p_adjusted": .0123456789}, "")
        self.assertIn("adjusted p = 0.0123456789", sentence)
        self.assertNotIn("could not estimate", sentence)

    def test_discussion_prioritises_comparable_conflicting_sources_and_withholds_direction_for_bad_data(self):
        self.start()
        analysis = self.analysis
        finding = {"endpoint": OUTCOME, "intervention": "Doxorubicin", "comparator": GROUPS[0],
                   "time_point": "Day 28", "species": "mouse", "direction": "decrease"}
        sources = [("101", {**finding, "species": "human"}), ("102", finding),
                   ("103", {**finding, "direction": "increase"})]
        written = manuscript_text._discussion(analysis, sources, None, self.version["design"])
        self.assertIn("[PMID 102]", written[0])
        self.assertIn("[PMID 103]", written[1])
        self.assertIn("group means had the same direction", written[0])
        self.assertIn("group means had the opposite direction", written[1])
        analysis["outcomes"][0]["issues"] = ["Fixture issue"]
        checked = manuscript_text._discussion(analysis, sources, None, self.version["design"])
        self.assertNotIn("direction", checked[0])
        self.assertNotIn("direction", checked[1])
        self.assertEqual(manuscript_text._summary({"group": "Missing arm", "mean": None, "n": 0}, "%"),
                         "Missing arm (n = 0)")

    def test_outline_falls_back_to_local_scaffold_and_records_successful_model(self):
        prepared = self.start("synthetic")
        options = {"section": "introduction", "revision": prepared["draft"]["revision"], "mode": "outline"}
        outline = section(prepared, "introduction")["outline"]

        def fake(points):
            def request(method, url, payload, timeout):
                self.assertEqual(payload["format"], manuscript.OUTLINE_SCHEMA)
                return {"response": json.dumps({"outline": points})}
            return request

        with patch.dict("os.environ", EVOLAB_OPENAI_MODEL="fixture-model"):
            manuscript.polish(self.store, self.project, options, send=fake(["Add the 42 cases", "Explain the gap."]))
            rejected = self.finished()
            self.assertEqual(rejected["job"]["status"], "fallback")
            self.assertEqual(section(rejected, "introduction")["outline"], outline)
            suggestions = ["Explain what the review found.", "Connect the question to the locked design."]
            manuscript.polish(self.store, self.project, options, send=fake(suggestions))
            revised = self.finished()
            self.assertEqual(revised["job"]["status"], "done")
            self.assertEqual(section(revised, "introduction")["outline"], suggestions)
            self.assertEqual(section(revised, "introduction")["paragraphs"], section(prepared, "introduction")["paragraphs"])
            draft = revised["draft"]
            self.assertIn("AI writing assistance in hippo", draft["ai_disclosure"])
            self.assertNotIn("fixture-model", draft["ai_disclosure"])
            tools = manuscript.disclosure_details(self.store, self.project, draft["id"], draft["revision"])["tools"]
            self.assertEqual([tool["model"] for tool in tools], ["fixture-model"])

    def finished(self):
        for _ in range(200):
            state = manuscript.state(self.store, self.project)
            if state["job"]["status"] != "running":
                return state
            time.sleep(.01)
        self.fail("The local edit did not finish.")
