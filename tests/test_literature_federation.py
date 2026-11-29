import unittest

from evolab.literature_discovery import merge_ranked
from evolab.literature_federation import fuse


def receipt(name, ids, *, candidates=()):
    return {"name": name, "query": name + " query", "ids": ids, "candidates": candidates}


def candidate(identifier, rank, source, source_id, **metadata):
    return {"id": identifier, "rank": rank, "source": source, "source_id": source_id, **metadata}


class LiteratureFederationTests(unittest.TestCase):
    def test_preserves_phase_one_ranks_for_pubmed_only(self):
        pubmed = [receipt("core", ["22", "17", "4"]), receipt("focused", ["4", "17"])]
        result = fuse(iter(pubmed), ())
        self.assertEqual(result["ids"], merge_ranked(pubmed))
        self.assertEqual(result["ids"], result["pubmed_ids"])
        self.assertEqual(result["europe_ids"], [])
        self.assertEqual(result["records"]["22"]["identifiers"]["pmid"], "22")

    def test_fuses_once_per_provider_and_preserves_all_rank_occurrences(self):
        pubmed = [receipt(f"same {i}", ["22", "17"]) for i in range(5)]
        europe = [receipt("core", ["53", "17"], candidates=[
            candidate("53", 1, "MED", "53", pmid="53"),
            candidate("53", 2, "PMC", "PMC909", pmid="53", pmcid="PMC909"),
            candidate("17", 3, "MED", "17", pmid="17"),
        ])]
        result = fuse(pubmed, europe)
        self.assertEqual(result["ids"], ["17", "22", "53"])
        seen_53 = result["records"]["53"]
        self.assertEqual([event["rank"] for event in seen_53["discoveries"]], [1, 2])
        self.assertEqual(seen_53["identifiers"]["pmcids"], ["PMC909"])
        self.assertEqual(seen_53["identifiers"]["europe_pmc"], [
            {"source": "MED", "id": "53"}, {"source": "PMC", "id": "PMC909"},
        ])
        seen_17 = result["records"]["17"]["discoveries"]
        self.assertEqual(len(seen_17), 6)
        self.assertEqual(seen_17[-1]["rank"], 3)

    def test_distinct_pubmed_strategies_do_not_outvote_europe_at_source_level(self):
        pubmed = [receipt("one", ["30", "40"]), receipt("two", ["30", "50"]),
                  receipt("three", ["30", "60"]), receipt("four", ["40", "50"])]
        europe = [receipt("other source", ["40", "70", "30"])]
        self.assertEqual(merge_ranked(pubmed + europe)[0], "30")
        self.assertEqual(fuse(pubmed, europe)["ids"][0], "40")

    def test_preserves_distinct_preprint_and_publication_even_with_related_metadata(self):
        europe = [receipt("topic", ["PPR:ABC", "17", "PMC88"], candidates=[
            candidate("PPR:ABC", 1, "PPR", "ABC", preprint=True, pmid="17", doi="10.1000/report"),
            candidate("17", 2, "MED", "17", pmid="17", doi="10.1000/report"),
            candidate("PMC88", 3, "PMC", "PMC88", pmcid="PMC88", doi="10.1000/report"),
        ])]
        result = fuse([receipt("topic", ["17"])], europe)
        self.assertEqual(result["ids"], ["17", "PPR:ABC", "PMC88"])
        preprint = result["records"]["PPR:ABC"]
        self.assertIsNone(preprint["identifiers"]["pmid"])
        self.assertTrue(preprint["discoveries"][0]["preprint"])
        self.assertEqual(preprint["discoveries"][0]["reported_pmid"], "17")

    def test_marks_adaptive_receipts_without_losing_previous_or_native_ids(self):
        result = fuse([receipt("topic", ["17"])], [{"stage": "adaptive", **receipt("alternate", ["PPR:42"])}],
                      supplemental_pubmed=[receipt("context", ["17", "92"])])
        self.assertEqual(set(result["ids"]), {"17", "92", "PPR:42"})
        self.assertEqual([event["stage"] for event in result["records"]["17"]["discoveries"]],
                         ["planned", "adaptive"])
        self.assertEqual(result["records"]["PPR:42"]["discoveries"][0]["stage"], "adaptive")

    def test_empty_inputs_do_not_create_records(self):
        self.assertEqual(fuse([receipt("empty", [])], []),
                         {"ids": [], "pubmed_ids": [], "europe_ids": [], "records": {}})


if __name__ == "__main__":
    unittest.main()
