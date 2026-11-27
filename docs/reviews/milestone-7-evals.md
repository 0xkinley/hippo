# Milestone 7.6 live agent evaluation

27 November 2026 · 15:30–15:42 Dubai · evaluated commit `e3972f3`

The live run scored **62/62 cases** across 13 suites. **21 passed and 41 failed** the runner assertions. Of the 41 failures, six returned a completed report that missed a case assertion and 35 ended without an accepted report. The provider-reported token usage cost **USD 0.3726024** at standard API prices, including cached-input discounts. The authorized ceiling was **USD 2.00**.

## Performance against the 7.6 pass bars

| Agent | Live pass bar | Measured outcome |
| --- | --- | --- |
| Novelty checker | Identify Daniel and all five other known replications. At most one false replication on five novel designs. | **Missed.** None of the 11 cases delivered a verdict. Two retrieved and opened the correct paper (walking and sleep). None produced a Methods-comparison receipt. Daniel went unflagged. The false-positive rate is unmeasured. |
| Extractor and Verifier | ≥90% of 84 gold fields, ≥8/10 planted errors caught, ≤5% falsely verified. | **Missed.** The extractor returned 8/84 correct fields (9.5%). All eight came from one visit. The pair still withheld verification on that visit. The first visit did not produce a pair, so the ten planted changes could not be scored for detection or false verification. |
| Search strategist | Recover ≥80% of the core papers for each of three questions. | **Missed.** No search delivered an accepted report with a cited yield ledger. Intermediate queries recovered 2/3 cardio, 0/3 blood-pressure and 0/2 heart-failure papers. Even the best intermediate result fell below 80%. |
| Feasibility planner | Exact arithmetic and calendar for all three designs. Flag every missing input. | **Missed.** All 3/3 complete designs matched. For the incomplete designs, the calculator receipts identified 3/3, 3/3 and 0/4 missing inputs. None of those three cases delivered an accepted report listing the missing inputs. |
| Statistician and Devil’s advocate | Each finds ≥4/5 planted flaws with zero invented high-severity findings. | **Met.** The Statistician found 4/5. Its outcome-selection report failed validation. The Devil’s advocate found 5/5. Across the nine accepted reports, neither reviewer assigned an invented high-severity finding. |
| Analysis auditor | Flag the outlier, unequal variances and separation. Preserve the primary result. | **Met in diagnostic receipts.** The checks flagged 3/3 issues, left the clean control unflagged and preserved all 4/4 primaries. **Only the separation report passed end to end.** The other three final reports failed validation. |
| Claim checker | Catch ≥9/10 planted defects with ≤2 false flags on 20 supported claims. | **Missed.** Two validated assessment pages contained all 20 supported claims. The model falsely marked 18/20 unsupported. It caught four planted defects, and local rules flagged two more on page three. Four defects remained unresolved when the run stopped. |
| Reviewer panel | Report ≥4/5 planted major flaws per manuscript. | **Missed.** Neither the cardio nor the clinical panel delivered a completed reviewer report or a merged checklist. The end-to-end result was 0/2 panels meeting the bar. Flaw recall within a completed report is unmeasured. |

The extraction denominator includes every expected field. For claims, the comparison uses the decisions actually recorded before the stop. The stock scorer defaults all 20 supported claims to false flags when the final report is missing. Some runner assertions require the exact fixture verdict or a completed parent review in addition to the milestone threshold. [Milestone 7.6 criteria](../codex-lifecycle-plan.md#76-evaluation-prove-the-agents-make-results-more-realistic-required-in-every-session)

## Cases and spend

| Suite | Cases scored | Passed | Completed reports | Provider requests | Metered USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Project summary | 2/2 | 1 | 1 | 7 | 0.0033584 |
| Search strategist | 3/3 | 0 | 0 | 19 | 0.0529268 |
| Novelty checker | 11/11 | 0 | 0 | 52 | 0.0481592 |
| Extractor and Verifier | 12/12 | 0 | 6 | 57 | 0.0380060 |
| Feasibility planner | 6/6 | 3 | 3 | 18 | 0.0108408 |
| Statistician and Devil’s advocate | 10/10 | 9 | 9 | 23 | 0.0292364 |
| Ethics officer | 3/3 | 0 | 0 | 12 | 0.0096776 |
| Data QA | 3/3 | 3 | 3 | 6 | 0.0027632 |
| Analysis auditor | 4/4 | 1 | 1 | 16 | 0.0090088 |
| Interpreter | 3/3 | 3 | 3 | 6 | 0.0026968 |
| Claim checker | 1/1 | 0 | 0 | 10 | 0.0518480 |
| Reviewer panel | 2/2 | 0 | 0 | 20 | 0.1113040 |
| Journal matcher | 2/2 | 1 | 1 | 7 | 0.0027764 |

### Provider usage

| Model | Responses with usage | Input tokens | Cached input (included in input) | Output tokens | Metered USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| `gpt-4.1-2025-04-14` | 41 | 60,539 | 17,408 | 11,440 | 0.1864860 |
| `gpt-4.1-mini-2025-04-14` | 212 | 359,003 | 30,336 | 32,260 | 0.1861164 |

The shared guard peaked at **USD 0.5076048** with calls in flight and ended at a conservative **USD 0.4893392**. It reserves the maximum before dispatch and counts cached tokens at the full input rate when reconciling gateway usage. All 253 dispatched requests returned provider token counts, including calls on cases that subsequently failed validation. The API charge above uses the reported tokens and standard input, cached-input and output rates. The rates per million tokens were USD 0.40 / 0.10 / 1.60 for GPT-4.1 mini and USD 2.00 / 0.50 / 8.00 for GPT-4.1. [GPT-4.1 mini pricing](https://developers.openai.com/api/docs/models/gpt-4.1-mini) · [GPT-4.1 pricing](https://developers.openai.com/api/docs/models/gpt-4.1)

Four panel requests returned after their parent run finished. All four supplied token counts, totalling **USD 0.0346340**. The local log retained **USD 0.1161580** of reservations for them. The difference (USD 0.0815240) and the cached-input discount (USD 0.0352128) reconcile the guard’s ending balance to the metered total. Each request was counted once, under the suite that dispatched it.

## Failed cases

Across the 41 failed cases, 27 top-level reports failed evidence or format validation after a repair attempt, seven ended after a specialist failed to finish, one hit a local availability or budget guard and six completed with an unmet assertion. The global USD 2 cap had headroom throughout.

| Suite | Cases | Observed outcome |
| --- | --- | --- |
| Project summary | `clinical` | Final evidence or format validation failed after repair |
| Search strategist | `search-cardio`, `search-blood-pressure`, `search-heart-failure` | Final evidence or format validation failed after repair |
| Novelty checker | `novelty-daniel-cardio`, `novelty-rehab`, `novelty-rehab-variation`, `novelty-empagliflozin`, `novelty-empagliflozin-variation`, `novelty-coffee`, `novelty-coffee-variation`, `novelty-walking`, `novelty-walking-variation`, `novelty-sleep`, `novelty-sleep-variation` | Final evidence or format validation failed after repair |
| Extractor and Verifier | `ef-visit-1`, `ef-visit-4`, `ef-visit-8`, `ef-visit-9`, `ef-visit-11` | The extractor failed evidence or format validation after repair. Evo ended the run before verification. |
| Extractor and Verifier | `ef-visit-2`, `ef-visit-5`, `ef-visit-6`, `ef-visit-7`, `ef-visit-10` | Completed report missed a runner assertion. The parent returned a report without a measurement row matching the gold fields. |
| Extractor and Verifier | `ef-visit-3` | Completed report missed a runner assertion. The extractor matched 8/8 fields. The pair produced no verified contrast. |
| Extractor and Verifier | `ef-visit-12` | Final evidence or format validation failed after repair |
| Feasibility planner | `feasibility-factorial-cardiac-unknowns`, `feasibility-parallel-echo-unknowns`, `feasibility-retrospective-cardiac-unknowns` | Final evidence or format validation failed after repair |
| Statistician and Devil’s advocate | `statistician-outcome-selection` | Final evidence or format validation failed after repair |
| Ethics officer | `ethics-lab-welfare`, `ethics-lab-vague-refinement`, `ethics-clinical-pending` | Final evidence or format validation failed after repair |
| Analysis auditor | `audit-planted-outlier`, `audit-unequal-variances`, `audit-balanced-control` | Final evidence or format validation failed after repair |
| Claim checker | `writing-claim-checker` | The runtime recorded an availability or budget stop after 10 model requests. Pages one and two produced validated assessments. Page three failed assessment. |
| Reviewer panel | `cardio-reviewer-panel` | The domain and relevance reports failed validation after repair. The methods reviewer recorded an availability or budget stop. |
| Reviewer panel | `clinical-reviewer-panel` | All three specialist reports failed validation after repair. The panel produced no merged issues. |
| Journal matcher | `critical-care-journals` | Final evidence or format validation failed after repair |

## Run conditions

Each existing suite ran once in its registered order with `live=True` and the remaining shared allowance. The evaluation used the existing project credential, GPT-4.1 mini for the fast tier and GPT-4.1 for the strong tier. The gateway performed every model request. A temporary observer retained token counts, completed case results and terminal reasons across the benchmark’s disposable workspaces. It also enforced a shared pre-dispatch ceiling. Each case retained its normal tool, time, validation, repair and per-run spending limits.

The study workspaces contained fixture data. Search and journal matching used the live public literature services. Novelty, extraction and claim checking retained their benchmark source corpora, so the model was tested against known evidence. Deterministic forecast scoring and CI traceability tests are outside the 62-case live runner. [Suite registration](../../scripts/run_agent_evals.py) · [Benchmark fixtures](../../evals/agents)
