import copy
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from evolab import harmonize, multisite, tabular
from evolab.storage import Store, read_json, sha256, write_json


class SynthesisTests(unittest.TestCase):
    def test_small_sample_interval_and_heterogeneity(self):
        for df, reference in ((1,12.706205),(2,4.302653),(3,3.182446),(10,2.228139)):
            self.assertAlmostEqual(multisite.t975(df), reference, places=5)
        combined = multisite.combine([.03,.03,.03,.03], [.0004]*4)
        self.assertEqual(combined["i2"], 0)
        np.testing.assert_allclose(combined["interval"], [.03-.03182446, .03+.03182446], atol=1e-8)
        mixed = multisite.combine([-.1,.1], [.0001]*2)
        self.assertAlmostEqual(mixed["tau2"], .0199)
        self.assertAlmostEqual(mixed["i2"], 99.5)
        self.assertIn("reason", multisite.combine([0.,.01], [0.,.01]))

    def test_source_only_score_fails_review(self):
        labels = [np.array([0]*8+[1]*2), np.array([1]*8+[0]*2)]
        margins = [np.zeros(10), np.ones(10)]
        check = multisite.source_check(labels, margins, 40, 100)
        self.assertAlmostEqual(check["overall"], .8)
        self.assertAlmostEqual(check["within_site_shuffled"], .8)
        self.assertEqual(check["p"], 1.)
        self.assertIn("could explain",check["message"])


class ReplicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.ids = []
        for i in range(4):
            rows = ["x,target"] + [f"{i+j/1000},{j%2}" for j in range(40)]
            self.ids.append(tabular.upload(self.store, f"site-{i}.csv", "\n".join(rows).encode())["dataset"])
        parent = self.store.create("Parent", "Outcome on x", 12, 300, "local", False, [], False)
        parent.update(kind="research",status="completed")
        self.store.save(parent)
        folder = self.store.project_dir(parent["id"])
        plan = {"dataset":self.ids[0],"target":"target","features":{"columns":["x"]},"excluded":[],
                "question":"Outcome on x","positive":"1","classes":["0","1"],"metric":"auroc","candidates":12,"seconds":300}
        artifacts = {"plan.json":plan, "verification.json":{"winner":"exp-01","replayed":True},
                     "trials/exp-01.json":{"config":{**tabular.BASELINE,"model":"knn"}},
                     "trials/baseline.json":{"config":tabular.BASELINE}}
        for name, data in artifacts.items():
            write_json(folder/name,data)
        write_json(folder/"manifest.json",{"artifacts":{name:sha256(folder/name) for name in artifacts}})
        self.spec = harmonize.inspect(self.store, {"datasets":self.ids,"target":"target"})
        self.payload = {"parent": parent["id"], "mode":"both","personal_data":False,
                        "basket":{"datasets":self.ids,"confirmed":True,"mapping":self.spec["mapping"]}}
        self.parent = folder

    def test_approval_source_guard_and_tamper_detection(self):
        with self.assertRaisesRegex(ValueError,"range or unit"):
            multisite.protocol(self.store, self.payload)
        self.payload["mode"] = "repeat"
        mutated = copy.deepcopy(self.payload)
        mutated["basket"]["confirmed"] = False
        with self.assertRaisesRegex(ValueError,"confirm"):
            multisite.protocol(self.store, mutated)
        plan = multisite.protocol(self.store,self.payload)
        with self.assertRaisesRegex(ValueError,"Review the current"):
            multisite.create(self.store, {**self.payload, "fingerprint":"altered"})
        with self.assertRaisesRegex(ValueError,"parent evidence changed"):
            path = self.parent/"trials/exp-01.json"
            path.write_bytes(path.read_bytes()+b"\n")
            multisite.create(self.store, {**self.payload,"fingerprint":plan["fingerprint"]})

    def test_every_patient_scored_once_without_training_overlap(self):
        # Overlap numeric ranges, keeping row keys distinct for checking membership.
        ids = []
        for i in range(4):
            csv = ["x,target"] + [f"{j+i/10},{j%2}" for j in range(40)]
            ids.append(tabular.upload(self.store, f"unit-{i}.csv", "\n".join(csv).encode())["dataset"])
        plan = read_json(self.parent/"plan.json")
        plan.update(dataset=ids[0])
        write_json(self.parent/"plan.json",plan)
        manifest=read_json(self.parent/"manifest.json")
        manifest["artifacts"]["plan.json"]=sha256(self.parent/"plan.json")
        write_json(self.parent/"manifest.json",manifest)
        spec = harmonize.inspect(self.store, {"datasets":ids,"target":"target"})
        self.payload["basket"].update(datasets=ids,mapping=spec["mapping"])
        lock = multisite.protocol(self.store,self.payload)
        state = multisite.create(self.store,{**self.payload,"fingerprint":lock["fingerprint"]})
        seen = []
        def instrument(plan,header,train,test,folder,deadline):
            self.assertEqual(header,["x","target"])
            training = {row[0] for row in train}
            self.assertFalse(training.intersection(row[0] for row in test))
            if len(test)==40:
                train_sites = {round(float(row[0])%1,1) for row in train}
                test_sites = {round(float(row[0])%1,1) for row in test}
                self.assertFalse(train_sites & test_sites)
            seen.append(len(test))
            raw = np.array([float(row[0]) for row in test])
            return np.array([int(row[1]) for row in test]), {"candidate":np.sin(raw),"baseline":np.cos(raw)}
        with patch.object(multisite,"fit_pair",instrument):
            multisite.run(self.store,state["id"])
        finished = self.store.load(state["id"])
        self.assertEqual(finished["status"],"completed",finished["events"][-1])
        self.assertEqual(seen.count(40),4)
        obs = read_json(self.store.project_dir(state["id"])/"predictions.json")
        self.assertEqual(len({(o["source"],o["labelled_row"]) for o in obs}),160)
        self.assertTrue(all("repeat" in o and "pool" in o for o in obs))
        self.assertEqual(len(finished["verification"]["sites"]),4)
        dataset = tabular.data_dir(self.store)/(ids[-1]+".csv")
        dataset.write_bytes(dataset.read_bytes()+b"\n")
        with self.assertRaisesRegex(ValueError,"dataset changed"):
            multisite.create(self.store,{**self.payload,"fingerprint":lock["fingerprint"]})

    def test_replay_mismatch_stops_verification(self):
        plan = {"target":"outcome","positive":"yes","classes":["no","yes"],"feature_code":{},
                "configs":{"candidate":tabular.BASELINE}}
        train = [[str(i), ["no","yes"][i%2]] for i in range(10)]
        with patch.object(tabular.Worker,"scores",side_effect=[np.array([[0.,1.]]),np.array([[0.,1.1]])]):
            with self.assertRaisesRegex(ValueError,"failed exact"):
                multisite.fit_pair(plan, ["x","outcome"],train,train[:1],self.parent,0)
