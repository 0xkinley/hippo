"""Recorded Responses for the four result saves in the signed browser journey."""
import json
from html import unescape


CASES = {'observed': {'method': ['exact_table'],
              'verdict': 'insufficient',
              'findings': [['The package permits a supplementary marginal comparison only. It cannot establish '
                            'robustness of this primary estimand.',
                            'r1'],
                           ['Sensitivity analysis · not prespecified. A two-sided conditional exact test '
                            'checks the saved marginal binary comparison. The package permits a supplementary '
                            'marginal comparison only. It cannot establish robustness of this primary '
                            'estimand.',
                            'r2']],
              'sentences': {'effect': 'The direction of the adjusted odds ratio was higher for elevated marker '
                                      'compared with normal marker.',
                            'uncertainty': 'The adjusted test reports p<0.05.',
                            'scope': 'An observational association can reflect selection and confounding. It '
                                     'cannot establish causation.'}},
 'protected': {'method': [],
               'verdict': 'insufficient',
               'findings': [['Released aggregates are insufficient for a compatible sensitivity analysis.',
                             'r1']],
               'sentences': {'effect': 'The saved outcome proportion was lower for elevated marker compared '
                                       'with normal marker. The planned adjusted association is withheld.',
                             'uncertainty': 'The saved test reports p<0.05. Exact estimates are protected.',
                             'scope': 'An observational association can reflect selection and confounding. It '
                                      'cannot establish causation.'}},
 'practice': {'method': [],
              'verdict': 'insufficient',
              'findings': [['Released aggregates are insufficient for a compatible sensitivity analysis.',
                            'r1']],
              'sentences': {'effect': 'The outcome comparison is withheld because of small numbers. The '
                                      'planned adjusted association is withheld.',
                            'uncertainty': 'The saved test withholds its p-value.',
                            'scope': 'These are practice results. They cannot establish an effect in an '
                                     'observed population. An observational association can reflect selection '
                                     'and confounding. It cannot establish causation.'}},
 'lab': {'method': ['robust_covariance'],
         'verdict': 'robust',
         'findings': [['Sensitivity analysis · not prespecified. An independent cell-means model uses '
                       'leverage-adjusted heteroscedasticity-robust uncertainty. The independent and locked '
                       'estimates agree within numerical tolerance. The sensitivity agrees with the locked '
                       'decision at its prespecified threshold.',
                       'r2']],
         'sentences': {'effect': 'At Week 4, the estimated difference in Ejection fraction associated with '
                                 'Doxorubicin changed by -4.321 percentage points in the presence of stress '
                                 '(95% confidence interval -8.018 to -0.6239).',
                       'uncertainty': 'The test found evidence of a difference at the planned threshold. Its '
                                      'practical importance depends on the effect size.',
                       'scope': 'The result describes the planned comparison in the studied animals. Its '
                                'applicability to other populations requires evidence.'}}}


def _call(name, note, **kwargs):
    return {"type": "function_call", "call_id": name, "name": name,
            "arguments": json.dumps({"step_note": note, **kwargs})}


def _message(report):
    return [{"type": "message", "content": [{"type": "output_text", "text": json.dumps(report)}]}]


def analysis_response(body):
    """Select the recorded turn by its allowed tools and prior, signed tool results."""
    names = {tool["name"] for tool in body["tools"]}
    records = {}
    for entry in body["input"]:
        if entry.get("type") == "function_call_output":
            block = entry["output"]
            data = json.loads(unescape(block.split("\n", 1)[1].rsplit("\n", 1)[0]))
            records[data["receipt"]] = data
    if names == {"assumption_checks", "alternative_analysis"}:
        if not records:
            output = [_call("assumption_checks", "Read assumptions for the saved primary analysis.")]
        else:
            baseline = records["r1"]["result"]
            if baseline["scope"].startswith("The audit follows"):
                case = CASES["lab"]
            elif baseline["allowed_methods"]:
                case = CASES["observed"]
            else:
                case = CASES["protected"]
            if case["method"] and len(records) == 1:
                method, = case["method"]
                output = [_call("alternative_analysis", "Check the compatible sensitivity analysis.", method=method)]
            else:
                headline = {"robust": "The locked result was robust to the reported sensitivity analysis.",
                            "insufficient": "There is insufficient evidence to establish robustness."}[case["verdict"]]
                output = _message({"headline": headline, "verdict": case["verdict"], "receipts": list(records),
                    "findings": [{"text": text, "agent": "analysis_auditor", "receipts": [receipt]}
                                 for text, receipt in case["findings"]]})
    elif names == {"read_result_context", "compare_result_literature"}:
        if not records:
            output = [_call("read_result_context", "Read the saved estimate and study limits."),
                      _call("compare_result_literature", "Check verified literature for a comparable study.")]
        else:
            sentences = next(case["sentences"] for case in CASES.values()
                             if case["sentences"] == records["r1"]["result"]["sentences"])
            findings = [{"topic": topic, "text": sentence, "agent": "interpreter", "receipts": ["r1"]}
                        for topic, sentence in sentences.items()]
            findings.append({"topic": "literature", "agent": "interpreter", "receipts": ["r2"],
                "text": "There is no verified published comparison matching this result closely enough to interpret agreement."})
            output = _message({"headline": "Interpretation of the saved analysis", "findings": findings})
    elif names == {"call_subagent", "get_project", "propose"} and any(
            r["result"].get("name") == "analysis_auditor" for r in records.values()):
        output = _message({"headline": "Review of the saved analysis", "proposals": [], "conflicts": [],
            "next_action": "Review the specialist receipts alongside the locked result.",
            "findings": [{"text": r["result"]["output"]["headline"], "agent": r["result"]["name"], "receipts": [key]}
                         for key, r in records.items()]})
    else:
        return None
    return {"status": "completed", "model": body["model"], "output": output,
            "usage": {"input_tokens": 550, "output_tokens": 160}}
