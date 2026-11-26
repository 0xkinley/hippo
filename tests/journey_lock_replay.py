"""Frozen, stateless provider responses for the lab and signed Chrome lock journeys."""
import json

from evolab.agents import design_review, evo
from scripts import eval_design_review as benchmark


class LockReplay:
    def __init__(self, kind):
        self.replays = {}
        for spec in (design_review.ADVOCATE, design_review.STATISTICIAN):
            if kind == "lab":
                report = benchmark.replay_output(spec, benchmark.corpus()[1]["no-blinding"])
            else:
                issue = {"field":"primary_analysis", "quote":"Adjusted logistic regression", "code":"null_interpretation",
                         "severity":"low", "observation":"An imprecise null estimate could still include meaningful effects.",
                         "fix":"Describe the interval and clinically relevant effects when interpreting a null result.", "receipts":["r1"]}
                report = benchmark.report(spec, issue)
            self.replays[frozenset(spec.tools)] = benchmark.Replay(spec, report)

    def response(self, body):
        names = frozenset(t["name"] for t in body["tools"])
        if names in self.replays:
            return self.replays[names]("POST", "", body, 30)
        if names != frozenset(evo.EVO.tools):
            raise AssertionError("Unexpected specialist in the lock journey.")
        report = {"headline":"Pre-lock reviews are available.", "conflicts":[], "proposals":[],
                  "findings":[{"text":"Review the pre-mortem with the investigator.", "agent":"devils_advocate", "receipts":["r1"]}],
                  "next_action":"Resolve the recorded concerns before locking."}
        return {"status":"completed", "model":body["model"], "usage":{"input_tokens":500,"output_tokens":100},
                "output":[{"type":"message","content":[{"type":"output_text","text":json.dumps(report)}]}]}
