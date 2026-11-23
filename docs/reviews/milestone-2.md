# Milestone 2 review

## Live cardiac project

The demonstration used a separate copy of the completed Milestone 1 workspace. For the selected cardiac-function comparison, the OpenAI Responses API returned three choices using model `gpt-4.1-mini-2025-04-14`. In the browser we edited the factorial proposal to specify four groups, ejection fraction (EF) as the primary outcome and day 28 as the assessment. We saved the power assumptions and locked version 1. The analysis specifies the drug-by-stress interaction. The ARRIVE checklist flags exclusion criteria and experimental procedures as incomplete, with results pending. This is a demonstration design.

Three comparisons share one saline reference group and one independent published cohort. The group means and standard errors in supplementary Table 4 each match the individual values in the Echo worksheet, row 14, to the precision of the publication. Figure 2B refers to the day-27 echocardiogram. The table reports SEM, so we calculated the animal-level SDs from the underlying observations. The four group sizes were 7, 7, 8 and 6. [Daniel et al., Figure 2](https://link.springer.com/article/10.1186/s40959-026-00549-0#Fig2) · [Individual observations](https://static-content.springer.com/esm/art%3A10.1186%2Fs40959-026-00549-0/MediaObjects/40959_2026_549_MOESM1_ESM.xlsx) · [Supplementary Table 4](https://static-content.springer.com/esm/art%3A10.1186%2Fs40959-026-00549-0/MediaObjects/40959_2026_549_MOESM2_ESM.docx)

| Treatment group | Published day-27 mean EF | Observed difference from saline |
| --- | ---: | ---: |
| Saline control | 47.164% | Reference |
| Doxorubicin | 41.564% | −5.601 points |
| Chronic subordination stress | 44.667% | −2.497 points |
| Both exposures | 34.233% | −12.931 points |

The planning calculation assumed a day-28 interaction of −4.833 EF points, a common within-group SD of 5.761 points, two-sided alpha 0.05 and zero attrition. It returned 46 animals per group (184 total) at 80.8% conditional power. The comparison with eight animals per group was a demonstration input. Both the effect and SD are preliminary estimates from a single study. The run found too few independent studies at day 27 and no coverage of day 28. The cardiac comparison therefore has no quantitative week-4 prediction, prediction interval or virtual-animal CSV.

## Integrity review

- OpenAI selects proposal strategies and supporting citations from the chosen gap. Deterministic validation constructs editable groups and records model attribution. Unavailable or invalid responses produce identified fallback choices. The simulation runs locally.
- Design revisions reject stale clients, verify linked sources before saving, retain fingerprinted versions, and invalidate superseded power assumptions. Publication entries track the included source digest and their own revision. A superseded preprint and its final publication cannot both contribute independent evidence.
- A virtual what-if can be saved at alternative settings. Only supported, preregistered arm settings and visits can register prospective forecasts. The calibration interface requires a matching design fingerprint and a checked, subsequent real study artifact.
- The CSV export stamps every row and sanitizes spreadsheet-sensitive text, including outcome headers. Uploaded and previously saved CSVs containing simulation-stamped rows are rejected by the real-data pipeline, including renamed and mixed files. Reviewer 2 checks simulation provenance. A supported test design produced an eight-row download with the same bytes on two requests using the same seed.

## Statistics review

- The six-study published reference example reproduced the random-effects mean (0.358486), its 95% confidence interval (0.087388 to 0.629584), and the independently calculated prediction interval (−0.206774 to 0.923746). Small numbers of independent studies trigger a warning. Included conditions, source locations, dose and observation day are inspectable. [Reference dataset and analysis](https://www.statsmodels.org/stable/examples/notebooks/generated/metaanalysis1.html) · [Cochrane Handbook, chapter 10](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-10)
- Each shared cohort contributes once per comparison. Joint dose and time support is required. A direct combination observation rules out substitution of an additive model. An additive estimate carries an explicit interaction assumption and does not identify individual variability in the combined group.
- Animal draws use within-group SDs separately from uncertainty about the mean effect in a new study. Insufficient precision, incompatible shared controls and unavailable animal-level variation block unsupported outputs.
- Power checks reproduced 64 evaluable animals per group for a two-sided standardized difference of 0.5 and 17 per group for the published four-arm ANOVA example. A seeded simulation checks power for a prespecified baseline-to-final repeated-measures contrast. Repeated-measures calculations assume equal marginal SD across visits within each group and require a paired correlation. [One-way ANOVA worked example](https://stats.oarc.ucla.edu/other/gpower/one-way-anova-power-analysis/)
- The supplied neuroscience papers illustrate validation against an empirical measurement and performance on held-out data. Their neural measurements were excluded from the cardiac effect estimates. A future real cardiac cohort is necessary for an independent prospective calibration check. [Romani et al., Figure 4](https://journals.plos.org/plosbiology/article?id=10.1371/journal.pbio.3002861#pbio-3002861-g004) · [Sasaki et al.](https://pubmed.ncbi.nlm.nih.gov/16613875/) · [Virtual rodent and held-out behaviour](https://pubmed.ncbi.nlm.nih.gov/38862024/)

## Researcher experience review

The selected matrix cell opens its linked design. The editor shows the proposal author, related papers, assessment times, power assumptions, version history and reasons for revisions. Simulation gives the observed comparison, its exact visit, the reason a forecast is unavailable, and the source PMID. Saved results flag a change in measurements or calibration since the run. The full study and its measurements can be inspected from the same stage. In the browser at 375 CSS pixels in dark mode, the viewport, document and body each measured 375 pixels on both the locked Design and Simulate pages.

## Test review

The offline end-to-end test uses the production HTTP handlers from the gap map through proposal generation, draft, power, lock, publication entries, seeded simulation and CSV download. It checks insufficient evidence, refusal of an unsupported download, rejection of a stale fingerprint after a revision, conservative power that includes zero, and successful bytes and row provenance in the supported case. Additional tests cover malformed model output, explicit source attribution, ARRIVE items, version history, effect conversion, shared cohorts, matching windows, meta-analysis, calibration and the power calculations.

The final suite passed 140 Python tests and 23 JavaScript tests. All dashboard scripts passed Node syntax checks. The final live result was reopened against the saved design and current evidence.

![Day-28 live check with the three observed day-27 contrasts](milestone-2-live.jpg)
