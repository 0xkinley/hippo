import io
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import Mock
from zipfile import ZipFile

from evolab import clinical_design, clinical_figures, clinical_manuscript, clinical_workflow, lifecycle, manuscript, manuscript_text, paper_export
from evolab.storage import Store, read_json, write_json
from clinical_fixtures import APPROVED, reference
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
        state = clinical_workflow.state(self.store, self.current())
        package, _ = reference(version, state["salt"], kind="real" if observed else "synthetic",
                               n=20 if observed else 100, events=(10, 6) if observed else (35, 20))
        analysis = clinical_workflow.save_result(self.store, self.current(), {"package": package, "attested": observed},
                                                min_cell=5, account="test-editor")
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
        self.assertIn("No AI writing assistance in hippo was recorded", draft["ai_disclosure"])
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
        version = self.lock(**APPROVED,
                            exposed_label="High marker", comparison_label="Normal marker")
        analysis, state = self.run_draft(version, observed=True)
        self.assertEqual(analysis["group_labels"], {"exposed": "High marker", "comparison": "Normal marker"})
        draft = state["draft"]
        self.assertFalse(draft["publication_ready"])
        results = " ".join(part["text"] for part in section(state, "results")["paragraphs"])
        self.assertIn("High marker had 10 events among 20 analysed records", results)
        self.assertIn("Normal marker had 6 events among 20 analysed records", results)
        variables = section(state, "methods")["paragraphs"][3]["text"]
        self.assertIn(f"Exposure (High marker) — {PROTOCOL['exposure']}", variables)
        self.assertIn(f"Comparison group (Normal marker) — {PROTOCOL['comparison']}", variables)
        svg = clinical_figures.render(analysis, "incidence", formats=("svg",))["svg"]
        self.assertIn(b"High marker", svg)
        self.assertIn(b"Normal marker", svg)
        self.assertIn("p =", results)
        self.assertIn(clinical_workflow.ATTESTATION, str(section(state, "methods")))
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
            self.assertIn(clinical_workflow.ATTESTATION.encode(), bundle.read("paper.md"))
            self.assertIn("figures/figure-1.png", bundle.namelist())
            self.assertNotIn(b"private fixture patient marker", bundle.read("paper.md"))
        path = clinical_workflow._run_path(self.store, self.current(), analysis["id"])
        verified = read_json(path)
        write_json(path, {**verified, "by": "changed"})
        with self.assertRaisesRegex(ValueError, "integrity check"):
            manuscript.for_export(self.store, self.current(), state["draft"]["revision"])

    def test_pending_ethics_blocks_observed_but_allows_synthetic_practice(self):
        locked = self.lock()
        with self.assertRaisesRegex(ValueError, "ethics approval or waiver"):
            self.run_draft(locked, observed=True)
        self.assertFalse(manuscript.state(self.store, self.current())["available"])
        _, state = self.run_draft(locked)
        self.assertFalse(state["draft"]["publication_ready"])

    def test_protected_effect_in_write_and_both_exports_has_a_local_completion_placeholder(self):
        locked = self.lock(**APPROVED, exposed_label="High marker", comparison_label="Normal marker")
        salt = clinical_workflow.state(self.store, self.current())["salt"]
        package, exact = reference(locked, salt, kind="real", n=30, events=(3, 12))
        self.assertEqual(exact["comparison"]["risk_ratio"]["estimate"], .25)
        run = clinical_workflow.save_result(self.store, self.current(), {"package": package, "attested": True},
                                            min_cell=5, account="test-editor")
        state = manuscript.generate(self.store, self.current(), {"run_id": run["id"]})
        draft = state["draft"]
        marker = draft["private_result_placeholders"][0]["marker"]
        self.assertIn("[AUTHOR TO COMPLETE IN LOCAL COPY", marker)
        self.assertIn("risk ratio", marker)
        self.assertIn("from the exact Analyse tab", marker)
        body = "\n\n".join(p["text"] for p in section(state, "results")["paragraphs"])
        self.assertIn("High marker relative to Normal marker", body)
        self.assertIn("direction was lower", body)
        self.assertIn(run["comparison"]["test"]["p_band"], body)
        self.assertEqual(body.count(marker), 1)
        self.assertEqual(draft["review_verdict"], "accept with caveats")
        payload = {"section": "results", "revision": draft["revision"]}
        with self.assertRaisesRegex(ValueError, "Keep the protected result placeholders"):
            manuscript.save(self.store, self.current(), {**payload, "text": body.replace(marker, "Risk ratio 0.25.")})
        with self.assertRaisesRegex(ValueError, "p-value could not be traced"):
            manuscript.save(self.store, self.current(), {**payload, "text": body + " The exact p = 0.05."})
        updated = manuscript.save(self.store, self.current(), {**payload, "text": body + " Findings require author review."})
        revision = updated["draft"]["revision"]
        archive, _ = paper_export.export(self.store, self.current(), "zip", revision, acknowledge_originality=True)
        with ZipFile(io.BytesIO(archive)) as bundle, ZipFile(io.BytesIO(bundle.read("paper.docx"))) as word:
            markdown = bundle.read("paper.md").decode()
            document = "".join(ET.fromstring(word.read("word/document.xml")).itertext())
        for content in (body, markdown, document):
            self.assertEqual(content.count(marker), 1)
            self.assertNotIn("0.25", content)
            self.assertNotIn("0.078408", content)
            self.assertNotIn("0.797109", content)

    def test_adjusted_paired_and_survival_placeholders_are_specific_to_protected_results(self):
        private = {"protected": True, "direction": "higher", "p_band": "p<0.01"}
        result = {"data_kind": "real", "group_labels": {"exposed": "Group A", "comparison": "Group B"},
                  "comparison": {"test": {}, "adjusted": private},
                  "paired": [{**private, "group": "exposed", "baseline_label": "Entry score", "followup_label": "Exit score"}],
                  "survival": {"groups": {"exposed": {"protected": True}, "comparison": {}}}}
        slots = clinical_manuscript.protected_results(result)
        self.assertEqual(len(slots), 3)
        self.assertIn("adjusted odds ratio, confidence interval and p-value", slots[0]["marker"])
        self.assertIn("Exit score in Group A", slots[1]["marker"])
        self.assertIn("Holm-adjusted p-value band was p<0.01", slots[1]["summary"])
        self.assertIn("Event-free probability in Group A", slots[2]["marker"])
        self.assertNotIn("p-value", slots[2]["summary"])
        self.assertEqual(clinical_manuscript.protected_results({**result, "data_kind": "synthetic"}), [])
