# Writing agent replay results

Fixture token counts use the configured test tariff. The model column identifies the root of each benchmark. Both panel trees use a fast parent and three strong children.

| Project | Result | Model | Tree cost (USD) | Measures |
| --- | --- | --- | --- | --- |
| writing-claim-checker | Pass | gpt-4.1 | 0.009120 | detected_of_ten=10, false_flags_on_twenty=0, claims_checked=30 |
| cardio-reviewer-panel | Pass | gpt-4.1-mini | 0.008400 | major_flaws_found=5, planted=5, lenses=3, merged_issues=5 |
| clinical-reviewer-panel | Pass | gpt-4.1-mini | 0.008400 | major_flaws_found=5, planted=5, lenses=3, merged_issues=5 |
| critical-care-journals | Pass | gpt-4.1-mini | 0.003216 | verified_journals=3, public_searches=1 |
| journals-without-screened-evidence | Pass | gpt-4.1-mini | 0.002144 | verified_journals=0, public_searches=0 |
