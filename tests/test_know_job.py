import json
import os
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from unittest.mock import patch
from urllib.request import Request

from evolab import ai_gateway, evidence, geo_search, know_job, lifecycle, egress, openai_review, pubmed_review, review_plan, screening
from evolab import journey, journey_history
from evolab.storage import Store, file_lock, read_json, write_json


def article(pmid):
    return f"""<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article>
        <ArticleTitle>Paper {pmid}</ArticleTitle>
        <AuthorList><Author><LastName>First</LastName></Author><Author><LastName>Senior</LastName>
        <AffiliationInfo><Affiliation>Last author institution</Affiliation></AffiliationInfo></Author></AuthorList>
        <Abstract><AbstractText>Mouse measurements of walking increased after treatment relative to vehicle at week 1.</AbstractText></Abstract>
        </Article></MedlineCitation></PubmedArticle>"""


class GeoTests(unittest.TestCase):
    def test_series_metadata_from_ncbi_with_two_organisms(self):
        def get(endpoint, **params):
            if endpoint == "esearch.fcgi":
                self.assertIn("gse[Entry Type]", params["term"])
                return {"esearchresult": {"idlist": ["11", "22"], "count": "2"}}
            self.assertEqual((endpoint, params["id"]), ("esummary.fcgi", "11,22"))
            return {"result": {"uids": ["11", "22"],
                    "11": {"uid": "11", "accession": "GSE1", "title": "Human series", "taxon": "Homo sapiens",
                           "n_samples": 15, "gpl": "22;33"},
                    "22": {"uid": "22", "accession": "GSE2", "title": "Mouse series", "taxon": "Mus musculus"}}}
        with patch("evolab.geo_search.time.sleep"):
            found = geo_search.search("exercise", get)
        self.assertEqual([r["organism"] for r in found["matches"]], ["Homo sapiens", "Mus musculus"])
        self.assertEqual(found["matches"][0]["sample_count"], 15)
        self.assertEqual(found["matches"][0]["platform"], "GPL22, GPL33")
        self.assertIsNone(found["matches"][1]["sample_count"])
        self.assertTrue(found["matches"][1]["url"].endswith("?acc=GSE2"))

    def test_empty_series_search_distinct_from_malformed_response(self):
        self.assertEqual(geo_search.search("topic", lambda *a, **kw: {"esearchresult": {"count": 0, "idlist": []}})["matches"], [])
        with self.assertRaisesRegex(ValueError, "GEO metadata"):
            geo_search.search("topic", lambda *a, **kw: {"esearchresult": {"count": 1, "idlist": []}})
        with self.assertRaisesRegex(ValueError, "search fields"):
            geo_search.search("topic", lambda *a, **kw: {"esearchresult": {
                "count": 0, "idlist": [], "errorlist": {"fieldsnotfound": ["bad"]}}})
        with self.assertRaisesRegex(ValueError, "incomplete"):
            geo_search.parse_summary({"uids": []}, ["1"])
        with self.assertRaisesRegex(ValueError, "accession"):
            geo_search.parse_summary({"uids": ["1"], "1": {"uid": "1", "accession": "GSM1"}}, ["1"])

    def test_source_redirects_checked_before_opening_destination(self):
        request = Request("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi")
        for url in ("https://clinicaltrials.gov/", "https://outside.invalid/", "http://eutils.ncbi.nlm.nih.gov/",
                    "https://eutils.ncbi.nlm.nih.gov@outside.invalid/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                egress._Redirect("literature").redirect_request(request, None, 302, "found", {}, url)


class KnowJobTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.store = Store(resources.enter_context(tempfile.TemporaryDirectory()))
        self.project = lifecycle.create(self.store, "Does treatment affect walking in mice?")
        self.id = self.project["id"]
        self.folder = lifecycle.project_dir(self.store, self.id)
        self.fields = {**dict.fromkeys(lifecycle.FIELDS, ""), "exposure": "treatment", "outcomes": "walking", "species": "mice"}
        self.query = "(treatment) AND (walking) AND (mice)"
        self.requests = []
        self.asked = []

        def get(endpoint, **params):
            self.requests.append(endpoint)
            if endpoint == "esearch.fcgi":
                return json.dumps({"esearchresult": {"count": 2, "idlist": ["1", "2"]}})
            return ("<PubmedArticleSet>" + article("1") + article("2") + "</PubmedArticleSet>").encode()

        original = pubmed_review.run
        self.pubmed = resources.enter_context(patch.object(pubmed_review, "run",
            side_effect=lambda *a, **kw: original(*a, get=get, **kw)))
        resources.enter_context(patch.object(pubmed_review.time, "sleep", return_value=None))
        self.trials = resources.enter_context(patch.object(know_job.trial_results, "find_trials", side_effect=lambda s, i, terms:
            {"terms": terms, "trials": []}))
        self.geo = resources.enter_context(patch.object(geo_search, "search",
            side_effect=lambda terms: {"terms": terms, "total": 0, "matches": []}))

        resources.enter_context(patch("socket.socket.connect", side_effect=AssertionError("Unexpected network connection")))

        def response(payload):
            return {"status": "completed", "model": openai_review.ai_gateway.DEFAULT_MODEL, "output": [{"type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(payload)}]}]}

        def transport(method, url, body, timeout):
            self.assertEqual((method, url), ("POST", openai_review.ai_gateway.OPENAI_URL))
            self.assertTrue(body["text"]["format"]["strict"])
            self.assertIs(body["store"], False)
            prompt = body["input"]
            self.assertNotIn("Last author institution", prompt)
            self.asked.append(prompt)
            if "screen papers" in prompt:
                return response({"status": "included", "reason": "Original measurements.", "design": "animal study",
                                 "population": "animal", "species_quote": "Mouse measurements of walking increased after treatment"})
            schema = body["text"]["format"]["schema"]["properties"]
            self.assertIn(2, schema["key_numbers"]["items"]["enum"])
            self.assertEqual(schema["findings"]["items"]["properties"]["quote"]["type"], "integer")
            return response({"species": "mouse", "strain": "", "age": "", "sex": "", "model": "", "confidence": "low",
                             "n": None, "key_numbers": [2], "findings": [{"species": "mouse", "cell_system": "",
                             "intervention": "treatment", "comparator": "vehicle", "endpoint": "measurements",
                             "time_point": "week 1", "direction": "increase", "quote": 2}]})
        self.ask = resources.enter_context(patch.object(openai_review, "SEND", side_effect=transport))
        self.response = response

    def confirm(self):
        return lifecycle.confirm(self.store, self.id, {"fields": self.fields, "query": self.query})

    def wait(self):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            state = know_job.status(self.store, self.id)
            if state["status"] not in know_job.ACTIVE:
                return state
            threading.Event().wait(.01)
        self.fail("Background job did not finish")

    def test_requires_confirmation_and_keeps_query_fixed_while_running(self):
        self.assertEqual(know_job.status(self.store, self.id)["status"], "idle")
        with self.assertRaisesRegex(ValueError, "Confirm"):
            know_job.start(self.store, self.id)
        self.confirm()
        gate, release = threading.Event(), threading.Event()
        run = self.pubmed.side_effect

        def held(*args, **kw):
            gate.set()
            if not release.wait(3):
                raise ValueError("Worker timed out")
            return run(*args, **kw)

        self.pubmed.side_effect = held
        know_job.start(self.store, self.id)
        try:
            self.assertTrue(gate.wait(3))
            self.assertEqual(know_job.start(self.store, self.id)["status"], "running")
            with self.assertRaisesRegex(ValueError, "already uses"):
                lifecycle.confirm(self.store, self.id, {"fields": self.fields, "query": "another"})
            with self.assertRaisesRegex(ValueError, "Pause"):
                know_job.start(self.store, self.id, rerun={"fields": self.fields, "query":"another",
                                                          "review_id":lifecycle.load(self.store, self.id)["review_id"]})
            self.assertEqual(know_job.stop(self.store, self.id)["status"], "stopping")
        finally:
            release.set()
        self.assertEqual(self.wait()["status"], "stopped")
        self.assertEqual(self.pubmed.call_count, 1)

    def test_rerun_creates_a_new_review_and_leaves_every_previous_checkpoint_intact(self):
        previous = self.confirm()
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        old_review = self.store.root / "review-plans" / previous["review_id"]
        kept_paths = [self.folder / name for name in ("know-job.json", "know-sources.json", "evidence.json")] + [
            old_review / name for name in ("pubmed.json", "screening.json")]
        original = {path: path.read_bytes() for path in kept_paths}
        simulation = self.folder / "simulations" / "saved.json"
        write_json(simulation, {"data_kind":"SIMULATED – virtual mouse"})
        lifecycle.update_stage(self.store, self.id, "simulate", {"status": "done", "summary": "Simulation saved."})

        # Even identical terms run against a newly versioned protocol, while transport retries reuse it.
        payload = {"fields":self.fields, "query":self.query, "review_id":previous["review_id"]}
        self.assertEqual(know_job.start(self.store, self.id, rerun=payload)["status"], "running")
        self.assertEqual(self.wait()["status"], "done")
        active = lifecycle.load(self.store, self.id)
        self.assertEqual(active["search_version"], 2)
        self.assertEqual(active["search_history"][0]["review_id"], previous["review_id"])
        self.assertNotEqual(active["review_id"], previous["review_id"])
        self.assertEqual(review_plan.load(self.store, active["review_id"])["search_version"], 2)
        self.assertTrue(review_plan.managed_by_know(self.store, review_plan.load(self.store, previous["review_id"])))
        self.assertTrue((lifecycle.evidence_dir(self.store, active) / "evidence.json").is_file())
        self.assertEqual({path: path.read_bytes() for path in kept_paths}, original)
        self.assertTrue(simulation.is_file())
        self.assertEqual(active["stages"]["simulate"]["status"], "needs attention")
        self.assertEqual(know_job.start(self.store, self.id, rerun=payload)["status"], "done")
        self.assertEqual(self.pubmed.call_count, 2)
        with self.assertRaisesRegex(ValueError, "another view"):
            know_job.start(self.store, self.id, rerun={**payload, "query":"stale changed query"})
        with self.assertRaisesRegex(ValueError, "no longer active"):
            know_job.set_inclusion(self.store, self.id, "1", digest="old", include=False, expected_review=previous["review_id"])

    def test_include_rat_as_exception_extract_once_and_restore_original_screening(self):
        project = self.confirm()
        mouse_article = article
        def by_species(pmid):
            xml = mouse_article(pmid)
            return xml.replace("Mouse measurements", "Rat measurements") if pmid == "2" else xml

        with patch(__name__ + ".article", side_effect=by_species):
            know_job.start(self.store, self.id)
            self.assertEqual(self.wait()["status"], "done")
        review_id = project["review_id"]
        path = self.store.root / "review-plans" / review_id / "screening.json"
        original = read_json(path)["decisions"]["2"]
        self.assertEqual((original["status"], original["by"]), ("excluded", screening.SPECIES_RULE))
        self.assertEqual([r["pmid"] for r in evidence.load_rows(self.folder)], ["1"])
        self.asked.clear()

        def include(value, digest=original["digest"]):
            return know_job.set_inclusion(self.store, self.id, "2", digest=digest, include=value,
                                          note="Include this related rat study.")

        with file_lock(self.folder / "know-worker.lock"), self.assertRaisesRegex(ValueError, "Pause"):
            include(True)
        with self.assertRaises(ValueError):
            include(True, digest="superseded")
        state = include(True)
        self.assertEqual(state["status"], "stopped")
        extraction = next(phase for phase in state["phases"] if phase["name"] == "Extraction")
        self.assertEqual((extraction["done"], extraction["total"]), (1, 2))
        manual = read_json(path)["decisions"]["2"]
        self.assertEqual(manual["original_decision"], original)
        self.assertEqual(pubmed_review.view(self.store, review_id)["counts"]["included"], 2)
        include(True)
        self.assertEqual(manual, read_json(path)["decisions"]["2"])
        self.assertEqual(include(False)["status"], "done")
        self.assertEqual(read_json(path)["decisions"]["2"], original)
        include(True)
        self.assertEqual(self.asked, [])
        transport = self.ask.side_effect

        def extract_rat(method, url, body, timeout):
            self.assertIn("Rat measurements", body["input"])
            result = transport(method, url, body, timeout)
            part = result["output"][0]["content"][0]
            data = json.loads(part["text"])
            data["species"] = data["findings"][0]["species"] = "rat"
            part["text"] = json.dumps(data)
            return result

        self.ask.side_effect = extract_rat
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.pubmed.call_count, 1)
        self.assertEqual(self.trials.call_count, 1)
        self.assertEqual(self.geo.call_count, 1)
        matrix = evidence.gap_map(evidence.load_rows(self.folder))["matrix"]
        self.assertEqual({r["species"] for r in matrix["rows"]}, {"mouse", "rat"})
        include(False)
        self.assertEqual(read_json(path)["decisions"]["2"], original)
        self.assertEqual(pubmed_review.view(self.store, review_id)["counts"]["excluded"], 1)
        self.assertEqual(include(True)["status"], "done")  # Cached rat extraction is still current.
        self.assertEqual(len(self.asked), 1)

    def test_progress_pause_at_saved_paper_then_resume_without_duplicate_requests(self):
        project = self.confirm()
        update = know_job._update
        ask = self.ask.side_effect
        seen = []

        def stop_mid_request(prompt, *args, **kwargs):
            know_job.stop(self.store, self.id)
            return ask(prompt, *args, **kwargs)

        def record(folder, **changes):
            result = update(folder, **changes)
            if changes.get("step") == "Screening":
                seen.append((changes["done"], changes["total"], changes["eta_minutes"]))
            return result

        self.ask.side_effect = stop_mid_request
        with patch.object(know_job, "_update", side_effect=record):
            know_job.start(self.store, self.id)
            stopped = self.wait()
            self.assertEqual((stopped["status"], stopped["done"]), ("stopped", 1))
        self.ask.side_effect = ask
        self.assertEqual(seen[0], (0, 2, None))
        self.assertEqual(len(self.asked), 2)
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(state["percent"], 100)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.trials.call_count, 1)
        self.assertNotIn("mice", self.trials.call_args.kwargs["terms"])
        self.assertEqual(self.geo.call_count, 1)
        self.assertEqual(len([p for p in self.asked if "screen papers" in p]), 4)
        rows = evidence.load_rows(self.folder)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1]["lab"], "Last author institution")
        self.assertEqual(rows[1]["by"], openai_review.by(openai_review.ai_gateway.DEFAULT_MODEL))
        self.assertEqual(rows[1]["findings"][0]["quote"], rows[1]["abstract"])
        self.assertEqual(rows[1]["key_numbers"], [rows[1]["abstract"]])
        saved = read_json(self.store.root / "review-plans" / project["review_id"] / "screening.json")
        self.assertEqual(saved["decisions"]["1"]["by"], openai_review.by(openai_review.ai_gateway.DEFAULT_MODEL))
        self.assertEqual(know_job.start(self.store, self.id)["status"], "done")
        self.assertEqual(lifecycle.load(self.store, self.id)["stages"]["know"]["status"], "done")

    def test_minute_wait_in_screening_and_extraction_can_stop_then_resume_without_redispatch(self):
        self.confirm()
        now = 1_700_000_000
        observed = {}

        def advance(seconds):
            nonlocal now
            calls = len(self.asked)
            # Stop during the second screen of the first paper, then before its extraction.
            if calls in (1, 4) and calls not in observed:
                before = know_job.status(self.store, self.id)
                now += seconds
                after = know_job.status(self.store, self.id)
                observed[calls] = (before, after)
                know_job.stop(self.store, self.id)
            else:
                now += seconds

        with (ai_gateway.scope(self.store.root, self.id, "reader"),
              patch.dict(os.environ, {"EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "1"}),
              patch.object(ai_gateway, "time", lambda: now), patch.object(ai_gateway, "sleep", advance)):
            for calls, step in [(1, "Screening"), (4, "Extraction")]:
                know_job.start(self.store, self.id)
                state = self.wait()
                self.assertEqual((state["status"], len(self.asked)), ("stopped", calls), state)
                self.assertNotIn("rate_limit_message", state)
                self.assertEqual(evidence.load_rows(self.folder), [])
                for snapshot in observed[calls]:
                    self.assertEqual((snapshot["status"], snapshot["step"], snapshot["current_paper"]["pmid"]),
                                     ("running", step, "1"))
                    message = ai_gateway.RATE_MESSAGE + " This task will continue automatically."
                    self.assertEqual((snapshot["message"], snapshot["rate_limit_message"]), (message, message))

            know_job.start(self.store, self.id)
            state = self.wait()
            self.assertEqual(state["status"], "done", state)
            self.assertNotIn("rate_limit_message", state)
        # Each of the two papers gets its two independent screens and one extraction.
        self.assertEqual(len(self.asked), 6)
        self.assertEqual(len(set(self.asked)), 6)
        self.assertEqual([row["pmid"] for row in evidence.load_rows(self.folder)], ["1", "2"])
        self.assertEqual((self.pubmed.call_count, self.trials.call_count, self.geo.call_count), (1, 1, 1))

    def test_privacy_holds_only_affected_papers_and_resume_uses_saved_decisions(self):
        review_id = self.confirm()["review_id"]
        folder = self.store.root / "review-plans" / review_id

        def papers(first, second):
            registered = article("3").replace("week 1.", "week 1. Trial registration: DRKS00028521.")
            raw = article("1").replace("week 1.", first) + article("2").replace("week 1.", second) + registered
            return list(pubmed_review.parse_records("<PubmedArticleSet>" + raw + "</PubmedArticleSet>").values())

        def screening_phase(state):
            return next(p for p in state["phases"] if p["name"] == "Screening")

        records = papers("contact: reader@example.com.", "study code 123456789.")
        snapshot = {"query": self.query, "translation": "", "searched_at": "2026-01-01", "records": records}
        write_json(folder / "pubmed.json", snapshot)
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "needs attention")
        phase = screening_phase(state)
        self.assertEqual((phase["done"], phase["total"], phase["failed"]), (1, 3, 2))
        self.assertEqual([issue["pmid"] for issue in phase["issues"]], ["1", "2"])
        self.assertEqual([row["pmid"] for row in evidence.load_rows(self.folder)], ["3"])
        self.assertEqual(len(self.asked), 3)
        self.assertTrue(all("DRKS00028521" in prompt for prompt in self.asked))
        self.assertTrue(all("reader@example.com" not in p and "123456789" not in p for p in self.asked))
        partials = read_json(folder / "screening.json")["screening_in_progress"]
        self.assertEqual({pmid: p["ai_refusal"] for pmid, p in partials.items()}, {"1": "email", "2": "long_digits"})
        manual = know_job.set_inclusion(self.store, self.id, "1", digest=records[0]["digest"],
                                        manual_status="excluded", previous_status="pending")
        self.assertEqual([i["pmid"] for i in screening_phase(manual)["issues"]], ["2"])
        updated = papers("contact: reader@example.com.", "week 1.")
        write_json(folder / "pubmed.json", {**snapshot, "records": updated})
        self.assertEqual(screening_phase(know_job.status(self.store, self.id))["issues"], [])
        self.asked.clear()
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(len(self.asked), 3)
        self.assertTrue(all("Paper 2" in prompt for prompt in self.asked))
        self.assertEqual(read_json(folder / "screening.json")["screening_in_progress"], {})

    def test_provider_declines_one_paper_and_screening_continues(self):
        rid = self.confirm()["review_id"]
        transport = self.ask.side_effect
        def decline_second_read(*args):
            prompt = args[2]["input"]
            if "Paper 1" in prompt and "Independently assess eligibility" in prompt:
                return {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}
            return transport(*args)

        self.ask.side_effect = decline_second_read
        know_job.start(self.store, self.id)
        state = self.wait()
        phase = next(p for p in state["phases"] if p["name"] == "Screening")
        self.assertEqual((phase["done"], phase["total"], phase["failed"]), (1, 2, 1))
        issue, = phase["issues"]
        self.assertEqual(issue["pmid"], "1")
        self.assertIn("provider declined", issue["reason"])
        self.assertNotIn("privacy", state["errors"]["Screening"])
        self.assertIsNone(state["extraction_pause"])
        self.assertEqual([row["pmid"] for row in evidence.load_rows(self.folder)], ["2"])
        first = pubmed_review.view(self.store, rid)["rows"][0]
        self.assertEqual((first["status"], first["manual_screening"], first["reason"]), ("pending", True, issue["reason"]))
        self.asked.clear()
        self.ask.side_effect = transport
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(len(self.asked), 2)
        self.assertTrue(all("Paper 1" in prompt for prompt in self.asked))
        self.assertIn("Independently assess eligibility", self.asked[0])

    def test_privacy_in_shared_criteria_stops_screening(self):
        self.fields["species"] = ""
        review_id = self.confirm()["review_id"]
        folder = self.store.root / "review-plans" / review_id
        write_json(folder / "screening.json", {"query": self.query, "criteria": "Contact reader@example.com."})
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "needs attention")
        self.assertEqual(set(read_json(folder / "screening.json")["screening_in_progress"]), {"1"})
        self.assertEqual(state["failed_paper"]["pmid"], "1")
        self.ask.assert_not_called()

    def test_manual_decision_clears_interrupted_paper_while_other_privacy_hold_remains(self):
        rid = self.confirm()["review_id"]
        first = article("1").replace("week 1.", "contact reader@example.com.")
        second = article("2")
        self.ask.side_effect = lambda *_: self.response({"status": "invalid"})
        with patch(__name__ + ".article", side_effect=[first, second]):
            know_job.start(self.store, self.id)
            state = self.wait()
        phase = next(p for p in state["phases"] if p["name"] == "Screening")
        self.assertEqual([issue["pmid"] for issue in phase["issues"]], ["1", "2"])
        record = pubmed_review.view(self.store, rid)["rows"][1]
        updated = know_job.set_inclusion(self.store, self.id, "2", digest=record["digest"],
                                         manual_status="excluded", previous_status="pending")
        phase = next(p for p in updated["phases"] if p["name"] == "Screening")
        self.assertEqual([issue["pmid"] for issue in phase["issues"]], ["1"])
        self.assertEqual(updated["errors"]["Screening"], screening.SCREENING_HOLD_NOTICE)

    def test_disabled_capacity_stops_know_without_waiting_or_dispatching(self):
        self.confirm()
        for setting in ["EVOLAB_AI_DAILY_USD_PER_USER", "EVOLAB_AI_MONTHLY_USD_TOTAL"]:
            with (self.subTest(setting=setting), ai_gateway.scope(self.store.root, self.id, "reader"),
                  patch.dict(os.environ, {setting: "0", "EVOLAB_AI_CALLS_PER_MINUTE_PER_USER": "1"}),
                  patch.object(ai_gateway, "sleep") as sleep):
                know_job.start(self.store, self.id)
                state = self.wait()
                self.assertEqual(state["status"], "needs attention", state)
                self.assertEqual(state["errors"]["Screening"], ai_gateway.CAP_DISABLED_MESSAGE)
                self.assertNotIn("rate_limit_message", state)
                sleep.assert_not_called()
                self.ask.assert_not_called()

    def test_daily_pause_keeps_independent_screens_and_extractions(self):
        self.confirm()
        clock = [datetime(2028, 2, 28, 23, 59, 59, tzinfo=timezone.utc).timestamp()]
        phases = []

        def reach_tomorrow(_seconds):
            state = know_job.status(self.store, self.id)
            self.assertEqual(state["status"], "running")
            self.assertIn(ai_gateway.DAILY_MESSAGE, state["rate_limit_message"])
            self.assertNotIn("Screening", state["errors"])
            phases.append(state["step"])
            clock[0] = state["rate_limit_until"]

        with (ai_gateway.scope(self.store.root, self.id, "reader"),
              patch.object(ai_gateway, "_nano_cost", return_value=10**9),
              patch.dict(os.environ, {"EVOLAB_AI_DAILY_USD_PER_USER": "1"}),
              patch.object(ai_gateway, "time", lambda: clock[0]),
              patch.object(ai_gateway, "sleep", reach_tomorrow)):
            know_job.start(self.store, self.id)
            result = self.wait()
        self.assertEqual(result["status"], "done", result)
        self.assertNotIn("rate_limit_message", result)
        self.assertEqual(phases, ["Screening"] * 3 + ["Extraction"] * 2)
        self.assertEqual((len(self.asked), len(set(self.asked))), (6, 6))
        self.assertEqual([row["pmid"] for row in evidence.load_rows(self.folder)], ["1", "2"])

    def test_retry_failed_services_only_and_leave_bad_screen_decision_pending(self):
        self.confirm()
        good = self.ask.side_effect
        self.ask.side_effect = lambda *args, **kw: self.response({"status": "invented"})
        self.geo.side_effect = ValueError("GEO offline: /private/secret-location")
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "needs attention", state)
        self.assertEqual(set(state["errors"]), {"Screening", "GEO"})
        phases = {phase["name"]: phase for phase in state["phases"]}
        self.assertEqual(phases["GEO"]["detail"], "GEO could not finish. Resume to retry.")
        self.assertEqual(phases["Extraction"]["state"], "blocked")
        failed = phases["Screening"]["issues"][0]
        self.assertEqual((failed["pmid"], failed["title"]), ("1", "Paper 1"))
        self.assertIn("invalid screening fields", failed["reason"])
        self.assertFalse(evidence.load_rows(self.folder))
        self.assertNotIn("geo", know_job.resources(self.store, self.id)["searched_at"])
        self.ask.side_effect = good
        self.geo.side_effect = lambda terms: {"terms": terms, "total": 0, "matches": []}
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "done", state)
        self.assertEqual(self.geo.call_count, 2)
        self.assertEqual(self.trials.call_count, 1)
        self.assertEqual(self.pubmed.call_count, 1)

    def test_failed_optional_discovery_leaves_verified_papers_ready_without_repeating_ai(self):
        self.fields["exposure"] = "treatment OR therapy"
        self.query = "(treatment OR therapy) AND walking[Title/Abstract] AND mouse"
        self.confirm()
        self.geo.side_effect = OSError("GEO timeout")
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "needs attention", state)
        self.assertEqual(set(state["errors"]), {"GEO"})
        self.assertEqual(state["coverage"], {"verified": 2, "included": 2, "unavailable_sources": ["GEO"]})
        geo = next(phase for phase in state["phases"] if phase["name"] == "GEO")
        self.assertEqual(geo["state"], "needs attention")
        project = lifecycle.load(self.store, self.id)
        self.assertTrue(journey.handoff(self.store, project, "know")["ready"])
        old = journey.evidence_source(self.store, project)
        requests = len(self.asked)
        self.geo.side_effect = lambda terms: {"terms": terms, "total": 0, "matches": []}
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(len(self.asked), requests)
        self.assertEqual(self.pubmed.call_count, 1)
        self.assertEqual(self.trials.call_count, 1)
        self.assertEqual(self.geo.call_count, 2)
        self.assertEqual(self.geo.call_args.args[0], "(treatment OR therapy) AND (walking)")
        self.assertEqual(journey_history.evidence_map(self.store, project, old["fingerprint"])["artifact"], old)

    def test_current_paper_retry_and_validated_counts(self):
        self.confirm()
        transport = self.ask.side_effect
        statuses = []

        def observe(*args):
            state = know_job.status(self.store, self.id)
            phase = next(p for p in state["phases"] if p["state"] == "running")
            statuses.append((phase["name"], state["current_paper"], phase["done"], state["message"]))
            if phase["name"] == "Extraction" and "first extraction failed" not in args[2]["input"]:
                return self.response({"findings": [], "key_numbers": [999]})
            return transport(*args)

        self.ask.side_effect = observe
        know_job.start(self.store, self.id)
        final = self.wait()
        self.assertEqual(final["status"], "done", final)
        self.assertIsNone(final["current_paper"])
        self.assertEqual([(name, paper, done) for name, paper, done, _ in statuses],
                         [(name, {"pmid": pmid, "title": f"Paper {pmid}"}, done) for name, pmid, done in [
                             ("Screening", "1", 0), ("Screening", "1", 0), ("Screening", "2", 1),
                             ("Screening", "2", 1), ("Extraction", "1", 0),
                             ("Extraction", "1", 0), ("Extraction", "2", 1), ("Extraction", "2", 1)]])
        self.assertIn("Retrying", statuses[5][3])
        self.assertIn("passage ID", statuses[5][3])

    def test_distinct_saved_validation_failures_visible_after_restart(self):
        self.confirm()
        transport = self.ask.side_effect

        def bad_extraction(*args):
            if "screen papers" in args[2]["input"]:
                return transport(*args)
            field = "key_numbers" if "Paper 1" in args[2]["input"] else "findings"
            return self.response({"findings": [], "key_numbers": [], field: [999]})

        self.ask.side_effect = bad_extraction
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "needs attention", state)
        phase = next(p for p in state["phases"] if p["name"] == "Extraction")
        self.assertEqual((phase["state"], phase["done"], phase["total"], phase["failed"]), ("needs attention", 0, 2, 2))
        self.assertEqual([issue["pmid"] for issue in phase["issues"]], ["1", "2"])
        self.assertIn("passage ID", phase["issues"][0]["reason"])
        self.assertIn("Each finding", phase["issues"][1]["reason"])
        self.assertIn("Attempted extraction for 2 of 2", phase["detail"])
        self.assertEqual(state, know_job.status(self.store, self.id))

    def test_resuming_extraction_preserves_the_verified_map_before_dispatch(self):
        self.confirm()
        transport = self.ask.side_effect

        def fail_second_extraction(*args):
            prompt = args[2]["input"]
            if "screen papers" not in prompt and "Paper 2" in prompt:
                return self.response({"findings": [], "key_numbers": [999]})
            return transport(*args)

        self.ask.side_effect = fail_second_extraction
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "needs attention")
        project = lifecycle.load(self.store, self.id)
        prior = journey.artifacts(self.store, project)["know"]
        self.assertEqual(journey_history.artifacts(self.store, project), [])
        archive_seen = []

        def inspect_archive(*args):
            archive = journey_history.evidence_map(self.store, project, prior["fingerprint"])
            archive_seen.append(archive["artifact"]["fingerprint"])
            return transport(*args)

        self.ask.side_effect = inspect_archive
        self.assertEqual(know_job.start(self.store, self.id)["status"], "running")
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(archive_seen, [prior["fingerprint"]])
        self.assertEqual(journey_history.artifacts(self.store, project), [prior])
        self.assertNotEqual(journey.artifacts(self.store, project)["know"]["fingerprint"], prior["fingerprint"])

    def test_provider_outage_pauses_remaining_extractions_and_manual_corrections_finish_the_job(self):
        project = self.confirm()
        transport = self.ask.side_effect
        attempts = []

        def unavailable(*args):
            if "screen papers" in args[2]["input"]:
                return transport(*args)
            attempts.append(args[2]["input"])
            raise ai_gateway.ProviderUnavailable(503)

        self.ask.side_effect = unavailable
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(len(attempts), 1)
        phase = next(p for p in state["phases"] if p["name"] == "Extraction")
        self.assertEqual([issue["pmid"] for issue in phase["issues"]], ["1"])
        self.assertIn("1 of 2", phase["detail"])
        self.assertIn("1 paper is awaiting a first extraction", phase["detail"])
        self.assertIn("503", state["extraction_pause"])
        for row in evidence.load_rows(self.folder):
            know_job.correct_evidence(self.store, self.id, row["pmid"], {
                "species": "mouse", "findings": [{"species": "mouse", "cell_system": "", "endpoint": "measurements",
                "intervention": "treatment", "comparator": "vehicle", "time_point": "week 1",
                "direction": "increase", "quote": row["abstract"]}]}, digest=row["digest"], review_id=project["review_id"])
            state = know_job.status(self.store, self.id)
            if row["pmid"] == "1":
                self.assertEqual(state["status"], "needs attention")
                phase = next(p for p in state["phases"] if p["name"] == "Extraction")
                self.assertEqual(phase["issues"], [])
        self.assertEqual(state["status"], "done")
        self.assertEqual(state["errors"], {})
        self.assertIsNone(state["extraction_pause"])
        self.assertEqual(read_json(self.folder / "know-job.json")["status"], "done")
        self.assertEqual(lifecycle.load(self.store, self.id)["stages"]["know"]["status"], "done")
        self.assertEqual(len(attempts), 1)

    def test_shared_provider_stop_in_screening_also_pauses_pending_extraction(self):
        self.confirm()
        transport = self.ask.side_effect
        calls = []

        def unavailable(*args):
            prompt = args[2]["input"]
            calls.append(prompt)
            if "Paper 2" in prompt:
                raise ai_gateway.ProviderUnavailable(503)
            return transport(*args)

        self.ask.side_effect = unavailable
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(state["status"], "needs attention")
        self.assertIn("503", state["errors"]["Screening"])
        self.assertIn("503", state["errors"]["Extraction"])
        self.assertEqual(len(calls), 3)
        self.assertTrue(all("screen papers" in prompt for prompt in calls))
        phase = next(p for p in state["phases"] if p["name"] == "Extraction")
        self.assertEqual(phase["issues"], [])
        self.assertIn("Attempted extraction for 0 of 1", phase["detail"])
        row, = evidence.load_rows(self.folder)
        self.assertTrue(row["awaiting_manual"])

    def test_interrupted_sample_size_repair_preserves_checked_findings_and_resumes_at_next_paper(self):
        self.confirm()
        transport = self.ask.side_effect
        attempts = []

        def fail_repair(*args):
            if "screen papers" in args[2]["input"]:
                return transport(*args)
            attempts.append(args[2]["input"])
            if len(attempts) == 2:
                raise ai_gateway.ProviderUnavailable(503)
            response = transport(*args)
            content = response["output"][0]["content"][0]
            content["text"] = json.dumps({**json.loads(content["text"]), "n": 119})
            return response

        self.ask.side_effect = fail_repair
        know_job.start(self.store, self.id)
        state = self.wait()
        self.assertEqual(len(attempts), 2)
        phase = next(p for p in state["phases"] if p["name"] == "Extraction")
        self.assertEqual((phase["done"], phase["total"], phase["issues"]), (1, 2, []))
        self.assertIn("503", phase["detail"])
        self.assertIn("1 paper is awaiting a first extraction", phase["detail"])
        kept, waiting = evidence.load_rows(self.folder)
        self.assertTrue(evidence.usable(kept))
        self.assertEqual(kept["n"], evidence.UNVERIFIED_N)
        self.assertTrue(kept["findings"])
        self.assertTrue(waiting["awaiting_manual"])
        self.ask.side_effect = transport
        self.asked.clear()
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(len(self.asked), 1)
        self.assertIn("Paper 2", self.asked[0])

    def test_abandoned_worker_can_resume_after_process_restart(self):
        self.confirm()
        write_json(self.folder / "know-job.json", {**know_job.IDLE, "status": "running", "step": "Screening"})
        self.assertEqual(know_job.status(self.store, self.id)["status"], "stopped")
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")

    def test_start_response_failure_keeps_worker_ownership(self):
        self.confirm()
        gate, release = threading.Event(), threading.Event()
        run = self.pubmed.side_effect

        def hold(*args, **kwargs):
            gate.set()
            if not release.wait(3):
                raise ValueError("Worker timed out")
            return run(*args, **kwargs)

        self.pubmed.side_effect = hold
        try:
            with patch.object(know_job, "_details", side_effect=OSError("Status read failed")):
                with self.assertRaisesRegex(OSError, "Status read failed"):
                    know_job.start(self.store, self.id)
            self.assertTrue(gate.wait(3))
            self.assertEqual(know_job.start(self.store, self.id)["step"], "PubMed")
        finally:
            release.set()
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(self.pubmed.call_count, 1)

    def test_unavailable_model_leaves_pending_decision(self):
        with self.assertRaisesRegex(ValueError, "awaits screening"):
            screening.screen_record("Question", "Original studies",
                                    {"pmid": "4", "title": "Source", "abstract": ["Data"], "digest": "1"},
                                    ask=lambda *args, **kw: (_ for _ in ()).throw(OSError("unreachable")))

    def test_confirmed_species_requires_evidence_even_if_model_includes(self):
        def check(abstract, indexed, quote):
            record = {"pmid": "3", "title": "Original study", "digest": "abc", "abstract": [abstract], "indexing": indexed}
            answer = {"status": "included", "design": "animal study", "population": "animal",
                      "reason": "Reports an effect.", "species_quote": quote}
            return screening.screen_record("Research question", "Original studies.", record, species="mice",
                                           ask=lambda *a, **kw: (answer, "test"), by=openai_review.by)
        rats = check("We tested rats.", ["Rats, Wistar"], "We tested rats.")
        self.assertEqual((rats["status"], rats["by"], rats["ai_status"], rats["ai_by"]),
                         ("excluded", screening.SPECIES_RULE, "included", openai_review.by("test")))
        self.assertTrue(screening.is_decision(rats, openai_review.is_author))
        for abstract, index, quote in [("Subjects underwent testing.", [], ""),
                ("Rats and mice show similar traits.", ["Rats", "Mice"], "Rats and mice show similar traits."),
                ("The trial measured a response.", ["Mice"], "We studied mice.")]:
            self.assertEqual(check(abstract, index, quote)["status"], "uncertain")
        self.assertEqual(check("We studied Mus musculus.", ["Mice"], "We studied Mus musculus.")["status"], "included")

    def test_species_receipt_can_be_recovered_from_an_unambiguous_study_passage(self):
        passage = "We assigned prediabetic rats to D-allulose and metformin together or vehicle."
        reply = {"status": "included", "design": "animal study", "population": "animal",
                 "reason": "Matches.", "species_quote": "Rats were treated with both drugs."}
        record = {"title": "Original controlled study", "pmid": "123", "digest": "public-fixture",
                  "abstract": [passage, "Brain mitochondrial ROS production was lower after treatment."]}
        options = {"species": "rat", "ask": lambda *args, **kw: (reply, "test"),
                   "concepts": {"exposure": "D-allulose, metformin", "outcomes": "brain mitochondrial ROS production"}}
        screened = screening.screen_record("Do D-allulose and metformin together alter brain mitochondrial ROS production?",
                                           "Original studies.", record, **options)
        self.assertEqual((screened["status"], screened["species_quote"]), ("included", passage))
        mixed = {**record, "abstract": [*record["abstract"], "We also treated mice with metformin."]}
        screened = screening.screen_record("Do D-allulose and metformin together alter brain mitochondrial ROS production?",
                                           "Original studies.", mixed, **options)
        self.assertEqual(screened["status"], "uncertain")
        self.assertNotIn("species_quote", screened)

    def test_screening_checks_studied_species_exposure_and_outcome_before_inclusion(self):
        cases = (
            ("Mice are often used to study gait. We treated rats with metformin and measured walking.",
             "Mice are often used to study gait.", "excluded", screening.SPECIES_RULE),
            ("Background: In earlier research, mice received metformin. Methods: We treated mice with zinc. Results: Liver fat fell.",
             "We treated mice with zinc.", "uncertain", screening.TOPIC_RULE),
            ("We treated mice with metformin. Results: Liver fat fell.",
             "We treated mice with metformin.", "uncertain", screening.TOPIC_RULE),
            ("We treated mice with metformin and measured gait.", "We treated mice with metformin and measured gait.",
             "included", openai_review.by("test")),
        )
        for abstract, quote, status, author in cases:
            with self.subTest(abstract=abstract):
                record = {"title": "Original controlled study", "pmid": "123", "digest": "public-fixture",
                          "abstract": [abstract]}
                reply = {"status": "included", "design": "animal study", "population": "animal",
                         "reason": "Matches.", "species_quote": quote}
                screened = screening.screen_record("Does metformin change walking in mice?", "Original studies.",
                    record, species="mice", ask=lambda *args, **kw: (reply, "test"))
                self.assertEqual((screened["status"], screened["by"]), (status, author))
                self.assertTrue(screening.is_decision(screened, openai_review.is_author))

    def test_screening_does_not_promote_separate_drug_arms_or_an_unmeasured_outcome(self):
        reply = {"status": "included", "design": "animal study", "population": "animal",
                 "reason": "Matches.", "species_quote": "We treated mice"}
        cases = (
            ("We treated mice with allulose alone, metformin alone, or vehicle. We measured walking distance. "
             "No group received the two drugs together.", "no group received the exposures together"),
            ("We treated mice with allulose and metformin together. Walking distance was not measured.",
             "do not identify the requested outcome"),
        )
        for abstract, reason in cases:
            with self.subTest(abstract=abstract):
                record = {"title": "Metformin and allulose for walking distance in mice", "pmid": "123",
                          "digest": "public-fixture", "abstract": [abstract]}
                screened = screening.screen_record("Does allulose and metformin together change walking distance in mice?",
                    "Original studies.", record, species="mice", ask=lambda *args, **kw: (reply, "test"),
                    concepts={"exposure": "allulose, metformin", "outcomes": "walking distance"})
                self.assertEqual((screened["status"], screened["by"]), ("uncertain", screening.TOPIC_RULE))
                self.assertIn(reason, screened["reason"])

    def test_earlier_eligibility_decisions_are_rescreened(self):
        project = self.confirm()
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        folder = self.store.root / "review-plans" / project["review_id"]
        first = read_json(folder / "screening.json")
        first["decisions"]["1"]["version"] = 1
        first["decisions"]["2"]["by"] = "other workflow"
        write_json(folder / "screening.json", first)
        stale = pubmed_review.view(self.store, project["review_id"])
        self.assertEqual(stale["counts"]["pending"], 2)
        self.assertEqual(stale["counts"]["included"], 0)
        self.assertTrue(all(row["by"] == "unverified" for row in stale["rows"]))
        job = read_json(self.folder / "know-job.json")
        write_json(self.folder / "know-job.json", {**job, "screening_version": 1})
        stale_status = know_job.status(self.store, self.id)
        self.assertEqual(stale_status["status"], "needs attention")
        phases = {phase["name"]: phase for phase in stale_status["phases"]}
        self.assertEqual(phases["Screening"]["done"], 0)
        self.assertIn("All 2 papers have earlier screening decisions.", phases["Screening"]["detail"])
        self.assertIn("earlier run attempted extraction for 2 papers", phases["Extraction"]["detail"])
        self.assertIn("2 extractions were saved under the earlier rules.", phases["Extraction"]["detail"])
        self.assertIsNone(phases["Extraction"]["total"])
        self.asked.clear()
        know_job.start(self.store, self.id)
        self.assertEqual(self.wait()["status"], "done")
        self.assertEqual(len(self.asked), 4)
        self.assertEqual(read_json(folder / "screening.json")["decisions"]["1"]["version"], screening.VERSION)
