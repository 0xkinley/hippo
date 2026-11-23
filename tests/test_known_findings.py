import tempfile
import unittest
from pathlib import Path

from evolab import known_findings, openai_review, virtual_mouse


def paper(pmid="17", **changes):
    return {"pmid": pmid, "title": "A published study", "digest": "digest-" + pmid,
            "producer": "EvoLab extraction", "status": "extracted", "by": openai_review.by("test-model"),
            "species": "mouse", "confidence": "high", "findings": [], **changes}


class KnownFindingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name) / "research" / "project"
        self.folder.mkdir(parents=True)
        self.project = {"question": "Does stress change treatment effects in mice?",
                        "question_structured": {"species":"mouse", "outcomes":"heart function"}}

    def test_observed_contrasts_share_a_reference_without_implying_an_interaction(self):
        rows = [paper()]
        base = {"pmid": "17", "record_type":"arms", "endpoint":"Ejection fraction", "species":"mouse",
                "exposure":"Treatment", "coexposure":"Stress", "comparator":"Vehicle", "unit":"%", "day":27,
                "dose_mg_kg":12, "cohort_id":"same study", "control_mean":70, "control_n":7, "control_sd":3,
                "treated_mean":57.1, "treated_n":6, "treated_sd":3, "locator":"Figure 2"}
        virtual_mouse.save_measurement(self.folder, rows, base)
        virtual_mouse.save_measurement(self.folder, rows, {**base, "locator":"Figure 3", "coexposure":"", "treated_mean":64.4})
        # This is never read by the publication summary.
        calibration = self.folder.parent.parent / "virtual-mouse" / "calibration.json"
        calibration.parent.mkdir()
        calibration.write_text("non-publication workspace calibration")
        summary = known_findings.summary(self.folder, rows, self.project, 2)
        self.assertEqual((summary["included_count"], summary["publication_count"]), (2, 1))
        finding, comparison = summary["finding"], summary["comparison"]
        self.assertEqual(finding["kind"], "published_measurement")
        self.assertEqual(finding["locator"], "Figure 2")
        self.assertEqual(finding["by"], "Researcher transcription")
        self.assertEqual(finding["comparator"], comparison["comparator"])
        self.assertAlmostEqual(finding["effect"], -12.9)
        self.assertAlmostEqual(comparison["effect"], -5.6)

        # A different reference mean, even in the same publication, is a separate comparison.
        virtual_mouse.save_measurement(self.folder, rows, {**base, "locator":"Figure 4", "coexposure":"", "control_mean":68})
        summary = known_findings.summary(self.folder, rows, self.project, 1)
        self.assertEqual(summary["comparison"]["locator"], "Figure 3")
        rows = [paper(digest="pubmed updated its record")]
        self.assertIsNone(known_findings.summary(self.folder, rows, self.project, 1)["finding"])

    def test_extracted_findings_keep_attribution_and_exclude_retracted_records(self):
        finding = {"direction":"decrease", "endpoint":"Body mass", "intervention":"Treatment", "comparator":"Vehicle",
                   "species":"mouse", "time_point":"Day 7", "quote":"Body mass decreased."}
        rows = [paper("1", findings=[finding], publication_types=["Retracted Publication"]), paper("2", findings=[finding])]
        summary = known_findings.summary(self.folder, rows, self.project, 2)
        self.assertEqual(summary["publication_count"], 1)
        self.assertEqual(summary["finding"]["pmid"], "2")
        self.assertEqual(summary["finding"]["kind"], "abstract_finding")
        self.assertEqual(summary["finding"]["by"], openai_review.by("test-model"))
        self.assertEqual(summary["finding"]["quote"], finding["quote"])
