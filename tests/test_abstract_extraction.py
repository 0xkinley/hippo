"""Offline title/abstract extraction through the same gateway and store used by Know."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from evolab import evidence


def record(title, abstract, *, pmid="100"):
    return {"pmid": pmid, "digest": "test-revision", "title": title, "abstract": abstract}


def finding(endpoint, passage, species="rat"):
    return {"species": species, "cell_system": "", "intervention": "supplement", "comparator": "control",
            "endpoint": endpoint, "time_point": "", "direction": "decrease", "quote": passage}


def draft(species, findings, *, n=None, numbers=()):
    return {"species": species, "strain": "", "sex": "", "age": "", "model": "", "n": n,
            "key_numbers": list(numbers), "confidence": "medium", "findings": findings}


def response(value):
    text = value if isinstance(value, str) else json.dumps(value)
    return {"status": "completed", "model": "offline-replay", "output": [
        {"type": "message", "content": [{"type": "output_text", "text": text}]}]}


class AbstractExtractionTests(unittest.TestCase):
    def test_truncated_response_gets_one_longer_attempt_with_the_original_source(self):
        paper = record("Body mass in rats", ["The supplement reduced mass in rats compared with controls."])
        truncated = {"status": "incomplete", "model": "offline-replay",
                     "incomplete_details": {"reason": "max_output_tokens"}}
        valid = response(draft("rat", [finding("mass", 2)]))
        for last, expected in [(valid, "extracted"), (truncated, "needs attention")]:
            with self.subTest(expected=expected):
                send = Mock(side_effect=[truncated, last])
                row = evidence.extract_record(paper, send)
                self.assertEqual(row["status"], expected)
                self.assertEqual([call.args[2]["max_output_tokens"] for call in send.call_args_list], [2048, 4096])
                self.assertIn(paper["abstract"][0], send.call_args.args[2]["input"])
                if expected == "needs attention":
                    self.assertIn("response length limit", row["reason"])

    def test_provider_declines_a_single_paper_without_automatic_retry(self):
        paper = record("Title", ["A published abstract."])
        incomplete = {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}
        declined = {"status": "completed", "model": "offline-replay",
                    "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "omitted"}]}]}
        for reply in (incomplete, declined):
            send = Mock(return_value=reply)
            row = evidence.extract_record(paper, send)
            self.assertEqual(row["status"], "needs attention")
            self.assertIn("declined", row["reason"])
            self.assertNotEqual(row.get("extraction_scope"), "run")
            send.assert_called_once()

    def test_imported_preprint_with_no_abstract_stays_editable(self):
        paper = {**record("Preprint from Europe PMC", [], pmid="PPR:PPR187"), "source": "PPR", "reference": "PPR187"}
        send = Mock(side_effect=AssertionError("Sent missing abstract"))
        row = evidence.extract_record(paper, send)
        self.assertEqual((row["status"], row["pmid"]), ("needs attention", "PPR:PPR187"))
        self.assertIn("No abstract", row["reason"])
        with tempfile.TemporaryDirectory() as tmp:
            evidence.prepare_manual(Path(tmp), [paper])
            self.assertEqual(evidence.load_rows(Path(tmp))[0]["pmid"], row["pmid"])
        send.assert_not_called()

    def test_dense_multi_endpoint_paper_can_repair_without_triggering_the_private_table_rule(self):
        # Synthetic: a dense biochemical abstract can contain more than 20 distinct findings.
        endpoints = ["triglycerides", "total cholesterol", "glucose", "insulin", "body mass",
                     "liver mass", "fat mass", "free fatty acids", "liver fat", "peroxidation",
                     "inflammatory score", "fibrosis score", "visceral fat", "fasting glucose",
                     "glycogen", "ketones", "lactate", "albumin", "bilirubin", "urea", "creatinine"]
        results = [f"In rats, the supplement lowered {name}, compared with control." for name in endpoints]
        paper = record("Metabolic effects of a dietary supplement in rats",
                       ["Forty-eight rats were included. " + " ".join(results)])
        findings = [finding(name, passage) for passage, name in enumerate(endpoints, start=3)]
        good = draft("rat", findings, n=48, numbers=[2])
        first = {**good, "findings": [*findings[:-1], {**findings[-1], "quote": 999}]}
        send = Mock(side_effect=[response(first), response(good)])

        row = evidence.extract_record(paper, send)

        self.assertEqual(send.call_count, 2)
        self.assertNotIn("rejected_draft", send.call_args.args[2]["input"])
        self.assertTrue(evidence.usable(row), row.get("reason"))
        self.assertEqual(row["n"], 48)
        self.assertEqual([(f["endpoint"], f["quote"]) for f in row["findings"]], list(zip(endpoints, results)))

    def test_checked_findings_survive_a_bad_sibling_for_researcher_review(self):
        quote = "Glucose was lower after the supplement than after control."
        paper = record("Changes in blood glucose after supplementation", [quote])
        grounded = finding("glucose", 2)
        unsupported = finding("unmeasured endpoint", 999)
        send = Mock(return_value=response(draft("rat", [grounded, unsupported])))
        row = evidence.extract_record(paper, send)

        self.assertFalse(evidence.usable(row))
        self.assertEqual(row["status"], "needs attention")
        self.assertIn("findings", row["reason"])
        self.assertEqual([(f["endpoint"], f["quote"]) for f in row["findings"]], [("glucose", quote)])
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            evidence.save_record(folder, row)
            restored, = evidence.current_rows(folder, {paper["pmid"]: paper["digest"]})
            self.assertEqual(restored["findings"], row["findings"])
            self.assertEqual(evidence.gap_map([restored])["matrix"]["columns"], [])
            checked = evidence.correct(folder, paper["pmid"], {"findings": restored["findings"]}, paper["digest"])
            matrix = evidence.gap_map([checked])["matrix"]
        self.assertEqual(matrix["columns"], ["glucose"])
        self.assertEqual(matrix["rows"][0]["cells"][0]["pmids"], [paper["pmid"]])

    def test_no_results_or_no_abstract_do_not_create_matrix_findings(self):
        # Use the saved clinical cohort excerpt: it reports the sample, without an outcome result.
        fixtures = json.loads((Path(__file__).parent / "fixtures" / "know-sample-size-pubmed.json").read_text())
        cohort = fixtures[0]
        paper = record(cohort["title"], cohort["abstract_excerpts"], pmid=cohort["pmid"])
        row = evidence.extract_record(paper, Mock(return_value=response(draft("human", [], n=cohort["included_n"]))))
        self.assertTrue(evidence.usable(row), row.get("reason"))
        self.assertEqual(row["n"], cohort["included_n"])
        self.assertEqual(evidence.gap_map([row])["matrix"]["columns"], [])

        missing = evidence.extract_record({**paper, "abstract": []}, Mock(side_effect=AssertionError("Sent missing text")))
        self.assertFalse(evidence.usable(missing))
        self.assertEqual(missing["findings"], [])

    def test_null_clinical_result_and_unreported_protocol_result_remain_distinct(self):
        # Published results excerpt from the saved septic-shock comparative study (PMID 42565679).
        statement = "Mortality and acute kidney injury rates were similar between groups."
        paper = record("Methylene blue versus hydroxocobalamin for septic shock: "
                       "a real-world comparative effectiveness study using TriNetX.", [statement], pmid="42565679")
        outcome = {**finding("mortality", 2, "human"), "direction": "no clear difference",
                   "intervention": "methylene blue", "comparator": "hydroxocobalamin"}
        cohort = evidence.extract_record(paper, Mock(return_value=response(draft("human", [outcome]))))
        self.assertTrue(evidence.usable(cohort), cohort.get("reason"))
        self.assertEqual(cohort["findings"], [{**outcome, "quote": statement}])

        protocol = record("Feasibility trial protocol", ["We will measure fatigue after rehabilitation."])
        planned = evidence.extract_record(protocol, Mock(return_value=response(draft("human", []))))
        self.assertTrue(evidence.usable(planned), planned.get("reason"))
        matrix = evidence.gap_map([planned, cohort])["matrix"]
        self.assertEqual(matrix["columns"], ["mortality"])
        self.assertEqual(matrix["rows"][0]["cells"][0]["pmids"], ["42565679"])

    def test_literal_table_and_private_contact_are_refused_before_sending(self):
        protected = [
            ("\n".join(f"subject {i},arm A,baseline" for i in range(1, 8)), "csv_shape"),
            ("Correspondence: private-contact@example.org.", "email"),
        ]
        for abstract, rule in protected:
            with self.subTest(rule=rule):
                send = Mock(side_effect=AssertionError("Protected source sent"))
                row = evidence.extract_record(record("Source material", [abstract]), send)
                send.assert_not_called()
                self.assertEqual(row["ai_refusal"], rule)
                self.assertFalse(evidence.usable(row))
                self.assertEqual(row["findings"], [])

    def test_valid_cell_result_is_preserved_without_storing_or_resending_private_generated_text(self):
        statement = "Compared with control, the supplement lowered enzyme activity in primary fibroblasts."
        paper = record("Enzyme activity in cultured cells", [statement])
        outcome = {**finding("enzyme activity", 2, "cells"), "cell_system": "primary fibroblasts"}
        private = "private-generated@example.org"
        send = Mock(return_value=response({**draft("cells", [outcome]), "model": private}))

        row = evidence.extract_record(paper, send)

        self.assertEqual(send.call_count, 2)
        self.assertNotIn(private, send.call_args.args[2]["input"])
        self.assertNotIn(private, json.dumps(row))
        self.assertEqual(row["model"], "")
        self.assertEqual(row["findings"], [{**outcome, "quote": statement}])
        self.assertFalse(evidence.usable(row))

    def test_unparseable_replies_do_not_create_evidence(self):
        paper = record("A cell culture experiment", ["The treated cells had lower enzyme activity."])
        send = Mock(return_value=response('{"findings": ['))
        row = evidence.extract_record(paper, send)
        self.assertFalse(evidence.usable(row))
        self.assertEqual(row["findings"], [])
        self.assertEqual(row["abstract"], paper["abstract"][0])
        self.assertTrue(row.get("reason"))
