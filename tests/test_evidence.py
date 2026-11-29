import json
import tempfile
import unittest
from pathlib import Path

from evolab import evidence, opportunity_plan


RECORD = {"pmid": "11", "title": "Plant extract in mice", "digest": "abc", "lab": "Unit A",
          "abstract": ["The experiment included 24 mice. After one week mass increased in extract-treated mice relative to vehicle."]}
FINDING = {"species": "mouse", "cell_system": "", "intervention": "extract", "comparator": "vehicle", "endpoint": "mass",
           "time_point": "one week", "direction": "increase", "quote": RECORD["abstract"][0].split(". ")[1]}
OUTPUT = {"species": "mouse", "strain": "", "sex": "", "age": "", "model": "", "n": 24,
          "key_numbers": ["24 mice"], "confidence": "medium", "findings": [FINDING]}


def fake(payload):
    def send(method, url, body, timeout):
        assert body["text"]["format"]["strict"] and method == "POST"
        assert "Unit A" not in str(body["input"])
        source_ids = {FINDING["quote"]: 3, "24 mice": 2}
        value = payload
        if isinstance(value, dict):
            value = {**value}
            if isinstance(value.get("key_numbers"), list):
                value["key_numbers"] = [source_ids.get(n, n) for n in value["key_numbers"]]
            if isinstance(value.get("findings"), list):
                value["findings"] = [{**f, "quote": source_ids.get(f["quote"], f["quote"])} for f in value["findings"]]
        return {"status": "completed", "model": "test", "output": [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(value)}]}]}
    return send


def example(pmid, **finding):
    return {**RECORD, **OUTPUT, "pmid": pmid, "by": evidence.openai_review.by("test"),
            "status": "extracted", "producer": "EvoLab extraction", "species": finding.get("species", "mouse"), "findings": [{**FINDING, **finding}]}


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_numeric_receipts_exclude_analyte_names_and_bibliographic_details(self):
        misleading = ["Treatment changed HbA1c, IRS-1, GLUT4 and Sirt1.",
                      "NADPH-dependent oxidoreductase (Nox) 4 levels were controlled.",
                      "Antioxid. Redox Signal. 37, 229-245."]
        measurements = ["Forty-eight rats were included.", "At week 1, rats received 1.9 g/kg/day.",
                        "Twelve-week-old mice were assessed.", "Follow-up lasted 10–14 days.",
                        "The marker fell by 3.5 (p < 0.05).", "The odds ratio was estimated at 1.2 and fell to 0.9."]
        paper = {**RECORD, "title": "Regulation of GLUT4 in rodents", "abstract": [*misleading, *measurements]}
        passages = evidence._passages(paper["title"], " ".join(paper["abstract"]))
        expected_ids = [key for key, passage in passages.items() if passage in measurements]

        def send(method, url, payload, timeout):
            schema = payload["text"]["format"]["schema"]
            self.assertEqual(schema["properties"]["key_numbers"]["items"]["enum"], expected_ids)
            return fake({**OUTPUT, "n": 48, "key_numbers": expected_ids, "findings": []})(method, url, payload, timeout)

        row = evidence.extract_record(paper, send)
        self.assertTrue(evidence.usable(row), row.get("reason"))
        self.assertEqual(row["key_numbers"], measurements)
        evidence.save_record(self.folder, row)
        for passage in misleading:
            with self.subTest(passage=passage), self.assertRaisesRegex(ValueError, "must contain its reported value"):
                evidence.correct(self.folder, paper["pmid"], {"key_numbers": [passage]})

    def test_schema_validation_and_model_fallback(self):
        row = evidence.extract_record(RECORD, fake(OUTPUT))
        self.assertEqual(row["n"], 24)
        self.assertEqual(row["status"], "extracted")
        self.assertEqual(row["by"], evidence.openai_review.by("test"))
        def offline(*args):
            raise OSError("model unavailable")
        bad_values = [{"model": "weekly for 6 weeks"},
                      {"key_numbers": ["24 rabbits"]}, {"species": "ammalian"}, {"confidence": 1},
                      {"findings": [{**FINDING, "direction": "protective"}]},
                      {"findings": [{**FINDING, "quote": "mass tripled"}]},
                      {"findings": [{**FINDING, "endpoint": ""}]}, {"pmid": "99"}]
        for send in [offline, fake(None), *(fake({**OUTPUT, **changes}) for changes in bad_values)]:
            with self.subTest(send=send):
                result = evidence.extract_record(RECORD, send)
                self.assertEqual((result["status"], result["by"]), ("needs attention", "unverified"))
                self.assertFalse(evidence.usable(result))
        empty = evidence.extract_record({**RECORD, "abstract": []}, lambda *args: self.fail("Missing abstract sent to model"))
        self.assertEqual(empty["status"], "needs attention")

    def test_source_ids_repair_once_and_keep_verbatim_words(self):
        source = {**RECORD, "abstract": ["Twelve-week-old mice were examined. Activity fell."]}
        template = {**OUTPUT, "age": "12 weeks", "n": None, "key_numbers": [2],
                    "findings": [{**FINDING, "endpoint": "activity", "direction": "decrease", "quote": 3}]}
        prompts = []
        def repair(method, url, body, timeout):
            prompts.append(body["input"])
            values = template if len(prompts) == 2 else {**template, "key_numbers": [3]}
            return fake(values)(method, url, body, timeout)
        result = evidence.extract_record(source, repair)
        self.assertEqual(result["status"], "extracted", result.get("reason"))
        self.assertEqual(len(prompts), 2)
        self.assertIn("first extraction failed validation", prompts[1])
        self.assertEqual(result["key_numbers"], ["Twelve-week-old mice were examined."])
        self.assertEqual(result["findings"][0]["quote"], "Activity fell.")
        result = evidence.extract_record(source, fake({**template, "key_numbers": [999]}))
        self.assertEqual(result["status"], "needs attention")

    def test_sample_size_from_real_abstract_populations(self):
        fixtures = json.loads((Path(__file__).parent / "fixtures" / "know-sample-size-pubmed.json").read_text())
        for fixture in fixtures:
            with self.subTest(pmid=fixture["pmid"]):
                record = {**RECORD, **fixture, "abstract": fixture["abstract_excerpts"]}
                source = " ".join(record["abstract"])
                value = {**OUTPUT, "species":"human", "n":fixture["included_n"], "key_numbers":[], "findings":[]}
                row = evidence.extract_record(record, fake(value))
                self.assertEqual(row["n"], fixture["included_n"], row.get("reason"))
                self.assertTrue(row["n_context"])
                for other in fixture["other_counts"]:
                    self.assertFalse(evidence._reported_n(source, other))
                inputs = []
                def correct_population(method, url, body, timeout):
                    inputs.append(body["input"])
                    proposed = fixture["other_counts"][0] if len(inputs) == 1 else fixture["included_n"]
                    return fake({**value, "n":proposed})(method, url, body, timeout)
                row = evidence.extract_record(record, correct_population)
                self.assertEqual(row["n"], fixture["included_n"])
                self.assertEqual(len(inputs), 2)
                self.assertIn(str(fixture["other_counts"][0]) + " is not identifiable", inputs[1])
        for separator in (" ", "\u2009", "\u202f", "\u00a0"):
            self.assertTrue(evidence._reported_n("25" + separator + "354 patients", 25354))
            self.assertFalse(evidence._reported_n("25" + separator + "354 patients", 354))
        for phrase in ("were included", "were analysed", "were analyzed", "were enrolled"):
            self.assertTrue(evidence._reported_n("A total of 218 " + phrase, 218))
        self.assertTrue(evidence._reported_n("a total of 5845 patients", 5845))

    def test_unconfirmed_n_preserves_validated_fields_and_repair_is_informed(self):
        for guess in (23, -1, True):
            with self.subTest(guess=guess):
                inputs = []
                def reply(method, url, body, timeout):
                    inputs.append(body["input"])
                    return fake({**OUTPUT, "n":guess})(method, url, body, timeout)
                row = evidence.extract_record(RECORD, reply)
                self.assertEqual(len(inputs), 2)
                self.assertIn('"validation_error":"n:', inputs[1])
                self.assertIn('"rejected_draft":', inputs[1])
                self.assertIn('"n":' + json.dumps(guess), inputs[1])
                self.assertEqual((row["status"], row["n"], row["n_context"]), ("extracted", "not verified", ""))
                self.assertEqual(row["findings"], [FINDING])
                self.assertEqual(row["key_numbers"], ["The experiment included 24 mice."])
        evidence.save_record(self.folder, row)
        self.assertEqual(evidence.correct(self.folder, row["pmid"], {"confidence":"high"})["n"], "not verified")
        self.assertEqual(evidence.correct(self.folder, row["pmid"], {"n":24})["n"], 24)
        bad = evidence.extract_record(RECORD, fake({**OUTPUT, "n":23, "model":"500 doses"}))
        self.assertFalse(evidence.usable(bad))
        responses = iter(({**OUTPUT, "n":23}, {**OUTPUT, "n":23, "model":"500 doses"}))
        preserved = evidence.extract_record(RECORD, lambda *args: fake(next(responses))(*args))
        self.assertEqual((preserved["n"], preserved["model"], preserved["findings"]), ("not verified", "", [FINDING]))
        for error in (OSError("offline"), evidence.ai_gateway.ProviderUnavailable(503),
                      evidence.ai_gateway.GatewayRefused("daily_cap", evidence.ai_gateway.DAILY_MESSAGE)):
            attempts = []
            def interrupted(*args):
                attempts.append(1)
                if len(attempts) == 2:
                    raise error
                return fake({**OUTPUT, "n":23})(*args)
            with self.subTest(error=type(error).__name__):
                saved = evidence.extract_record(RECORD, interrupted)
                self.assertEqual(len(attempts), 2)
                self.assertEqual((saved["status"], saved["n"], saved["findings"]), ("extracted", "not verified", [FINDING]))
                self.assertEqual(saved["extraction_scope"], "run")
                self.assertTrue(saved["extraction_notice"])
                if isinstance(error, evidence.ai_gateway.GatewayRefused):
                    self.assertEqual(saved["ai_refusal"], "daily_cap")
        absent = evidence.extract_record({**RECORD, "abstract":["Study population was unspecified."]},
                                         fake({**OUTPUT, "n":None, "key_numbers":[], "findings":[]}))
        self.assertTrue(evidence.usable(absent))
        self.assertIsNone(absent["n"])

    def test_repair_reports_the_semantic_field_and_screens_rejected_text_before_progress(self):
        inputs = []
        wrong = {**OUTPUT, "findings":[{**FINDING, "endpoint":"activity at 90 weeks"}]}
        def repair(method, url, body, timeout):
            inputs.append(body["input"])
            return fake(wrong if len(inputs) == 1 else OUTPUT)(method, url, body, timeout)
        self.assertTrue(evidence.usable(evidence.extract_record(RECORD, repair)))
        self.assertIn("findings[0].endpoint: a number in this field does not appear", inputs[1])
        self.assertIn('"endpoint":"activity at 90 weeks"', inputs[1])
        with_secret = {**OUTPUT, "n":23, "model":"contact@example.com"}
        prompts, progress = [], []
        def fresh(method, url, body, timeout):
            prompts.append(body["input"])
            return fake(with_secret if len(prompts) == 1 else OUTPUT)(method, url, body, timeout)
        repaired = evidence.extract_record(RECORD, fresh, on_retry=progress.append)
        self.assertTrue(evidence.usable(repaired))
        self.assertEqual(len(prompts), 2)
        self.assertNotIn("rejected_draft", prompts[1])
        self.assertNotIn("contact@example.com", str((repaired, prompts, progress)))
        failed = evidence.extract_record(RECORD, fake(with_secret))
        self.assertFalse(evidence.usable(failed))
        self.assertEqual(failed["model"], "")
        self.assertNotIn("contact@example.com", str(failed))

    def test_malformed_json_repairs_only_from_source_and_decoder_position(self):
        cases = ['{"n":\n?}', '{"model":"contact@example.com",\n}',
                 r'{"model":"contact\u0040example.com",}', r'{"patient\u005frows":[],}']
        for raw in cases:
            prompts, messages = [], []
            def reply(method, url, body, timeout):
                prompts.append(body["input"])
                response = fake(OUTPUT)(method, url, body, timeout)
                if len(prompts) == 1:
                    response["output"][0]["content"][0]["text"] = raw
                return response
            with self.subTest(raw=raw):
                row = evidence.extract_record(RECORD, reply, on_retry=messages.append)
                self.assertEqual(row["status"], "extracted")
                self.assertEqual(len(messages), 1)
                self.assertIn("invalid JSON at line ", messages[0])
                self.assertIn(messages[0], prompts[1])
                self.assertIn(RECORD["title"], prompts[1])
                self.assertNotIn("rejected_draft", prompts[1])
                self.assertNotIn(raw, str((row, messages, prompts)))
                self.assertNotIn("contact@example.com", str((row, messages, prompts)))

    def test_partial_findings_survive_failed_repair_and_a_later_unavailable_provider(self):
        other = {**FINDING, "endpoint":"body mass"}
        wrong = {**FINDING, "quote":999}
        drafts = iter(({**OUTPUT, "findings":[FINDING, wrong]}, {**OUTPUT, "findings":[other, wrong]}))
        row = evidence.extract_record(RECORD, lambda *args: fake(next(drafts))(*args))
        self.assertEqual(row["status"], "needs attention")
        self.assertFalse(evidence.usable(row))
        self.assertEqual(row["findings"], [FINDING, other])
        self.assertIn("Hippo kept the fields", row["reason"])
        self.assertNotIn("extraction_scope", row)
        self.assertEqual(evidence.eligible_publications([row]), {})
        evidence.save_record(self.folder, row)
        calls = []
        def unavailable(*args):
            calls.append(1)
            raise evidence.ai_gateway.ProviderUnavailable(503)
        failed = evidence.extract_record(RECORD, unavailable)
        self.assertEqual((len(calls), failed["extraction_scope"]), (1, "run"))
        self.assertIn("503", failed["reason"])
        saved = evidence.save_record(self.folder, failed)
        self.assertEqual(saved["findings"], row["findings"])
        self.assertEqual(saved["extraction_scope"], "run")
        fresh = evidence.save_record(self.folder, {**failed, "digest":"changed"})
        self.assertEqual(fresh["findings"], [])

    def test_repair_that_empties_previously_cited_findings_stays_for_review(self):
        initial = {**OUTPUT, "findings": [FINDING, {**FINDING, "quote": 999}]}
        empty = {**OUTPUT, "findings": []}
        replies = iter((initial, empty))
        row = evidence.extract_record(RECORD, lambda *args: fake(next(replies))(*args))
        self.assertFalse(evidence.usable(row))
        self.assertEqual(row["findings"], [FINDING])
        self.assertIn("omitted previously checked fields: findings", row["reason"])
        evidence.save_record(self.folder, row)
        still_partial = evidence.save_record(self.folder, evidence.extract_record(RECORD, fake(empty)))
        self.assertFalse(evidence.usable(still_partial))
        self.assertEqual(still_partial["findings"], [FINDING])
        complete = evidence.save_record(self.folder, evidence.extract_record(RECORD, fake(OUTPUT)))
        self.assertTrue(evidence.usable(complete))
        self.assertNotIn("partial_fields", complete)

    def test_repair_and_resume_keep_omitted_entries_even_when_new_ones_are_supplied(self):
        source = {**RECORD, "abstract": ["The experiment included 24 mice. Mass increased. Speed fell. Pressure rose after 12 days."]}
        mass = {**FINDING, "quote": 3}
        speed = {**FINDING, "endpoint": "speed", "direction": "decrease", "quote": 4}
        pressure = {**FINDING, "endpoint": "pressure", "quote": 5}
        initial = {**OUTPUT, "key_numbers": [2, 5], "findings": [mass, speed, {**pressure, "quote": 999}]}
        full = {**OUTPUT, "key_numbers": [2, 5], "findings": [mass, speed, pressure]}
        for guess in (24, 23):
            with self.subTest(repair_n=guess):
                record = {**source, "pmid": str(guess)}
                subset = {**OUTPUT, "n": guess, "key_numbers": [2], "findings": [mass, pressure]}
                replies = iter((initial, subset))
                repaired = evidence.extract_record(record, lambda *args: fake(next(replies))(*args))
                evidence.save_record(self.folder, repaired)
                resumed = evidence.save_record(self.folder, evidence.extract_record(record, fake(subset)))
                for row in (repaired, resumed):
                    self.assertFalse(evidence.usable(row))
                    self.assertIn("omitted previously checked fields", row["reason"])
                    self.assertEqual({f["endpoint"] for f in row["findings"]}, {"mass", "speed", "pressure"})
                    self.assertEqual(row["key_numbers"], ["The experiment included 24 mice.", "Pressure rose after 12 days."])
                    self.assertEqual(row["n"], 24)
                restored = evidence.save_record(self.folder, evidence.extract_record(record, fake(full)))
                self.assertTrue(evidence.usable(restored))

    def test_conflicting_directions_on_repair_are_held_for_review(self):
        initial = {**OUTPUT, "findings": [FINDING, {**FINDING, "quote":999}]}
        reversed_finding = {**FINDING, "direction": "decrease"}
        replies = iter((initial, {**OUTPUT, "findings": [reversed_finding]}))
        repaired = evidence.extract_record(RECORD, lambda *args: fake(next(replies))(*args))
        self.assertFalse(evidence.usable(repaired))
        self.assertIn("different directions for the same comparison", repaired["reason"])
        self.assertEqual(repaired["findings"], [{**FINDING, "direction": "unclear"}])

    def test_sglt2_39284334_keeps_verified_results_when_a_summary_uses_an_unnamed_endpoint(self):
        # Short excerpts from the two result contexts in the saved live PubMed record.
        outcomes = ("Clinical outcomes of interest included three-point major adverse cardiovascular events "
                    "(non-fatal acute myocardial infarction, non-fatal stroke, and fatal cardiovascular disease), "
                    "all-cause mortality, hospitalisation for heart failure, dialysis or renal transplant, severe "
                    "diabetic foot complications, retinopathy, hospitalisation for severe hyperglycaemia, and "
                    "hospitalisation for severe hypoglycaemia.")
        results = ("All clinical outcomes were comparable between users of GLP-1 receptor agonists and SGLT2 "
                   "inhibitors among each frailty subgroup, except for a higher risk of hospitalisation for severe "
                   "hyperglycaemia with GLP-1 receptor agonists than with SGLT2 inhibitors in the mild frailty "
                   "subgroup (subdistribution hazard ratio 1·25 [95% CI 1·13-1·38]; p<0·0001) and a higher risk "
                   "of dialysis or renal transplant with GLP-1 receptor agonists than with SGLT2 inhibitors in "
                   "the fit (2·43 [1·82-3·23]; p<0·0001), mild frailty (3·93 [3·03 -5·09]; p<0·0001), and moderate "
                   "or severe frailty (2·60 [2·03-3·31]; p<0·0001) subgroups.")
        source = {**RECORD, "pmid": "39284334", "title": "Effect of frailty on effectiveness and safety of GLP-1 "
                  "receptor agonists versus SGLT2 inhibitors in people with type 2 diabetes in Taiwan",
                  "abstract": [outcomes, results]}
        comparison = {**FINDING, "species": "human", "intervention": "GLP-1 receptor agonist",
                      "comparator": "SGLT2 inhibitor", "time_point": "", "quote": 3}
        draft = {**OUTPUT, "species": "human", "n": None, "key_numbers": [3], "findings": [
            {**comparison, "endpoint": "hospitalization for severe hyperglycemia", "direction": "increase"},
            {**comparison, "endpoint": "hospitalization for heart failure", "direction": "no clear difference"},
        ]}
        retries = []
        row = evidence.extract_record(source, fake(draft), on_retry=retries.append)
        self.assertTrue(evidence.usable(row), row.get("reason"))
        self.assertEqual(retries, [])
        self.assertEqual(row["key_numbers"], [results])
        self.assertEqual([item["direction"] for item in row["findings"]], ["increase", "unclear"])
        self.assertEqual([item["quote"] for item in row["findings"]], [results, results])
        rejected = "findings[1].quote: choose a passage naming the measured endpoint."
        evidence.save_record(self.folder, {**row, "status": "needs attention", "by": "unverified",
                                          "key_numbers": [outcomes], "reason": rejected,
                                          "extraction_validation": 3, "partial_fields": ["key_numbers"]})
        resumed = evidence.save_record(self.folder, row)
        self.assertTrue(evidence.usable(resumed), resumed.get("reason"))
        self.assertEqual(resumed["previous_incomplete"]["reason"], rejected)

    def test_doxorubicin_42977987_keeps_the_dose_and_named_result_when_a_quote_is_ambiguous(self):
        dose = ("Twelve-week-old tumor-free male C57BL/6 N mice were administered 3 doses of DOX "
                "(8 mg/kg/week) or vehicle in the presence/absence of CSS for 26 days.")
        results = ("However, the combination of CSS and DOX led to both systolic and diastolic dysfunction "
                   "and increased mortality.")
        source = {**RECORD, "pmid": "42977987", "title": "Psychosocial stress exacerbates doxorubicin-induced "
                  "cardiotoxicity in adult C57BL/6N mice.", "abstract": [dose, results]}
        comparison = {**FINDING, "intervention": "DOX (8 mg/kg/week) + CSS",
                      "comparator": "DOX alone", "time_point": "", "quote": 3}
        draft = {**OUTPUT, "n": None, "key_numbers": [2], "findings": [
            {**comparison, "endpoint": "deaths"},
            {**comparison, "endpoint": "echocardiographic dysfunction"},
        ]}
        retries = []
        row = evidence.extract_record(source, fake(draft), on_retry=retries.append)
        self.assertTrue(evidence.usable(row), row.get("reason"))
        self.assertEqual(retries, [])
        self.assertEqual(row["key_numbers"], [dose])
        self.assertEqual([item["direction"] for item in row["findings"]], ["increase", "unclear"])
        self.assertEqual([item["quote"] for item in row["findings"]], [results, results])

    def test_finding_quote_keeps_defined_abbreviations_and_adjacent_results(self):
        cases = (
            ("Reactive oxygen species (ROS) were measured.", "ROS levels fell by 5%.",
             "reactive oxygen species level", False),
            ("Walking distance was the primary outcome.", "It fell by 5%.", "gait distance", True),
        )
        for context, result, endpoint, include_context in cases:
            with self.subTest(endpoint=endpoint):
                source = {**RECORD, "abstract": [context, result]}
                draft = {**OUTPUT, "n": None, "key_numbers": [3], "findings": [
                    {**FINDING, "endpoint": endpoint, "direction": "decrease", "quote": 3}]}
                row = evidence.extract_record(source, fake(draft))
                self.assertTrue(evidence.usable(row), row.get("reason"))
                self.assertEqual(row["findings"][0]["direction"], "decrease")
                self.assertEqual(row["findings"][0]["quote"], f"{context} {result}" if include_context else result)

    def test_unstated_cell_identity_does_not_block_a_source_checked_finding(self):
        dose = "Cell growth increased after exposure."
        record = {**RECORD, "abstract": [dose]}
        finding = {**FINDING, "species": "cells", "cell_system": "Lung epithelial cells",
                   "time_point": "", "endpoint": "cell growth", "quote": 2}
        calls = []

        def send(*args):
            calls.append(args)
            return fake({**OUTPUT, "species": "cells", "n": None, "key_numbers": [], "findings": [finding]})(*args)

        row = evidence.extract_record(record, send)
        self.assertTrue(evidence.usable(row))
        self.assertEqual(len(calls), 1)
        self.assertEqual(row["findings"], [{**finding, "cell_system": "", "quote": dose}])
        evidence.save_record(self.folder, row)
        with self.assertRaisesRegex(ValueError, "copy the passage exactly"):
            evidence.correct(self.folder, row["pmid"], {"findings": [{**finding, "quote": dose}]})

    def test_validated_resume_replaces_legacy_incomplete_extraction_and_keeps_audit_copy(self):
        complete = evidence.extract_record(RECORD, fake(OUTPUT))
        legacy = {**complete, "status": "needs attention", "by": "unverified",
                  "reason": "The old extraction was incomplete.", "partial_fields": ["findings", "key_numbers"],
                  "findings": [{**FINDING, "endpoint": "paraphrased mass"}], "key_numbers": ["GLUT4 expression"]}
        legacy.pop("extraction_validation")
        evidence.save_record(self.folder, legacy)

        def unavailable(*args):
            raise OSError("offline")

        failed = evidence.save_record(self.folder, evidence.extract_record(RECORD, unavailable))
        self.assertFalse(evidence.usable(failed))
        self.assertEqual(failed["findings"], legacy["findings"])
        self.assertNotIn("extraction_validation", failed)

        restored = evidence.save_record(self.folder, complete)
        self.assertTrue(evidence.usable(restored))
        self.assertEqual(restored["findings"], [FINDING])
        self.assertEqual(restored["key_numbers"], complete["key_numbers"])
        self.assertEqual(restored["previous_incomplete"]["fields"]["findings"], legacy["findings"])

    def test_correction_validates_cites_and_survives_worker(self):
        row = evidence.extract_record(RECORD, fake(OUTPUT))
        evidence.save_record(self.folder, row)
        for patch in [{"pmid": "other"}, {"by": "new author"}, {"n": 25}, {"key_numbers": ["24 people"]}]:
            with self.assertRaises(ValueError):
                evidence.correct(self.folder, row["pmid"], patch)
        with self.assertRaises(ValueError):
            evidence.correct(self.folder, "12", {"confidence": "high"})
        updated = evidence.correct(self.folder, row["pmid"], {"confidence": "high"})
        self.assertEqual((updated["status"], updated["by"], updated["confidence"]), ("checked", "checked by researcher", "high"))
        self.assertEqual(updated["original_by"], row["by"])
        evidence.correct(self.folder, row["pmid"], {"confidence": "medium"})
        evidence.save_record(self.folder, row)
        stored, = evidence.load_rows(self.folder)
        self.assertEqual(stored["by"], "checked by researcher")
        self.assertEqual(stored["original"]["confidence"], "medium")

    def test_distinct_papers_and_comparable_study_settings(self):
        a = example("11")
        a["findings"] *= 2
        b = example("12", endpoint="MASS", comparator="Vehicle")
        c = example("13", intervention="extract plus activity", endpoint="speed")
        d = example("14", time_point="two weeks", direction="decrease")
        e = example("15", species="rat", direction="decrease")
        data = [a, b, c, d, e]
        report = evidence.gap_map(data)
        self.assertEqual(report, evidence.gap_map(list(reversed(data))))
        self.assertEqual(report["established"][0]["pmids"], ["11", "12"])
        self.assertFalse(report["disagree"])
        columns = report["matrix"]["columns"]
        combo = next(r for r in report["matrix"]["rows"] if r["intervention"] == "extract plus activity")
        missing = combo["cells"][columns.index("mass")]
        self.assertEqual((missing["count"], missing["direction"], missing["pmids"]), (0, "empty", []))
        self.assertTrue(any(g["intervention"] == combo["intervention"] and g["endpoint"] == "mass" for g in report["untested"]))
        data.append(example("16", direction="decrease"))
        revised = evidence.gap_map(data)
        self.assertFalse(revised["established"])
        self.assertEqual(revised["disagree"][0]["increase"], ["11", "12"])
        self.assertEqual(revised["disagree"][0]["decrease"], ["16"])

    def test_bundled_outcomes_keep_source_and_do_not_vote_for_one_direction(self):
        for name in ("mass and speed", "mass, speed", "mass & speed", "AA/BB"):
            papers = [example(p, endpoint=name) for p in ("11", "12")]
            result = evidence.gap_map(papers)
            self.assertFalse(result["established"])
            self.assertEqual(result["matrix"]["rows"][0]["cells"][0]["direction"], "unclear")
            self.assertIn("bundled-endpoints", [f["code"] for f in result["reviewer"]])
            self.assertEqual(papers[0]["findings"][0]["direction"], "increase")
        evidence.save_record(self.folder, papers[0])
        row, = evidence.current_rows(self.folder, {"11": RECORD["digest"]})
        self.assertEqual(row["bundled_endpoints"], ["AA/BB"])
        self.assertFalse(evidence.bundled_endpoint("AA/BB ratio"))
        self.assertFalse(evidence.bundled_endpoint("speed (m/s)"))

    def test_hidden_or_uncertain_comparisons_and_nulls(self):
        unknowns = [example(p, comparator="") for p in ("11", "12")]
        self.assertFalse(evidence.gap_map(unknowns)["established"])
        no_diff = [example(p, direction="no clear difference") for p in ("11", "12")]
        self.assertFalse(evidence.gap_map(no_diff)["established"])
        unknowns[0]["by"] = "unverified"
        filtered = evidence.gap_map(unknowns, included_pmids={"11", "13"})
        self.assertFalse(filtered["matrix"]["rows"])
        self.assertIn("incomplete", [f["code"] for f in filtered["reviewer"]])

    def test_empty_pairing_requires_shared_measured_context(self):
        rows = [example("11", intervention="A"), example("12", intervention="B"),
                example("13", intervention="C", time_point="week six")]
        report = evidence.gap_map(rows)
        gaps = [g for g in report["untested"] if g.get("derived")]
        self.assertEqual([(g["intervention"], g["basis_pmids"]) for g in gaps], [("A + B", ["11", "12"])])
        rows.append(example("14", intervention="B plus A"))
        self.assertFalse([g for g in evidence.gap_map(rows)["untested"] if g.get("derived")])

    def test_reading_priorities_reference_saved_papers_and_both_timing_labels(self):
        def review_for(rows, time, endpoint, species="mouse"):
            matrix = evidence.gap_map(rows)["matrix"]
            row = next(r for r in matrix["rows"] if r["time_point"] == time and r["species"] == species and not r.get("derived"))
            return row["cells"][matrix["columns"].index(endpoint)]["review"]

        row = example("11", endpoint="width", time_point="day one")
        row["findings"].append({**FINDING, "endpoint": "mass", "time_point": "day two"})
        other = example("12", endpoint="velocity", species="rat", time_point="day two")
        rows = [row, other]
        lead = review_for(rows, "day one", "mass")
        self.assertEqual((lead["priority"], lead["related_pmids"]), ("check", ["11"]))
        self.assertIn("same publication", lead["reason"])
        self.assertTrue(lead["visit_alias"])
        self.assertNotIn("opportunity", lead)
        self.assertIn("day one", lead["steps"][0])
        self.assertIn("day two", lead["steps"][0])
        self.assertEqual(len(lead["steps"]), 3)
        report = evidence.gap_map(rows)
        self.assertFalse(any(g["endpoint"] == "mass" and g["time_point"] == "day one" for g in report["untested"]))
        matrix = report["matrix"]
        day_one = next(r for r in matrix["rows"] if r["time_point"] == "day one")
        review = day_one["cells"][matrix["columns"].index("mass")]["review"]
        # Simulate a checkmark saved under the old Explore classification.
        previous = review.pop("_plan_priority")
        review["priority"] = previous
        plans = opportunity_plan.attach(self.folder, matrix)
        old_id = review["plan_id"]
        opportunity_plan.set_step(self.folder, plans, {"plan_id": old_id, "step": 0, "checked": True})
        review.update(priority="check", _plan_priority=previous)
        opportunity_plan.attach(self.folder, matrix)
        self.assertEqual((review["plan_id"], review["completed"]), (old_id, [0]))
        self.assertEqual(review_for(rows, "day one", "width")["priority"], "reported")
        distant = review_for(rows, "day one", "velocity")
        self.assertEqual(distant["priority"], "defer")
        self.assertNotIn("12", distant["related_pmids"])
        row["confidence"] = "low"
        self.assertEqual(review_for(rows, "day one", "mass")["priority"], "check")

    def test_unclear_or_similarly_named_endpoints_need_verification(self):
        first = example("11", endpoint="cardiac function", time_point="day one")
        second = example("12", endpoint="cardiac function parameters", time_point="day two")
        third = example("13", endpoint="mass and length", time_point="day two")
        hidden = example("14", comparator="", endpoint="width", time_point="day one")
        matrix = evidence.gap_map([first, second, third, hidden])["matrix"]
        row = next(r for r in matrix["rows"] if r["time_point"] == "day one" and r["comparator"] == "vehicle")
        by_endpoint = dict(zip(matrix["columns"], row["cells"]))
        similar = by_endpoint["cardiac function parameters"]["review"]
        self.assertEqual((similar["priority"], similar["related_pmids"]), ("check", ["11"]))
        self.assertIn("similarly named", similar["reason"])
        self.assertEqual(by_endpoint["mass and length"]["review"]["priority"], "defer")
        unclear = next(r for r in matrix["rows"] if not r["comparator"])
        self.assertEqual(unclear["cells"][matrix["columns"].index("cardiac function")]["review"]["priority"], "check")

    def test_synthetic_combinations_offer_only_grounded_outcomes(self):
        rows = [example("11", intervention="A"), example("12", intervention="B"),
                example("13", intervention="A", endpoint="velocity")]
        matrix = evidence.gap_map(rows)["matrix"]
        combo = next(r for r in matrix["rows"] if r.get("derived"))
        cells = dict(zip(matrix["columns"], combo["cells"]))
        supported = cells["mass"]["review"]
        self.assertEqual((supported["priority"], supported["related_pmids"]), ("explore", ["11", "12"]))
        self.assertIn("each exposure separately", supported["opportunity"])
        self.assertEqual(cells["velocity"]["review"]["priority"], "unlinked")
        rows[1]["confidence"] = "low"
        matrix = evidence.gap_map(rows)["matrix"]
        combo = next(r for r in matrix["rows"] if r.get("derived"))
        self.assertEqual(combo["cells"][matrix["columns"].index("mass")]["review"]["priority"], "check")

    def test_related_records_and_cell_lines(self):
        row = evidence.extract_record({**RECORD, "types": ["Duplicate Publication"]}, fake(OUTPUT))
        a = example("12")
        report = evidence.gap_map([row, a])
        self.assertFalse(report["established"])
        self.assertIn("publication-status", [f["code"] for f in report["reviewer"]])
        a["findings"].append({**FINDING, "direction": "decrease"})
        self.assertFalse(evidence.gap_map([a, example("13")])["disagree"])
        cells = [example("11", species="cells", cell_system="line A"), example("12", species="cells", cell_system="line B")]
        self.assertFalse(evidence.gap_map(cells)["established"])
        cells[1]["findings"][0]["cell_system"] = "line A"
        self.assertEqual(evidence.gap_map(cells)["established"][0]["species"], "cells")

    def test_preprint_and_its_published_successor_count_once(self):
        original = {**RECORD, "types": ["Preprint"], "notices": [["UpdateIn", "12"]]}
        article = {**RECORD, "pmid": "12", "types": ["Journal Article"], "notices": [["UpdateOf", "11"]]}
        rows = [evidence.extract_record(r, fake(OUTPUT)) for r in (original, article)]
        report = evidence.gap_map(rows)
        self.assertFalse(report["established"])
        self.assertEqual(report["matrix"]["rows"][0]["cells"][0]["pmids"], ["12"])
        self.assertIn("updated-preprint", [f["code"] for f in report["reviewer"]])
        only_preprint = evidence.gap_map(rows, included_pmids={"11"})
        self.assertEqual(only_preprint["matrix"]["rows"][0]["cells"][0]["pmids"], ["11"])
        for row in rows:
            row["publication_updates"] = []
        self.assertEqual(evidence.gap_map(rows)["established"][0]["pmids"], ["11", "12"])

    def test_sample_sizes_remain_attached_to_source_context(self):
        row = evidence.extract_record(RECORD, fake(OUTPUT))
        self.assertIn("24 mice", row["n_context"])
        for misleading in ("3.24 mice", "-24 mice", "n = 24.5", "n=24,500"):
            with self.subTest(misleading=misleading):
                self.assertFalse(evidence._reported_n(misleading, 24))
        self.assertTrue(evidence._reported_n("n=24,500", 24500))

    def test_changed_digest_and_imported_provenance(self):
        row = evidence.extract_record(RECORD, fake(OUTPUT))
        evidence.save_record(self.folder, row)
        self.assertEqual(evidence.current_rows(self.folder, {"11": "revised"}), [])
        with self.assertRaises(ValueError):
            evidence.correct(self.folder, "11", {"confidence": "high"}, expected_digest="revised")
        evidence.save_record(self.folder, {**row, "by": "other workflow"})
        rows = evidence.current_rows(self.folder, {"11": RECORD["digest"]})
        self.assertEqual(rows[0]["by"], "unverified")
        self.assertFalse(evidence.gap_map(rows)["matrix"]["rows"])
        unsigned = {**row, "status": "checked", "by": "checked by researcher", "producer": ""}
        evidence.save_record(self.folder, unsigned)
        self.assertFalse(evidence.usable(unsigned))
        self.assertEqual(evidence.save_record(self.folder, row)["by"], row["by"])

    def test_mouse_to_human_requires_same_comparison(self):
        mouse, human = example("11"), example("12", species="human")
        geo = [{"id": "a", "organism": "Mus musculus"}, {"id": "b", "organism": "Homo sapiens"}]
        trials = [{"id": "NCT00000012"}]
        human_map = evidence.gap_map([mouse, human], trials, geo)["human"]
        self.assertEqual(human_map["pmids"], ["12"])
        comparison, = human_map["comparisons"]
        self.assertEqual((comparison["label"], comparison["mouse_pmids"], comparison["human_pmids"]),
                         ("matches the mouse finding", ["11"], ["12"]))
        self.assertEqual(human_map["geo"], [geo[1]])
        self.assertEqual(human_map["trials"], trials)
        for changed, expected in [({"direction": "decrease"}, "contradicts the mouse finding"),
                                  ({"direction": "unclear"}, "direction unclear or mixed"),
                                  ({"intervention": "placebo"}, "no human data for this comparison in this map")]:
            with self.subTest(changed=changed):
                comp, = evidence.gap_map([mouse, example("12", species="human", **changed)], trials, geo)["human"]["comparisons"]
                self.assertEqual(comp["label"], expected)

    def test_reviewer_rules_require_complete_metadata(self):
        data = [example(str(i)) for i in range(4)]
        data[0]["confidence"] = data[1]["confidence"] = "low"
        findings = lambda: {f["code"] for f in evidence.gap_map(data)["reviewer"]}
        self.assertEqual(findings(), {"few-papers", "one-lab", "one-species"})
        data[2]["confidence"] = "low"
        self.assertIn("low-confidence", findings())
        data.append(example("5", species="human"))
        data[4]["lab"] = ""
        self.assertEqual(findings(), {"low-confidence"})
        incomplete = evidence.gap_map(data, included_pmids={r["pmid"] for r in data} | {"6"})
        self.assertIn("incomplete", [f["code"] for f in incomplete["reviewer"]])
