import csv
import io
import tempfile
import unittest
from collections import Counter
from xml.etree import ElementTree
from zipfile import ZipFile

from openpyxl import load_workbook

from evolab import lab_data, run_kit_artifacts
from evolab.storage import Store
from ai_identity_scan import scan
from lab_demo import BLOT, GROUPS, OUTCOME, PCR, prepare


def csv_rows(data):
    return list(csv.reader(io.StringIO(data.decode("utf-8"))))


def document_text(data):
    with ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
    return "\n".join(root.itertext())


class RunKitArtifactTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        _, self.version = prepare(Store(directory.name), n=3, summary_statistics={OUTCOME: "median_iqr"})
        self.options = {"kit_id": "0123456789abcdef", "seed": 21, "start_date": "2026-11-24"}

    def build(self, step):
        summary, files = run_kit_artifacts.build(step, self.version, **self.options)
        for filename, content in files.items():
            scan(self, filename, content)
        return summary, files

    def test_seed_reproduces_balanced_allocation_and_blinds_recording_file(self):
        _, first = self.build("randomise")
        self.assertEqual(first, self.build("randomise")[1])
        blinded = csv_rows(first["blinded-allocation.csv"])
        key = csv_rows(first["restricted-allocation-key.csv"])
        self.assertEqual(blinded[1:], [row[:2] for row in key[1:]])
        self.assertEqual(Counter(row[2] for row in key[1:]), Counter(dict.fromkeys(GROUPS, 3)))
        self.assertNotIn("allocation_seed", blinded[0])
        self.assertEqual(key[0][-1], "allocation_seed")
        self.assertEqual({row[-1] for row in key[1:]}, {str(self.options["seed"])})
        self.assertEqual(len({row[0] for row in blinded[1:]}), 12)
        self.assertEqual(len({row[1] for row in blinded[1:]}), 4)
        for name in GROUPS:
            self.assertNotIn(name.encode(), first["blinded-allocation.csv"])
        self.options["seed"] += 1
        self.assertNotEqual(first, self.build("randomise")[1])

    def test_allocation_failures_explain_missing_or_grouped_inputs(self):
        design = self.version["design"]
        design["experimental_unit"] = "Cage"
        with self.assertRaisesRegex(ValueError, "locked blocks, strata, pairs or experimental units"):
            self.build("randomise")
        design["experimental_unit"] = "Animal"
        design["strategy"] = "replication"
        with self.assertRaisesRegex(ValueError, "allocation roster"):
            self.build("randomise")
        design["strategy"] = "factorial"
        design["n_per_group"] = None
        with self.assertRaisesRegex(ValueError, "planned sample size"):
            self.build("randomise")
        result, files = self.build("templates")
        self.assertTrue(result["notes"])
        blank_csv = next(data for name, data in files.items() if name.endswith("-qpcr.csv"))
        self.assertEqual(len(csv_rows(blank_csv)), 1)

    def test_allocation_requires_an_affirmative_simple_locked_procedure(self):
        design = self.version["design"]
        for wording in (
            "Simple randomization.",
            "   BALANCED RANDOM  ALLOCATION ",
            "Use a computer-generated allocation sequence before exposure.",
        ):
            with self.subTest(allowed=wording):
                design["randomisation"] = wording
                self.assertEqual(len(run_kit_artifacts.allocations(self.version, self.options["seed"])), 12)
        for wording in (
            "",
            "Do not use a computer-generated allocation sequence before exposure.",
            "Assign animals within predefined blocks",
            "Use simple randomisation unless there is an imbalance; then assign by weight.",
            "Use alternate assignment.",
            "Randomly allocate animals to groups, matched by cage.",
        ):
            with self.subTest(blocked=wording):
                design["randomisation"] = wording
                with self.assertRaisesRegex(ValueError, "explicit simple computer-generated"):
                    self.build("randomise")
                with self.assertRaisesRegex(ValueError, "explicit simple computer-generated"):
                    self.build("dose")
                output, files = self.build("templates")
                self.assertIn("explicit simple computer-generated", output["notes"][0])
                template = files[run_kit_artifacts.template_filename(self.options["kit_id"], "continuous", "csv")]
                self.assertEqual(len(csv_rows(template)), 1)

    def test_schedule_uses_explicit_dates_and_preserves_unresolved_labels(self):
        design = self.version["design"]
        design["time_points"] += ["Day 1.5", "Recovery"]
        design["arms"][1]["schedule"] = "Days 0, 2 and 7"
        summary, files = self.build("schedule")
        self.assertIn("3 assessment visits", summary["summary"])
        self.assertIn("2026-12-22 · Week 4", summary["preview"])
        self.assertIn("Date needs review · Recovery", summary["preview"])
        self.assertEqual(files, self.build("schedule")[1])
        calendar = files["assessment-calendar.ics"].decode()
        self.assertIn("PRODID:-//hippo//Run kit//EN", calendar)
        self.assertEqual(calendar.count("BEGIN:VEVENT"), 3)
        self.assertIn("DTSTART;VALUE=DATE:20261124", calendar)
        self.assertIn("DTSTART;VALUE=DATE:20261208", calendar)
        self.assertIn("DTSTART;VALUE=DATE:20261222", calendar)
        self.assertNotIn("Recovery", calendar)
        self.assertNotIn("Doxorubicin", calendar)
        self.assertIn(f"DESCRIPTION:{OUTCOME}\\, {PCR}\\, {BLOT}", calendar)
        self.assertTrue(all(len(line) <= 75 for line in files["assessment-calendar.ics"].splitlines()))
        restricted_rows = csv_rows(files["restricted-procedure-schedule.csv"])
        self.assertEqual([row[0] for row in restricted_rows if row[1] == GROUPS[1]],
                         ["2026-11-24", "2026-11-26", "2026-12-01"])
        procedure_calendar = files["restricted-procedure-calendar.ics"].decode()
        self.assertIn("DTSTART;VALUE=DATE:20261126", procedure_calendar)
        self.assertIn("Locked procedure · Doxorubicin", procedure_calendar)
        assessments = csv_rows(files["assessment-schedule.csv"])
        self.assertIn(["", "Recovery", "Date needs review", OUTCOME], assessments)
        self.assertIn(["", "Day 1.5", "Date needs review", OUTCOME], assessments)

    def test_dose_sheet_requires_measured_weight_and_per_administration_dose(self):
        self.version["design"]["arms"][1]["dose_mg_kg"] = 4
        _, files = self.build("dose")
        self.assertEqual(files, self.build("dose")[1])
        book = load_workbook(io.BytesIO(files["restricted-dose-worksheet.xlsx"]))
        sheet = book["Dose worksheet"]
        for index, row in enumerate(list(sheet.values)[1:], 2):
            self.assertIsNone(row[4])
            if row[2] == GROUPS[1]:
                self.assertEqual(row[5], 4)
                self.assertEqual(row[6], f'=IF(AND(ISNUMBER(E{index}),E{index}>0),E{index}*F{index}/1000,"")')
            else:
                self.assertIsNone(row[5])
                self.assertIsNone(row[6])
            if row[2] == GROUPS[3]:
                self.assertEqual(row[7], "Only cumulative dose is locked")

    def test_spreadsheet_exports_keep_locked_text_from_becoming_excel_formulas(self):
        value = '=HYPERLINK("https://example.test","unsafe")'
        self.version["design"]["arms"][1]["intervention"] = value
        _, materials = self.build("materials")
        self.assertIn("'" + value, [row[2] for row in csv_rows(materials["restricted-materials-checklist.csv"])])
        _, dose = self.build("dose")
        book = load_workbook(io.BytesIO(dose["restricted-dose-worksheet.xlsx"]))
        self.addCleanup(book.close)
        cells = [item for item in book["Dose worksheet"]["D"] if item.value == value]
        self.assertEqual(len(cells), 3)
        self.assertTrue(all(item.data_type == "s" for item in cells))

    def test_templates_have_the_existing_columns_and_assay_visits_with_no_outcome_values(self):
        _, files = self.build("templates")
        self.assertEqual(files, self.build("templates")[1])
        standard = lab_data.templates(self.version)
        self.assertEqual(len(files), 2 * len(standard))
        for kind, baseline in standard.items():
            with self.subTest(kind=kind):
                prefix = run_kit_artifacts.template_filename(self.options["kit_id"], kind, "csv")
                rows = csv_rows(files[prefix])
                xlsx = files[prefix.removesuffix(".csv") + ".xlsx"]
                book = load_workbook(io.BytesIO(xlsx), read_only=True)
                self.addCleanup(book.close)
                columns = rows[0]
                self.assertEqual(columns, csv_rows(baseline)[0])
                self.assertEqual(len(rows), len(csv_rows(baseline)))
                self.assertEqual(rows, [[cell or "" for cell in row] for row in book.active.values])
                aliases = run_kit_artifacts.group_aliases(self.version, self.options["seed"])
                self.assertEqual({row[columns.index("group")] for row in rows[1:]}, set(aliases))
                target = OUTCOME if kind == "continuous" else "target"
                self.assertTrue(all(not row[columns.index(target)] for row in rows[1:]))
                if kind != "continuous":
                    self.assertEqual({row[columns.index("time_point")] for row in rows[1:]}, {"Week 4"})

    def test_materials_and_documents_are_sourced_from_the_lock(self):
        _, files = self.build("materials")
        checklist = files["restricted-materials-checklist.csv"].decode()
        for label in (OUTCOME, PCR, BLOT, "Gapdh for qPCR", "Doxorubicin"):
            self.assertIn(label, checklist)
        _, files = self.build("protocol")
        self.assertEqual(files, self.build("protocol")[1])
        self.assertTrue(files["restricted-protocol.pdf"].startswith(b"%PDF"))
        self.assertIn(b"/Creator (hippo)", files["restricted-protocol.pdf"])
        with ZipFile(io.BytesIO(files["restricted-protocol.docx"])) as archive:
            props = ElementTree.fromstring(archive.read("docProps/app.xml"))
            self.assertEqual(props.findtext("{*}Application"), "hippo")
        protocol = document_text(files["restricted-protocol.docx"])
        self.assertIn(self.version["fingerprint"], protocol)
        self.assertIn("median and interquartile range", protocol)
        self.assertIn("Planned total — 12", protocol)
        self.assertIn("Two-way ANOVA", protocol)
        ethics_output, files = self.build("ethics")
        self.assertIn("Approval reference and date are still pending", ethics_output["preview"])
        self.assertIn(self.version["fingerprint"], ethics_output["preview"])
        ethics = document_text(files["restricted-ethics-draft.docx"])
        self.assertIn("needs institutional review", ethics)
        self.assertIn("investigator and institutional details", ethics)
        self.assertIn(self.version["design"]["question"], ethics)
