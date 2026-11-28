# AI provider settings

hippo starts with AI off. Set the chosen provider and its credentials in the server process environment. Keep secrets outside the repository and workspace. Chart records are processed in the browser. Clinical analysis and clinical manuscript generation use local calculations and templates.

| Setting | Value for hosting |
| --- | --- |
| `EVOLAB_AI_PROVIDER` | `off`, `openai` or `azure_openai` |
| `OPENAI_API_KEY` | An OpenAI project key, for the OpenAI provider |
| `EVOLAB_OPENAI_MODEL` | Defaults to `gpt-4.1-mini`. The model must support strict structured output. |
| `EVOLAB_AI_MODEL_FAST`, `EVOLAB_AI_MODEL_STRONG` | Model names (or Azure deployment names) for agent tiers. OpenAI defaults to the configured base model for fast turns and GPT-4.1 for strong turns. Azure defaults to the configured deployment. Use Responses models that support function tools and strict JSON output. |
| `EVOLAB_AI_FAST_INPUT_USD_PER_MILLION`, `EVOLAB_AI_FAST_OUTPUT_USD_PER_MILLION` and their `STRONG` equivalents | Set both rates for each distinct custom tier model. The gateway refuses dispatch if its tariff is missing. A tier using the base model can use the base rates. |
| `AZURE_OPENAI_ENDPOINT` | The HTTPS origin of the chosen Azure resource, such as `https://RESOURCE.openai.azure.com` |
| `AZURE_OPENAI_DEPLOYMENT`, `AZURE_OPENAI_API_KEY` | The deployment name and key from that Azure resource |
| `EVOLAB_AI_INPUT_USD_PER_MILLION`, `EVOLAB_AI_OUTPUT_USD_PER_MILLION` | Input and output prices in USD per million tokens. Configure both for Azure and custom models. Use the highest applicable rates for the configured deployment. |
| `EVOLAB_AI_DAILY_USD_PER_USER` | Defaults to $1 per account per UTC day |
| `EVOLAB_AI_MONTHLY_USD_TOTAL` | Defaults to $20 across all accounts per UTC calendar month |
| `EVOLAB_AI_CALLS_PER_MINUTE_PER_USER` | Defaults to 10 |
| `EVOLAB_OWNER_EMAILS` | Comma-separated Cloudflare Access account emails authorized to view usage. The usage report shows hashed identities. |

## OpenAI retention

Every Responses request sets `store: false`. Ask OpenAI for Zero Data Retention, confirm eligibility for the selected model and endpoint, and check the effective project setting under **Settings → Organization → Data controls** after approval. Standard abuse-monitoring retention is a separate account control. Set a provider-side monthly budget as an additional billing control. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

## Azure processing location

Select the resource region when creating the Azure resource. In Microsoft Foundry, choose a supported model and deployment type for the processing geography approved for the pilot. Global deployments can process requests across regions. Geography-based deployments can process across regions within their designated geography. Confirm the resulting processing boundary with the institution, then copy the endpoint and deployment name into the server environment. [Azure deployment types](https://learn.microsoft.com/en-us/azure/foundry/foundry-models/concepts/deployment-types) · [Azure Responses API and region availability](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses)

## Usage in hippo

A researcher can open **What Hippo shared with AI** on the project page to see the time, purpose, data classes and request size. A refusal records only the rule and data classes. A private research question or draft can be included when the user requests a feature that needs it.

Gateway receipts retain the configured provider, requested model, returned model identifier and any separately reported model version. Signed accounts listed in `EVOLAB_OWNER_EMAILS` can see these details under **Account and data controls → Owner AI usage**. The owner view includes per-run spend and token counts, daily and monthly totals and remaining funds. For older days it uses retained audit receipts. Missing historical counts are labelled unavailable. The privacy notice identifies the installation’s configured provider. Researchers who need a precise writing-tool citation can open **AI-use disclosure** in Write for the selected manuscript revision.

The gateway reserves a conservative maximum cost before contacting the provider, including during concurrent jobs. Provider usage reconciles the reservation. A timeout or missing usage can leave the larger estimate in the ledger. The app's cap covers requests made through this installation. Review deployment prices whenever you change the model or service tier.

Background AI jobs wait when the rolling minute, UTC day or UTC month is full. The dashboard shows when AI is expected to return. The worker can resume early if another reservation settles and releases enough capacity. It rechecks the data policy and available capacity before sending the pending request. A researcher can stop a Know or agent run during the wait. A request that exceeds the full allowance for a single window or the ceiling for its own review ends with the work already saved. Unset caps use the defaults above. A zero allowance, invalid configuration or unavailable provider requires operator action.

The usage ledger stays available during a pause. When an entire request and its workers are waiting for AI capacity, a backup can take a snapshot. Any active sibling or provider request keeps the backup lease. Workers reacquire it before continuing. A hosted account export or deletion returns a conflict while the account has an active or queued worker. A service restart interrupts queued work. Use Resume in Know to continue from the last saved assessment, or Retry for an interrupted agent review.

Search, novelty, extraction, independent verification, claim checking and the three manuscript reviewers collect evidence on the fast tier. The strong tier writes their final reports with tools disabled. Hippo also uses strong synthesis when summarising these specialists. Data QA, the Analysis auditor, Interpreter, Feasibility planner, Statistician, Ethics officer and Journal matcher use the fast tier. The pre-lock Devil’s advocate uses the strong tier. Each paper receives two independent screening passes. Disagreement requests a strong-tier adjudication under the same gateway limits. Forecast scoring runs locally on saved observations.

Each AI turn passes through the same gateway as the existing single-call features. The gateway supplies the agent’s registered function schemas and a checked transcript, sets `store: false`, and returns tool calls to hippo for local execution. The parent run and specialist share a spending limit in addition to the workspace and pilot limits. [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)

In Write, the Claim checker reads claims from the selected saved draft, compares them with pinned analysis evidence and checks passages in cited papers. The methods, domain and relevance reviewers can inspect anchored draft excerpts and individual sections. Journal matching reads the manuscript’s article type and screened publication IDs through `journal_search_profile`. The matcher selects public MeSH terms from a verified PubMed anchor for `search_journal_studies`. A search sends only public terms, study filters and citation IDs to PubMed. Each suggested venue cites a comparable original study.

Journal-specific guidance in the matcher was checked against the publishers’ author instructions on 2026-11-26. Annals of Palliative Medicine specifies a 200–450 word structured abstract for Original Articles and lists STROBE for observational studies. The PLOS One entry records its word-count policy and distinguishes observational reporting standards from its encouragement to follow ARRIVE for animal studies. The JAMA entry covers main-text length for Original Investigations and STROBE for cohort and case-control studies. For other venues the matcher identifies the reporting guideline for the study design and labels the journal’s word limit unverified. [Annals of Palliative Medicine author guidelines](https://apm.amegroups.org/pages/view/guidelines-for-authors) · [PLOS One submission guidelines](https://journals.plos.org/plosone/s/submission-guidelines) · [JAMA instructions for authors](https://jamanetwork.com/journals/jama/pages/instructions-for-authors)

Run `python scripts/run_agent_evals.py` to replay all benchmarks offline. Use `--suite claims`, `--suite panel` or `--suite journals` for the writing benchmarks. The Quality appraiser’s `--suite appraisal` checks source-linked risk-of-bias judgments with full text and with only a saved abstract and extraction. Both cases include a study without usable evidence. The other suite names are `summary`, `search`, `novelty`, `extraction`, `feasibility`, `design`, `ethics`, `qa`, `audit` and `interpretation`. An explicit `--live` outside CI evaluates the configured OpenAI benchmark models with a default USD 2 total ceiling. Each live invocation creates a dated directory under `evals/agents/live-runs/` with case diagnostics and a usage ledger. A later invocation has its own budget. [Evaluation runner](../scripts/run_agent_evals.py)

OpenAI requests explicitly select the standard service tier. The gateway reserves $0.40 per million input tokens and $1.60 per million output tokens for GPT-4.1 mini, and $2.00 and $8.00 respectively for GPT-4.1. The live evaluation meter reconciles cached input at $0.10 and $0.50 respectively. Check model availability and rates before enabling the provider. [GPT-4.1 mini pricing](https://developers.openai.com/api/docs/models/gpt-4.1-mini) · [GPT-4.1 pricing](https://developers.openai.com/api/docs/models/gpt-4.1) · [Responses service tiers](https://developers.openai.com/api/reference/resources/responses/methods/create)

In a fresh checkout, run `python scripts/fetch_pyodide.py` before a paid evaluation. Clinical manuscript fixtures read software versions from the pinned runtime when preparing their inputs. To check an existing installation offline, run `python scripts/fetch_pyodide.py --verify-only`.

For one full live sweep with a USD 3 ceiling, run `python scripts/run_agent_evals.py --live --budget 3`. All 64 cases share a single charge ledger. Each suite retains its USD 2 ceiling and each agent retains its own limits.

For a consistency evaluation, run `python scripts/run_agent_evals.py --live --consistency --budget 3` from the committed implementation. The first batch scores all 64 cases. Three subsequent batches each score the 11 novelty and 12 extraction cases in fresh workspaces. Each batch settles every outstanding reservation before the next can spend. The session ledger deducts provider-reported charges and the maximum possible charge for missing usage from the same ceiling. The campaign index records the tested Git commit and links each batch to its diagnostics.
