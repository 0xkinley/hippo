from argparse import Namespace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import numpy as np

from scripts import eval_hsre_dense as dense


class DenseDiagnosticTests(unittest.TestCase):
    def test_rankings_share_the_same_documents_and_deduplicate(self):
        docs = [{"_id": "a", "title": "Cardiac surgery", "text": "Valve replacement"},
                {"_id": "b", "title": "Neural pathways", "text": "Brain imaging"},
                {"_id": "c", "title": "Cardiac imaging", "text": "Valve imaging"}]
        database = dense._build_lexical(docs)
        try:
            lexical = dense.lexical_rank(database, "Valve surgery", 3)
            self.assertEqual(lexical, ["a", "c"])
            self.assertEqual(dense.lexical_rank(database, '""', 3), [])
        finally:
            database.close()
        vectors = np.array([[2, 0], [0, 1], [1, 0]], dtype=np.float32)
        self.assertEqual(dense.dense_rank(vectors, ["a", "b", "c"], np.array([1, 0]), 3), ["a", "c", "b"])
        self.assertEqual(dense.fuse_rankings((lexical, ["c", "c", "b"]), 3), ["c", "a", "b"])

    def test_score_distinguishes_reference_coverage_from_recall(self):
        judged = {"a": 1, "z": 2}
        unconditional = dense.retrieval_metrics(["a", "b"], judged)
        conditional = dense.retrieval_metrics(["a", "b"], {"a": 1})
        self.assertEqual(unconditional["recall@100"], 0.5)
        self.assertEqual(conditional["recall@100"], 1)
        self.assertEqual(conditional["ndcg@10"], 1)
        self.assertAlmostEqual(unconditional["ndcg@10"], 1 / (2 + 1 / np.log2(3)))

    def test_split_extraction_keeps_qrels_separate_and_only_extracts_fixed_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            zip_path = path / "archive.zip"
            with zipfile.ZipFile(zip_path, "w") as archive:
                archive.writestr("nfcorpus/corpus.jsonl", '{"_id":"a","title":"A","text":"Article"}\n')
                archive.writestr("nfcorpus/queries.jsonl", '{"_id":"q","text":"query"}\n'
                                 '{"_id":"train","text":"not a test query"}\n')
                archive.writestr("nfcorpus/qrels/test.tsv", "query-id\tcorpus-id\tscore\nq\ta\t2\n")
                archive.writestr("../ignored", "this unrelated entry must never be extracted")
            with patch.multiple(dense, CORPUS_SIZE=1, TEST_SIZE=1, CORPUS_MD5=dense.digest(zip_path, "md5")):
                dense._unpack_corpus(zip_path, path)
            self.assertEqual(dense.jsonl(path / "test-queries.jsonl"), [{"_id": "q", "text": "query"}])
            self.assertFalse((path / "ignored").exists())
            self.assertEqual(dense._judgments(path / "test-qrels.tsv"), {"q": {"a": 2}})

    def test_label_blind_index_and_run_with_sealed_score(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            (path / "corpus.jsonl").write_text('{"_id":"a","title":"Valve repair","text":"Surgery"}\n'
                                              '{"_id":"b","title":"Imaging","text":"Brain"}\n')
            (path / "test-queries.jsonl").write_text('{"_id":"q","text":"valve surgery"}\n')
            qrels = "query-id\tcorpus-id\tscore\nq\ta\t1\nq\tz\t2\n"
            hashes = {name: dense.digest(path / name) for name in ("corpus.jsonl", "test-queries.jsonl")}
            hashes["test-qrels.tsv"] = hashlib.sha256(qrels.encode()).hexdigest()
            dense.write_json(path / "prepared.json", {"assets_sha256": hashes})

            def encode(_, role, rows, *_unused):
                vectors = np.zeros((len(rows), dense.DIMENSIONS), dtype=np.float32)
                vectors[0, 0] = 1
                return vectors, {"seconds_per_item": [0.01] * len(rows), "device": "mock", "elapsed_seconds": 0.02}

            observations = path / "observations.json"
            report = path / "report.json"
            with patch.multiple(dense, CORPUS_SIZE=2, TEST_SIZE=1, MODEL_FILES=(), _encode=encode):
                dense.index(Namespace(assets=path, device="cpu", batch_size=1))
                dense.run(Namespace(assets=path, out=observations, device="cpu", batch_size=1))
                self.assertFalse((path / "test-qrels.tsv").exists())
                with self.assertRaisesRegex(ValueError, "seal"):
                    dense.score(Namespace(assets=path, observations=observations, seal="bad", out=report))
                (path / "test-qrels.tsv").write_text(qrels)
                dense.score(Namespace(assets=path, observations=observations, seal=dense.digest(observations),
                                      out=report))
            scores = json.loads(report.read_bytes())
            self.assertEqual(scores["coverage"]["in_corpus_positive_pairs"], 1)
            self.assertEqual(scores["metrics"]["medcpt"]["all"]["recall@100"], 0.5)
            self.assertEqual(scores["metrics"]["medcpt"]["within_corpus"]["recall@100"], 1)

    def test_download_destinations_are_allowlisted_and_https(self):
        dense._approved_url(dense.CORPUS_URL)
        with self.assertRaises(ValueError):
            dense._approved_url("https://huggingface.co@untrusted.test/weights")
        with self.assertRaises(ValueError):
            dense._approved_url("http://huggingface.co/weights")


if __name__ == "__main__":
    unittest.main()
