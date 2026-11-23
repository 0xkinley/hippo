# Milestone 3 review

## What shipped

| Part | Outcome |
| --- | --- |
| 3A · Import | Analyse opens from a locked lab design. Download templates for continuous measurements, raw qPCR Ct and western blot densitometry, or map CSV, TSV and Excel files. The review identifies invalid values, duplicate measurements, missing visits and unbalanced groups. Saving requires the reviewed mapping and explicit acknowledgement of warnings. |
| 3B · Analysis | The locked plan selects Welch and Mann–Whitney, one-way ANOVA and its matching post-hoc tests, two-way factorial ANOVA, blocked comparisons or a repeated-measures mixed model. qPCR inference uses ΔCt and displays fold change. Western inference uses log ratios and displays values normalised to the control mean. Results keep individual observations, exact statistics, adjustments, intervals, assumptions and exclusions with their written reasons. Reviewer 2 reports issues alongside the results. |
| 3C · Figures | Choose up to four outcomes for one figure with per-animal points, group summaries and time courses where available. Export editable SVG, 300 dpi PNG, PDF and a legend derived from the analysis. A supported saved virtual cohort has a separate preview and simulation stamp. |
| 3D · Comparison | Compare matching lab measurements with a sealed prediction interval. Researchers can record calibration after confirming eligible observed data. The translation panel maps mouse genes to human orthologs and checks comparable findings already saved in Know. The bundled MGI table records its source, date, checksum and licence. |

## Independent reviews

| Review | Findings and fixes |
| --- | --- |
| Integrity | Attrition or an overlapping re-import could count the same animals twice. Calibration now uses cohort membership across the upload and checks for overlapping animals under the calibration lock. Collection timing refers to the earliest measurement in the upload. Single-sex forecasts require matching recorded sex, and comparisons without estimable variability stay out of calibration. Synthetic imports leave measured-stage progress unchanged. Human directional verdicts require observed lab data and matching exposure sets and comparators. |
| Statistics | Cage and litter allocations could be treated as independent animal observations. The engine now requires an individual-animal unit before producing inference. Failed factorial tests retain the actual locked primary contrast. Mixed models with unreliable covariance withhold inference and avoid pooling correlated observations into a normality p-value. The output identifies unadjusted Holm intervals and simultaneous post-hoc intervals. A balanced-design calculation checks the mixed-model variance, statistic and interval independently. |
| Researcher experience | The reviewers identified ambiguous EF difference units, crowded phone results and a hard-to-locate duplicate. The first result sentence names the visit and describes the estimated interaction. Effects use EF percentage points, assay values keep their measurement units, and detailed diagnostics sit behind a disclosure. Figure building is reachable from the results heading. Duplicate errors identify the animal, visit, file and rows. |
| Tests | Added coverage for a lock changing during upload confirmation or analysis and for the stamped virtual cohort export. Old-version operations write no dataset or run, and changed evidence makes a previous virtual cohort unavailable for export. The complete Python suite ran under a socket and DNS audit that rejected any attempt. |

## Live verification

Chrome ran against a copy of the EvoLab workspace. The synthetic fixture included 32 mice in four groups, three echo visits, two qPCR readings per animal and a western blot pair per animal. The upload blocked an EF value above 100% and a duplicate, then accepted the corrected 192 measurements. The locked analysis displayed the Week 4 factorial result and secondary mixed-model trajectory. The estimated treatment differences were −9.356 EF percentage points without stress and −13.68 with stress in the synthetic dataset. The practice comparison displayed the fixture’s saved prediction interval and remained ineligible for calibration. Separate isolated tests exercised the prospective measured-data calibration path using fabricated inputs and checked an assay comparison on its forecast scale.

The browser checked NPPA and BAX mappings, the figure preview, four download types, and the 375 px layout in Paper and Dark. **204 Python tests and 78 JavaScript tests passed**, with zero socket or DNS attempts during the Python run. All changed JavaScript files passed syntax checks.

| View | Paper | Dark |
| --- | --- | --- |
| Desktop analysis | [1440 px](milestone-3/analyse-desktop-paper.jpg) | [1440 px](milestone-3/analyse-desktop-dark.jpg) |
| Phone analysis | [375 px](milestone-3/analyse-phone-paper.jpg) | [375 px](milestone-3/analyse-phone-dark.jpg) |
| Upload and figures | [Planted validation errors](milestone-3/upload-validation-paper.jpg) · [Three-panel preview](milestone-3/figure-preview-paper.jpg) | |

## Limits

- Inference supports individual-animal designs. Designs allocated by cage, litter or another clustered unit need a model for that unit. Mixed-model Wald inference is approximate, particularly for small groups.
- Prospective calibration uses the researcher's earliest recorded collection time. It requires an interval forecast frozen for the same locked settings. Point forecasts still appear in Simulate and have no interval to check. This milestone’s browser run used synthetic data.
- The orthology table covers one-to-one protein-coding mouse–human mappings. Trial registrations and GEO metadata can point to relevant sources. Directional comparisons require comparable findings, and the panel reports consistency only.
- Manuscript writing is scheduled for Milestone 4.
