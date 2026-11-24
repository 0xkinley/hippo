import io
import tempfile
import unittest
from unittest.mock import Mock
from zipfile import ZipFile

from evolab import clinical_data, clinical_design, clinical_figures, clinical_workflow, lifecycle, manuscript, manuscript_text, paper_export
from evolab.storage import Store, read_json, write_json
from test_clinical_design import PROTOCOL
from test_manuscript import section


class ClinicalManuscriptTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.store = Store(work.name)
        self.project = lifecycle.create(self.store, "Is an admission marker associated with transfer?", "clinical_retrospective")
        fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "population": "adults", "exposure": "elevated admission marker",
                  "comparison": "admission marker in range", "outcomes": "critical care transfer", "time_frame": "seven days"}
        self.project = lifecycle.confirm(self.store, self.project["id"], {"fields": fields, "query": "admission marker"})

    def current(self):
        return lifecycle.load(self.store, self.project["id"])

    def lock(self, **protocol):
        state = clinical_design.state(self.store, self.current())
        return clinical_design.save(self.store, self.project["id"], {
            "protocol": {**PROTOCOL, **protocol}, "revision": state["revision"], "review_id": state["review_id"],
            "question_fingerprint": state["question_fingerprint"],
        }, locking=True)["versions"][-1]

    def run_draft(self, version, observed=False):
        if observed:
            # Made-up rows exercise the local observed-data path in this isolated test.
            schema = clinical_data.state(self.store, self.current())["schema"]
            records = [{"record_code": f"private-fixture-code-{group}-{i}",
                        "group": schema["group_labels"][group] if i % 2 else schema["group_definitions"][group],
                        "outcome_event": int(i < events), "age": 27 + i, "index_date": "2022-02-11",
                        "patient_name": "private fixture patient marker"}
                       for group, events in (("exposed", 6), ("comparison", 2)) for i in range(12)]
            source = {"records": records, "data_kind": "real"}
        else:
            source = {"demo": True, "data_kind": "synthetic"}
        options = {**source, "fingerprint": version["fingerprint"]}
        preview = clinical_data.preview(self.store, self.current(), options)
        self.assertTrue(preview["can_save"], preview["issues"])
        saved = clinical_data.confirm(self.store, self.project["id"], {
            **options, "preview_token": preview["preview_token"], "acknowledge_warnings": True,
        })
        analysis = clinical_workflow.run(self.store, self.current(), {"fingerprint": version["fingerprint"], "dataset_id": saved["id"]})
        return analysis, manuscript.generate(self.store, self.current(), {"run_id": analysis["id"]})

    def test_200_synthetic_charts_reach_a_local_practice_draft_without_ai_or_figures(self):
        self.assertFalse(manuscript.state(self.store, self.current())["available"])
        analysis, state = self.run_draft(self.lock())
        self.assertEqual(analysis["flow"]["included"], 200)
        self.assertTrue(analysis["figures"])
        draft = state["draft"]
        self.assertEqual(draft["reporting_checklist"], "STROBE")
        self.assertEqual(draft["figures"], [])
        self.assertFalse(draft["publication_ready"])
        self.assertFalse(draft["local_ai_available"])
        self.assertEqual(section(state, "results")["paragraphs"][0]["text"], manuscript_text.PRACTICE_RESULTS)
        self.assertTrue(section(state, "results")["read_only"])
        self.assertEqual(section(state, "abstract")["paragraphs"][0]["text"], manuscript_text.PRACTICE_ABSTRACT)
        methods = section(state, "methods")["paragraphs"]
        self.assertEqual([part["text"].split(".", 1)[0] for part in methods[:9]], [
            "Study design", "Setting and dates", "Participants", "Variables", "Data sources and measurement",
            "Potential sources of bias", "Study size", "Quantitative variables", "Statistical methods",
        ])
        self.assertIn(PROTOCOL["outcome"], methods[3]["text"])
        discussion = " ".join(part["text"] for part in section(state, "discussion")["paragraphs"])
        for term in ("Retrospective", "one centre", "confounding", "Missing or incomplete records"):
            self.assertIn(term, discussion)
        self.assertIn("No AI model", draft["ai_disclosure"])
        send = Mock(side_effect=AssertionError("Clinical manuscript called a remote or local model"))
        with self.assertRaisesRegex(ValueError, "Edit chart-review drafts directly"):
            manuscript.polish(self.store, self.current(), {"revision": draft["revision"], "section": "methods"}, send=send)
        with self.assertRaisesRegex(ValueError, "local author review"):
            paper_export.zenodo_draft(self.store, self.current(), {"confirm_release": True}, send=send)
        send.assert_not_called()
        with self.assertRaises(FileNotFoundError):
            paper_export.preview(self.store, self.current(), "flow", draft["revision"])
        archive, _ = paper_export.export(self.store, self.current(), "zip", draft["revision"], acknowledge_originality=True)
        with ZipFile(io.BytesIO(archive)) as bundle:
            self.assertEqual(set(bundle.namelist()), {"paper.md", "paper.docx", "strobe-checklist.md"})
            self.assertIn(b"SYNTHETIC", bundle.read("paper.md"))
            self.assertIn(b"STROBE checklist", bundle.read("paper.md"))
            self.assertNotIn(b"200 chart-review records", bundle.read("paper.md"))

    def test_observed_writer_uses_verified_aggregates_and_explicit_section_acceptance(self):
        version = self.lock(ethics_status="exempt", ethics_approval="Fixture approval reference", consent_status="not_applicable",
                            exposed_label="High marker", comparison_label="Normal marker")
        analysis, state = self.run_draft(version, observed=True)
        self.assertEqual(analysis["group_labels"], {"exposed": "High marker", "comparison": "Normal marker"})
        draft = state["draft"]
        self.assertFalse(draft["publication_ready"])
        results = " ".join(part["text"] for part in section(state, "results")["paragraphs"])
        self.assertIn("High marker had 6 events among 12 analysed records", results)
        self.assertIn("Normal marker had 2 events among 12 analysed records", results)
        variables = section(state, "methods")["paragraphs"][3]["text"]
        self.assertIn(f"Exposure (High marker) — {PROTOCOL['exposure']}", variables)
        self.assertIn(f"Comparison group (Normal marker) — {PROTOCOL['comparison']}", variables)
        svg = clinical_figures.render(analysis, "incidence", formats=("svg",))["svg"]
        self.assertIn(b"High marker", svg)
        self.assertIn(b"Normal marker", svg)
        self.assertIn("p =", results)
        self.assertNotIn("private fixture patient marker", str(draft))
        self.assertNotIn("private-fixture-code", str(draft))
        with self.assertRaisesRegex(ValueError, "could not be traced"):
            manuscript.save(self.store, self.current(), {"section": "results", "revision": draft["revision"],
                                                        "text": "The study had n = 987654."})
        self.assertTrue(paper_export.preview(self.store, self.current(), "flow", draft["revision"]).startswith(b"\x89PNG"))
        for key, _ in manuscript_text.LAYOUT:
            state = manuscript.accept(self.store, self.current(), {
                "section": key, "revision": state["draft"]["revision"], "acknowledge_originality": True,
            })
        self.assertTrue(state["draft"]["publication_ready"])
        self.assertFalse(state["draft"]["remote_release_available"])
        archive = paper_export.package(self.store, self.current(), {"revision": state["draft"]["revision"],
                                       "authors": [{"name": "Fixture Author"}], "license": "cc-by-4.0"})
        with ZipFile(io.BytesIO(archive)) as bundle:
            self.assertIn("CITATION.cff", bundle.namelist())
            self.assertIn("figures/figure-1.png", bundle.namelist())
            self.assertNotIn(b"private fixture patient marker", bundle.read("paper.md"))
        path = clinical_workflow._run_path(self.store, self.current(), analysis["id"])
        verified = read_json(path)
        write_json(path, {**verified, "by": "changed"})
        with self.assertRaisesRegex(ValueError, "integrity check"):
            manuscript.for_export(self.store, self.current(), state["draft"]["revision"])

    def test_pending_ethics_leaves_local_draft_and_explains_citation_package_gate(self):
        _, state = self.run_draft(self.lock(), observed=True)
        self.assertIn("ethics approval or exemption", state["draft"]["publication_note"])
        for key, _ in manuscript_text.LAYOUT:
            state = manuscript.accept(self.store, self.current(), {
                "section": key, "revision": state["draft"]["revision"], "acknowledge_originality": True,
            })
        self.assertFalse(state["draft"]["publication_ready"])
        with self.assertRaisesRegex(ValueError, "Publication packages require"):
            paper_export.package(self.store, self.current(), {"revision": state["draft"]["revision"]})
