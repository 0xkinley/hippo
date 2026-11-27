"""Repair diagnostics, report-wide source IDs and computed literature count provenance."""
from copy import deepcopy
import unittest

from evolab.agents import appraisal, design_review, evo, novelty, tools, validation


def record(ref, name, value, data_class="public"):
    return {"id": ref, "tool": name, "data_class": data_class, "value": value}


def report(text="Review the evidence."):
    return {"headline": "Review the project.", "findings": [{"text": text, "agent": "project_summariser", "receipts": ["r1"]}],
            "conflicts": [], "proposals": [], "next_action": "Inspect the sources."}


class ReportGroundingTests(unittest.TestCase):
    def test_inline_receipt_ids_must_be_declared_and_never_ground_quantities(self):
        refs = {"r10":record("r10","get_project",{"comment":"Mentions r99."}),
                "r11":record("r11","get_project",{"comment":"Another source."})}
        draft = report("See r10 for the original record.")
        draft["findings"][0]["receipts"] = ["r10"]
        validation.check_final(draft,evo.SUMMARISER,refs)
        for text, error in (("See r99 for the original record.", "receipt r99"),
                            ("See r11 for the original record.", "receipt r11"),
                            ("The dose was 10 mg according to r10.", "number 10"),
                            ("The dose was 99 mg according to r10.", "number 99")):
            draft["findings"][0]["text"] = text
            with self.subTest(text=text), self.assertRaisesRegex(ValueError,error):
                validation.check_final(draft,evo.SUMMARISER,refs)

    def test_collects_structure_evidence_numbers_and_authors_with_locations(self):
        draft = report("27 and 28 participants.")
        draft.pop("next_action")
        draft["headline"] = 34
        draft["findings"].append({"receipts": ["r12", "r13"], "agent": "evo"})
        draft["proposals"] = ["unverified"]
        refs = {"r1": record("r1", "get_project", {"n": 2})}
        with self.assertRaises(validation.ReportProblems) as caught:
            validation.check_final(draft, evo.SUMMARISER, refs)
        problems = "\n".join(caught.exception.problems)
        for phrase in ("next_action: required", "headline: expected string", "finding 2.text: required",
                       "receipt r12 does not exist", "receipt r13 does not exist", "finding 2.agent: cite",
                       "finding 1.text: number 27", "finding 1.text: number 28", "proposals 1: use"):
            self.assertIn(phrase, problems)

    def test_ids_require_whole_identifier_and_cannot_ground_unrelated_measurements(self):
        refs = {"r1": record("r1", "pubmed_search", {"papers": [
            {"pmid": "35432123", "year": "2021", "doi": "10.1234/paper.17", "nct_id": "NCT00000123"}]})}
        valid = report("PMID 35432123 (2021), doi:10.1234/paper.17 and NCT00000123.")
        validation.check_final(valid, evo.SUMMARISER, refs)
        for sentence in ("PMID 2021", "NCT35432123", "DOI 10.1234/other.17", "17 outcomes",
                         "35432123 participants", "125 participants", "Outcomes in 2022"):
            with self.subTest(sentence=sentence), self.assertRaises(ValueError):
                validation.check_final(report(sentence), evo.SUMMARISER, refs)

    def test_computed_counts_use_a_matching_subset_and_total_together(self):
        refs = {"r1": record("r1", "get_project", {"n": 3, "maximum": 4}),
                "r2": record("r2", "count_records", {"kind": "papers", "matched": 3, "total": 4})}
        draft = report("Three of four studies met the criterion.")
        with self.assertRaisesRegex(ValueError, "matching count_records"):
            validation.check_final(draft, evo.SUMMARISER, refs)
        draft["findings"][0]["receipts"].append("r2")
        validation.check_final(draft, evo.SUMMARISER, refs)
        for claim in ("4 of 3 studies", "3 of 4 trials", "2 of 4 studies", "4 papers out of 3"):
            draft["findings"][0]["text"] = claim
            with self.assertRaisesRegex(ValueError, "matching count_records"):
                validation.check_final(draft, evo.SUMMARISER, refs)


    def test_search_yield_has_a_total_but_cannot_stand_in_for_a_matched_subset(self):
        refs = {"r1": record("r1", "search_yield", {"unique": 5})}
        validation.check_final(report("Five unique records."), evo.SUMMARISER, refs)
        with self.assertRaisesRegex(ValueError, "matching count_records"):
            validation.check_final(report("5 of 5 studies reported benefits."), evo.SUMMARISER, refs)

    def test_specialist_problems_keep_independent_design_and_appraisal_errors(self):
        refs = {"r1": record("r1", "inspect_study_design", {"checks": [], "fields": {"primary_outcome": "survival"}}),
                "r2": record("r2", "verified_design_power", {"status": "insufficient", "sensitivity": [], "reductions": []})}
        draft = {"issues": [{"code": "blinding", "field": "primary_outcome", "quote": "wrong", "severity": "high",
                              "receipts": ["r2"]}], "receipts": ["r1", "r2"], "sensitivity": ["wrong"]}
        with self.assertRaises(validation.ReportProblems) as caught:
            design_review.STATISTICIAN.validate_output(draft, refs)
        for field in ("issues 1.quote", "issues 1.severity", "issues 1.receipts", "power_status:", "sensitivity:", "reductions:"):
            self.assertIn(field, str(caught.exception))
        refs["r3"] = record("r3", "assess_bias", {})
        with self.assertRaises(validation.ReportProblems) as caught:
            appraisal.validate_final({"headline": appraisal.UNASSESSED, "receipts": ["r1", "r2"]}, refs)
        for field in ("headline:", "receipts 1:", "receipts 2:", "include checked appraisal r3"):
            self.assertIn(field, str(caught.exception))

    def test_unrelated_semantic_diagnostics_survive_malformed_draft_without_replacing_it(self):
        spec = novelty.make_spec()
        draft = {"headline": "Review studies.", "verdict": "already_tested", "receipts": [{}, "r100"],
                 "closest_studies": [{"citation": "candidate", "differences": None, "receipts": "wrong"}]}
        original = deepcopy(draft)
        schema_errors = validation.check_final_problems(draft, spec, {})
        view = validation.specialist_view(draft, spec.output_schema, {})
        specialist_errors = spec.validate_output(view, {})
        self.assertTrue(any("variations: required" in error for error in schema_errors))
        self.assertTrue(any("receipt r100 does not exist" in error for error in schema_errors))
        for term in ("variations", "trials_search", "closest study 1", "verdict"):
            self.assertTrue(any(term in error for error in specialist_errors), term)
        self.assertEqual(draft, original)
        clean = report()
        self.assertIs(validation.specialist_view(clean, evo.SUMMARISER.output_schema, {}), clean)

    def test_schema_checks_all_scalar_and_container_constraints(self):
        schema = {"type": "object", "properties": {
            "id": {"type": "string", "enum": ["red"], "minLength": 2, "pattern": "^[a-z]+$"},
            "n": {"type": "number", "minimum": 0}, "refs": {"type": "array", "items": {"type": "integer"}, "minItems": 2}
        }, "required": ["id", "n", "refs"]}
        problems = validation.schema_problems({"id": "0", "n": float("nan"), "refs": [False], "pmid": "secret"}, schema)
        self.assertEqual(len(problems), 7)
        self.assertNotIn("secret", str(problems))
        self.assertIn("refs 1: expected integer.", problems)


class RecordCountTests(unittest.TestCase):
    def test_count_uses_distinct_source_ids_and_actual_public_receipts_only(self):
        evidence = {
            "r1": record("r1", "pubmed_search", {"papers": [{"pmid": "11"}, {"pmid": "12"}]}),
            "r2": record("r2", "europepmc_search", {"papers": [
                {"source": "MED", "reference": "PMID 11", "pmcid": "PMC114"},
                {"source": "PMC", "reference": "PMC114", "pmcid": "PMC114"}]}),
            "r3": record("r3", "read_full_text", {"source": "PMC114"}),
            "r4": record("r4", "read_abstract", {"pmid": "13"}),
            "r5": record("r5", "pubmed_search", {"papers": []}, "patient_aggregate"),
            "r6": record("r6", "trials_search", {"trials": [{"nct_id": "NCT00000001"}]})}
        tool = tools.REGISTRY["count_records"]
        ctx = tools.ToolContext(None, {}, evidence=evidence)
        def call(**args):
            validation.validate(args, tool.input_schema)
            value = tool.handler(ctx, args).value
            validation.validate(value, tool.output_schema)
            return value
        for _ in range(2):
            self.assertEqual(call(kind="papers", receipts=["r1", "r2", "r1"], subset_receipts=["r3"]),
                             {"kind": "papers", "matched": 1, "total": 2})
        self.assertEqual(call(kind="trials", receipts=["r6"], subset_receipts=[])["matched"], 0)
        self.assertEqual(call(kind="trials", receipts=["r6"])["matched"], 1)
        for invalid in ({"subset_receipts": ["r4"]}, {"receipts": ["r5"]}, {"receipts": ["r6"]},
                        {"receipts": ["r7"]}, {"matched": 2}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                call(**({"kind": "papers", "receipts": ["r1"]} | invalid))
