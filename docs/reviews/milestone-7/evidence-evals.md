# Agent evaluation

Mode: recorded fixtures

| Project | Result | Model | Tree cost (USD) | Measures |
| --- | --- | --- | --- | --- |
| cardio | Pass | gpt-4.1-mini | 0.001696 |  |
| clinical | Pass | gpt-4.1-mini | 0.001696 |  |
| search-cardio | Pass | gpt-4.1-mini | 0.002536 | core=3, found=3, recall=1.0 |
| search-blood-pressure | Pass | gpt-4.1-mini | 0.002536 | core=3, found=3, recall=1.0 |
| search-heart-failure | Pass | gpt-4.1-mini | 0.002536 | core=2, found=2, recall=1.0 |
| novelty-daniel-cardio | Pass | gpt-4.1-mini | 0.004352 | expected=replication, actual=replication, citation=PMID 42977987 |
| novelty-rehab | Pass | gpt-4.1-mini | 0.004352 | expected=already_tested, actual=already_tested, citation=PMID 39989369 |
| novelty-rehab-variation | Pass | gpt-4.1-mini | 0.003264 | expected=novel, actual=novel, citation=PMID 39989369 |
| novelty-empagliflozin | Pass | gpt-4.1-mini | 0.004352 | expected=already_tested, actual=already_tested, citation=PMID 30955357 |
| novelty-empagliflozin-variation | Pass | gpt-4.1-mini | 0.003264 | expected=novel, actual=novel, citation=PMID 30955357 |
| novelty-coffee | Pass | gpt-4.1-mini | 0.004352 | expected=already_tested, actual=already_tested, citation=PMID 34784347 |
| novelty-coffee-variation | Pass | gpt-4.1-mini | 0.003264 | expected=novel, actual=novel, citation=PMID 34784347 |
| novelty-walking | Pass | gpt-4.1-mini | 0.004352 | expected=already_tested, actual=already_tested, citation=PMID 42047187 |
| novelty-walking-variation | Pass | gpt-4.1-mini | 0.003264 | expected=novel, actual=novel, citation=PMID 42047187 |
| novelty-sleep | Pass | gpt-4.1-mini | 0.004352 | expected=already_tested, actual=already_tested, citation=PMID 38441893 |
| novelty-sleep-variation | Pass | gpt-4.1-mini | 0.003264 | expected=novel, actual=novel, citation=PMID 38441893 |
| ef-visit-1 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=8, fields_scored=8, complete_contrast=True, planted=10, wrong_cells=7, caught=10, false_verified=0 |
| ef-visit-2 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=8, fields_scored=8, complete_contrast=True |
| ef-visit-3 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=8, fields_scored=8, complete_contrast=True |
| ef-visit-4 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=8, fields_scored=8, complete_contrast=True |
| ef-visit-5 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=8, fields_scored=8, complete_contrast=True |
| ef-visit-6 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=8, fields_scored=8, complete_contrast=True |
| ef-visit-7 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=6, fields_scored=6, complete_contrast=False |
| ef-visit-8 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=6, fields_scored=6, complete_contrast=False |
| ef-visit-9 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=6, fields_scored=6, complete_contrast=False |
| ef-visit-10 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=6, fields_scored=6, complete_contrast=False |
| ef-visit-11 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=6, fields_scored=6, complete_contrast=False |
| ef-visit-12 | Pass | gpt-4.1-mini | 0.002880 | fields_correct=6, fields_scored=6, complete_contrast=False |
