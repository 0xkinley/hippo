import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from xml.etree.ElementTree import Element, SubElement, tostring

from evolab import hsre_direct_planning, hsre_scientific_judging, know_discovery


QUESTION = "Does early mobilisation after hip fracture reduce mortality?"
FIELDS = {"exposure": "early mobilisation", "population": "hip fracture", "outcomes": "mortality"}


class _Stopped(Exception):
    pass


def _model_plan():
    concepts = [{"term": "early mobilisation", "alternatives": ["early mobilization", "early ambulation"]},
                {"term": "hip fracture", "alternatives": []}, {"term": "mortality", "alternatives": ["death"]}]
    strategies = [{"groups": list(groups), "combine": "all", "scope": "mapped", "rationale": "fixture"}
                  for groups in ((1, 2), (2, 3), (1, 3), (1, 2, 3))]
    return {"concepts": concepts, "strategies": strategies, "reformulation": QUESTION,
            "unresolved_criteria": []}


def _records(ids):
    root = Element("PubmedArticleSet")
    for pmid in ids:
        citation = SubElement(SubElement(root, "PubmedArticle"), "MedlineCitation")
        SubElement(citation, "PMID").text = pmid
        article = SubElement(citation, "Article")
        SubElement(article, "ArticleTitle").text = f"Comparative hip-fracture mobility study {pmid}"
        SubElement(SubElement(article, "Abstract"), "AbstractText").text = (
            "Early mobilisation after hip fracture surgery reduced all-cause mortality."
        )
    return tostring(root)


class KnowDiscoveryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.events = []
        self.requests = []
        self.ai = []
        self.missing_records = set()
        self.fail_query = None
        self.stop = False
        self.routes = hsre_direct_planning._compile(_model_plan())
        self.ids = [[str(pid) for pid in interval] for interval in
                    (range(100, 200), range(150, 250), range(230, 240), range(245, 255))]
        pacer = patch.object(know_discovery._PACER, "wait")
        gateway = patch.object(know_discovery.ai_gateway, "complete", side_effect=self.complete)
        for replacement in (pacer, gateway):
            self.addCleanup(replacement.stop)
            replacement.start()

    def complete(self, purpose, parts, **kwargs):
        self.ai.append(purpose)
        self.assertEqual(parts[0]["text"], QUESTION)
        if purpose == hsre_direct_planning.PURPOSE:
            self.assertEqual(parts[1]["data"]["confirmed_research_fields"], FIELDS)
            return _model_plan(), "fixture"
        self.assertEqual(purpose, hsre_scientific_judging.PURPOSE)
        self.assertEqual(self.events[0]["kind"], "first_page")
        papers = parts[1]["data"]["papers"]
        return {"judgments": [{"alias": item["alias"], "label": "direct", "score": 85, "reason": "fixture"}
                              for item in papers]}, "fixture"

    def get(self, endpoint, **params):
        self.requests.append((endpoint, params))
        if endpoint == "esearch.fcgi":
            index = next((i for i, route in enumerate(self.routes) if route["query"] == params["term"]), None)
            if index is None:
                ids = ["123", "456"]
            elif index == self.fail_query:
                raise OSError("transient fixture failure")
            else:
                ids = self.ids[index]
            return json.dumps({"esearchresult": {"count": len(ids) + (100 if len(ids) == 100 else 0),
                                                  "idlist": ids, "querytranslation": params["term"]}})
        ids = params["id"].split(",")
        return _records(pid for pid in ids if pid not in self.missing_records)

    def publish(self, event):
        self.events.append(event)

    def check_stop(self):
        if self.stop:
            raise _Stopped()

    def collect(self, *, title_only=False, publish=None):
        return know_discovery.collect(QUESTION, FIELDS, title_only=title_only, checkpoint=self.path,
                                      publish=publish or self.publish, check_stop=self.check_stop, get=self.get)

    def test_early_and_scientific_ranking_keep_all_candidates_with_provenance(self):
        result = self.collect()
        self.assertEqual([event["kind"] for event in self.events], ["first_page", "ranked_page_ready"])
        self.assertFalse(self.events[1]["replace_visible_page"])
        self.assertEqual(len(self.events[0]["papers"]), 10)
        self.assertEqual(self.ai.count(hsre_direct_planning.PURPOSE), 1)
        self.assertEqual(self.ai.count(hsre_scientific_judging.PURPOSE), 2)
        self.assertEqual(result["assessment"]["assessed"], 20)
        self.assertEqual(result["outcome"], "candidates")
        pool = {pid for route in self.ids for pid in route}
        self.assertEqual(len(result["ranked_ids"]), len(pool))
        self.assertEqual(set(result["ranked_ids"]), pool)
        self.assertEqual(set(result["records"]), pool)
        self.assertTrue(result["records"]["100"]["digest"])
        self.assertEqual(len(result["discoveries"]["150"]), 2)
        self.assertEqual(len(result["queries"]), 4)
        self.assertTrue(result["queries"][0]["capped"])
        self.assertEqual(result["queries"][0]["reported_count"], 200)
        # Default discovery keeps the planned scope. These fixture strategies are mapped, so PubMed term
        # mapping applies (live miss: literal phrases lost PMIDs 39284334 and 42977987).
        for query in result["queries"]:
            self.assertNotIn("[Title/Abstract]", query["query"])
            self.assertNotIn("[Title]", query["query"])

    def test_rate_limited_title_only_fallback_for_search_and_ranking(self):
        def reject(*args, **kwargs):
            raise know_discovery.ai_gateway.GatewayRefused("rate_cap", "fixture limit")

        with patch.object(know_discovery.ai_gateway, "complete", side_effect=reject):
            result = self.collect(title_only=True)
        self.assertTrue(result["used_lexical_fallback"])
        self.assertIn("hip fracture", result["queries"][0]["query"])
        self.assertTrue(all("[Title]" in row["query"] and "[Title/Abstract]" not in row["query"]
                            for row in result["queries"]))
        self.assertEqual(result["assessment"]["assessed"], 0)
        self.assertTrue(any(row["source"] == "Scientific ranking" for row in result["limitations"]))
        self.assertEqual(set(result["ranked_ids"]), {"123", "456"})

    def test_title_only_constrains_every_direct_route(self):
        self.routes = hsre_direct_planning._compile(_model_plan(), "pubmed_title")
        result = self.collect(title_only=True)
        self.assertFalse(result["used_lexical_fallback"])
        self.assertEqual(result["assessment"]["assessed"], 20)
        self.assertTrue(all("[Title]" in row["query"] and "[Title/Abstract]" not in row["query"]
                            for row in result["queries"]))
        self.assertEqual({row["scope"] for row in result["queries"]}, {"title"})

    def test_stop_and_resume_reuses_completed_strategy_metadata_and_assessment(self):
        def stop_on_preview(event):
            self.publish(event)
            self.stop = event["kind"] == "first_page"

        with self.assertRaises(_Stopped):
            self.collect(publish=stop_on_preview)
        had_queries = {params["term"] for endpoint, params in self.requests if endpoint == "esearch.fcgi"}
        had_records = {pmid for endpoint, params in self.requests if endpoint == "efetch.fcgi"
                       for pmid in params["id"].split(",")}
        self.assertEqual(len(had_queries), 2)
        self.assertTrue(had_records)
        self.requests.clear()
        self.stop = False
        result = self.collect()
        self.assertEqual(len(result["queries"]), 4)
        self.assertEqual(self.ai.count(hsre_direct_planning.PURPOSE), 1)
        self.assertFalse(had_queries & {params["term"] for endpoint, params in self.requests
                                       if endpoint == "esearch.fcgi"})
        self.assertFalse(had_records & {pmid for endpoint, params in self.requests if endpoint == "efetch.fcgi"
                                       for pmid in params["id"].split(",")})
        self.requests.clear()
        self.ai.clear()
        replay = self.collect()
        self.assertEqual(replay, result)
        self.assertEqual((self.requests, self.ai), ([], []))

    def test_resume_refills_partial_metadata_and_keeps_successful_followup_candidates(self):
        self.ids = [["100", "101"], [str(pid) for pid in range(102, 145)], ["220"], ["221"]]
        self.fail_query = 1
        self.missing_records.add("220")
        first = self.collect()
        self.assertEqual(set(first["ranked_ids"]), {"100", "101", "220", "221"})
        self.assertNotIn("220", first["records"])
        self.assertEqual(first["queries"][1]["status"], "failed")
        self.assertEqual(len(first["queries"]), 4)
        self.fail_query = None
        self.missing_records.clear()
        self.requests.clear()
        resumed = self.collect()
        queried = [params["term"] for endpoint, params in self.requests if endpoint == "esearch.fcgi"]
        hydrated = {pmid for endpoint, params in self.requests if endpoint == "efetch.fcgi"
                    for pmid in params["id"].split(",")}
        self.assertEqual(queried, [self.routes[1]["query"]])
        self.assertEqual(hydrated, set(self.ids[1]) | {"220"})
        self.assertEqual(len(resumed["queries"]), 4)
        self.assertTrue(set(first["ranked_ids"]) < set(resumed["ranked_ids"]))
        self.assertEqual(set(resumed["records"]), set(resumed["ranked_ids"]))

    def test_corrupt_receipt_is_recovered_without_reloading_other_strategies(self):
        first = self.collect()
        folder = next(self.path.glob("*/queries"))
        corrupted = next(path for path in folder.iterdir()
                         if self.routes[0]["query"] in json.loads(path.read_text())["successful"])
        corrupted.write_text("{}")
        self.requests.clear()
        resumed = self.collect()
        self.assertEqual([params["term"] for endpoint, params in self.requests if endpoint == "esearch.fcgi"],
                         [self.routes[0]["query"]])
        self.assertEqual(set(first["records"]), set(resumed["records"]))


class SpellingRouteTests(TestCase):
    """Field-tagged PubMed phrases are literal, so a route needs both spellings (live SGLT2 miss, PMID 39284334)."""

    def plan(self, alternatives, scope="title_abstract"):
        return {"concepts": [{"term": "SGLT2 inhibitors", "alternatives": []},
                             {"term": "hospitalization for heart failure", "alternatives": alternatives}],
                "strategies": [{"groups": [1, 2], "combine": "all", "scope": scope, "rationale": "fixture"}],
                "reformulation": "SGLT2 inhibitors and heart failure hospitalisation", "unresolved_criteria": []}

    def test_tagged_routes_add_british_and_american_spellings(self):
        for mode, tag in (("pubmed_text", "[Title/Abstract]"), ("pubmed_title", "[Title]")):
            query = hsre_direct_planning._compile(self.plan(["heart failure hospitalisations"]), mode)[0]["query"]
            for phrase in ("hospitalization for heart failure", "hospitalisation for heart failure",
                           "heart failure hospitalisations", "heart failure hospitalizations"):
                self.assertIn(f'"{phrase}"{tag}', query)
            self.assertEqual(query.count('"SGLT2 inhibitors"'), 1)

    def test_mapped_routes_are_unchanged_and_long_routes_fall_back_to_planned_terms(self):
        mapped = hsre_direct_planning._compile(self.plan([], scope="mapped"))[0]["query"]
        self.assertNotIn("hospitalisation", mapped)
        long_terms = [f"{'x' * 70} hospitalization variant {index}" for index in range(3)]
        routes = hsre_direct_planning._compile(self.plan(long_terms), "pubmed_text")
        self.assertEqual(len(routes), 1)
        self.assertLessEqual(len(routes[0]["query"]), hsre_direct_planning._MAX_QUERY)
        self.assertNotIn("hospitalisation", routes[0]["query"])
