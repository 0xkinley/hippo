# Session 7.3 replay results

All runs used recorded provider responses. Costs use the replay tariff.

| Case | Result | Fixture model | Estimated USD | Measures |
| --- | --- | --- | ---: | --- |
| feasibility-factorial-cardiac | Pass | gpt-4.1-mini | 0.001776 | arithmetic_and_calendar_match=True, missing_inputs=0, expected_verdict=constrained |
| feasibility-factorial-cardiac-unknowns | Pass | gpt-4.1-mini | 0.001776 | arithmetic_and_calendar_match=True, missing_inputs=3, expected_verdict=needs_inputs |
| feasibility-parallel-echo | Pass | gpt-4.1-mini | 0.001776 | arithmetic_and_calendar_match=True, missing_inputs=0, expected_verdict=within_resources |
| feasibility-parallel-echo-unknowns | Pass | gpt-4.1-mini | 0.001776 | arithmetic_and_calendar_match=True, missing_inputs=3, expected_verdict=needs_inputs |
| feasibility-retrospective-cardiac | Pass | gpt-4.1-mini | 0.001332 | arithmetic_and_calendar_match=True, missing_inputs=0, expected_verdict=not_reachable |
| feasibility-retrospective-cardiac-unknowns | Pass | gpt-4.1-mini | 0.001332 | arithmetic_and_calendar_match=True, missing_inputs=4, expected_verdict=needs_inputs |
| statistician-no-blinding | Pass | gpt-4.1-mini | 0.001296 | expected=['blinding'], detected=['blinding'], false_high=[] |
| devils_advocate-no-blinding | Pass | gpt-4.1 | 0.000864 | expected=['blinding'], detected=['blinding'], false_high=[] |
| statistician-wrong-repeated-test | Pass | gpt-4.1-mini | 0.001296 | expected=['repeated_measures'], detected=['repeated_measures'], false_high=[] |
| devils_advocate-wrong-repeated-test | Pass | gpt-4.1 | 0.000864 | expected=['repeated_measures'], detected=['repeated_measures'], false_high=[] |
| statistician-cage-confounding | Pass | gpt-4.1-mini | 0.001296 | expected=['cage_confounding'], detected=['cage_confounding'], false_high=[] |
| devils_advocate-cage-confounding | Pass | gpt-4.1 | 0.000864 | expected=['cage_confounding'], detected=['cage_confounding'], false_high=[] |
| statistician-immortal-time | Pass | gpt-4.1-mini | 0.001296 | expected=['immortal_time'], detected=['immortal_time'], false_high=[] |
| devils_advocate-immortal-time | Pass | gpt-4.1 | 0.000864 | expected=['immortal_time'], detected=['immortal_time'], false_high=[] |
| statistician-outcome-selection | Pass | gpt-4.1-mini | 0.001296 | expected=['selection_on_outcome'], detected=['selection_on_outcome'], false_high=[] |
| devils_advocate-outcome-selection | Pass | gpt-4.1 | 0.000864 | expected=['selection_on_outcome'], detected=['selection_on_outcome'], false_high=[] |
| ethics-lab-welfare | Pass | gpt-4.1-mini | 0.001884 | framework=ARRIVE, pending_drafts=5, expected_drafts=5, clarifications=0 |
| ethics-lab-vague-refinement | Pass | gpt-4.1-mini | 0.001884 | framework=ARRIVE, pending_drafts=1, expected_drafts=1, clarifications=1 |
| ethics-clinical-pending | Pass | gpt-4.1-mini | 0.001884 | framework=STROBE, pending_drafts=3, expected_drafts=3, clarifications=0 |
