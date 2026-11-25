"""The same strict package contract is exercised by native Python and the worker."""
from copy import deepcopy
import json
from math import exp, isclose, log, sqrt
from pathlib import Path
import random
import unittest

from evolab import clinical_analysis, clinical_figures, clinical_results as results, clinical_schema, experiment_design
from clinical_fixtures import APPROVED, reference


LOCKED = {
    "fingerprint": "a" * 64, "version": 1, "time_to_event": True,
    "protocol": {"study_start": "2023-01-01", "study_end": "2023-02-28", "exposure": "Exposed",
                 "comparison": "Comparison", "outcome": "Readmission", "outcome_window": "Eight weeks",
                 "missing_data": "Report missingness for each group."},
    "collection_fields": [{"key": "binary_field", "type": "binary", "label": "Baseline condition", "unit": "",
                           "role": "confounder", "minimum": None, "maximum": None}],
    "analysis_plan": {"adjust": False},
}


def sample(n=30, sparse=False):
    rows = []
    for group in results.GROUPS:
        for i in range(n):
            age = 90 if i < 3 else 35 + i % 40
            event = i < (3 if sparse and group == "exposed" else n // 2)
            rows.append({"group": group, "outcome_event": int(event), "age": age, "age_90_plus": age == 90,
                         "binary_field": None if i < 3 else int(i % 3 == 0),
                         "event_days": (9 if i < 2 else 22) if event else None, "followup_days": 35})
    return rows


def pack(rows, *, locked=LOCKED, k=5):
    dataset = {"rows": rows, "id": "local", "seal": "local-seal", "data_kind": "synthetic",
               "schema": clinical_schema.describe(locked)}
    exact = clinical_analysis.analyse(locked, dataset)
    package = results.make_package(exact, locked, "e" * 64, k)
    return package, results.validate_package(package, locked, k), exact


class ClinicalPackageTests(unittest.TestCase):
    def test_small_counts_complements_and_deduplicated_margins(self):
        package, saved, exact = pack(sample(sparse=True))
        wire = package["aggregates"]["counts"]
        self.assertEqual(wire["exposed/events"], "<5")
        for key in ("exposed/non_events", "comparison/events", "comparison/non_events"):
            self.assertIsInstance(wire[key], str)
        for group in results.GROUPS:
            incidence = saved["incidence"][group]
            self.assertIsNone(incidence["interval"])
            self.assertIsNone(incidence["rate"])
            self.assertEqual(incidence["reason"], results.SMALL_NOTICE)
            self.assertEqual(wire[group + "/binary_field/missing"], "<5")
            # Present = group total – missing; at least one of those other two must be hidden.
            self.assertTrue(any(type(wire[group + "/" + k]) is str for k in ("included", "binary_field/present")))
            self.assertEqual(wire[group + "/age/positive"], "<5")
            self.assertTrue(any(type(wire[group + "/age/" + k]) is str for k in ("present", "other")))
        for key in ("risk_ratio", "odds_ratio"):
            self.assertIsNotNone(exact["comparison"][key])
            self.assertIsNone(saved["comparison"][key])
        self.assertTrue(saved["comparison"]["test"]["protected"])
        self.assertIsNone(saved["comparison"]["test"]["p"])
        self.assertEqual(wire["duplicates"], 0)
        self.assertEqual(saved["flow"]["excluded"], 0)
        self.assertNotIn("incidence", package["figures"])
        self.assertNotIn("expected", saved["comparison"]["test"])

    def test_saved_package_does_not_identify_the_three_vs_twelve_event_table(self):
        # Hold the group totals and all baseline data fixed. The project HMAC
        # identifies the source file and cannot be evaluated without its secret.
        old = json.loads((Path(__file__).parent / "fixtures/clinical-results-v1.json").read_text())
        plan = {"version": 1, "parent": None, "protocol": APPROVED, "analysis_plan": {"adjust": False}}
        plan["fingerprint"] = experiment_design._hash(plan)
        salt = "42" * 32
        package, exact = reference(plan, salt, kind="real", n=30, events=(3, 12))
        self.assertEqual(package["dataset_fingerprint"], old["dataset_fingerprint"])
        with self.assertRaises(ValueError):
            results.validate_package(old, plan, 5)
        ratio = old["aggregates"]["risk_ratio"]
        self.assertEqual(ratio["estimate"], .25)
        self.assertEqual([round(v, 6) for v in ratio["interval"]], [.078408, .797109])
        self.assertEqual(exact["comparison"]["risk_ratio"]["interval"], ratio["interval"])
        n = package["aggregates"]["counts"]["exposed/analysed"]
        self.assertEqual(n, package["aggregates"]["counts"]["comparison/analysed"])
        old_matches, matches = [], []
        for a in range(n + 1):
            for c in range(n + 1):
                if not any(0 < v < package["min_cell"] for v in (a, n-a, c, n-c)):
                    continue
                if a and c and isclose(a/c, ratio["estimate"]):
                    delta = 1.959963984540054 * sqrt(1/a + 1/c - 2/n)
                    if all(isclose(exp(log(a/c) + sign*delta), bound)
                           for sign, bound in zip((-1, 1), ratio["interval"])):
                        old_matches.append((a, c))
                # An explicit primary suppression range rules out other counts
                # before the more expensive comparison of every released field.
                counts = package["aggregates"]["counts"]
                if any(counts[key] == "<5" and not 0 < value < 5 for key, value in (
                        ("exposed/events", a), ("exposed/non_events", n-a),
                        ("comparison/events", c), ("comparison/non_events", n-c))):
                    continue
                candidate, _ = reference(plan, salt, kind="real", n=n, events=(a, c))
                if candidate["aggregates"] == package["aggregates"] and candidate["figures"] == package["figures"]:
                    matches.append((a, c))
        self.assertEqual(old_matches, [(3, 12)])
        self.assertIn((3, 12), matches)
        self.assertGreater(len(matches), 1, "The saved package identifies a unique protected table.")
        self.assertGreater(len({a for a, c in matches}), 1, "The saved package identifies the protected count.")
        self.assertEqual(package["aggregates"]["test"], {"direction": "lower", "p_band": "p<0.05"})
        self.assertEqual(results.upgrade_package(old, plan, 5), package)
        for key in ("risk_ratio", "odds_ratio", "test"):
            altered = deepcopy(package)
            altered["aggregates"][key] = old["aggregates"][key]
            with self.assertRaises(ValueError):
                results.validate_package(altered, plan, 5)

    def test_p_band_is_withheld_when_it_alone_would_identify_a_sparse_table(self):
        protocol = {**LOCKED, "time_to_event": False, "collection_fields": []}
        def outcome(a, c):
            rows = [{"group": group, "age": 40, "age_90_plus": False, "outcome_event": int(i < events),
                     "event_days": None, "followup_days": 7}
                    for group, n, events in (("exposed", 10, a), ("comparison", 12, c)) for i in range(n)]
            return pack(rows, locked=protocol)
        target, _, _ = outcome(1, 7)
        matches, significant = [], []
        for a in range(1, 5):
            for c in range(5, 8):
                candidate, _, exact = outcome(a, c)
                if exact["comparison"]["test"]["p"] < .05:
                    significant.append((a, c))
                if candidate == target:
                    matches.append((a, c))
        self.assertEqual(significant, [(1, 7)])
        self.assertGreater(len({a for a, _ in matches}), 1)
        self.assertEqual(target["aggregates"]["test"], {"direction": "lower", "p_band": None})
        target["aggregates"]["test"]["p_band"] = "p<0.05"
        with self.assertRaises(ValueError):
            results.validate_package(target, protocol, 5)

    def test_v1_masks_on_baseline_counts_require_a_browser_rerun(self):
        old = json.loads((Path(__file__).parent / "fixtures/clinical-results-v1.json").read_text())
        plan = {"version": 1, "parent": None, "protocol": APPROVED, "analysis_plan": {"adjust": False}}
        plan["fingerprint"] = experiment_design._hash(plan)
        # Previously, baseline counts of 12 and 18 could both be masked just
        # because they matched the comparison group's two outcome cells.
        counts = old["aggregates"]["counts"]
        counts["exposed/age/positive"] = counts["exposed/age/other"] = results.HIDDEN
        upgraded = results.upgrade_package(old, plan, 5)
        self.assertEqual(upgraded["dataset_fingerprint"], old["dataset_fingerprint"])
        shared = upgraded["aggregates"]
        self.assertEqual(set(shared["counts"].values()), {results.UNREPORTED})
        self.assertEqual(shared["test"], {"direction": None, "p_band": None})
        self.assertIsNone(shared["quartiles"]["age"]["exposed"])
        self.assertNotIn("effects", upgraded["figures"])
        results.validate_package(upgraded, plan, 5)

    def test_a_group_of_twice_the_threshold_with_two_complements_withholds_the_table(self):
        plan = {"version": 1, "fingerprint": "a" * 64, "protocol": APPROVED, "analysis_plan": {"adjust": False}}
        package, _ = reference(plan, "42" * 32, n=10, events=(1, 5))
        results.validate_package(package, plan, 5)
        counts = package["aggregates"]["counts"]
        for g in results.GROUPS:
            for key in ("events", "non_events"):
                self.assertEqual(counts[g + "/" + key], results.UNREPORTED)
        self.assertEqual(package["aggregates"]["test"], {"direction": None, "p_band": None})

    def test_p_bands_have_strict_boundaries(self):
        for p, band in ((0, "p<0.001"), (.001, "p<0.01"), (.01, "p<0.05"), (.05, "p≥0.05"), (1, "p≥0.05"), (None, None)):
            self.assertEqual(results._p_band(p), band)

    def test_adjusted_paired_and_survival_estimates_are_checked_independently(self):
        from test_clinical_analysis import LOCKED as regression_plan, _rows
        protocol = {**regression_plan, "fingerprint": "a" * 64, "analysis_plan": {"adjust": True},
                    "time_to_event": True}
        rows = _rows()
        # Primary outcomes are reportable. The complete-case model, paired
        # family and survival risk sets each have their own small subgroups.
        for row in rows:
            if row["outcome_event"]:
                row["event_days"] = 6
        next(row for row in rows if row["outcome_event"])["event_days"] = 10
        package, saved, exact = pack(rows, locked=protocol)
        self.assertEqual(saved["comparison"]["risk_ratio"], exact["comparison"]["risk_ratio"])
        a = package["aggregates"]
        self.assertIsNotNone(exact["comparison"]["adjusted"]["estimate"])
        self.assertEqual(set(a["adjusted"]), {"direction", "p_band"})
        for item in saved["paired"]:
            self.assertTrue(item["protected"])
            self.assertIsNone(item["estimate"])
            self.assertIsNone(item["p_adjusted"])
        curve = saved["survival"]["groups"]["exposed"]
        self.assertTrue(curve["protected"])
        self.assertTrue(all(point["event_free"] is None for point in curve["points"]))
        for target in ("adjusted", "paired", "survival"):
            changed = deepcopy(package)
            aggregates = changed["aggregates"]
            if target == "adjusted":
                aggregates["adjusted"]["interval"] = exact["comparison"]["adjusted"]["interval"]
            elif target == "paired":
                aggregates["paired"]["0"]["exposed"]["p"] = exact["paired"][0]["p"]
            else:
                aggregates["survival"] = {"event_free": .99}
            with self.assertRaises(ValueError):
                results.validate_package(changed, protocol, 5)

    def test_primary_threshold_zero_and_bound_reconstruction(self):
        for n in range(1, 5):
            with self.subTest(n=n):
                rows = [{"group": "exposed", "outcome_event": 1, "age": 33, "binary_field": 1,
                         "event_days": 0, "followup_days": 0} for _ in range(n)]
                p, saved, _ = pack(rows)
                self.assertEqual(saved["flow"]["groups"]["exposed"]["included"], "<5")
                self.assertEqual(saved["flow"]["groups"]["comparison"]["included"], 0)
                for item in saved["table1"]:
                    if item["type"] != "binary":
                        self.assertIsNone(item["groups"]["exposed"]["median"])
        c = {"total": 8, "a": "<5", "b": "<5"}
        with self.assertRaises(ValueError):
            results._visible_sum(c, "total", ("a", "b"), 5)

    def test_marker_ranges_cannot_identify_a_single_positive_in_six(self):
        rows = sample(6)
        for i, row in enumerate(rows):
            row.update(binary_field=int(i % 6 == 0), age=40, age_90_plus=False)
        protocol = {**LOCKED, "time_to_event": False}
        package, _, _ = pack(rows, locked=protocol)
        c = package["aggregates"]["counts"]
        self.assertEqual(c["exposed/binary_field/positive"], "<5")
        self.assertEqual(c["exposed/binary_field/other"], results.HIDDEN)
        self.assertIsInstance(c["exposed/binary_field/present"], str)
        # The complementary category is known to contain at least five.
        # Publishing six as the total would identify the protected positive.
        c["exposed/binary_field/present"] = 6
        with self.assertRaises(ValueError):
            results.validate_package(package, protocol, 5)
        self.assertFalse(results._partition_safe(6, ["<5", results.HIDDEN], 5))

    def test_four_nonempty_intervals_of_a_small_total_do_not_reveal_four_ones(self):
        rows = sample(4)
        for i, row in enumerate(rows):
            row.update(outcome_event=1, event_days=(i % 4) * 7 + 1, age=40, age_90_plus=False)
        package, _, _ = pack(rows)
        c = package["aggregates"]["counts"]
        self.assertTrue(all(isinstance(c[f"exposed/week/{i}/events"], str) for i in range(4)))
        self.assertIn(c["exposed/survival/events"], (results.WITHHELD, results.UNREPORTED))
        c["exposed/survival/events"] = "<5"
        with self.assertRaises(ValueError):
            results.validate_package(package, LOCKED, 5)
        self.assertFalse(results._partition_safe("<5", ["<5"] * 4, 5))

    def test_two_linked_groups_do_not_reveal_small_cells_by_chained_subtraction(self):
        # Each group has three different nonempty weekly intervals. A visible
        # total of six would give away both small group sizes and every bin.
        equations = [("all", ("exposed", "comparison"))]
        mixed = {"all": 6}
        for g in results.GROUPS:
            parts = tuple(g + str(i) for i in range(3))
            equations.append((g, parts))
            mixed.update(dict.fromkeys((g, *parts), "<5"))
        self.assertTrue(all(results._partition_safe(mixed[t], [mixed[k] for k in p], 5) for t, p in equations))
        self.assertFalse(results._linked_bounds_safe(mixed, equations, 5))
        rows = sample(3)
        for i, row in enumerate(rows):
            row.update(outcome_event=1, event_days=7 * (i % 3) + 1)
        package, _, _ = pack(rows)
        c = package["aggregates"]["counts"]
        self.assertIsInstance(c["included"], str)
        self.assertTrue(all(isinstance(c[g + "/included"], str) for g in results.GROUPS))

    def test_incomplete_adjustment_and_overprecise_paired_effect_are_rejected(self):
        from test_clinical_analysis import LOCKED as regression_plan, _rows
        protocol = {**regression_plan, "fingerprint": "a" * 64, "analysis_plan": {"adjust": True}}
        rows = _rows()
        for row in rows:
            if row["severity"] is None:
                row.update(severity=0, measure_after=row["measure_before"] + 1)
        package, _, _ = pack(rows, locked=protocol)
        self.assertIsNotNone(package["aggregates"]["adjusted"]["estimate"])
        for slot in ("interval", "p"):
            corrupted = deepcopy(package)
            corrupted["aggregates"]["adjusted"][slot] = None
            with self.assertRaises(ValueError):
                results.validate_package(corrupted, protocol, 5)
        package["aggregates"]["paired"]["0"]["exposed"]["estimate"] = 61.23457
        with self.assertRaises(ValueError):
            results.validate_package(package, protocol, 5)

    def test_non_sparse_incidence_retains_counts_and_cis_and_only_aggregate_quartiles(self):
        _, saved, exact = pack(sample())
        for group in results.GROUPS:
            self.assertEqual(saved["incidence"][group], exact["incidence"][group])
        age = next(t for t in saved["table1"] if t["key"] == "age")["groups"]["exposed"]
        self.assertTrue({"mean", "min", "max", "sd", "whisker_low", "whisker_high"}.isdisjoint(age))
        if age["median"] is not None:
            self.assertTrue(age["q1"] <= age["median"] <= age["q3"])

    def test_km_curves_and_downloads_use_only_binned_protected_data(self):
        package, saved, exact = pack(sample())
        self.assertEqual(saved["survival"]["binned_days"], 7)
        self.assertIn(9, [p["day"] for p in exact["survival"]["groups"]["exposed"]["points"]])
        pts = saved["survival"]["groups"]["exposed"]["points"]
        self.assertTrue(all(p["day"] % 7 == 0 for p in pts))
        self.assertTrue(any(p["events"] == "<5" for p in pts))
        self.assertTrue(all(p["event_free"] is None for p in pts if p["events"] == "<5"))
        for key in ("at_risk", "events", "censored"):
            self.assertFalse(any(type(p[key]) is int and 0 < p[key] < 5 for p in pts))
        for plot in clinical_figures.available(saved):
            assets = clinical_figures.render(saved, plot["id"], formats=("svg", "png"))
            self.assertIn(b"SYNTHETIC", assets["svg"])
            self.assertTrue(assets["png"].startswith(b"\x89PNG"))
        self.assertEqual(package["figures"], results._figures(saved))

    def test_schema_rejects_hidden_raw_cells_downgrade_and_unplanned_content(self):
        package, _, _ = pack(sample(sparse=True))
        def broken(mutate):
            data = deepcopy(package)
            mutate(data)
            with self.assertRaisesRegex(ValueError, "clinical result package") as rejected:
                results.validate_package(data, LOCKED, 5)
            self.assertNotIn("CANARY", str(rejected.exception))

        for field in ("name", "mrn", "dob", "phone", "email", "address", "record_code", "index_date"):
            broken(lambda p: p["aggregates"].update({field: "CANARY-text"}))
        for key, value in (("min_cell", 2), ("code_version", "stale"), ("dataset_fingerprint", "CANARY-id"),
                           ("protocol_fingerprint", "b" * 64), ("data_kind", "CANARY-type")):
            broken(lambda p: p.update({key: value}))
        broken(lambda p: p["aggregates"]["counts"].update({"exposed/events": 3}))
        broken(lambda p: p["aggregates"].update({"table1": [{"age": 32}] * 25000}))
        broken(lambda p: p["aggregates"]["wilson"].update(exposed=[0.2, 0.8]))
        broken(lambda p: p["aggregates"]["counts"].update({"exposed/week/1000/risk": 70}))
        broken(lambda p: p["figures"].update(flow="<svg>CANARY</svg>"))
        broken(lambda p: p["figures"].update(extra="iVBOR...CANARY..."))
        broken(lambda p: p["aggregates"]["quartiles"]["age"].update(exposed=[4, 6, 8, 10]))
        broken(lambda p: p["aggregates"]["test"].update(p=float("nan")))
        encoded = json.dumps(package)
        self.assertFalse(any(s in encoded for s in ("record_code", "index_date", "whisker", "event_free", "filename")))

    def test_bounds_propagate_across_a_long_sparse_risk_set(self):
        rng = random.Random(9)
        locked = {**LOCKED, "protocol": {**LOCKED["protocol"], "study_start": "2000-01-01"}}
        rows = sample(250)
        for i, row in enumerate(rows):
            row.update(outcome_event=int(i % 2 == 0), followup_days=rng.randrange(1, 8000),
                       event_days=rng.randrange(1, 8000) if i % 2 == 0 else None)
        for k in (2, 5, 20, results.MAX_RECORDS):
            with self.subTest(k=k):
                package, safe, _ = pack(rows, locked=locked, k=k)
                self.assertEqual(safe["min_cell"], k)
                self.assertLessEqual(len(safe["survival"]["groups"]["exposed"]["points"]), results.MAX_BINS)
                self.assertIn("flow", package["figures"])

    def test_late_followup_includes_all_outcomes_without_assigning_them_a_plot_time(self):
        short = {**LOCKED, "protocol": {**LOCKED["protocol"], "study_end": "2023-01-06"}}
        rows = sample()
        for item in rows:
            if item["event_days"] == 9:
                item["event_days"] = 2
        package, saved, exact = pack(rows, locked=short)
        for group in results.GROUPS:
            curve = saved["survival"]["groups"][group]
            self.assertEqual([p["day"] for p in curve["points"]], [7])
            self.assertEqual(curve["points"][0]["events"], "<5")
            late = curve["later_followup"]
            self.assertEqual(late["from_day"], 7)
            self.assertNotIn("day", late)
            self.assertNotIn("event_free", late)
            self.assertEqual(curve["events"], exact["survival"]["groups"][group]["events"])
            self.assertTrue(all(p["day"] in (2, 22, 35) for p in exact["survival"]["groups"][group]["points"]))
        self.assertIn("open-ended interval", saved["survival"]["caveat"])
        self.assertLessEqual(len([k for k in package["aggregates"]["counts"] if k.startswith("exposed/week/")]), 6)
