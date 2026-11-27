# Milestone 7 review

## 7.1 · Evo and the project summariser

**Ask Evo** starts a background review. Evo chooses a tool, reads its result and decides what to do next. The project summariser is the first available specialist. The existing **Next step** card still runs on rules, and features such as abstract screening still make a single structured AI call. Imported data, calculations, design locks, manuscript acceptance and downloads retain their existing controls.

### Agents and replay results

| Agent | Goal and available tools | Runtime limits | Tier | Mean estimated cost in the two replays | Result |
| --- | --- | --- | --- | --- | --- |
| Evo | Coordinate a project review, cite findings and recommend a researcher action. Can read a project section, delegate to Project summariser and propose a review note. | 12 model turns, 30 tool calls, USD 0.60, 300 seconds across the entire run tree. Up to three independent calls at a time. | Fast | USD 0.000848 for its own turns. USD 0.001696 including the child. | Both reports cited the child and described the correct project. |
| Project summariser | Read the saved question or project section through `get_project` and return a finding with its receipt. | 12 turns, 30 tool calls, USD 0.25, 300 seconds, also subject to every remaining parent limit. | Fast | USD 0.000848 | Both summaries cited the saved project overview. |

These are fixture token counts priced at the default model tariff. The replay made four gateway calls per project and incurred no provider charge. The runner also offers an opt-in live evaluation outside CI with a default USD 2 total ceiling. Live provider quality, latency and billing have not been measured. [Evaluation cases](../../evals/agents/project-summary.json) · [Runner](../../scripts/run_agent_evals.py)

The cardio fixture asked about cardiac outcomes in mice. The clinical fixture asked about an admission marker and later intensive-care transfer. Each transcript includes the goal, parent and child IDs, model, public step notes, checked arguments, tool result digests and summaries, actual receipt contents, final reports, tokens, timings and estimated costs. [Full cardio replay](milestone-7/cardio-replay.json) · [Full clinical replay](milestone-7/clinical-replay.json)

### What the runtime enforces

- Every model turn goes through `ai_gateway` using stateless Responses function calling. The gateway applies data classes, identifier and canary checks, the existing spending caps, and reservations for the entire run tree. Only application-executed tools can contribute native function-call results to the next turn. Provider reasoning is discarded. [Gateway](../../evolab/ai_gateway.py) · [Runtime](../../evolab/agents/runtime.py)
- The registry declares each tool’s inputs, outputs, data classes, side effects and cost/latency hints. Read-only adapters cover project data, literature search and reads, quoted extraction, design comparison, power, forecasting and aggregate analysis. Only `propose` can write a research proposal. Each agent receives its own allowlist. The researcher’s separate **Apply** action adds a review note to the notebook. **Dismiss** records that decision. [Registry](../../evolab/agents/tools.py) · [Proposal decisions](../../evolab/agents/proposals.py)
- Europe PMC adds one explicit egress destination, `www.ebi.ac.uk`, for checked public search and open-access full-text GETs. External article identifiers must come from public search evidence or a reviewed project citation. Public retrieval caches are scoped to the project, bounded in memory and cleared on project or account deletion. The two agents available in this session have no literature-search tool. [Literature adapters](../../evolab/agents/literature.py) · [Egress rules](../../evolab/egress.py)
- Stage actions request reviews on Design entry, before lock, after a saved analysis and before export. The server validates the project and deduplicates repeat automatic triggers for the same state. A limited budget permits one specialist. Reopening a project shows its persisted activity. Stop takes effect at a boundary. An interrupted run keeps its evidence and offers a fresh, linked Retry. [Orchestrator](../../evolab/agents/evo.py)
- A malformed or unsupported final answer gets one repair attempt. Claims need receipts from the current run. Code checks quantities against those receipts, including inequality signs on protected values. Users can inspect the cited tool result. Unsupported work, timeouts and spending limits are labelled in the feed. [Traceability checks](../../evolab/agents/validation.py)

### Review findings and verification

| Review | Finding and change |
| --- | --- |
| Scientific integrity | A protected count or p-value band could be mistaken for an exact number. Validation now distinguishes bounds from exact estimates and checks the receipt attached to the specific claim. The clinical adapter revalidates the saved protected package and rejects tampering. [Runtime tests](../../tests/test_agent_runtime.py) · [Tool tests](../../tests/test_agent_tools.py) |
| Data protection and cost | An ordinary JSON object could resemble a previous function call. Only a runtime-created transcript record now gets that role. Inputs and tool results still go through the gateway. Custom tier models require their own tariff. Tests cover forbidden data classes, planted identifiers, prompt injection and child spending against the parent cap. [Gateway integration tests](../../tests/test_evo_agents.py) |
| Recovery and access | A crash between creating a run and indexing it could hide the Retry action. The run and its launch information are now saved together before scheduling. Signed HTTP tests interrupt scheduling, recover and retry, reject another account’s requests, and confirm that detailed agent costs are owner-only in both the feed and AI activity drawer. [Signed HTTP tests](../../tests/test_evo_agents.py) |
| Researcher controls | Proposal approval travels through a separate human endpoint. Applying it twice produces a single notebook entry. The feed displays the agent label, limitations, expandable receipts and a rule-based next action when AI is unavailable. [Dashboard tests](../../tests/test_agent_ui.cjs) |

All 432 Python tests and 133 JavaScript tests passed with replayed model responses. Coverage includes schema repair, invalid tool arguments, unknown tools, parallel calls, hard limits, stop/recovery, a malicious source that attempts to create a proposal, and registering a review before a manuscript download. Backup tests skipped locally with installation instructions when `age` was missing and failed as required with `EVOLAB_REQUIRE_AGE=1`. With `age` installed, encryption and checksum-verified restore passed.

The headless Chrome test creates a fresh synthetic project, starts Evo from the dashboard, expands Project summariser, opens its receipt and reloads the saved review. It checked all 78 browser requests and captured the feed in Paper at a 1060 px viewport and in Dark at 375 px. [Browser test](../../tests/browser/agent_feed.py) · [Desktop feed](milestone-7/agent-feed-desktop.png) · [Phone feed](milestone-7/agent-feed-phone.png)

The separate clinical regression passed browser-to-Python parity for 200 records, completed a 20,000-record run and checked its canaries across 143 captured requests and 21 request bodies. [Clinical browser test](../../tests/browser/clinical.py)

### Limits and owner checks

Receipt and number checks do not establish that a paraphrase preserved clinical meaning, units or causality. Neither agent can provide specialist novelty, feasibility, statistical, auditing or manuscript reviews in this session. Four registry entries for future cost-sheet, sensitivity-analysis and assumption-check tools remain unavailable until their corresponding sessions. A provider request already in flight can still be billed after Stop or timeout. EvoLab discards its late answer and keeps the cost reservation until settlement.

- [ ] Confirm the selected Responses deployments, their effective retention settings, tier prices and provider spending limits before enabling agents for real projects. [Provider configuration](../ai-provider.md)
- [ ] On a synthetic lab project and a synthetic clinical project, open **Ask Evo**, expand the child and its receipt, and compare the finding with the saved question. Try a note, inspect it before applying, then check the notebook.
- [ ] On staging, reload a running review, stop it, and check Retry after a service restart. Verify the free next step with AI disabled and confirm only the owner sees dollar amounts.

## 7.2 · Evidence agents

Evo can now review the search behind a confirmed question, check a proposed design against published Methods, commission two independent readings of reported measurements, and appraise study bias. Know keeps its existing screening queue. The researcher decides whether to send a search result to that queue and resolves outstanding eligibility decisions.

| Agent | Job and tools | Tier | Mean replay cost per run | Replay result |
| --- | --- | --- | ---: | --- |
| Search strategist | Read the confirmed question, run PubMed and Europe PMC variants with preprints, then measure new records and overlap. | Fast | USD 0.002536 | Recovered 3/3 cardio, 3/3 blood-pressure and 2/2 heart-failure core papers. |
| Novelty checker | Read the saved design or selected gap, search PubMed, Europe PMC and ClinicalTrials.gov, read candidate Methods, compare design fields and search suggested variations. | Fast | USD 0.003857 | Found Daniel and all five other published priors. Zero of five changed designs received a false positive in the frozen corpus. |
| Extractor | Read the planned outcomes and reopen included publications at stable section or table locations. Report each arm’s values, units and spread label. | Fast | USD 0.001080 | Matched 84/84 scored numeric fields across 12 visits from four publications. |
| Verifier | Reopen the cited public locations in a separate run. Transcribe the measurements using the original source labels, blind to the first reading. | Fast | USD 0.001080 | Caught 10/10 planted errors, including seven genuine values taken from the wrong cell. Zero of ten were falsely verified. |
| Quality appraiser | Read the included studies and their Methods, then check each domain judgement against its source quote. | Fast | USD 0.001632 per completed appraisal | Covered ten SYRCLE domains and three Newcastle–Ottawa domains. An inaccessible paper remained unassessed. |

Each specialist has a ceiling of 12 model turns, 30 tool calls, USD 0.25 and 300 seconds. The whole Evo run shares its 12-turn, 30-tool, USD 0.60 and 300-second ceilings with its children. Costs in the table use fixture token counts and the configured test tariff. The combined runner passed all 26 evidence cases and both summary regressions with recorded responses. [Per-case results](milestone-7/evidence-evals.md) · [Evaluation runner](../../scripts/run_agent_evals.py)

### What the examples establish

- **Cardio.** The locked four-arm demo reproduces the central comparison in Daniel et al. Evo classified it as a replication. The receipt shows how specific each source is: the design says adult, stress and week four, while the paper gives an age, a stress model and day 27. Both proposed variations have their own search receipts. “Novel” describes the designs within the retrieved corpus. [Full cardio transcript](milestone-7/cardio-novelty.json) · [Daniel et al.](https://pubmed.ncbi.nlm.nih.gov/42977987/) · [Six published references and comparison designs](../../evals/agents/novelty-corpus.json)
- **Clinical.** On the synthetic project about an admission marker and later intensive-care transfer, Evo delegated the confirmed search. The strategist reported overlap and limited adequacy, and a researcher sent the candidates to Know. Headless Chrome opened the yield receipt and reloaded the persisted run. All 80 captured browser requests stayed within the permitted local or browser URLs. [Full clinical transcript](milestone-7/clinical-search.json) · [Desktop feed](milestone-7/evidence-desktop.png) · [375 px feed](milestone-7/evidence-phone.png)
- **Screening.** Each reader sees the original record and criteria, with a different instruction. A strong-tier call adjudicates disagreements. If uncertainty remains, the researcher sees both the need for a decision and the source. Cohen’s kappa uses the original independent decisions and displays as undefined when chance agreement is one. The paired regression had one agreement in two records and κ = 0. [Screening and handoff tests](../../tests/test_search_strategy.py)
- **Measurements.** The gold set includes training and held-out EF transcriptions. Six visits lacked group size or dispersion and stayed ineligible for calculation. Verified comparable arm summaries can reach the virtual mouse and forecast-based power. The frozen DOX model keeps its researcher-transcribed training set. Know displays disputed readings with their source locations. The fixture passages reproduce the transcribed material, so the score measures agreement with this gold set. Prospective model accuracy on publisher layouts remains unmeasured. [Gold source fixtures](../../evals/agents/extraction-sources.json) · [Verification and downstream tests](../../tests/test_verified_extraction.py)
- **Risk of bias.** Know shows the assessed risk alongside the corresponding finding, the number assessed and each judgement’s quote. Missing information can leave a domain unclear. The model’s interpretation of the quote still requires researcher review. [Appraisal tests](../../tests/test_quality_appraisal.py) · [SYRCLE framework](https://link.springer.com/article/10.1186/1471-2288-14-43) · [Newcastle–Ottawa framework](https://ohri.ca/en/who-we-are/core-facilities-and-platforms/ottawa-methods-centre/newcastle-ottawa-scale)

### Verification and owner checks

All 457 Python tests and 134 JavaScript tests passed. The Python run required `age` and exercised the encrypted restore. Both the original summary journey and the new evidence-screening journey passed in Chrome.

Review found that a refused public query could reach the activity feed before its outbound check. The runtime now screens proposed search terms, public identifiers and their step note before saving the tool call. A signed regression planted protected values in another project under the same account and checked model requests, literature requests, saved files, activity and audit logs. The clinical Chrome regression also passed its browser-to-Python parity checks, its 20,000-record run and its network capture of 147 requests and 21 request bodies. [Signed boundary test](../../tests/test_evidence_boundaries.py) · [Clinical browser regression](../../tests/browser/clinical.py)

- [ ] Open the cardio comparison, inspect the Methods behind the replication verdict, and check the week-four/day-27 difference before deciding whether to change the study.
- [ ] Inspect the confirmed clinical search, its widening and its saturation note. Send candidates to Know, then make a decision on an unresolved record.
- [ ] Compare the two readings for a disputed unit or spread against the cited cell. Check that the value is absent from calculations.
- [ ] Verify the fast and strong deployments, prices, retention settings and pilot spending limits before any paid evaluation. [Provider settings](../ai-provider.md)

## 7.3 · Review a study before locking it

Both Design pages now include a project planning sheet and a pre-lock review. At Design entry, Evo requests novelty and feasibility checks for a confirmed question or a saved design. Before a new lock it requests the Devil’s advocate and Statistician. With a limited budget it prioritises the novelty check at entry and the pre-mortem at lock. A researcher can also request a specialist from Ask Evo or open the Ethics officer from either run kit. [Orchestration](../../evolab/agents/evo.py) · [Design lock](../../evolab/agents/design_gate.py)

| Agent | Goal and tools | Tier | Mean estimated USD per specialist replay | Replay result |
| --- | --- | --- | ---: | --- |
| Feasibility planner | Use `feasibility_inputs`, `cost_lookup` and `feasibility_calc` to check the calendar, staff, equipment, costs or cohort accrual against confirmed site facts. | Fast | 0.001628 | All three hand-calculated designs matched. Three incomplete variants asked for all ten withheld inputs. |
| Statistician | Inspect allocation, the primary question and analysis with `inspect_study_design`. Use `verified_design_power` for source-backed sensitivity and conditional 3Rs reductions. | Fast | 0.001296 | Found all five planted flaws with zero unexpected high-severity findings. Flagged the 184-mouse plan. |
| Devil’s advocate | Inspect the saved plan with `inspect_study_design`. Rank threats to inference and propose a fix, with the source field and its wording. | Strong | 0.000864 | Found all five planted flaws with zero unexpected high-severity findings. |
| Ethics officer | Use `ethics_checklist` to review ARRIVE or STROBE planning items, welfare and consent documentation. Use `propose` for missing wording. | Fast | 0.001884 | Both lab cases and the pending clinical protocol passed. They produced five, one and three pending drafts respectively. The second lab case also raised a question about vague wording. |

Each specialist has ceilings of 12 model turns, 30 tool calls, USD 0.25 and 300 seconds. It also shares Evo’s 12 turns, 30 tool calls, USD 0.60 and 300 seconds across the entire run tree. Estimates use fixture token counts and the test tariff, including for the strong deployment. No provider was billed. [Per-case results](milestone-7/design-evals.md) · [Replay runner](../../scripts/run_agent_evals.py)

### What the replays demonstrate

- **Feasibility.** The 32-mouse plan costs USD 4,340 and needs two scanner days per assessment date. The smaller parallel plan costs USD 338. The retrospective plan has 400 eligible charts in four years, including only 80 exposed charts. Filling both arms of 100 takes five years and abstracting the target takes 50 hours. The receipt shows the breakdown and assumptions. A change to the design calls for fresh confirmation of the planning sheet. [Hand calculations](../../evals/agents/feasibility.json) · [Rate sources and units](../feasibility-defaults.md)
- **Statistical review.** The paired readings for PMID 23516478 support 16, 8 and 5 animals per group at half, three quarters and the full observed contrast in the matched two-arm fixture. Disputing a source value removes the curve. The separate 184-mouse cardio demo highlights enrolment and reports insufficient comparable evidence for its four-arm contrast. [Verified power regression](../../tests/test_design_review_agents.py) · [Full cardio run](milestone-7/cardio-statistician.json) · [Desktop feed](milestone-7/design-cardio-1060.png)
- **Pre-mortem.** The planted flaws cover unblinded scoring, an independent test of repeated measures, cage-level allocation, immortal time and selection on the outcome. On the clinical demo the critic quoted the admission-lactate definition and asked how to handle changes in the laboratory reference range. This concern was moderate. A high-severity finding requires a corroborating local check. [Planted designs](../../evals/agents/design-flaws.json) · [Full clinical run](milestone-7/clinical-devils-advocate.json) · [Phone feed](milestone-7/design-clinical-375.png)
- **Human decisions.** The lock transaction checks the reviewed draft and requires a fixed or dismissed decision and a reason for each current high-severity issue. Edits trigger review of the new draft. If AI becomes unavailable or capped, existing design validations still work and outstanding high-severity issues remain visible for resolution. Interrupted reviews can be retried. The Ethics officer can suggest bracketed wording or ask for clarification. Adding a draft to the notebook leaves approval, consent, the locked protocol and the browser’s observed-data gate under researcher control. [Signed lock and account isolation tests](../../tests/test_design_gate.py) · [Ethics and canary tests](../../tests/test_ethics_officer.py)

### Review findings and limits

Review caught a false selection-bias alert on admission-based eligibility and a way to evade a known finding by editing a draft when AI was offline. The eligibility check now distinguishes baseline criteria from outcome-based selection. The lock preserves unresolved risks across an offline edit. The feasibility review also found that an undersized cage headcount or an accrual window longer than the protocol could yield an optimistic verdict. Both now produce questions, as does a missing workload for explicit dosing or stress procedures. The entry-review cache includes the sheet revision so updated hospital facts and local rates can get a fresh review.

The prices are illustrative rates from multiple institutions. Researchers must confirm local quantities, booking capacity and prices. Clinical chart capacity assumes the supplied admissions and exposure rates apply over the protocol period. The power tool needs a complete comparable contrast. The quantitative readers currently verify continuous measurements, so the Statistician cannot derive clinical risk-based power from unverified event counts. The design checks rely on recognisable language. More nuanced timing, clustering or bias can require a human reviewer. The Ethics officer reviews EvoLab’s planning checklist and local documentation status. Institutional approval and prospective model performance require separate verification.

### Verification

All 482 Python tests and 139 JavaScript tests passed. The Python suite required `age` and exercised encrypted backup and restore. All 47 agent replays passed, including the 19 session 7.3 cases. Each of the two design journeys opened a specialist receipt in Chrome, reloaded the persisted activity and checked desktop and 375 px layouts. The existing summary and search journeys also passed. The signed clinical Chrome regression completed the pre-lock review, browser-to-Python parity checks and 20,000-record run. It captured 151 browser requests and 23 HTTP bodies with no patient canary disclosure. [Browser design fixtures](../../tests/browser/design_demos.py) · [Signed clinical browser regression](../../tests/browser/clinical.py)

### Owner checks

- [ ] Open the four-arm design, inspect the animal-count receipt and the source requirements, and compare the scanner estimate with the local booking calendar.
- [ ] Change the clinical exposure fraction or usable years. Confirm the slower arm determines reachability and inspect the planning-sheet revision on the agent result.
- [ ] Start a lock on a blinded-assessment or immortal-time fixture. Inspect the quoted field, record a decision and reason, and reopen the locked version to check the record.
- [ ] Request an ethics review with consent pending. Add a wording draft to the notebook and verify the institutional decision and observed-data gate separately.
- [ ] Confirm fast and strong deployment names and their individual tariffs before a paid evaluation. [Provider configuration](../ai-provider.md)

## 7.4 · Review saved results and score frozen forecasts

Saving an analysis in Analyse starts the Analysis auditor and the Interpreter on that specific result. With a low budget, Evo prioritises the auditor. A researcher can request Data QA from **Check saved data quality** on Analyse. The launch and retry bind to a result in the requesting project’s current locked design. Saving and viewing results also work with AI off. Practice results carry their data label in the activity feed.

| Role | Goal and tools | Tier and limits | Mean estimated USD per replay | Verification |
| --- | --- | --- | ---: | --- |
| Data QA | Use `quality_summaries` to check allocation, dispersion and rounding, and `quality_reference_ranges` to compare observed arm means with matched literature. | Fast, read-only, two tool types | 0.001104 | All three replays passed. The observed case flagged cage, block and batch imbalance, identical SDs, repeated measurement profiles and digit preference. The clinical case preserved suppression. |
| Analysis auditor | Inspect `assumption_checks`, then use `alternative_analysis` for compatible independent calculations. Report the effect and decision comparison with a verdict and reasons. | Fast, read-only, one to three distinct sensitivities when supported | 0.001968 | The auditor flagged the planted outlier, unequal variances and logistic separation. It classified the balanced control as robust. All four saved primary results were byte-identical after audit. |
| Interpreter | Use `read_result_context` and `compare_result_literature` for the estimate, uncertainty, study limits and agreement with verified sources. Every finding cites its own receipt. | Fast, read-only, up to eight distinct published comparisons | 0.001200 | All three replays passed, covering a factorial interaction, an inconclusive cohort comparison and a protected outcome. Separate regressions cover matching sources and attempted overclaims. |
| Forecaster scoring | On observed lab save, calculate absolute error, interval coverage and direction for each eligible frozen forecast. Show workspace totals by outcome, scale and model on Simulate. | Deterministic Python, zero model calls | 0 | Six tests cover eligibility, duplicate or overlapping cohorts, concurrent saves, previous records, boundary values and the width used for future intervals. |

The three specialists each have ceilings of 12 model turns, 30 tool calls, USD 0.25 and 300 seconds. They share Evo’s tree ceilings of 12 turns, 30 tool calls, USD 0.60 and 300 seconds. Costs above use recorded token counts. The demo trees cost an estimated USD 0.003864 for cardio and USD 0.003248 for clinical. All provider traffic was replayed. [Per-case results](milestone-7/analysis-evals.md)

### Evidence from the two demos

- **Cardio.** In the four-arm practice study, the locked week-four interaction was −4.321 percentage points with a 95% confidence interval of −8.018 to −0.6239. Independent cell-means regression with robust uncertainty agreed on direction and the threshold decision. The activity labels that sensitivity as exploratory. The Interpreter explains the interaction and records that a verified published comparison for this contrast was unavailable. [Full cardio transcript](milestone-7/cardio-analysis.json) · [Nested desktop feed](milestone-7/analysis-cardio-1060.png)
- **Clinical.** The admission-lactate practice case saved a lower outcome proportion in the exposed group and the band p<0.05. The adjusted estimate was withheld. The auditor reported insufficient evidence for a compatible sensitivity, and the Interpreter preserved the released precision and the observational limit on causal inference. Both reviews start from the revalidated browser package. [Full clinical transcript](milestone-7/clinical-analysis.json) · [Nested phone feed](milestone-7/analysis-clinical-375.png)
- **Forecasts.** In the worked ejection-fraction fixture, the direct model covered one of two prospective observations. Its mean absolute error was 4.27775 percentage points and it got one direction right. The empirical 95th percentile of errors relative to original interval half-widths gave a future width multiplier of 7.199625. The conditional additive model covered its separate observation and retained a multiplier of one. [Formula and worked example](../forecast-calibration.md) · [Fixed inputs and expected scores](../../evals/agents/forecast-scores.json)

### Interpretation and disclosure limits

- QA compares ranges of **published group means**. Matching requires multiple independent publications, checked cohort metadata and compatible arms, endpoint, visit, exposure and units. In the range regression, an observed mean of 52.5% fell below the 55–70% range from two qualifying studies. Missing batch labels leave that comparison unassessed. Heaping, excess similarity or imbalance calls for checking acquisition and allocation with the researcher. [QA regressions](../../tests/test_data_qa.py)
- The auditor checks the saved method and estimand before choosing an alternative. A repeat-measures check needs the matching first-to-final contrast. Clinical packages with an estimable and fully released adjusted fit can carry a browser-computed indicator of agreement between robust and model-based uncertainty. Older packages may lack it. When disclosure or the available estimand precludes a compatible check, the auditor records the limit. A grouped hazard-stability screen needs adequately populated released intervals. [Audit regressions](../../tests/test_analysis_auditor.py)
- The Interpreter and Evo validate scientific sentences against their cited findings. Inconclusive comparisons retain their uncertainty, and an observational association cannot establish causation or a subgroup effect. A numerical mouse-literature match currently needs a comparable two-arm continuous contrast. Disputed readings, changed clinical matches and insufficient evidence prevent a claim of agreement. [Interpretation regressions](../../tests/test_interpreter.py)
- Forecast scores require a matching forecast registered before the researcher’s earliest collection timestamp. Practice, simulation and retrospective measurements are ineligible. Coverage is descriptive and can be unstable with few or correlated observations. Reopening a historical saved result is read-only. Saving the same eligible analysis again can score it once. [Save-path and isolation tests](../../tests/test_forecast_scores.py)

### Verification

All **506 Python tests**, **141 JavaScript tests** and **57 gateway replays** passed, including ten new specialist replays. The Python run required `age` and restored the encrypted backup. Both new browser demos opened the receipt drawer, verified desktop and phone layouts and reloaded the saved feed. The four existing feed journeys passed. The signed clinical Chrome regression verified all four post-save review trees, browser-to-Python parity, the 20,000-record workload and the capture of 166 requests and 23 HTTP bodies. Its scans found no patient canaries or protected exact effects in transport, logs or persisted workspace files. [Browser replay harness](../../tests/browser/agent_feed.py) · [Signed clinical journey](../../tests/browser/clinical.py)

### Owner checks

- [ ] Open an observed lab analysis with a recorded batch column. Run Data QA, inspect a flagged allocation or rounding pattern, and follow the source locator for a published range.
- [ ] Save the cardio practice analysis. Compare the auditor’s exploratory method and the locked estimate, then inspect the Interpreter’s statement of uncertainty.
- [ ] Save a protected chart result. Check the Auditor, Interpreter and parent receipts against the released direction and p-value band. Confirm the exact adjusted estimate is unavailable throughout the feed.
- [ ] Freeze a supported forecast before collecting observations. Save the matching observed analysis twice and check that Simulate counts the observation once. Compare the next interval with the documented width formula.

## 7.5 · Check manuscript claims and prepare for submission

Write now checks human and generated prose against the saved analysis, locked methods and cited literature. Each claim has a paragraph anchor, a label and a reason. Paper findings carry a quote and a source location. Accepting a section with an unsupported, contradicted or citation-mismatched claim requires an edit or a recorded dismissal. Partial support identifies what evidence is missing. The gate checks the current manuscript on the server, including when a flagged sentence has moved or the provider subsequently goes offline. Researcher-supplied Methods details carry their author-reported provenance.

**Before you submit** combines three parallel reviewers. The report groups duplicate concerns at the same anchor and retains each reviewer's words, severity and recommendation. The researcher can record a fix or rebuttal and download the report and responses as Markdown. After an edit, a previous review identifies the wording it assessed. A new review keeps earlier responses in the checklist's history. The journal shortlist links each venue to a comparable indexed study and displays article type, reporting guidance and sourced limits.

| Role | Work and tools | Tier | Mean replay cost (USD) | Replay result |
| --- | --- | --- | ---: | --- |
| Claim checker | Inspect each claim page with `inspect_manuscript_claims`, open cited abstracts or full-text sections with `open_claim_paper`, and verify labels and passages with `assess_manuscript_claims`. | Strong | 0.009120 | Caught all 10 planted errors and cleared all 20 supported claims in a human-written section. The benchmark uses constructed paper passages and a checked analysis. It requires at least 9 detections and at most 2 false flags. |
| Methods and statistics reviewer | Inspect the saved draft and selected paragraphs with `panel_read_draft` and `panel_read_section`. Check design, measurement and analysis. | Strong | 0.002400 | Identified methods flaws on both practice manuscripts. |
| Domain expert | Use the same two read tools to check interpretation in the research field. | Strong | 0.002400 | Identified unsupported interpretations and cited the affected passages. |
| Clinical or translational relevance reviewer | Use the same two read tools to check generalisation and claims about patient benefit. | Strong | 0.002400 | Both panels recovered all five planted major flaws. Six issue mentions merged into five anchored issues on each draft. |
| Journal matcher | Select a screened paper with `journal_search_profile` and find comparable original studies with `search_journal_studies`. | Fast | 0.002680 | Returned three distinct venues in the clinical case. The draft without screened evidence received an empty, explicitly limited shortlist. |

Each specialist has limits of 12 model turns, 30 tool calls, USD 0.25 and 300 seconds. An explicitly requested writing review has a shared limit of 36 turns, 80 tool calls, USD 0.60 and 300 seconds, with up to four specialists in parallel. The pre-export replay completed the Claim checker and all three reviewers. With USD 0.55 left in the daily budget it completed the Claim checker alone. A capped or unavailable provider preserves the draft workflow and any blocking findings already recorded. A malformed answer requires a retry. A completed three-reviewer tree used an estimated USD 0.008400. All costs here use fixture tokens and no provider was billed. [Per-case results](milestone-7/writing-evals.md) · [Combined export replay](../../tests/test_writing_export.py)

### Browser evidence

The cardio and clinical transcripts include the parent, all three children, step notes, checked arguments, evidence receipts, recommendations and usage. Chrome opened each reviewer's receipt, reloaded the saved report, recorded a rebuttal and checked that the downloaded checklist retained both that response and the pending issues. The desktop and phone captures show the nested activity feed. [Cardio transcript](milestone-7/cardio-panel.json) · [Clinical transcript](milestone-7/clinical-panel.json) · [Desktop screenshot](milestone-7/panel-cardio-1060.png) · [Phone screenshot](milestone-7/panel-clinical-375.png)

### Review findings and limits

- A generic Ask Evo request on Write could select a manuscript specialist. The dedicated writing actions now bind the signed draft, requested feature and optional section. A generic request cannot grant draft access. The parent receives the specialist headline, recommendation when present, and a reference to its evidence. Full passages remain in the specialist's receipts.
- Screening the isolated number missed written-out small counts and could confuse an allowed protocol threshold with a protected effect of equal value. Clinical numerical passages now require a match in context to regenerated, disclosure-controlled prose. Individual-record markers and ethics details are screened locally. The checker screens the containing paragraph before splitting it into claims. New numerical clinical phrasing may need review in the tab. Free-text identification is bounded by the screening rules.
- Screening only the latest lab upload missed identifiers after a different dataset became current. The draft review now checks identifiers for its pinned dataset as well. Older datasets without a usable identifier index have their prose withheld. Individual lab exclusion reasons also stay local.
- A stopped or capped run can contain a valid blocking assessment. The gate preserves that assessment across edits, outages and retries. A researcher can still review and dismiss the individual finding. A change to the manuscript keeps an earlier reviewer response attached to the original quote.
- The panel reads figure titles and outcome labels. Image interpretation and semantic deduplication across different anchors remain researcher tasks. Very long drafts or inaccessible papers can exhaust a check before coverage is complete. Write currently searches saved run histories when loading a draft. Performance with years of accumulated reviews has not been benchmarked.
- Journal matching uses up to four screened PubMed sources and their public indexing. A sparse search can yield fewer than three venues. Publisher-specific policy snapshots cover Annals of Palliative Medicine, JAMA and PLOS One. Other venues identify the study reporting guideline and label unverified limits. Acceptance probability and impact factor are outside the report. Live model quality, production latency and current publisher rules still need human verification. [Policy sources and retrieval date](../ai-provider.md)

### Verification

All 533 Python tests, 143 JavaScript tests and 62 gateway replay benchmarks passed, including the five writing benchmarks. Python ran with `EVOLAB_REQUIRE_AGE=1` and restored the encrypted backup. All ten Chrome journeys passed. The claim journey confirmed that the editor blocked acceptance, opened the source receipt and accepted the section after the researcher recorded a dismissal. The six earlier agent-feed journeys and both panel journeys also passed. The signed clinical browser regression checked browser-to-Python parity, the 20,000-record workload and disclosure across 177 requests and 23 bodies. It found no patient canaries or protected exact estimates in transport or persisted records. [Browser replay harness](../../tests/browser/agent_feed.py) · [Signed clinical regression](../../tests/browser/clinical.py)

### Owner checks

- [ ] In Write, save an unsupported claim and try to accept the section. Open the source receipt, edit the claim or dismiss it with a reason, then check the saved acceptance state.
- [ ] On both practice tracks, request the panel, open each reviewer's source, record a fix and a rebuttal, edit the manuscript and download the checklist. Verify the reviewed revision and retained response history.
- [ ] Check a protected clinical result and an individual lab exclusion. Inspect the specialist and parent receipts for the released aggregate, withheld wording and correct source.
- [ ] Request journal suggestions from a manuscript with screened papers. Open each comparable study and recheck the dated author instructions before submitting.

## 7.7 Reliability after the first live evaluation

A failed report now gets up to two repair attempts. Each attempt includes the screened draft and the errors from the schema, evidence checks and specialist validator, with field locations. When evidence is missing, the agent can reopen a source before writing again. Numeric claims can use any receipt cited in the report. Each finding still needs attribution, and a qualified bound cannot support an exact estimate. The new `count_records` tool deduplicates public papers or trials and checks that a counted subset belongs to the denominator.

Search, novelty, extraction, independent verification, claim checking and the three reviewer lenses gather evidence on the fast tier. The strong tier writes the final report with tools disabled. Source collection runs through the registered tools and the same budget, privacy and stop checks. A requested change to a study still requires a proposal and a human decision.

The earlier claim-checker run made six full-text lookups that returned no passages. The reader now falls back to the cited PMID’s abstract and retains which part it actually opened. A complete unqualified statement found verbatim in every cited paper can receive a code-verified supported decision. For a proposed decision about study methods, the checker can also match active and passive wording when the action, subject, timing and any named actor agree. Quantified or qualified claims, compound statements, endpoint identity and the researcher’s own results retain separate evidence checks. The strong writer receives a compact index of the checked pages and assessment receipts.

Each live invocation saves its case scores, screened final drafts, validation errors, ordered tool and model steps, and child runs under a dated directory. The usage ledger reconciles cached, uncached and output tokens and retains the maximum reservation when usage is unknown. The live evaluation review records the targets, case failures and total spend. [Live results](milestone-7-evals.md)

## 7.8 · Know extraction, rate limits and hosted account controls

### Know evidence

Know recognises study counts with comma, space and thin-space thousands separators, and counts followed by inclusion, enrolment or analysis language. For a failed extraction, the repair turn includes the screened rejected draft and the specific validation error. A proposed count that still fails its source check appears as **not verified**. A missing count appears as **not reported**. Both leave the other validated findings available. An unsupported finding or invalid passage reference still requires correction. [Extraction tests](../../tests/test_evidence.py) · [PubMed regression fixtures](../../tests/fixtures/know-sample-size-pubmed.json)

| Paper | Verified study population | Source distinction |
| --- | ---: | --- |
| Heiden et al. | 218 | The authors initially identified 485 patients. Only 218 met the inclusion criteria. [PMID 32694326](https://pubmed.ncbi.nlm.nih.gov/32694326/) |
| Warren et al. | 7,947 | The weight-bearing subgroup comprised 5,845 patients. [PMID 31134326](https://pubmed.ncbi.nlm.nih.gov/31134326/) |
| Kristensen et al. | 25,354 | The abstract uses a space inside the count and separately reports an age threshold and study years. [PMID 27591269](https://pubmed.ncbi.nlm.nih.gov/27591269/) |

When the abstract lacks a verified sample size, the researcher can select **Extract sample size from full text**. The action opens the current included paper through PubMed Central, saves the section and passage supporting each candidate, and keeps that evidence separate from the abstract extraction. Some papers lack accessible full text. Several populations, treatment arms or visits can have different counts, so choosing the cohort can require reading the methods. [Full-text route tests](../../tests/test_lifecycle.py) · [Evidence UI tests](../../tests/test_know_progress.cjs)

### Background AI work

Know and the agent activity feed show **Waiting for AI rate limit, continuing in N s** while a worker waits for the next slot. The same call resumes automatically. On wakeup the gateway checks the current data policy, spending limits and available slot again. Researchers can stop queued Know and agent runs. A shared wait across parallel specialists counts once toward their parent’s elapsed waiting time. Provider work remains subject to its timeout. The daily and monthly dollar caps still stop AI work and preserve completed evidence. [Know stop and resume tests](../../tests/test_know_job.py) · [Gateway tests](../../tests/test_ai_gateway.py) · [Agent runtime tests](../../tests/test_agent_runtime.py)

The role tables in sessions 7.1–7.5 document each specialist’s tools, limits, tier and replay cost. Fresh Chrome captures show the parent and all three manuscript reviewers on both practice tracks. Their transcripts include the steps, receipts and fixture usage. [Desktop feed](milestone-7/7.8-panel-cardio-1060.png) · [Phone feed](milestone-7/7.8-panel-clinical-375.png) · [Cardio transcript](milestone-7/7.8-cardio-panel.json) · [Clinical transcript](milestone-7/7.8-clinical-panel.json)

### Account and exports

The hosted dashboard includes **Sign out** in its navigation and footer. Both links use the same-origin Cloudflare Access logout endpoint. Local mode omits the links. Current pages, policy text, generated downloads and export metadata use **hippo**. The Python module, storage identifiers and protocol headers retain their existing names. Legacy screening decisions and de-identified CSVs remain readable. [Hosted and local UI tests](../../tests/test_http_monitoring.py) · [Export metadata tests](../../tests/test_run_kit_artifacts.py) · [CSV compatibility tests](../../tests/test_clinical_data.py)

### Verification

All 589 Python tests, 149 JavaScript tests and 62 recorded agent benchmarks passed. Python required `age` and restored an encrypted backup. Nine headless Chrome agent journeys passed, covering search, design, analysis, manuscript reviews and the activity feed. Model responses came from fixtures. A separate live PubMed GET retrieved all three complete abstracts. The parser accepted each study population and rejected the screened, subgroup and incidental numbers listed in the regression fixtures. CI uses attributed abstract excerpts and runs offline. [Chrome harness](../../tests/browser/agent_feed.py) · [Replay runner](../../scripts/run_agent_evals.py)

A tenth Chrome journey followed both hosted sign-out links to a local signed test edge. The local dashboard rendered neither link. The signed clinical journey also passed browser-to-Python parity and analysed 20,000 synthetic records. Its disclosure checks covered 235 requests and 23 request bodies. Signing out of a deployed Cloudflare Access session remains an owner check. [Signed browser regression](../../tests/browser/clinical.py)

### Owner checks

- [ ] Use a disposable account on the deployed pilot. Follow each sign-out link and check that reopening the dashboard requires signing in.
- [ ] Open the three papers in Know. Compare each saved cohort size with its source, then try full-text extraction on an included paper with a missing count.
- [ ] On a disposable project, run Know with a low positive minute limit. Watch the countdown, stop while queued, resume, and confirm that completed papers appear once.

### Researcher-facing AI attribution

Researcher pages and downloads use **Drafted by AI · check before relying** for generated drafts. The agent feed uses Evo and the specialist’s role. Project activity shows when a request occurred, its purpose, data classes, size and estimated cost. Its displayed refusal reason and classes remain content-free. The gateway keeps the provider, requested model, returned model and any separately reported version in the audit records. The signed owner usage page can show exact versions for earlier days when the original receipts are available. [Gateway and ownership tests](../../tests/test_ai_gateway.py) · [Signed feed and receipt tests](../../tests/test_evo_agents.py)

The privacy notice identifies the configured provider in one sentence. Write’s default declaration states whether the manuscript used **AI writing assistance in hippo**. Its disclosure details show the writing tools recorded for that draft revision, including historical edits. Researchers can add a journal’s required wording themselves. Manuscript and account exports preserve researcher-authored text. The numerical study bundle includes its replay code and omits the optional developer adapter for generating fresh hypotheses. The exported manifest hashes identify the files in that download. [Export tests](../../tests/test_export_attribution.py) · [UI identity scan](../../tests/test_ai_identity_ui.cjs)

All 605 Python tests, 151 JavaScript tests and 62 recorded agent evaluations passed. Ten Chrome journeys checked rendered pages, tooltips, activity and downloads. The signed clinical journey also passed browser-to-Python parity with 20,000 synthetic records. A fresh evidence bundle verified all 14 artifact hashes and reproduced both prediction sets. The command-line regression covers help, errors, reports and resuming an older signed study. [Browser checks](../../tests/browser/ai_identity.cjs) · [Command-line tests](../../tests/test_cli_attribution.py)
