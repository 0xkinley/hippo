"""Scan downloaded file contents, including nested archives, and verify the source audit trail."""
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from evolab import account_data, export_files, manuscript, paper_export, publish, storage
from ai_identity_scan import scan
import test_memory_publish
import test_paper_export


class ExportAttributionTests(unittest.TestCase):
    def test_saved_study_events_and_verification_keep_the_scientific_results(self):
        state = {"title": "Investigator comparison of EvoScientist methods",
                 "events": [{"message": "Requesting live hypotheses from EvoScientist."}],
                 "trials": [{"proposal_source": "EvoScientist"}],
                 "plan": {"original_budget": 6},
                 "verification": {"arms": {"with": {"replayed": True, "candidates": 6, "winner": "exp1",
                                                     "tokens": 0, "average_precision": .026573329093988067}}}}
        visible = json.loads(export_files.visible_file("state.json", json.dumps(state).encode()))
        self.assertEqual(visible.pop("title"), state["title"])
        scan(self, "state.json", json.dumps(visible).encode())
        self.assertEqual(visible["plan"], {"original_candidate_count": 6})
        self.assertEqual(visible["trials"][0]["proposal_source"], "Hippo")
        self.assertEqual(visible["verification"]["arms"]["with"]["average_precision"],
                         state["verification"]["arms"]["with"]["average_precision"])

    def test_account_activity_and_damaged_saved_packages(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            store = storage.Store(root / "workspace")
            profile = root / "profile.json"
            storage.write_json(profile, {"email": "author@example.org"})
            log = store.root / ".ai-usage"
            receipt = {"time": "today", "purpose": "Review plan", "classes": ["public"], "bytes": 123,
                       "input_tokens": 40, "model": "private-deployment", "preview": "Private prompt"}
            storage.write_bytes(log / "ai-log.jsonl", json.dumps(receipt).encode() + b"\n")
            storage.write_json(log / ".ai-pending/a.json", receipt)
            storage.write_bytes(log / ".ai-pending/b.json", b'{"preview":"Private prompt\xff"')
            storage.write_json(log / "global.json", {"estimated_cost_usd": .10})
            old_id = "bbbbee11aaaa"
            damaged = store.root / f"evolab-{old_id}.zip"
            damaged.write_bytes(b"PK\x03\x04" + b"damaged")
            with ZipFile(store.root / f"hippo-{old_id}.zip", "w") as archive:
                archive.writestr("state.json", json.dumps({"id": old_id, "title": "Saved study"}))
                archive.writestr("manifest.json", json.dumps({"provenance": {"files": {}}, "artifacts": {}}))
            stream = io.BytesIO()
            account_data.export(store, profile, stream)
            scan(self, "account.zip", stream.getvalue())
            with ZipFile(stream) as archive:
                permitted = {key: receipt[key] for key in ("time", "purpose", "classes", "bytes")}
                for name in ("ai-log.jsonl", ".ai-pending/a.json"):
                    self.assertEqual(json.loads(archive.read("workspace/ai-activity/" + name)), permitted)
                incomplete = archive.read("workspace/ai-activity/.ai-pending/b.json")
                self.assertEqual(json.loads(incomplete), {"status": "incomplete audit entry"})
                self.assertFalse(any(".ai-usage/" in name for name in archive.namelist()))
                self.assertIn(f"workspace/previous-downloads/hippo-{old_id}.zip.unavailable.txt", archive.namelist())
                with ZipFile(io.BytesIO(archive.read(f"workspace/hippo-{old_id}.zip"))) as saved:
                    self.assertEqual(json.loads(saved.read("state.json"))["title"], "Saved study")
            self.assertEqual(damaged.read_bytes(), b"PK\x03\x04damaged")

    def test_existing_kit_metadata_is_updated_without_editing_researcher_text(self):
        calendar = b"PRODID:-//EvoLab//Run kit//EN\r\nUID:abc123@evolab.local\r\n"
        self.assertEqual(export_files.kit_download("schedule.ics", calendar),
                         b"PRODID:-//hippo//Run kit//EN\r\nUID:abc123@hippo.local\r\n")
        with self.assertRaises(AssertionError):
            scan(self, "schedule.ics", calendar)
        pdf = b"%PDF-1.4\n/Creator (EvoLab)\n/Title (The original study title)\n"
        current = export_files.kit_download("protocol.pdf", pdf)
        self.assertEqual(len(current), len(pdf))
        self.assertIn(b"/Creator (hippo)", current)
        scan(self, "protocol.pdf", current)
        with self.assertRaises(AssertionError):
            scan(self, "protocol.pdf", pdf)
        with io.BytesIO() as stream:
            with ZipFile(stream, "w") as archive:
                archive.writestr("docProps/app.xml", b"<app><Application>EvoLab</Application></app>")
                archive.writestr("word/document.xml", b"<document>Researcher quoted EvoLab.</document>")
            legacy = stream.getvalue()
        with ZipFile(io.BytesIO(export_files.kit_download("protocol.docx", legacy))) as updated:
            self.assertIn(b">hippo<", updated.read("docProps/app.xml"))
            self.assertIn(b"Researcher quoted EvoLab.", updated.read("word/document.xml"))

    def test_manuscript_disclosure_and_author_text(self):
        fixture = test_paper_export.PaperExportTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        store, project = fixture.store, fixture.project
        draft = fixture.draft("synthetic")
        path = manuscript._location(store, project) / (draft["id"] + ".json")
        stored = storage.read_json(path)
        section = manuscript._section(stored, "discussion")
        section["outline_by"] = "gpt-4.1-mini-2025-04-14 (AI, check before relying)"
        section["outline_provider"] = "azure_openai"
        section["outline_model_version"] = "2025-04-14"
        stored["ai_disclosure"] = "The authors used gpt-4.1-mini to revise the wording."
        storage.write_json(path, stored)
        original = path.read_bytes()
        for fmt in ("md", "docx", "zip"):
            raw, _ = paper_export.export(store, project, fmt, draft["revision"], acknowledge_originality=True)
            scan(self, "manuscript." + fmt, raw)
            if fmt == "md":
                self.assertIn(b"AI writing assistance in hippo", raw)
        self.assertEqual(path.read_bytes(), original)
        details = manuscript.disclosure_details(store, project, draft["id"], draft["revision"])
        self.assertEqual(details["tools"], [{"model":"gpt-4.1-mini-2025-04-14", "provider":"azure_openai",
                                            "model_version":"2025-04-14"}])
        self.assertRaises(ValueError, manuscript.disclosure_details, store, project, "other", draft["revision"])
        # An author's deliberate journal disclosure stays in the exported prose.
        section["paragraphs"].append(manuscript._paragraph("The authors used Azure for editing.", "researcher", manuscript.RESEARCHER))
        storage.write_json(path, stored)
        md, _ = paper_export.export(store, project, "md", draft["revision"], acknowledge_originality=True)
        self.assertIn(b"The authors used Azure for editing.", md)

    def test_evidence_publication_and_account_archives_keep_valid_hashes(self):
        with TemporaryDirectory() as directory:
            store = storage.Store(directory)
            study_id = "aaaaaa11bbbb"
            state = test_memory_publish.digits_study(store, study_id, "2026-01-01")
            root = store.project_dir(study_id)
            state["ai"] = {"provider":"bedrock", "model":"private-deployment"}
            store.save(state)
            trace = {"mode":"agent", "model":"private-deployment", "steps":[{"model":"claude-test"}]}
            storage.write_json(root / "agent-trace.json", trace)
            storage.write_bytes(root / "features/one.py", b"# AI-written by private-deployment; passed: tests\nscore = 42\n")
            storage.write_bytes(root / "report.md", b"Fitted values by private-deployment (AI, check before relying).\n")
            storage.write_bytes(root / "snapshot/evolab/evoscientist.py", b"provider = 'ollama'\n")
            manifest = storage.read_json(root / "manifest.json")
            manifest["provenance"]["files"] = {"evolab/evoscientist.py":storage.sha256(root / "snapshot/evolab/evoscientist.py")}
            for name in ("agent-trace.json", "features/one.py", "report.md"):
                manifest["artifacts"][name] = storage.sha256(root / name)
            storage.write_json(root / "manifest.json", manifest)
            publish.build(store, study_id, {"authors":[{"name":"Ada Lovelace"}]})
            bundle = publish.bundle(store, study_id)
            scan(self, "publication.zip", bundle)
            with ZipFile(io.BytesIO(bundle)) as publication:
                record = json.loads(publication.read("publication.json"))
                for name, digest in record["files"].items():
                    self.assertEqual(sha256(publication.read(name)).hexdigest(), digest)
                with ZipFile(io.BytesIO(publication.read("evidence.zip"))) as archive:
                    self.assertEqual(sha256(archive.read("manifest.json")).hexdigest(), record["manifest_sha256"])
                    self.assertIn(record["manifest_sha256"].encode(), publication.read("paper.md"))
                    for name, digest in json.loads(archive.read("manifest.json"))["artifacts"].items():
                        self.assertEqual(sha256(archive.read(name)).hexdigest(), digest)
                    self.assertIn(b"score = 42", archive.read("features/one.py"))

            log = {"time":"yesterday", "model":"gemini-test", "provider":"openai", "purpose":"Draft report",
                   "classes":["public"], "bytes":245, "estimated_cost_usd":0.012, "preview":"used llama"}
            storage.write_bytes(root / "ai-log.jsonl", json.dumps(log).encode() + b"\n")
            storage.write_json(root / ".ai-pending/c.json", {"rule":"azure_endpoint", "classes":["public"]})
            storage.write_json(store.root / ".ai-usage/workspace.json", {"days":{"yesterday":{
                "calls":1, "nano_usd":10, "tools":{"azure_openai":{"gpt-4.1":10}}}}})
            old_id = "bbbbee11aaaa"
            with ZipFile(store.root / f"evolab-{old_id}.zip", "w") as cached:
                cached.writestr("state.json", json.dumps({"id":old_id, "title":"Earlier study"}))
                cached.writestr("manifest.json", json.dumps({"provenance":{"files":{}}, "artifacts":{}}))
            research = store.root / "research" / study_id
            storage.write_json(research / "agents/aaaaaa11bbbbcccc.json", {"model":"private-deployment", "model_tier":"fast",
                               "steps":[{"model":"pilot", "input_tokens":12}]})
            storage.write_json(research / "agents/proposals/aaaabbbbcccc1111.json", {
                "run_id":"aaaaaa11bbbbcccc", "text":"Review prepared by private-deployment."})
            storage.write_json(research / "evo-notebook.json", [{"result":"Review prepared by private-deployment."}])
            note = {"notes": "Plan a pilot before recruitment."}
            storage.write_json(research / "protocol.json", note)
            # Account profile is separate from the workspace in production.
            with TemporaryDirectory() as hosted:
                profile = Path(hosted) / "account.json"
                storage.write_json(profile, {"email":"author@example.org"})
                stream = io.BytesIO()
                account_data.export(store, profile, stream)
                scan(self, "account.zip", stream.getvalue())
                with ZipFile(stream) as archive:
                    entry = json.loads(archive.read(f"workspace/projects/{study_id}/ai-log.jsonl"))
                    self.assertEqual(entry["bytes"], log["bytes"])
                    self.assertNotIn("estimated_cost_usd", entry)
                    self.assertFalse(any(".ai-usage/" in name for name in archive.namelist()))
                    self.assertIn(f"workspace/research/{study_id}/hippo-notebook.json", archive.namelist())
                    with ZipFile(io.BytesIO(archive.read(f"workspace/hippo-{old_id}.zip"))) as cached:
                        self.assertEqual(json.loads(cached.read("state.json"))["title"], "Earlier study")
                    self.assertEqual(json.loads(archive.read(f"workspace/research/{study_id}/protocol.json")), note)
            self.assertEqual(storage.read_json(root / "agent-trace.json"), trace)
            self.assertEqual(storage.read_json(root / "manifest.json"), manifest)
            self.assertEqual(json.loads((root / "ai-log.jsonl").read_text()), log)
