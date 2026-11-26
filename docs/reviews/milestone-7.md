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
