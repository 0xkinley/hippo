# Forecast calibration

When a researcher saves an observed lab analysis, EvoLab checks its measurements against the first registered interval forecast for each matching setting. Simulate shows the number of observations inside the issued interval, the number with the predicted direction, and the mean absolute error on the forecast's scale. Each workspace has its own record. Calculations run in Python.

## Which observations count

The forecast must belong to the same project and locked design. The investigator must have recorded an earliest collection time strictly after the freeze. The comparison needs one matching treatment arm, reference group and planned visit, with the same exposure, dose, coexposure, species, strain, sex, outcome and effect scale. The contrast uses the observed group means on the original measurement scale. For example, ejection fraction uses the percentage-point difference, and qPCR uses the log₂ ratio of the group's mean fold changes. Each group needs measurements from at least two animals, and every compared animal must match a specified sex. The saved analysis must have usable outcome measurements.

Each distinct frozen visit or arm receives its own score, even when visits share animals. The displayed denominator therefore counts forecast checks. Repeated visits and comparisons sharing a reference group can be correlated. A repeated upload or partially overlapping cohort contributes at most once to a given frozen prediction. Cohorts already used to fit that prediction are ineligible. Practice data, virtual cohorts, point-only previews, ambiguous matches and retrospective collections contribute no scores. Prospectivity relies on the researcher's earliest collection timestamp.

The saved score contains the predicted and observed contrasts, interval, and receipt linking the analysis and forecast. A project-private set of hashed cohort membership keys prevents duplicate contributions. Only the aggregate performance record appears on Simulate. Older explicitly checked forecasts contribute once if their original registration is intact. An older saved analysis can be scored when run again. Researchers can separately choose to add eligible observed group summaries to the evidence used for future point estimates.

## Coverage and interval width

Compute the following separately for each normalized outcome, effect scale and model. The models currently issuing registered intervals are the direct random-effects model and the conditional additive model.

1. Given observed contrast `y`, frozen estimate `m` and frozen bounds `[L, U]`, record absolute error `|y − m|`, interval coverage `L ≤ y ≤ U`, and whether the observed and predicted effects have the same sign. An exact zero matches another zero.
2. Report the proportion covered and the arithmetic mean of the absolute errors. Both refer to the interval and estimate originally shown to the researcher.
3. Recover the original unadjusted half-width on the side of the observation. Use `(m − L) / f` when `y < m` and `(U − m) / f` otherwise. The frozen width multiplier `f` is the square root of variance inflation, or 1 for earlier unadjusted forecasts. Divide the absolute error by that half-width. A zero half-width still supplies an accuracy score and contributes no ratio.
4. Sort the `n` usable ratios in ascending order. The width factor is the larger of 1 and the ratio at one-based rank `ceil(0.95 × n)`. With no usable ratios, use 1. An error inside the unadjusted interval has a ratio at most 1. The factor rises when fewer than 95% fit the unadjusted intervals. Using original widths lets a useful adjustment persist as issued-interval coverage recovers.
5. For a future prediction from the same outcome, scale and model, multiply the unadjusted half-width by that factor. If existing intervention-specific evidence calibration calls for a larger width, use the larger width once. The conditional additive model applies its own performance adjustment after combining component uncertainties. The point estimate, mean-effect confidence interval and frozen artifacts retain their original values.

This factor describes past errors and can change substantially with few observations. Comparing a forecast to an estimated study contrast includes sampling variation in the observation. Nominal 95% coverage is a target. Each conditional additive forecast also assumes no interaction.

## Reproducible example

The fixed-seed echo fixture has eight fabricated subjects per arm. At week 2, treatment and control means of 61.746250 and 67.945875 yield an observed difference of −6.199625 percentage points. The frozen direct forecast was +1 with interval [0, 2]. Its absolute error was 7.199625, its direction was wrong, and the observation fell below the lower bound. At week 4 the observed difference was −9.355875, inside the frozen interval [−18, 0] around −8. Across those two forecasts the workspace reports one of two covered, one direction correct, and mean absolute error 4.277750 percentage points. The future direct interval width factor is 7.199625. The week-4 conditional additive forecast covered its own observation, so its performance factor is 1. [Fixture](../evals/agents/forecast-scores.json) · [Save-path tests](../tests/test_forecast_scores.py)
