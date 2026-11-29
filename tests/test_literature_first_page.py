import unittest

from evolab.literature_first_page import RERANK_LIMIT, rank


def record(title, *abstract, types=(), indexing=()):
    return {"title": title, "abstract": list(abstract), "types": list(types), "indexing": list(indexing)}


class FirstPageRankingTests(unittest.TestCase):
    def test_joint_procedure_and_condition_precede_outcome_only_and_neighboring_procedure(self):
        ids = ["1", "2", "3"]
        records = {
            "1": record("Mortality and recovery after surgery for abdominal trauma"),
            "2": record("Mortality after external fixation for pelvic fractures"),
            "3": record("Percutaneous fixation of unstable pelvic fractures", "We measured mortality in a cohort."),
        }
        intent = {"fields": {"population": "pelvic fractures", "exposure": "percutaneous fixation", "outcomes": "mortality"}}
        self.assertEqual(rank(ids, records, intent), ["3", "2", "1"])

    def test_qualified_comparator_distinguishes_a_direct_study_from_adjacent_procedures(self):
        records = {
            "1": record("Early weight bearing after ankle fractures", "Early weight bearing was used after surgery."),
            "2": record("Rehabilitation following ankle fractures", "Our study compared early with delayed weight bearing."),
            "3": record("Early versus delayed weight bearing after ankle fractures",
                        "Participants receiving early weight bearing or delayed weight bearing were followed."),
        }
        intent = {"population": "ankle fractures", "exposure": "early weight bearing", "comparison": "delayed weight bearing"}
        self.assertEqual(rank(list(records), records, intent)[0], "3")

    def test_distinct_negative_prefix_remains_part_of_a_qualified_procedure(self):
        records = {
            "1": record("Non-invasive ventilation for respiratory failure"),
            "2": record("Invasive ventilation for respiratory failure"),
            "3": record("A direct comparison of invasive and noninvasive ventilation in respiratory failure",
                        "Invasive ventilation and non-invasive ventilation were compared."),
        }
        intent = {"population": "respiratory failure", "exposure": "invasive ventilation",
                  "comparison": "non-invasive ventilation"}
        self.assertEqual(rank(list(records), records, intent), ["3", "2", "1"])

    def test_numeric_and_molecular_qualifiers_remain_distinct(self):
        cases = (
            ("serum IL-6", "serum IL-8"),
            ("CD4+ T cells", "CD4− T cells"),
            ("0.5 mg dexamethasone", "5 mg dexamethasone"),
        )
        for target, related in cases:
            with self.subTest(target=target):
                records = {"1": record(f"{related} in asthma"), "2": record(f"{target} in asthma")}
                self.assertEqual(rank(list(records), records, {"population": "asthma", "exposure": target}), ["2", "1"])

    def test_overlapping_arm_label_alone_has_no_comparison_bonus(self):
        records = {
            "1": record("Exercise for chronic pain"),
            "2": record("Supervised exercise for chronic pain", types=("Comparative Study",)),
        }
        intent = {"exposure": "exercise", "comparison": "supervised exercise", "population": "chronic pain"}
        self.assertEqual(rank(list(records), records, intent), ["1", "2"])

    def test_population_topic_anchors_support_long_contextual_fields(self):
        records = {
            "1": record("Low-dose aspirin after major abdominal surgery"),
            "2": record("Low-dose aspirin after laparoscopic ovarian cystectomy"),
        }
        intent = {"fields": {"population": "women undergoing laparoscopic ovarian cystectomy in acute care",
                             "exposure": "low-dose aspirin"},
                  "topic_anchors": {"population": ["laparoscopic ovarian cystectomy"]}}
        self.assertEqual(rank(list(records), records, intent), ["2", "1"])

    def test_review_intent_can_prioritize_a_review_when_topics_match(self):
        records = {
            "1": record("Bariatric surgery for severe obesity", types=("Clinical Trial",)),
            "2": record("Bariatric surgery for severe obesity", types=("Systematic Review",)),
        }
        intent = {"fields": {"population": "severe obesity", "exposure": "bariatric surgery"},
                  "question": "What systematic reviews cover bariatric surgery for severe obesity?"}
        self.assertEqual(rank(list(records), records, intent), ["2", "1"])

    def test_missing_records_keep_their_slots_and_the_unhydrated_tail_stays_intact(self):
        ids = [str(i) for i in range(RERANK_LIMIT + 4)]
        records = {"0": record("Inflammation in one cohort"), "2": record("Acute appendicitis and gut inflammation"),
                   str(RERANK_LIMIT): record("Gut inflammation in acute appendicitis")}
        intent = {"population": "acute appendicitis", "outcomes": "gut inflammation"}
        self.assertEqual(rank(ids, records, intent), ["2", "1", "0", *ids[3:]])
        self.assertEqual(ids, [str(i) for i in range(RERANK_LIMIT + 4)])

    def test_empty_and_unmatched_intents_preserve_source_order(self):
        records = {"1": record("First paper"), "2": record("Second paper")}
        receipts = [{"ids": ["2"], "status": "complete"}]
        ids = ["1", "2"]
        self.assertEqual(rank(ids, records, {}, receipts), ids)
        self.assertEqual(rank(ids, records, {"exposure": "hip fracture"}, receipts), ids)

    def test_provider_support_only_breaks_near_ties_and_duplicate_lists_count_once(self):
        records = {"1": record("Lupus"), "2": record("Lupus")}
        receipts = [{"ids": ["2"], "status": "complete"}]
        ids = ["1", "2"]
        intent = {"population": "lupus"}
        self.assertEqual(rank(ids, records, intent, receipts * 4), ids)
        receipts.append({"ids": ["2", "3"], "status": "complete"})
        self.assertEqual(rank(ids, records, intent, receipts), ["2", "1"])


if __name__ == "__main__":
    unittest.main()
