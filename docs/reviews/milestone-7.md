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
