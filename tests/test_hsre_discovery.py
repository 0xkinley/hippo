import json
from unittest import TestCase
from unittest.mock import patch

from evolab import hsre_discovery as hsre


GRAPH = {"original_wording": "test question", "entities": [], "frames": []}


def search_reply(ids):
    return json.dumps({"esearchresult": {"count": len(ids), "idlist": ids}})


def metadata(ids, *, references=False):
    rows = []
    for identifier in ids:
        ref = ('<PubmedData><ReferenceList><Reference><ArticleIdList>'
               '<ArticleId IdType="pubmed">33</ArticleId></ArticleIdList>'
               '</Reference></ReferenceList></PubmedData>') if references else ""
        rows.append(f"<PubmedArticle><MedlineCitation><PMID>{identifier}</PMID><Article>"
                    f"<ArticleTitle>Paper {identifier}</ArticleTitle></Article></MedlineCitation>{ref}</PubmedArticle>")
    return "<PubmedArticleSet>" + "".join(rows) + "</PubmedArticleSet>"


def no_wait(seconds):
    pass


class HSREDiscoveryTests(TestCase):
    def test_progressive_results_and_bounded_adaptation_after_empty_initial_routes(self):
        calls, previews = [], []

        def provider(endpoint, **params):
            calls.append((endpoint, params))
            if endpoint == "efetch.fcgi":
                return metadata(params["id"].split(","))
            return search_reply(["11", "22"] if params["term"] == "recovery" else [])

        with patch.object(hsre.hsre_term_routes, "routes", return_value=[
            {"name": term, "query": term} for term in ("a", "b", "recovery", "d")
        ]):
            result = hsre.search_graph(GRAPH, validate=lambda graph: None, get=provider, pace=no_wait,
                                       on_first_page=previews.append)
        self.assertEqual(result["adaptive_reason"], "empty")
        self.assertEqual(result["pubmed_search_calls"], 4)
        self.assertEqual(len(previews), 1)
        self.assertEqual(previews[0]["ids"], [])
        self.assertEqual(result["unreranked_ids"], ["11", "22"])
        self.assertEqual(result["first_page"][0]["pmid"], "11")
        self.assertEqual(result["metadata_calls"], 1)

    def test_native_europe_dense_and_link_ids_keep_distinct_provenance(self):
        def provider(endpoint, **params):
            return search_reply(["11"]) if endpoint == "esearch.fcgi" else metadata(params["id"].split(","), references=True)

        europe = {"ids": ["PPR:abc", "11"], "candidates": [
            {"id": "PPR:abc", "source": "PPR", "source_id": "abc", "rank": 1, "preprint": True, "title": "A paper"},
            {"id": "11", "source": "MED", "source_id": "11", "rank": 2, "pmid": "11"},
        ]}
        with (patch.object(hsre.hsre_term_routes, "routes", return_value=[{
                  "name": "a", "query": "a", "europe_pmc_query": "a"}]),
              patch.object(hsre.literature_europe_pmc, "search", return_value=europe)):
            result = hsre.search_graph(GRAPH, validate=lambda graph: None, get=provider, pace=no_wait,
                                       europe=True, dense=lambda _: {"ids": ["22", "11"]}, citations=True)
        self.assertEqual(set(result["ranked_ids"]), {"11", "22", "33", "PPR:abc"})
        records = result["records"]
        self.assertEqual({row["provider"] for row in records["11"]["discoveries"]}, {"PubMed", "Europe PMC", "Dense"})
        self.assertEqual(result["citations"]["links"][0], {"seed": "11", "id": "33", "rank": 1, "direction": "references"})
        self.assertIn("PPR:abc", [row["id"] for row in result["first_page"]])

    def test_optional_source_failure_does_not_turn_into_zero(self):
        def provider(endpoint, **params):
            return search_reply([])

        with patch.object(hsre.hsre_term_routes, "routes", return_value=[{"name": "a", "query": "a"}]):
            result = hsre.search_graph(GRAPH, validate=lambda graph: None, get=provider, pace=no_wait,
                                       dense=lambda _: {"ids": ["11", "11"]})
        self.assertEqual(result["dense"]["status"], "failed")
        self.assertEqual(result["outcome"], "undetermined")

    def test_unresolved_generation_stays_unresolved(self):
        result = hsre.search_question("uncertain wording", interpret=lambda _: {"status": "incomplete", "graph": None},
                                      validate=lambda graph: self.fail("No graph can be validated"))
        self.assertEqual(result["outcome"], "undetermined")
        self.assertEqual(result["ranked_ids"], [])
