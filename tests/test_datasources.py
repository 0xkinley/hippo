import json
import tempfile
import unittest

from evolab import datasources, tabular
from evolab.storage import Store

CSV = "\n".join(['"glucose","bmi","age","class"'] + [
    f"{100 + (index * 37) % 90},{20 + (index * 13) % 20},{20 + (index * 7) % 60},{'tested_positive' if index % 3 == 0 else 'tested_negative'}"
    for index in range(300)] + ["150,30,50,'tested_positive\\t'"]).encode()


def fake_openml(description):
    calls = []

    def get(url, limit=datasources.MAX_BYTES):
        calls.append(url)
        if "/api/v1/json/data/" in url:
            return json.dumps({"data_set_description": description}).encode()
        return CSV
    return get, calls


DESCRIPTION = {"id": "37", "name": "diabetes", "version": "1", "status": "active", "licence": "Public", "visibility": "public",
               "file_id": "37", "default_target_attribute": "class", "citation": "Smith et al.", "original_data_url": "https://example.org"}


class DataSourceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.store = Store(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_keyword_matching_stays_local(self):
        result = datasources.suggest("Can we predict diabetes from glucose and BMI?", use_ai=False)
        self.assertEqual(result["matches"][0]["id"], 37)
        self.assertEqual(result["chooser"], "keyword match")
        self.assertEqual(datasources.suggest("Effects of chronic fatigue", use_ai=False)["matches"], [])

    def test_ai_suggestions_are_limited_to_the_catalog(self):
        def model(method, url, body, timeout):
            self.assertNotIn("http", body["messages"][-1]["content"].split("researcher asks:")[0])
            return {"message": {"content": json.dumps({"picks": [{"id": 999, "why": "made up"}, {"id": 42972, "why": "kidney"}]})}}
        self.assertEqual([pick["id"] for pick in datasources.ai_suggest("kidney disease", send=model)], [42972])

    def test_no_match_for_b12_and_septic_shock(self):
        result = datasources.suggest("What is the evidence of vitamin B12 in septic shock?", send=lambda *args: self.fail("unrelated catalog"))
        self.assertEqual(result["matches"], [])

    def test_empty_ai_selection_is_respected(self):
        result = datasources.suggest("kidney disease", send=lambda *args: {"message": {"content": '{"picks":[]}'}})
        self.assertEqual(result["matches"], [])

    def test_fetch_records_source_and_cleans_labels_transparently(self):
        get, calls = fake_openml(DESCRIPTION)
        profile = datasources.fetch(self.store, 37, get=get)
        self.assertTrue(all(url.startswith("https://www.openml.org/") for url in calls))
        self.assertEqual(profile["source"]["licence"], "Public")
        plan = tabular.draft_plan(self.store, {"question": "Predict diabetes?", "dataset": profile["dataset"], "target": "class",
                                               "candidates": 3, "seconds": 60, "use_ai": False})
        self.assertEqual(plan["source"]["url"], "https://www.openml.org/d/37")
        self.assertEqual(set(plan["counts"]), {"tested_negative", "tested_positive"})
        self.assertEqual(plan["label_cleaning"], [{"raw": "'tested_positive\\t'", "now": "tested_positive", "rows": 1}])

    def test_four_heart_releases_keep_their_published_schemas(self):
        for identifier, rows, width, outcome in [(194,303,14,"num"), (231,294,14,"num"),
                                                  (1513,123,13,"Class"), (1512,200,14,"Class")]:
            entry = datasources.BY_ID[identifier]
            self.assertEqual((entry["rows"],entry["outcome"]), (rows,outcome))
            numbered = entry["coded"]
            headers = ([f"V{i+1}" for i in range(width-1)] if numbered else
                       "age sex cp trestbps chol fbs restecg thalach exang oldpeak slope ca thal".split()) + [outcome]
            content = (",".join(headers) + "\n" + "\n".join(
                ",".join([str(i)]*(width-1) + [str((i % 2)+int(numbered))]) for i in range(rows))).encode()
            description = {**DESCRIPTION, "id": str(identifier), "default_target_attribute": outcome}
            def get(url, limit=datasources.MAX_BYTES):
                return json.dumps({"data_set_description":description}).encode() if "/api/" in url else content
            result = datasources.fetch(self.store, identifier, get=get)
            self.assertEqual((result["rows"],len(result["columns"])), (rows,width))
            self.assertEqual(result["source"]["id"], identifier)
            self.assertTrue(result["source"]["licence"])

    def test_fetch_refuses_unlicensed_inactive_or_offsite_data(self):
        for change, message in (({"licence": ""}, "licence"), ({"status": "deactivated"}, "not active"),
                                ({"visibility": "private"}, "public")):
            get, _ = fake_openml({**DESCRIPTION, **change})
            with self.assertRaisesRegex(ValueError, message):
                datasources.fetch(self.store, 37, get=get)
        with self.assertRaisesRegex(ValueError, "only downloads from openml.org"):
            datasources._get("https://example.org/data.csv")
        with self.assertRaisesRegex(ValueError, "numeric"):
            datasources.fetch(self.store, "37")


if __name__ == "__main__":
    unittest.main()
