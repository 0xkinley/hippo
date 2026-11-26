"""Replay the saved-analysis trigger with both required specialists on each demo."""
import json

from scripts import eval_audit, eval_interpreter


def seed(store, kind):
    case = "cardio-interaction" if kind == "cardio" else "clinical-protected"
    cases = json.loads(eval_interpreter.CASES.read_text())
    project = eval_interpreter.seed(store, next(row for row in cases if row["case"] == case))
    sentences = eval_interpreter.Replay(case)
    audit = json.loads((eval_interpreter.ROOT / "tests/agent_fixtures/saved-analysis.json").read_text())[kind]
    reviewer = eval_audit.Replay(audit)
    parent = {"headline":"Review of the saved analysis", "next_action":"Review the specialist receipts alongside the locked result.",
              "findings":[{"text":audit["response"]["headline"],"receipts":["r1"],"agent":"analysis_auditor"},
                          {"text":sentences.report["findings"][0]["text"],"receipts":["r2"],"agent":"interpreter"}],
              "conflicts":[], "proposals":[]}

    def replay(method, url, payload, timeout):
        if method != "POST" or payload["store"] is not False:
            raise AssertionError("Expected stateless model traffic.")
        functions = {tool["name"] for tool in payload["tools"]}
        if "read_result_context" in functions:
            return sentences(method, url, payload, timeout)
        if "assumption_checks" in functions:
            if kind == "cardio" or not reviewer.calls:
                return reviewer(method, url, payload, timeout)
            output = audit["response"]
        elif "call_subagent" in functions:
            output = parent
        else:
            raise AssertionError("Unexpected model capability.")
        return {"status":"completed", "model":payload["model"], "usage":{"input_tokens":1100,"output_tokens":160},
                "output":[{"type":"message","content":[{"type":"output_text","text":json.dumps(output)}]}]}

    return project, replay
