"""Offline experimental eligibility screening tests."""

from copy import deepcopy
from unittest import TestCase

from scripts import eval_know_screening as evaluation


def paper(number):
    return {"pmid": str(number), "title": f"Study {number}", "abstract": [f"Study {number} recorded recovery."],
            "types": ["Journal Article"], "digest": f"source-{number}"}


def case(count):
    return {"id": "clinical", "question": "Does treatment change recovery?", "criteria": "Original studies.",
            "species": "", "concepts": {"exposure": "treatment", "outcomes": "recovery"},
            "papers": [paper(number) for number in range(1, count + 1)]}


def response(record, *, status="included", quote=None):
    return {"id": record["id"], "status": status, "reason": "The trial measured recovery.",
            "design": "randomized trial", "population": "human",
            "quote": record["abstract"] if quote is None else quote}


def checkpoint(state):
    return None


class ScreeningExperimentTests(TestCase):
    def test_batch_uses_only_masked_paper_fields_and_handles_out_of_order_responses(self):
        source = case(3)
        parts, schema, _, aliases = evaluation.batch_packet(source, source["papers"], "first")
        public = [part["data"] for part in parts[1:]]
        self.assertEqual(schema["properties"]["decisions"]["minItems"], 3)
        self.assertEqual(schema["properties"]["decisions"]["maxItems"], 3)
        self.assertEqual(set(public[0]), {"id", "title", "abstract", "types"})
        self.assertNotIn("source-1", repr(parts))
        raw = {"decisions": [response(row) for row in reversed(public)]}
        results = evaluation.validate_batch(raw, aliases)
        self.assertEqual(list(results), ["1", "2", "3"])
        self.assertTrue(all(row["source_quote_valid"] for row in results.values()))

    def test_invalid_batch_membership_cannot_cross_contaminate_sources(self):
        source = case(2)
        parts, _, _, aliases = evaluation.batch_packet(source, source["papers"], "first")
        rows = [response(part["data"]) for part in parts[1:]]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            evaluation.validate_batch({"decisions": [rows[0], rows[0]]}, aliases)
        with self.assertRaisesRegex(ValueError, "one decision"):
            evaluation.validate_batch({"decisions": rows[:1]}, aliases)
        ungrounded = {**rows[0], "quote": rows[1]["quote"]}
        self.assertFalse(evaluation.validate_batch({"decisions": [ungrounded, rows[1]]}, aliases)["1"][
            "source_quote_valid"])

    def test_single_batch_arms_process_identical_papers_with_requested_sizes(self):
        cases = [case(11)]
        for arm, expected in (("B", [3, 3, 3, 2]), ("C", [5, 5, 1]), ("D", [10, 1])):
            with self.subTest(arm=arm):
                sizes = []

                def ask(parts, schema, **options):
                    sizes.append(len(parts) - 1)
                    return {"decisions": [response(part["data"]) for part in parts[1:]]}, "fixture"

                observed = evaluation.collect_arm(cases, arm, ask, {}, checkpoint)
                self.assertEqual(list(observed["decisions"]["clinical"]), [str(n) for n in range(1, 12)])
                self.assertEqual(sizes, expected)

    def test_resume_reuses_completed_batches_and_rejects_changed_cohort(self):
        cases = [case(6)]
        calls = []
        snapshots = []
        state = {}

        def failing_ask(parts, schema, **options):
            calls.append(parts[1]["data"]["title"])
            if len(calls) == 2:
                raise OSError("temporary")
            return {"decisions": [response(part["data"]) for part in parts[1:]]}, "fixture"

        with self.assertRaises(OSError):
            evaluation.collect_arm(cases, "B", failing_ask, state, lambda data: snapshots.append(deepcopy(data)))
        self.assertEqual(len(snapshots), 1)
        observed = evaluation.collect_arm(cases, "B", failing_ask, snapshots[0], checkpoint)
        self.assertEqual(calls, ["Study 1", "Study 4", "Study 4"])
        self.assertEqual(observed["requests"], 2)
        revised = deepcopy(cases)
        revised[0]["papers"][1]["digest"] = "new digest"
        with self.assertRaisesRegex(ValueError, "different frozen cohort"):
            evaluation.collect_arm(revised, "B", failing_ask, snapshots[0], checkpoint)

    def test_batched_dual_uses_two_independent_readers_then_adjudicates_disagreements(self):
        cases = [case(3)]
        requests = []

        def ask(parts, schema, send=None, **options):
            requests.append(parts)
            if "decisions" in schema["properties"]:
                second = "Independently check" in options["instructions"]
                rows = [response(part["data"]) for part in parts[1:]]
                if second:
                    rows[1]["status"] = "excluded"
                return {"decisions": rows}, "fixture"
            self.assertEqual(options["model_tier"], "strong")
            self.assertEqual([row["status"] for row in parts[-1]["data"]["independent_assessments"]],
                             ["included", "excluded"])
            return {"status": "uncertain", "reason": "The abstract is ambiguous.", "design": "other",
                    "population": "human"}, "fixture"

        result = evaluation.collect_arm(cases, "F", ask, {}, checkpoint)
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(len(requests), 3)
        self.assertEqual(result["decisions"]["clinical"]["2"]["status"], "uncertain")

    def test_exploratory_arm_verifies_exclusions_and_unsupported_inclusions(self):
        cases = [case(3)]
        checks = []

        def ask(parts, schema, **options):
            row = parts[1]["data"]
            checks.append(row["title"])
            # The first paper has a grounded inclusion, the second is excluded,
            # and the third has a source quote that cannot be verified.
            status = "excluded" if row["title"] == "Study 2" else "included"
            quote = "foreign quote" if row["title"] == "Study 3" else None
            return {"decisions": [response(row, status=status, quote=quote)]}, "fixture"

        result = evaluation.collect_arm(cases, "E", ask, {}, checkpoint)
        self.assertEqual(checks, ["Study 1", "Study 2", "Study 3", "Study 2", "Study 3"])
        self.assertEqual(result["requests"], 5)

    def test_scoring_counts_false_decisions_and_uncertainty_on_common_ground_truth(self):
        cases = [case(4)]
        expected = ["included", "excluded", "uncertain", "included"]
        measured = ["excluded", "included", "uncertain", "included"]
        references = [{"case_id": "clinical", "pmid": row["pmid"], "digest": row["digest"],
                       "status": label, "reviewer": "independent fixture reviewer"}
                      for row, label in zip(cases[0]["papers"], expected, strict=True)]
        decisions = {row["pmid"]: {"status": label, "quote": row["abstract"][0]}
                     for row, label in zip(cases[0]["papers"], measured, strict=True)}
        observations = [{"arm": arm, "cohort_sha256": evaluation._digest(cases), "requests": 5,
                         "decisions": {"clinical": deepcopy(decisions)}} for arm in evaluation.ARMS]
        grounding = [{"arm": arm, **{key: references[0][key] for key in ("case_id", "pmid", "digest", "reviewer")},
                      "supported": arm != "A"} for arm in evaluation.ARMS]
        results = evaluation._accuracy(observations, references, cases, grounding)
        arm = results["arms"]["A"]
        self.assertEqual((arm["eligibility_accuracy"], arm["false_exclusions"], arm["false_inclusions"]), (.5, 1, 1))
        self.assertEqual((arm["correct_uncertain"], arm["verbatim_quotes"], arm["independently_supported_reasons"]),
                         (1, 4, 0))
        self.assertEqual(results["arms"]["B"]["independently_supported_reasons"], 1)
        observations[0]["decisions"]["clinical"].pop("4")
        with self.assertRaisesRegex(ValueError, "same frozen papers"):
            evaluation._accuracy(observations, references, cases)
