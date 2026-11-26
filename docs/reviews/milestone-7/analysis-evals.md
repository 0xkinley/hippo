# Session 7.4 replay results

Recorded provider responses ran through the gateway and production tool registry. Costs are estimates from fixture token usage.

| Project | Result | Model | Tree cost (USD) | Measures |
| --- | --- | --- | --- | --- |
| qa-observed-lab | Pass | gpt-4.1-mini | 0.001104 | signals=['batch_imbalance', 'block_imbalance', 'cage_imbalance', 'digit_preference', 'identical_sd', 'uniform_profile'], canaries_clear=True |
| qa-practice-lab | Pass | gpt-4.1-mini | 0.001104 | signals=['batch_imbalance', 'block_imbalance', 'cage_imbalance'], canaries_clear=True |
| qa-protected-clinical | Pass | gpt-4.1-mini | 0.001104 | signals=['clinical_clear', 'clinical_limits', 'suppressed'], canaries_clear=True |
| audit-planted-outlier | Pass | gpt-4.1-mini | 0.001968 | flagged=['residual_normality', 'influential_observation'], sensitivities=1, primary_unchanged=True |
| audit-unequal-variances | Pass | gpt-4.1-mini | 0.001968 | flagged=['residual_normality', 'heteroscedasticity', 'influential_observation'], sensitivities=1, primary_unchanged=True |
| audit-logistic-separation | Pass | gpt-4.1-mini | 0.001968 | flagged=['separation'], sensitivities=1, primary_unchanged=True |
| audit-balanced-control | Pass | gpt-4.1-mini | 0.001968 | flagged=[], sensitivities=1, primary_unchanged=True |
| cardio-interaction | Pass | gpt-4.1-mini | 0.001200 | cited_findings=4, protected=False |
| clinical-inconclusive | Pass | gpt-4.1-mini | 0.001200 | cited_findings=4, protected=False |
| clinical-protected | Pass | gpt-4.1-mini | 0.001200 | cited_findings=4, protected=True |
