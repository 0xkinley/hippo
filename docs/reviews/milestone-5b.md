# Milestone 5B review

The clinical Design stage opens in existing retrospective projects after Ask is confirmed. A researcher can draft while the evidence review is still in progress. The editor starts with the confirmed Ask fields when available and records eligibility, study dates, exposure, comparator, outcome window, confounders, primary and secondary analysis plans, missing data, ethics, and consent. It includes a protocol-focused STROBE checklist. [STROBE checklists](https://www.strobe-statement.org/checklists/)

Sample-size planning handles precision for one proportion and power for two independent proportions. A rate can come from an eligible human extraction in Know with an explicit numerator and denominator, or from a documented researcher assumption. A published rate receipt keeps the exact passage, PMID, digest, counts, and the researcher's explanation of how it fits the protocol. Each read-only locked version has a fingerprint. Amendments require a reason and retain the earlier version. [NIST sample size guidance](https://www.itl.nist.gov/div898/handbook/ppc/section3/ppc333.htm) · [Statsmodels two-proportion power](https://www.statsmodels.org/stable/generated/statsmodels.stats.proportion.power_proportions_2indep.html)

## Independent reviews

| Review | Findings and fixes |
| --- | --- |
| Integrity | A stale Design tab could misattribute suggestions to a later Ask or Know search. Save and lock now check the search ID and a fingerprint of the confirmed question. An older draft is labelled for review. Cited rates retain their exact numbers and source text in the locked receipt. Calculator and save requests prevent edits while their results are being accepted. Historical rates remain visible in older locked versions. Amendments prompt the researcher to replace an out-of-date source or remove that estimate. |
| Statistics | The reviewers reproduced the reference sample sizes and flagged low expected counts, source relevance, and ambiguity at extreme displayed rates. Results visibly flag unreliable normal approximations. The researcher records why the cited count fits the planned group and outcome. The receipt names each group and discloses the equal-allocation and independent-cohort assumptions. The protocol displays the analysis the researcher wrote. |
| Researcher experience | Draft editing can continue during a partial evidence review. The editor can save the draft and open Know in one action. Amendment prompts now cover draft saves as well as locks. The locked view shows ethics and consent status beside the version. |
| Tests | Added coverage for the clinical route, stale question and revision, wrong study type, required fields, immutable lock chains, and Know-derived versus assumed rates. The HTTP test re-screens and re-extracts a revised publication, checks that old rate provenance is rejected for an amendment, then locks the amendment against the refreshed source. |

## Verification

Chrome opened Design from the existing B12 project on a workspace copy while Know still required four extractions. The check used a synthetic protocol fixture to calculate both sample-size methods, reopen a saved draft, save before opening Know, lock a version, and create a reasoned amendment. The original protocol version, question, and review were verified after the amendment. The form fit 375 px in Paper and Dark.

All **220 Python tests** and **85 JavaScript tests** passed. The Python run recorded zero socket or DNS attempts. The changed JavaScript passed syntax checks.

- [B12 Design on desktop](milestone-5b/design-desktop.jpg)
- [B12 Design at 375 px in Paper](milestone-5b/design-phone-light.jpg) · [Dark](milestone-5b/design-phone-dark.jpg)
- [Locked protocol using the synthetic test fixture](milestone-5b/locked-desktop.jpg)

## Limits

Power calculations cover independent binary outcomes, with equal allocation for two proportions. The saved B12 review has no eligible human passage that pairs an event count with its group size, so an estimate for that project uses a labelled assumption until a rate is available. Protocol locking preserves the plan and the documented ethics status. Patient data collection, analysis, and the wider clinical workflow are later parts of Milestone 5.
