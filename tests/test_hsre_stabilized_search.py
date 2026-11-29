from collections import Counter
import json
from unittest import TestCase
from xml.etree.ElementTree import Element, SubElement, tostring

from evolab.hsre_stabilized_search import MetadataCache, search
from scripts.eval_hsre_integrated_latency import _summarize


QUESTION = "Does structured rehabilitation after hip surgery improve physical function in older patients?"


class _NoPace:
    def wait(self):
        pass


def _provider(endpoint, **parameters):
    if endpoint == "esearch.fcgi":
        offset = 100 if "rehabilitation" in parameters["term"] else 160
        ids = [str(pid) for pid in range(offset, offset + 75)]
        return json.dumps({"esearchresult": {"count": len(ids), "idlist": ids}}).encode()
    root = Element("PubmedArticleSet")
    for pmid in parameters["id"].split(","):
        citation = SubElement(SubElement(root, "PubmedArticle"), "MedlineCitation")
        SubElement(citation, "PMID").text = pmid
        article = SubElement(citation, "Article")
        SubElement(article, "ArticleTitle").text = f"Hip surgery recovery report {pmid}"
        SubElement(SubElement(article, "Abstract"), "AbstractText").text = "Hip rehabilitation and function."
    return tostring(root)


def _plan(question, usage):
    usage.update(model="fixture", cost_usd=.001, input_tokens=25, output_tokens=40)
    return {"status": "ready", "routes": [{"query": "hip rehabilitation"}, {"query": "hip function"}]}


def _assess(packet, usage):
    usage.update(model="fixture", cost_usd=.001, input_tokens=25, output_tokens=40)
    labels = {pid: {"label": "direct", "score": int(pid) % 100}
              for pid in packet["id_by_alias"].values()}
    return {"status": "ready", "judgments": labels, "submitted_count": len(labels)}


def _search(**kwargs):
    return search(QUESTION, **{"planner": _plan, "assess_batch": _assess, "get": _provider,
                               "pacer": _NoPace(), **kwargs})


class StabilizedSearchTests(TestCase):
    def test_cold_and_warm_live_paths_preserve_candidates_and_early_page(self):
        cache = MetadataCache()
        captured, details = [], []

        def get(endpoint, **parameters):
            details.append((endpoint, parameters, len(captured)))
            return _provider(endpoint, **parameters)

        cold = _search(metadata_cache=cache, get=get, publish=captured.append)
        self.assertEqual([event["kind"] for event in captured], ["first_page", "ranked_page_ready"])
        self.assertFalse(captured[1]["replace_visible_page"])
        self.assertEqual(cold["metadata"]["available"], 135)
        self.assertEqual(set(cold["ranked_ids"]), set(cold["discovery"]["unreranked_ids"]))
        enrichments = [row for row in details if row[0] == "efetch.fcgi" and len(row[1]["id"].split(",")) > 32]
        self.assertTrue(enrichments)
        self.assertTrue(all(published == 1 for _, _, published in enrichments))
        seen_ids = [pid for endpoint, args, _ in details if endpoint == "efetch.fcgi" for pid in args["id"].split(",")]
        self.assertEqual(len(seen_ids), len(set(seen_ids)))
        self.assertEqual(Counter(call["stage"] for call in cold["model_calls"]), {"planner": 1, "scientific": 2})
        timings = cold["timings"]
        self.assertLessEqual(timings["first_screen_seconds"], timings["ranked_page_seconds"])
        self.assertLessEqual(timings["ranked_page_seconds"], timings["completion_seconds"])

        def fail_planner(question, usage):
            self.fail("The explicit warm plan should be reused.")

        warm = _search(metadata_cache=cache, planner=fail_planner, plan_receipt=cold["discovery"]["planning"])
        self.assertTrue(warm["policy"]["reused_plan"])
        self.assertEqual(warm["ranked_ids"], cold["ranked_ids"])
        self.assertEqual(Counter(call["endpoint"] for call in warm["provider_requests"]), {"esearch.fcgi": 2})
        self.assertEqual(Counter(call["stage"] for call in warm["model_calls"]), {"scientific": 2})
        self.assertGreater(warm["metadata"]["efetch_reused_ids"], 0)

    def test_ready_pages_survive_unavailable_scientific_assessment_and_lexical_fallback(self):
        result = _search(planner=lambda question, usage: {"status": "unavailable"},
                         assess_batch=lambda packet, usage: {"status": "unavailable", "judgments": {}})
        self.assertTrue(result["discovery"]["used_lexical_fallback"])
        self.assertLessEqual(result["discovery"]["pubmed_search_calls"], 4)
        self.assertEqual(len(result["events"]), 2)
        self.assertEqual(result["scientific_assessment"]["assessed"], 0)
        self.assertEqual(set(result["ranked_ids"]), set(result["discovery"]["unreranked_ids"]))

    def test_cross_assessment_operates_on_only_first_fifty_without_dropping_candidates(self):
        selected = []

        def cross(question, metadata):
            selected.extend(metadata)
            return {pid: float(position) for position, pid in enumerate(metadata)}

        result = _search(priority="medcpt", cross_scores=cross,
                         assess_batch=lambda packet, usage: {"status": "unavailable", "judgments": {}})
        initial = result["discovery"]["unreranked_ids"]
        self.assertEqual(selected, initial[:50])
        self.assertEqual(result["ranked_ids"], initial[:50][::-1] + initial[50:])
        self.assertEqual(result["policy"]["cross_assessed"], 50)

    def test_cache_rejects_unrequested_metadata(self):
        cache = MetadataCache()
        with self.assertRaises(ValueError):
            cache.remember(_provider("efetch.fcgi", id="199"), ["100"])
        self.assertFalse(cache.records(["100", "199"]))

    def test_latency_uses_actual_populated_callbacks_and_measured_call_cost(self):
        result = _search()
        result["delivery_callbacks"] = [
            {"kind": "first_page", "ids": [], "elapsed_seconds": 1.0},
            {"kind": "ranked_page_ready", "ids": ["100"], "elapsed_seconds": 2.0},
        ]
        report = _summarize([{"id": "fixture", "cold": result}], "cold", {"fixture": {"100"}})
        self.assertEqual(report["timings"]["first_screen_seconds"]["n"], 0)
        self.assertEqual(report["first_known_direct_seconds"]["p50"], 2.0)
        self.assertEqual(report["max_model_attempts_per_case"], 3)
        self.assertAlmostEqual(report["estimated_model_cost_per_case_usd"]["p95"], .003)
