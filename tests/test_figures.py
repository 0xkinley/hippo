import struct
import unittest
from xml.etree import ElementTree

from evolab import figures


SVG = {"svg": "http://www.w3.org/2000/svg"}


def endpoint(name, assay, unit, analysis_unit, visits):
    groups = ["Vehicle", "Treated"]
    points = []
    summaries = []
    for visit_index, visit in enumerate(visits):
        for group_index, group in enumerate(groups):
            mean = 4.0 + group_index + visit_index
            points.extend({"group": group, "animal_id": f"{group}-{index}", "time_point": visit,
                           "value": value}
                          for index, value in enumerate([mean - .25, mean + .25]))
            summaries.append({"group": group, "time_point": visit, "n": 2, "mean": mean,
                              "sd": .3535533905932738, "median": mean, "q1": mean - .125, "q3": mean + .125})
    return {"outcome": name, "assay": assay, "assessment_time": visits[-1], "plot_unit": unit,
            "analysis_unit": analysis_unit, "plot_points": points, "group_summaries": summaries,
            "tests": [{"label": "Treated versus Vehicle", "test": "Welch's t-test",
                       "p": .012345678901, "p_adjusted": .024691357802, "role": "primary"},
                      {"label": "Sensitivity comparison", "test": "Mann–Whitney",
                       "p": .025, "role": "sensitivity"}]}


class LabFiguresTests(unittest.TestCase):
    def setUp(self):
        self.analysis = {"data_kind": "simulated", "groups": ["Vehicle", "Treated"],
                         "time_points": ["Baseline", "Day 7", "Day 28"],
                         "outcomes": [
                             endpoint("Heart function", "continuous", "EF (%)", "EF (%)", ["Baseline", "Day 7", "Day 28"]),
                             endpoint("Marker transcript", "qpcr", "Fold change", "ΔCt", ["Day 28"]),
                         ]}

    def test_edits_use_real_svg_text_and_exports_contain_matching_panels_and_labels(self):
        files = figures.render(self.analysis, ["Marker transcript", "Heart function"], annotate=True)
        self.assertEqual(set(files), {"svg", "png", "pdf", "legend"})
        svg = ElementTree.fromstring(files["svg"])
        panels = [node for node in svg.findall(".//svg:g", SVG)
                  if node.get("id", "").startswith("panel-")]
        self.assertEqual([node.get("id") for node in panels], ["panel-A", "panel-B"])
        text = [[part.text for part in panel.findall(".//svg:text", SVG)] for panel in panels]
        self.assertIn("A   Marker transcript", text[0])
        self.assertIn("B   Heart function", text[1])
        self.assertIn("Day 7", text[1])
        self.assertIn("Adjusted p = 0.024691357802", text[0])
        self.assertNotIn("p = 0.025", text[0])
        self.assertIn("SIMULATED – virtual mouse", files["svg"].decode())
        for color in ("#0072b2", "#e69f00"):
            self.assertIn(color, ElementTree.tostring(panels[0]).decode().casefold())
            self.assertIn(color, ElementTree.tostring(panels[1]).decode().casefold())
        png = files["png"]
        self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
        # pHYs stores pixels per metre for a PNG. 11811 is 300 pixels per inch.
        offset = png.index(b"pHYs")
        self.assertEqual(struct.unpack(">IIB", png[offset + 4:offset + 13]), (11811, 11811, 1))
        self.assertIn(b"SIMULATED", png)
        self.assertTrue(files["pdf"].startswith(b"%PDF-"))
        legend = files["legend"].decode()
        self.assertIn("SIMULATED – virtual mouse", legend)
        self.assertIn("mean ± SD", legend)
        self.assertIn("Vehicle (n = 2), Treated (n = 2)", legend)
        self.assertIn("Tests used ΔCt.", legend)
        self.assertIn("Welch's t-test", legend)
        self.assertIn("p = 0.012345678901, adjusted p = 0.024691357802", legend)
        self.assertIn("Sensitivity comparison (Mann–Whitney), p = 0.025", legend)

    def test_synthetic_export_uses_its_source_stamp_and_locked_summary_type(self):
        self.analysis["data_kind"] = "synthetic"
        self.analysis["outcomes"][1]["summary_statistic"] = "median_iqr"
        files = figures.render(self.analysis, ["Marker transcript"])
        legend = files["legend"].decode()
        self.assertIn("SYNTHETIC – practice data", legend)
        self.assertIn("median with interquartile range", legend)
        self.assertNotIn("Bars show the group mean", legend)
        self.assertNotIn("Adjusted p", files["svg"].decode())
        self.assertIn("SYNTHETIC – practice data", files["svg"].decode())

    def test_selection_needs_distinct_analysis_outcomes(self):
        for choice in ([], ["Heart function", "Heart function"], ["A missing outcome"], "Heart function"):
            with self.subTest(choice=choice), self.assertRaisesRegex(ValueError, "one to four distinct outcomes"):
                figures.render(self.analysis, choice)
        self.analysis["data_kind"] = "unknown"
        with self.assertRaisesRegex(ValueError, "recognised data source"):
            figures.render(self.analysis)
