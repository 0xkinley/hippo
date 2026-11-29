import io
import json
import tempfile
import unittest
from unittest.mock import patch

from evolab import pubmed_review, review_plan, server, source_fit
from evolab.storage import Store, read_json, write_json


def _articles(ids):
    citations = (f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID>"
                 f"<Article><ArticleTitle>Article {pmid}</ArticleTitle></Article></MedlineCitation></PubmedArticle>"
                 for pmid in ids)
    return "<PubmedArticleSet>" + "".join(citations) + "</PubmedArticleSet>"


class ReviewSourcesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(folder.name)
        self.plan = review_plan.draft(self.store, {"question": "Vitamin B12 in septic shock?"})

    def test_dashboard_can_list_review_questions(self):
        with patch.object(server, "ThreadingHTTPServer") as http, patch("builtins.print"):
            server.serve(self.store, 8765)
        handler = http.call_args.args[1]
        request = io.BytesIO(b"GET /api/research/review-plans HTTP/1.0\r\nHost: localhost:8765\r\n\r\n")
        response = io.BytesIO()
        class Connection:
            def makefile(self, *args):
                return request

            def sendall(self, data):
                response.write(data)

        handler(Connection(), ("127.0.0.1", 12345), None)
        headers, body = response.getvalue().split(b"\r\n\r\n")
        self.assertIn(b"200 OK", headers)
        self.assertEqual(json.loads(body), [{"id": self.plan["id"], "question": self.plan["question"]}])

    def test_review_keeps_old_snapshot_on_failure_and_flags_changed_papers(self):
        folder = self.store.root / "review-plans" / self.plan["id"]
        xml = b"<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1</PMID><Article><ArticleTitle>Trial</ArticleTitle></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"
        records = pubmed_review.parse_records(xml)
        write_json(folder / "screening.json", {"decisions": {"1": {"status": "included", "digest": records["1"]["digest"]}},
                                               "summary": [{"text": "Screened finding"}]})

        def run(raw):
            def get(endpoint, **params):
                if endpoint == "esearch.fcgi":
                    return json.dumps({"esearchresult": {"count": "1", "idlist": ["1"]}})
                return raw
            return pubmed_review.run(self.store, self.plan["id"], get)

        with patch.object(pubmed_review.time, "sleep"):
            self.assertTrue(run(xml)["summary"])
            with self.assertRaises(ValueError):
                run(b"<PubmedArticleSet/>")
            self.assertTrue(pubmed_review.view(self.store, self.plan["id"])["summary"])
            changed = run(xml.replace(b"Trial", b"Revised trial"))
            self.assertEqual(changed["counts"]["pending"], 1)
            self.assertFalse(changed["summary"])

    def test_review_resume_reuses_only_batches_bound_to_the_saved_query(self):
        folder = self.store.root / "review-plans" / self.plan["id"]
        ids = [str(i) for i in range(1, 121)]
        calls = []
        fail_last = True

        def get(endpoint, **params):
            if endpoint == "esearch.fcgi":
                calls.append(("search", params["term"]))
                return json.dumps({"esearchresult": {"count": len(ids), "idlist": ids}})
            batch = params["id"].split(",")
            calls.append(("batch", batch[0]))
            return _articles(batch[:-1] if fail_last and batch[0] == "101" else batch)

        with patch.object(pubmed_review.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "did not return all requested citations"):
                pubmed_review.run(self.store, self.plan["id"], get)
            self.assertFalse((folder / "pubmed.json").exists())
            self.assertIsNone(pubmed_review.view(self.store, self.plan["id"])["searched_at"])
            self.assertEqual(calls, [("search", self.plan["terms"]), ("batch", "1"), ("batch", "101")])
            fail_last = False
            calls.clear()
            received = pubmed_review.run(self.store, self.plan["id"], get)
            self.assertEqual(calls, [("batch", "101")])
            self.assertEqual([row["pmid"] for row in received["rows"]], ids)

            calls.clear()
            fail_last = True
            with self.assertRaisesRegex(ValueError, "did not return all requested citations"):
                pubmed_review.run(self.store, self.plan["id"], get)
            self.assertEqual(calls[0], ("search", self.plan["terms"]))
            changed = "(vitamin B12 OR cyanocobalamin) AND sepsis[Title/Abstract]"
            write_json(folder / "screening.json", {"query": changed})
            fail_last = False
            calls.clear()
            pubmed_review.run(self.store, self.plan["id"], get)
            self.assertEqual(calls, [("search", changed), ("batch", "1"), ("batch", "101")])

    def test_pubmed_resume_fetches_a_checkpoint_with_a_changed_citation(self):
        folder = self.store.root / "review-plans" / self.plan["id"]
        ids = [str(i) for i in range(1, 102)]
        calls = []
        fail_last = True

        def get(endpoint, **params):
            if endpoint == "esearch.fcgi":
                return json.dumps({"esearchresult": {"count": len(ids), "idlist": ids}})
            batch = params["id"].split(",")
            calls.append(batch[0])
            return _articles([] if fail_last and batch[0] == "101" else batch)

        with patch.object(pubmed_review.time, "sleep"):
            with self.assertRaises(ValueError):
                pubmed_review.run(self.store, self.plan["id"], get)
            first = folder / "pubmed-retrieval" / "0.json"
            changed = read_json(first)
            changed["records"][0]["title"] = "Wrong title"
            write_json(first, changed)
            calls.clear()
            fail_last = False
            result = pubmed_review.run(self.store, self.plan["id"], get)
        self.assertEqual(calls, ["1", "101"])
        self.assertEqual(result["rows"][0]["title"], "Article 1")

    def test_descriptive_answer_uses_observed_rows_across_different_outcomes(self):
        tables = {"a": (["V1", "Class"], [["20", "1"], ["bad", "2"]], {"source": {"id": 1480}}),
                  "b": (["AGE", "Class"], [["60", "LIVE"], ["60", "DIE"], ["40", "LIVE"]], {"source": {"id": 55}}),
                  "c": (["age", "classification"], [["?", "ckd"], ["80", "ckd"]], {"source": {"id": 42972}})}
        with patch.object(source_fit.tabular, "load_table", side_effect=lambda _, key: tables[key]):
            fit = source_fit.assess(self.store, list(tables), self.plan["question"])
        self.assertTrue(fit["unusable"])
        self.assertEqual(fit["age_summary"]["rows"], 7)
        self.assertEqual(fit["age_summary"]["n"], 5)
        self.assertEqual(fit["age_summary"]["median"], 60)

    def test_changing_attachments_keeps_each_saved_answer_with_its_own_data(self):
        def fit(store, ids, question):
            return {"sources": [{"id": i} for i in ids]}
        with patch.object(source_fit, "assess", side_effect=fit):
            a, b = [review_plan.draft(self.store, {"question": self.plan["question"], "datasets": ids})
                    for ids in (["one", "two"], ["three"])]
            self.assertNotEqual(a["id"], b["id"])
            self.assertEqual(pubmed_review.view(self.store, a["id"])["fit"]["sources"], [{"id": "one"}, {"id": "two"}])
            self.assertNotIn("fit", pubmed_review.view(self.store, self.plan["id"]))
