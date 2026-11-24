import io
import tempfile
import unittest
from xml.etree import ElementTree
from zipfile import ZipFile

from evolab import lab_workflow, lifecycle, manuscript, paper_export, publish
from evolab.storage import Store
from lab_demo import files, prepare


class PaperExportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(temporary.name)
        self.project, self.version = prepare(self.store)

    def draft(self, kind):
        fingerprint = self.version["fingerprint"]
        upload = {"fingerprint": fingerprint, "data_kind": kind, "files": files(data_kind=kind)}
        inspected = lab_workflow.inspect(self.store, self.project, upload)
        saved = lab_workflow.confirm(self.store, self.project, {
            **upload, "digest": inspected["digest"],
            "acknowledged": [row["id"] for row in inspected["issues"] if row["severity"] == "warning"],
        })
        self.project = lifecycle.load(self.store, self.project["id"])
        result = lab_workflow.run(self.store, self.project, {"fingerprint": fingerprint, "dataset_id": saved["id"]})
        self.project = lifecycle.load(self.store, self.project["id"])
        return manuscript.generate(self.store, self.project, {"run_id": result["id"]})["draft"]

    def test_observed_word_embeds_numbered_figures_and_markdown_links_to_available_assets(self):
        draft = self.draft("real")
        raw, mime = paper_export.export(self.store, self.project, "zip", draft["revision"], acknowledge_originality=True)
        self.assertEqual(mime, "application/zip")
        with ZipFile(io.BytesIO(raw)) as bundle:
            md = bundle.read("paper.md").decode()
            order = [md.index(f"## {name}") for name in ("Figures", "Results", "Methods", "Introduction", "Discussion", "Abstract", "References")]
            self.assertEqual(order, sorted(order))
            self.assertIn("![Figure 1](figures/figure-1.png)", md)
            self.assertIn("Ejection fraction", md)
            self.assertIn("ARRIVE checklist", md)
            self.assertIn("AI-use disclosure", md)
            self.assertIn("author review", md)
            self.assertIn("arrive-checklist.md", bundle.namelist())
            self.assertNotIn("CITATION.cff", bundle.namelist())
            figure = bundle.read("figures/figure-1.png")
            with ZipFile(io.BytesIO(bundle.read("paper.docx"))) as docx:
                self.assertEqual(docx.read("word/media/figure-1.png"), figure)
                markup = ElementTree.fromstring(docx.read("word/document.xml"))
                self.assertTrue(any(node.tag.endswith("}drawing") for node in markup.iter()))
                self.assertIn("Figure 1. Observed lab data.", "".join(markup.itertext()))
                self.assertIn(b'media/figure-1.png', docx.read("word/_rels/document.xml.rels"))
        self.assertEqual(paper_export.preview(self.store, self.project, draft["figures"][0]["id"], draft["revision"]), figure)

    def test_synthetic_practice_download_never_embeds_a_measurement_figure(self):
        draft = self.draft("synthetic")
        raw, _ = paper_export.export(self.store, self.project, "zip", draft["revision"], acknowledge_originality=True)
        with ZipFile(io.BytesIO(raw)) as bundle:
            self.assertFalse(any(name.startswith("figures/") for name in bundle.namelist()))
            self.assertIn("SYNTHETIC", bundle.read("paper.md").decode())
            with ZipFile(io.BytesIO(bundle.read("paper.docx"))) as docx:
                self.assertNotIn("word/media/figure-1.png", docx.namelist())
        payload = {"revision": draft["revision"], "authors": [{"name": "Example Researcher"}],
                   "acknowledge_originality": True}
        with self.assertRaisesRegex(ValueError, "requires|require"):
            paper_export.package(self.store, self.project, payload)

    def test_publication_preserves_authorship_and_private_deposit_needs_an_explicit_action(self):
        draft = self.draft("real")
        for section in draft["sections"]:
            draft = manuscript.accept(self.store, self.project, {"revision": draft["revision"], "section": section["id"],
                                                                  "acknowledge_originality": True})["draft"]
        self.assertTrue(draft["publication_ready"])
        payload = {"revision": draft["revision"], "authors": [{"name": "Example Researcher"}],
                   "acknowledge_originality": True}
        with ZipFile(io.BytesIO(paper_export.package(self.store, self.project, payload))) as zipped:
            self.assertIn(b'family-names: "Researcher"', zipped.read("CITATION.cff"))
            self.assertNotIn("lab.csv", zipped.namelist())
        calls = []

        def send(method, url, token, body, content_type="application/json"):
            calls.append((method, url, content_type))
            if method == "POST":
                return {"links": {"bucket": f"{publish.SANDBOX}/api/files/fixture",
                                  "html": f"{publish.SANDBOX}/deposit/1"},
                        "metadata": {"prereserve_doi": {"doi": "10.1234/fixture"}}}
            return {}

        with self.assertRaisesRegex(ValueError, "Confirm"):
            paper_export.zenodo_draft(self.store, self.project, payload, env={"ZENODO_TOKEN": "fixture"}, send=send)
        self.assertEqual(calls, [])
        payload["confirm_release"] = True
        first = paper_export.zenodo_draft(self.store, self.project, payload, env={"ZENODO_TOKEN": "fixture"}, send=send)
        second = paper_export.zenodo_draft(self.store, self.project, payload, env={"ZENODO_TOKEN": "fixture"}, send=send)
        self.assertEqual(first, second)
        self.assertFalse(first["published"])
        self.assertEqual([row[0] for row in calls], ["POST", "PUT", "PUT"])

    def test_zenodo_links_cannot_send_the_token_to_another_server(self):
        for value in ("https://other.example/api/files/fixture", f"{publish.SANDBOX}/api/files/../deposit",
                      f"{publish.SANDBOX}/api/files/fixture?target=https://other.example"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "verified"):
                paper_export._zenodo_link(value, publish.SANDBOX, "/api/files/")
