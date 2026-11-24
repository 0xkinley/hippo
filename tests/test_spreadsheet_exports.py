import csv
import io
import unittest
from contextlib import closing

from openpyxl import load_workbook

from evolab import clinical_data, design_workflow, run_kit_artifacts


class SpreadsheetExportTests(unittest.TestCase):
    text = ("=1+2", "+group", "-group", "@group", "  =label", "\tvisit")

    def test_csv_literal_prefixes_and_numeric_cells(self):
        raw = (*self.text, -12.5, "ordinary text", "'=already escaped")
        expected = [*("'" + value for value in self.text), "-12.5", "ordinary text", "'=already escaped"]
        simulation = dict(zip((f"column{n}" for n in range(len(raw))), raw))
        for exported in (clinical_data._csv([raw]), run_kit_artifacts._csv([raw]), design_workflow._csv_bytes([simulation])):
            with self.subTest(exported=exported):
                rows = list(csv.reader(io.StringIO(exported.decode())))
                self.assertEqual(rows[-1], expected)
        header = design_workflow._csv_bytes([{"  =label": 14}])
        self.assertEqual(next(csv.reader(io.StringIO(header.decode()))), ["'  =label"])

    def test_xlsx_literal_cells_including_instructions_preserve_intended_formulas(self):
        kit = run_kit_artifacts._sheet("Measurements", [(*self.text, -12.5)], formulas={"H2": "=1+2"}, notes=self.text)
        clinical = clinical_data._workbook(list(self.text), [(*self.text, -12.5)])
        for exported in (kit, clinical):
            with closing(load_workbook(io.BytesIO(exported))) as book:
                for cell, expected in zip(book.active[1], self.text):
                    self.assertEqual((cell.value, cell.data_type, cell.quotePrefix), (expected, "s", True))
                if "Codebook" in book:
                    checks = list(book["Codebook"][1][:len(self.text)])
                    self.assertEqual(book["Codebook"]["G1"].value, -12.5)
                else:
                    checks = [row[0] for row in book["Instructions"].iter_rows()]
                    self.assertEqual(book.active["G1"].value, -12.5)
                    self.assertEqual((book.active["H2"].value, book.active["H2"].data_type), ("=1+2", "f"))
                self.assertEqual([(cell.value, cell.data_type, cell.quotePrefix) for cell in checks],
                                 [(value, "s", True) for value in self.text])
