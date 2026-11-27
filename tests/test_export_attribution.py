"""Scan downloaded file contents, including nested archives, and verify the source audit trail."""
from hashlib import sha256
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from evolab import account_data, manuscript, paper_export, publish, storage
from ai_identity_scan import scan
import test_memory_publish
import test_paper_export


class ExportAttributionTests(unittest.TestCase):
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
                    self.assertEqual(entry["estimated_cost_usd"], log["estimated_cost_usd"])
                    self.assertEqual(json.loads(archive.read(f"workspace/research/{study_id}/protocol.json")), note)
            self.assertEqual(storage.read_json(root / "agent-trace.json"), trace)
            self.assertEqual(storage.read_json(root / "manifest.json"), manifest)
            self.assertEqual(json.loads((root / "ai-log.jsonl").read_text()), log)
