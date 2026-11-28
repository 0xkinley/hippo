# Milestone 7 agent evaluations

## Milestone 7.10 deployment — 20/30 over six live rounds

On 28 November 2026 `fff2894` (application code identical to `9cee330`) was deployed in place of `cf199ac`. Three further live rounds on a clean checkout of `fff2894` passed **9/15** for USD 0.2023592, with no unconfirmed charges. Together with the three rounds below, the same implementation passed **20/30 (67%)** against **7/15 (47%)** for `cf199ac`. [Round 1](../../evals/agents/live-runs/2026-11-28/101314Z-0a73/summary.json) · [Round 2](../../evals/agents/live-runs/2026-11-28/101858Z-e411/summary.json) · [Round 3](../../evals/agents/live-runs/2026-11-28/102232Z-4e7e/summary.json)

| Case | Rounds 1–3 | Rounds 4–6 | Combined | `cf199ac` |
| --- | ---: | ---: | ---: | ---: |
| Cardio search | 2/3 | 3/3 | 5/6 | 3/3 |
| Blood-pressure search | 2/3 | 2/3 | 4/6 | 0/3 |
| Heart-failure search | 2/3 | 3/3 | 5/6 | 2/3 |
| Full-text appraisal | 3/3 | 1/3 | 4/6 | 2/3 |
| Abstract-only appraisal | 2/3 | 0/3 | 2/6 | 0/3 |

Run-to-run variation is large at three rounds: the appraiser code was identical across both sets and scored 5/6 and then 1/6. Judge changes on combined rounds, not single sets.

- **Abstract-only appraisal.** All three new failures rated outcome ascertainment `low` from "The abstract reports readmission rates by exposure group." Reporting rates does not describe how readmissions were ascertained; the benchmark expects `not assessable`. Selection and comparability were correct in all six runs.
- **Full-text appraisal.** Both new failures had all three ratings correct; the `unclear` outcome judgement cited a different section from the gold location `Methods / Outcomes`.
- **Benchmark caveat.** The search instructions in this version use "psychosocial stress and oxidative stress" as the example of ambiguous wording, which is the cardio benchmark's answer. Cardio results for this version are therefore optimistic. On `codex/milestone-7-10`, replacing the example with a neutral one (`7f3f3d3`) scored cardio 1/3; the AI then listed the question's concepts ("stress", "doxorubicin") as meanings, so the automatic meaning searches from `4c28a68` searched those instead of senses of "stress". Those commits, and the reverted Boolean bracketing (`5528235`, 4/10 over two rounds), remain undeployed on that branch.

## Milestone 7.10

**The candidate missed the acceptance criterion.** On `9cee330`, 11/15 live cases passed, up from 7/15 on `cf199ac`. Cardio fell from 3/3 to 2/3. Every other case held steady or improved. The three rounds used the same implementation and the same five cases. There were no retests.

The 48-run diagnosis found that search and appraisal passed 15% of runs with at least six rejected tool calls and none with ten or more. Each agent had 12 model turns and 30 tool calls. Search rejected 34 yields in 17 runs for lack of saturation and 29 in nine runs for truncated retrieval. Appraisal requested a classification quote 28 times in ten runs, even when the source already identified the design or contained no evidence. Another 46 tool errors appeared as `[withheld]` in the diagnostics.

| Case | Baseline passes | Candidate passes | Baseline rejections/run | Candidate rejections/run |
| --- | ---: | ---: | ---: | ---: |
| Cardio search | 3/3 | 2/3 | 4.33 | 0.33 |
| Blood-pressure search | 0/3 | 2/3 | 7.67 | 0.67 |
| Heart-failure search | 2/3 | 2/3 | 2.33 | 0.00 |
| Full-text appraisal | 2/3 | 3/3 | 10.00 | 0.00 |
| Abstract-only appraisal | 0/3 | 2/3 | 4.00 | 2.67 |
| **All case runs** | **7/15** | **11/15** | **5.67** | **0.73** |

A rejection is a tool step with status `error`, including policy refusals. The total fell from 85 to 11. No candidate run exhausted the 12-turn budget. Search still required at least 80% recall by study, counting a preprint and its journal article once. Appraisal still required the exact domain ratings, quotes and accepted source locations. The existing benchmark and replay fixtures were unchanged.

| Live round | Passes | Rejected calls | Provider-reported USD | Unconfirmed charge, maximum USD |
| --- | ---: | ---: | ---: | ---: |
| [Round 1](../../evals/agents/live-runs/2026-11-28/083104Z-ca56/summary.json) | 1/5 | 1 | 0.0765076 | 0.0241564 |
| [Round 2](../../evals/agents/live-runs/2026-11-28/083448Z-4fdd/summary.json) | 5/5 | 7 | 0.0752616 | 0 |
| [Round 3](../../evals/agents/live-runs/2026-11-28/083932Z-5592/summary.json) | 5/5 | 3 | 0.0626912 | 0 |

The three baseline rounds cost USD 0.3041540. The candidate has **USD 0.2144604 in confirmed spend** across 95 of 96 requests. One blood-pressure request ended without provider usage. Including its full reservation brings the upper bound to **USD 0.2386168**. Each round stayed within its own USD 0.30 cap.

All four failures came in round 1. Cardio finished with zero rejected calls and missed the core study with PMID 35942624. Its searches combined psychological and oxidative stress in one block. Both passing rounds ran a separate query for psychological stress with doxorubicin. Blood-pressure search recovered two of three core studies in an intermediate yield before the agent service stopped. The next two rounds retrieved all three and completed their reports. Heart-failure search missed one of its two core studies. The abstract-only appraisal correctly rated Selection low and Comparability high, but rated ascertainment low when the abstract did not describe it. [Cardio queries](../../evals/agents/live-runs/2026-11-28/083104Z-ca56/search-search-cardio.json) · [Blood-pressure trace](../../evals/agents/live-runs/2026-11-28/083104Z-ca56/search-search-blood-pressure.json) · [Abstract-only domain scores](../../evals/agents/live-runs/2026-11-28/083104Z-ca56/appraisal-appraisal-observational-no-full-text.json)

After three successful variants, search returns the deduplicated yield, the remaining variant allowance and specific coverage gaps. It can search another exposure meaning, synonym or intervention-versus-comparator phrase before writing the report. A gap bars an adequate rating. The evaluation now records each successful variant’s exact queries and applied filters.

Appraisal derives the framework and its citation from the paper when screening lacks a design. It resolves a misplaced verbatim quotation within the cited source and checks numerical reasons against the entire receipt. Both source types require quotations for low and high risk. An unreported domain in full-text Methods is unclear. An undescribed domain in the fallback material is not assessable and carries an empty quote. An empty source produces an explicit instruction to leave the paper unassessed.

The archived rounds contain both query strings and the applied filters for all 40 successful variants. All six tool validation errors retained their messages and the five policy refusals retained their rule names. A subsequent exporter-only fix applies the same privacy check when recognizing receipt-backed public identifiers and preserves verified public quantities in mixed clinical diagnostics.

Offline verification passed **64/64 agent benchmarks, 687 Python tests and 161 JavaScript tests**. The Python suite exercised all 32 rating-table combinations and replayed missing classification, misplaced quotes, numerical reasons, early yields, descriptive meanings and attempts to assess a paper with no evidence. Each replay finished within the existing turn budget with at most one rejected call.

## Milestone 7.9

The five-suite live retest on deployed revision `f4e8b00` passed **15/18 cases**. It cost **USD 0.1179756** under a **USD 0.50** cap, with usage reported for all 76 requests. The Claim checker, Statistician’s immortal-time case and Ethics officer’s vague-refinement case passed. The Quality appraiser recorded a cohort assessment, then hit an unavailable full-text control and failed to finish a report. Cardio search retrieved **0/3** core papers after follow-up queries narrowed to molecular targets. The Statistician’s repeated-measures case detected the flaw in its draft, but the draft failed report validation. [Run summary](../../evals/agents/live-runs/2026-11-28/053927Z-e383/summary.json) · [Usage ledger](../../evals/agents/live-runs/2026-11-28/053927Z-e383/usage.jsonl)

The isolated repeated-measures check passed **3/3 live attempts** on clean `f4e8b00` at **USD 0.0051260** total, under a separate **USD 0.10** cap. Every accepted report flagged the repeated-measures mismatch. The earlier draft was rejected for an unsupported number in the headline. The diagnostic did not meet the threshold for a Statistician change. [Earlier draft](../../evals/agents/live-runs/2026-11-28/053927Z-e383/design-statistician-wrong-repeated-test.json) · [Diagnostic attempts](../../evals/agents/live-runs/2026-11-28/055205Z-be42/summary.json)

The single live verification sweep passed **11/15 cases**. Design passed **10/10**, Search passed **1/3** and Appraisal passed **0/2**. Actual spend was **USD 0.1084356** under the shared **USD 0.50** cap. All 70 requests returned provider usage. No cases were rerun after the sweep. The new diagnostic and verification runs together cost **USD 0.1135616**. [Verification summary](../../evals/agents/live-runs/2026-11-28/055838Z-c820/summary.json) · [Usage ledger](../../evals/agents/live-runs/2026-11-28/055838Z-c820/usage.jsonl)

The Search strategist prompts for the confirmed exposure and outcome, with common aliases and MeSH terms, and reserves mechanism terms for questions that ask about them. Cardio search retrieved **3/3** core papers across six completed variants, up from **0/3** on `f4e8b00`. Its report recorded capped retrieval and incomplete coverage. Blood-pressure search ended without an accepted yield. Heart-failure search repeatedly hit the new first-query method and filter check, so it ended without a successful lookup. The follow-up applies the first-query method and omits separate filters automatically, with subsequent refinements unchanged. [Cardio search trace](../../evals/agents/live-runs/2026-11-28/055838Z-c820/search-search-cardio.json) · [Blood-pressure trace](../../evals/agents/live-runs/2026-11-28/055838Z-c820/search-search-blood-pressure.json) · [Heart-failure trace](../../evals/agents/live-runs/2026-11-28/055838Z-c820/search-search-heart-failure.json)

The Quality appraiser can use the saved abstract and verified extraction quotes when it cannot verify full text. It scores the domains that the source supports, marks the remaining domains **not assessable** with a reason, and can finish from checked assessments after repeated tool-less turns. Both live appraisal cases retrieved the source after correcting bare PMIDs in their step notes, then stopped when their assessment calls were rejected. The traces omit the rejected arguments, so the precise cause remains unconfirmed. The offline follow-up gives the model specific errors for missing or unsupported study classification and mis-cited evidence. A regression exercises repair and report completion. [Full-text case](../../evals/agents/live-runs/2026-11-28/055838Z-c820/appraisal-appraisal-observational-cohort.json) · [Fallback case](../../evals/agents/live-runs/2026-11-28/055838Z-c820/appraisal-appraisal-observational-no-full-text.json)

The final code passed **64/64 recorded benchmark cases** and **650 Python unit tests** in a clean copy with just the milestone changes. Both appraisal replays matched **3/3** expected domain judgments. The original fixtures and pass criteria were preserved. The appraisal and first-query follow-ups were verified offline only.

## Milestone 7.8 follow-up — 58/62 live and 63/63 offline

On 28 November 2026, all 62 cases ran once live on `aeb2228`, with no retests. **58 passed and 4 failed**, up from 53/62 in the preceding sweep. **Actual spend was USD 0.7760416 against the USD 3.00 cap.** All 325 requests returned provider usage, including calls from failed cases and panel reviewers. The ledger closed with zero pending requests and zero unconfirmed charges. [Case results](../../evals/agents/live-runs/2026-11-28/042538Z-967f/summary.json) · [Request ledger](../../evals/agents/live-runs/2026-11-28/042538Z-967f/usage.jsonl)

After fixes to the Claim checker, Search strategist, Statistician and Ethics officer, **63/63 cases passed offline** using recorded fixtures, with **USD 0.00 in provider spend**. The additional case covers the Quality appraiser. It matched all three expected risk-of-bias judgments to their source passages and left the inaccessible study unassessed. [Offline runner](../../scripts/run_agent_evals.py) · [Quality appraiser benchmark](../../evals/agents/quality-appraisal.json)

### Live case outcomes on `aeb2228`

| Case | Result | What happened |
| --- | --- | --- |
| Cardio search | Failed | The final report passed validation this time. Five queries returned 81 unique candidates, including **1/3 core papers (33%)**, below the 80% recall threshold. The previous final failed validation, leaving its retrieval recall unknown. [Search report](../../evals/agents/live-runs/2026-11-28/042538Z-967f/search-search-cardio.json) |
| Claim checker | Failed | The checker reached its 12-turn limit with **18/30 decisions saved** and no accepted final report. It caught **4/10 planted defects**, below the required nine, and correctly marked the previously unresolved primary-interaction estimate as contradicted. Of 20 supported claims, it accepted 12, falsely flagged two and left six unresolved. Six planted defects also remained unresolved. [Saved decisions and validation errors](../../evals/agents/live-runs/2026-11-28/042538Z-967f/claims-writing-claim-checker.json) |
| Cardio reviewer panel | Passed | All three reviewers and the parent finished. The merged checklist contained 13 issues and matched **5/5 planted major flaws**, including the extrapolation from mice to patients and the unsupported mechanism claim. The previous panel matched 3/5. [Cardio panel](../../evals/agents/live-runs/2026-11-28/042538Z-967f/panel-cardio-reviewer-panel.json) |
| Clinical reviewer panel | Passed | All three reviewers and the parent finished. The six merged issues covered **5/5 planted major flaws**, including selection on ICU transfer and using transfer as a proxy for illness severity. The previous panel stopped after its relevance reviewer failed validation. [Clinical panel](../../evals/agents/live-runs/2026-11-28/042538Z-967f/panel-clinical-reviewer-panel.json) |

The other two failures were the Statistician’s immortal-time case and the Ethics officer’s vague-refinement case. [Statistician result](../../evals/agents/live-runs/2026-11-28/042538Z-967f/design-statistician-immortal-time.json) · [Ethics result](../../evals/agents/live-runs/2026-11-28/042538Z-967f/ethics-ethics-lab-vague-refinement.json)

## Milestone 7.8 clean live sweep — 53/62 first attempts passed

28 November 2026, Dubai · Tested implementation `f0abc78` · 13 agent suites

All 62 cases received one live attempt on the same implementation. The original invocation dispatched 59 cases and passed 51. Its raw score was 51/62 because three clinical manuscript fixtures stopped during setup before their first model call. The clean checkout lacked the pinned Pyodide bundle used to record manuscript software versions. After all 27 assets passed manifest verification, the clinical reviewer panel and both journal cases received their first live attempts. Those three ran after the consistency rounds. The initial setup records and their first live outcomes are both in the index. The 69 requested repeat outcomes are scored separately. [Case index and cost reconciliation](../../evals/agents/live-runs/2026-11-27/220643Z-b952/scorecard.json) · [Original sweep](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep/summary.json) · [First dispatch of the three missing cases](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep-continuation/summary.json)

### Results against the pass bars

The previous 7.7 first sweep passed 32/62. Its eventual 50/62 combined results from successive revisions and targeted retests. The 7.8 first-attempt score exceeds the 45/62 target and includes an accepted Daniel replication.

| Suite | First attempts | Measured outcome |
| --- | ---: | --- |
| Project summary | 2/2 | Both reports passed. |
| Search strategist | 2/3 | Blood pressure recovered 3/3 core papers and heart failure 2/2. Cardio received 0/3 because its final report failed validation. All three drafts cited a count of six variants that the yield receipt did not support. The saved trace does not establish the underlying retrieval recall for cardio. The 80% bar was met on two questions. |
| Novelty checker | 10/11 | Identified Daniel (PMID 42977987) and four of the other five known priors. All five novel variations received the correct verdict. An unsupported number in the coffee case's proposed next action prevented an accepted verdict. The bar requires all six priors. |
| Extractor and Verifier | 12/12 | All 84 fields matched, the verifier caught all 10 planted errors and falsely verified none. The bars are 90% extraction accuracy, 8/10 detected and at most 5% false verification. |
| Feasibility planner | 6/6 | All three complete plans matched the fixture arithmetic and calendar. All three incomplete plans reported every missing input. |
| Statistician and Devil’s advocate | 8/10 | Each found 4/5 planted design flaws, with zero invented high-severity findings in accepted reports. Each met the scientific bar. Both immortal-time reports failed final validation. |
| Ethics officer | 1/3 | The clinical case passed. Nine expected drafts stayed pending across all three cases. The lab-welfare final failed to ground its clarification quotes. The vague-refinement case returned a report that omitted the required clarification. |
| Data QA | 3/3 | All three fixtures passed their signal and privacy assertions. |
| Analysis auditor | 4/4 | Flagged the outlier, unequal variances and separation. The clean control remained unflagged. All four reports preserved the primary result and passed final validation on the first draft. |
| Interpreter | 3/3 | All three interpretations passed, including the protected clinical case. |
| Claim checker | 0/1 | The run saved 29/30 decisions, caught 9/10 planted defects and falsely flagged 0/20 supported claims. It reached the 12-turn ceiling without an accepted final report. |
| Reviewer panel | 0/2 | The cardio parent and all three reviewers finished, but the checklist covered 3/5 planted major flaws. The clinical reviewers' merged issues covered 4/5, but the relevance reviewer failed validation and the parent stopped. Each manuscript needs four major flaws in a completed panel report. |
| Journal matcher | 2/2 | One live public search returned five distinct verified venues for the critical-care manuscript. The control correctly returned a limited result with zero suggestions and zero searches. |

Search now hands the computed yield directly to the strong writer. The panel parent receives each child’s recommendation with its receipt, plus the reviewer pairs behind each disagreement. The claim checker opens the cited evidence for the current claim page and saves validated decisions during repairs. The auditor builds its report from completed checks. The journal matcher searches for a second manuscript topic when needed and verifies comparable studies against their indexed titles and populations. The benchmark independently checks that the anchored shortlist contains three to five distinct verified venues. [Search trace](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep/search-search-cardio.json) · [Auditor trace](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep/audit-audit-unequal-variances.json) · [Journal scorer](../../scripts/eval_journals.py)

The claim checker’s remaining failure was the planted wrong-number claim on the primary interaction. Four attempts supplied evidence that failed the claim-page check. Nine other defects received blocking decisions, four with the exact planted subtype and five with the broader label `unsupported`. Together with the 20 correctly supported claims, those decisions meet the binary detection and false-flag thresholds at the receipt level. A researcher would still receive an incomplete review. The scorer’s missing-report defaults of zero detected and 20 false flags describe the absent final, whereas the stored decisions show the work completed. [Claim decisions, validation errors and ordered steps](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep/claims-writing-claim-checker.json)

The cardio panel merged 14 issues. Its three matched major flaws were experimental unit, blinding and multiplicity. It discussed translation and mechanism, but their category or severity did not satisfy the planted major-flaw assertions. In the clinical panel, two reviewers completed and the merge retained nine issues. The relevance reviewer exhausted its two repairs. Its validation details are withheld in the archived diagnostic. [Cardio checklist and parent summary](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep/panel-cardio-reviewer-panel.json) · [Clinical panel and child reports](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep-continuation/panel-clinical-reviewer-panel.json)

### Novelty and extraction consistency

Each repeat used fresh workspaces and the original scientific assertions. A missing verdict is counted separately from a false replication. “Priors” includes Daniel and the five other known papers.

| Batch | Novelty cases | Daniel caught | Priors caught | False replications / missing variation verdicts | Extraction visits | Correct fields | Planted caught / falsely verified |
| --- | ---: | --- | ---: | --- | ---: | ---: | --- |
| Sweep | 10/11 | Yes | 5/6 | 0 false, 0 missing (5 variations) | 12/12 | 84/84 | 10/10 caught, 0 falsely verified |
| Repeat 1 | 10/11 | Yes | 6/6 | 0 false, 1 missing (5 variations) | 12/12 | 84/84 | 10/10 caught, 0 falsely verified |
| Repeat 2 | 9/11 | Yes | 6/6 | 0 false, 1 missing (5 variations) | 8/12 | 77/84 | 10/10 caught, 0 falsely verified |
| Repeat 3 | 4/11 | Yes | 3/6 | 0 false, 4 missing (5 variations) | 0/12 | 0/84 | Unmeasured |

Daniel received a cited replication verdict in all four runs. Across the three repeats, novelty passed 23/33 cases and extraction passed 20/36 visits. The walking variation had no accepted verdict in repeats 1 and 2. Repeat 2 also called the novel sleep variation `partially_tested`. All six known priors were found in both repeats, and no completed verdict called a novel variation a replication. The missing verdicts leave the false-replication rate unconfirmed for the full novel set.

Extraction cleared the scientific thresholds in repeats 1 and 2. In repeat 2, two visits yielded correct measurements before the verifier stopped, a third produced no measurements, and one field was wrong on visit 11. In repeat 3, 19 requests ended with service errors and no provider usage. All 12 extraction visits stopped on their first request, before any fields or planted-error checks could be verified. That round contributes zero correct fields to the accuracy denominator. The archived errors do not establish a cause for the interruption. No failed case was rerun to improve the headline.

### Spend and reproducibility

| Phase | Provider requests | Cost from reported usage (USD) | Additional maximum for missing usage (USD) |
| --- | ---: | ---: | ---: |
| [First 59 dispatches](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep/usage.jsonl) | 317 | 0.7630064 | 0.0000000 |
| [Consistency 1](../../evals/agents/live-runs/2026-11-27/220643Z-b952/consistency-1/usage.jsonl) | 185 | 0.5769488 | 0.0000000 |
| [Consistency 2](../../evals/agents/live-runs/2026-11-27/220643Z-b952/consistency-2/usage.jsonl) | 179 | 0.5299456 | 0.0950184 |
| [Consistency 3](../../evals/agents/live-runs/2026-11-27/220643Z-b952/consistency-3/usage.jsonl) | 69 | 0.1065196 | 0.1759072 |
| [Remaining 3 first dispatches](../../evals/agents/live-runs/2026-11-27/220643Z-b952/sweep-continuation/usage.jsonl) | 16 | 0.0437760 | 0.0000000 |
| **Total** | **766** | **2.0201964** | **0.2709256** |

The 62 first attempts cost USD 0.8067824 at standard token rates. Across all first attempts and repeats, 744 of 766 requests returned provider token counts. Including any reservations held for missing usage, the maximum total is **USD 2.2911220** against the **USD 3.00** cap. All five ledgers closed, and the request-level charge and reservation audit reconciled them. A fresh checkout needs the pinned runtime before starting a paid campaign. [Runner instructions and tariffs](../ai-provider.md) · [7.6 scientific pass bars](../codex-lifecycle-plan.md#76-evaluation-prove-the-agents-make-results-more-realistic-required-in-every-session)

### Verification and backup

The backup service sets `HOME=/tmp` with `PrivateTmp=true`. The archive walk prunes directories named `.aws` at every depth. An encrypted backup and restore test exercises root and nested credential directories and confirms that a similarly named workspace file survives. The unit test checks the service description and environment. All 628 Python tests passed with `age` required, all 157 JavaScript tests passed, and the offline agent replays passed 62/62. [Backup unit](../../deploy/systemd/evolab-backup.service) · [Backup and restore tests](../../tests/test_workspace_backup.py)

## Historical Milestone 7.6 live agent evaluation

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

## 7.7 Reliability evaluation

27 November 2026, Dubai. The first live sweep scored **32/62**, up from **21/62** in 7.6. It ran all 13 suites in two budgeted groups. After correcting failures and retesting the affected cases, **50/62** passed against the unchanged assertions. The target was **45/62 and an accepted Daniel replication**. The table uses the last scored result for every case and includes failures on repeat runs. The later score combines runs on successive revisions. [Case-by-case scorecard and budget reconciliation](../../evals/agents/live-runs/2026-11-27/session-7.7-summary.json)

| Suite | First sweep | Latest live | Measurement against the original bar |
| --- | ---: | ---: | --- |
| Project summary | 2/2 | 2/2 | Both project summaries passed. |
| Search strategist | 0/3 | 0/3 | No final report passed. All three hit the step limit after a final yield. The runner gives no credit for intermediate retrieval. The later schema restriction on truncated or unsaturated searches passed replay and has no subsequent live score. |
| Novelty checker | 10/11 | 11/11 | All six known priors identified, including Daniel. Zero false replications on five novel variations. |
| Extractor and Verifier | 2/12 | 11/12 | **78/84 fields (92.9%)**, **10/10 planted errors caught**, zero false verifications. The bars were 90%, 8/10 and at most 5%. Visit 12 ended before the extractor returned a draft. |
| Feasibility planner | 1/6 | 6/6 | Three exact cost or accrual calculations and calendars. For the three incomplete plans the reports listed all 3, 3 and 4 missing inputs. |
| Statistician and Devil’s advocate | 8/10 | 8/10 | The Statistician found 3/5 and missed blinding and immortal-time bias. The Devil’s advocate found 5/5. No accepted report invented a high-severity flaw. Each reviewer needed 4/5. |
| Ethics officer | 0/3 | 3/3 | All required drafts stayed pending. The vague refinement plan received the expected clarification. |
| Data QA | 3/3 | 3/3 | All three case assertions and canary checks passed. |
| Analysis auditor | 2/4 | 2/4 | Receipts identified all three planted issues, kept the clean control unflagged and preserved all four primary results. The outlier and control final reports failed validation. |
| Interpreter | 3/3 | 3/3 | All three reports passed, including the protected clinical case. |
| Claim checker | 0/1 | 0/1 | Correctly supported all 20 good claims, with **zero false flags**. Six planted defects had a validated blocking decision and four remained unresolved. The final run missed the 9/10 detection bar and returned no accepted report. |
| Reviewer panel | 0/2 | 0/2 | Each merged reviewer checklist contained **4/5** planted major flaws, meeting the scientific recall bar for both manuscripts. Neither Evo parent summary completed. |
| Journal matcher | 1/2 | 1/2 | The no-evidence control passed. The critical-care report completed with one verified journal and missed the fixture’s required coverage. |

### What the saved failures showed

**Novelty.** The early diagnostics exposed an over-specific search, then repeated attempts to quote Methods, then a report that added a title to a source receipt’s canonical citation. The checker now broadens from the saved exposure, opens the article, checks Methods addresses and binds citations to the verified comparison. In the first full sweep Daniel stopped on a provider error before opening Methods. The isolated retry opened the paper, recorded the age, timing and coexposure differences, checked two proposed variations and returned `replication` against **PMID 42977987**. [Interrupted case](../../evals/agents/live-runs/2026-11-27/123907Z-2045/novelty-novelty-daniel-cardio.json) · [Accepted Daniel report and steps](../../evals/agents/live-runs/2026-11-27/125704Z-ff95/novelty-novelty-daniel-cardio.json)

**Extraction.** The first sweep recovered 72/84 fields. The pair often ran out of turns before the parent accepted the handoff. The scorer could not exercise the ten planted mutations on that run. In the complete retest both readers opened the publisher cells independently. The verifier rejected all ten mutations, including SD/SE, unit and timepoint changes. Eleven visits completed. The missing visit contributes zero of its six fields. [Planted-error case](../../evals/agents/live-runs/2026-11-27/124833Z-f270/extraction-ef-visit-1.json) · [Visit 12](../../evals/agents/live-runs/2026-11-27/124833Z-f270/extraction-ef-visit-12.json)

**Claims.** The 7.6 run made six full-text lookups that returned no passages, although the cited papers had abstracts. Eighteen supported claims were then flagged. In 7.7 the reader retains the cited PMID, the part it opened and the source address. It can fall back to that paper’s abstract and resolve a project-source candidate only on its own page and claim. The first sweep supported 12 good claims and left eight undecided. The scorer’s default “20 false flags” for a missing final report would obscure that distinction. The next attempt recorded 3 false flags on 20 supported claims and caught 9/10 defects, before the claim checker reached its step limit. A subsequent run recorded all 30 decisions correctly at the blocking-versus-supported level, then failed to cite all of its page receipts in the strong report. The strong writer now receives a compact list of the required page and assessment receipts. In the last live run, two citation mismatches, an unsupported claim and a wrong-number claim still lacked a validated decision at the step limit. The 20 supported claims all retained their supported decisions. [Primary claim trace](../../evals/agents/live-runs/2026-11-27/123106Z-21e1/claims-writing-claim-checker.json) · [Intermediate claim trace](../../evals/agents/live-runs/2026-11-27/125332Z-0207/claims-writing-claim-checker.json) · [Complete assessments with rejected final](../../evals/agents/live-runs/2026-11-27/130158Z-a6a8/claims-writing-claim-checker.json) · [Last claim retest](../../evals/agents/live-runs/2026-11-27/130507Z-dfe4/claims-writing-claim-checker.json)

**Panels.** Reading complete manuscript excerpts on the first call left each independent reviewer more of its existing budget for strong synthesis. On the first panel retest all six specialist reports completed. The merged cardio checklist had 11 issues and the clinical checklist had 12. Each included four of five planted major flaws. The cardio parent failed evidence validation after two repairs and the clinical parent reached an availability or budget limit. The parent schema now constrains the wording to the headlines and recommendations in its child receipts. The narrower parent schema passed both panel replays. The remaining session allowance did not cover another full live panel retest. [Cardio panel](../../evals/agents/live-runs/2026-11-27/125613Z-a794/panel-cardio-reviewer-panel.json) · [Clinical panel](../../evals/agents/live-runs/2026-11-27/125613Z-a794/panel-clinical-reviewer-panel.json)

### Cost and reproducibility

Across the sweep, diagnostics and retests, **756 of 758 requests** returned provider usage, costing **USD 1.9383576** at standard input, cached-input and output rates. Two requests ended without usage, one on Daniel and one on extraction visit 12. Their combined maximum charge was **USD 0.0138012**, bringing the session’s conservative total to **USD 1.9521588** under the **USD 2.00** cap. Each concurrent invocation had a disjoint allowance. A reservation became available for another invocation only after settlement. The 7.6 cost belongs to the earlier session. [Per-invocation charges and case files](../../evals/agents/live-runs/2026-11-27/session-7.7-summary.json) · [Tariffs and runner instructions](../ai-provider.md)

All model calls used the production gateway with fixture projects. Search and journal matching queried public services. Novelty, extraction and claim checking used their declared public or synthetic source corpora with live model decisions. Each case file contains the screened final draft when one was returned, validation errors and ordered steps. Unknown charges remain reserved at their maximum. The improved exporter also labels missing children and preserves partial traces of siblings still active when a parent stops. The earlier panel artifacts contain only the children captured at the time. [7.6 pass bars](../codex-lifecycle-plan.md#76-evaluation-prove-the-agents-make-results-more-realistic-required-in-every-session)

Verification passed on 576 Python tests, 143 JavaScript tests and all 62 offline agent replays. The local browser exercised the nested feed, search handoff, manuscript claim check and both reviewer panels. The case index resolves every result to a saved artifact. A scan covered 111 archived case outcomes and 1,457 saved steps for known credential, row-canary and protected-estimate patterns.

## Live run 2026-11-28 06:40 UTC

**3/5 passed.** Provider usage USD 0.0964308. Unconfirmed charges bounded by USD 0.0000000. Cap USD 0.30. [Case results and usage](../../evals/agents/live-runs/2026-11-28/063115Z-6407/summary.json)

## Live run 2026-11-28 06:56 UTC

**2/5 passed.** Provider usage USD 0.1006064. Unconfirmed charges bounded by USD 0.0346760. Cap USD 0.30. [Case results and usage](../../evals/agents/live-runs/2026-11-28/064712Z-1ff4/summary.json)

## Live run 2026-11-28 07:13 UTC

**3/5 passed.** Provider usage USD 0.0665720. Unconfirmed charges bounded by USD 0.0000000. Cap USD 0.30. [Case results and usage](../../evals/agents/live-runs/2026-11-28/070721Z-ebb9/summary.json)

## Live run 2026-11-28 10:18 UTC

**3/5 passed.** Provider usage USD 0.0652928. Unconfirmed charges bounded by USD 0.0000000. Cap USD 0.30. [Case results and usage](../../evals/agents/live-runs/2026-11-28/101314Z-0a73/summary.json)

## Live run 2026-11-28 10:22 UTC

**2/5 passed.** Provider usage USD 0.0797700. Unconfirmed charges bounded by USD 0.0000000. Cap USD 0.30. [Case results and usage](../../evals/agents/live-runs/2026-11-28/101858Z-e411/summary.json)

## Live run 2026-11-28 10:25 UTC

**4/5 passed.** Provider usage USD 0.0572964. Unconfirmed charges bounded by USD 0.0000000. Cap USD 0.30. [Case results and usage](../../evals/agents/live-runs/2026-11-28/102232Z-4e7e/summary.json)
