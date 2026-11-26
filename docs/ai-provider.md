# AI provider settings

EvoLab starts with AI off. Set the chosen provider and its credentials in the server process environment. Keep secrets outside the repository and workspace. Chart records are processed in the browser. Clinical analysis and clinical manuscript generation use local calculations and templates.

| Setting | Value for hosting |
| --- | --- |
| `EVOLAB_AI_PROVIDER` | `off`, `openai` or `azure_openai` |
| `OPENAI_API_KEY` | An OpenAI project key, for the OpenAI provider |
| `EVOLAB_OPENAI_MODEL` | Defaults to `gpt-4.1-mini`. The model must support strict structured output. |
| `EVOLAB_AI_MODEL_FAST`, `EVOLAB_AI_MODEL_STRONG` | Model names (or Azure deployment names) for agent tiers. An unset tier uses the existing provider model. Use Responses models that support function tools and strict JSON output. |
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

## Usage in EvoLab

A researcher can open **What Evo shared with AI** on the project page. A sent entry identifies the feature, model, data classes, request size, tokens, estimated cost and request fingerprint. A refusal records only the rule and data classes. A private research question or draft can be included when the user requests a feature that needs it.

The gateway reserves a conservative maximum cost before contacting the provider, including during concurrent jobs. Provider usage reconciles the reservation. A timeout or missing usage can leave the larger estimate in the ledger. The app's cap covers requests made through this installation. Review deployment prices whenever you change the model or service tier.

Evo, Data QA, the Analysis auditor, Interpreter, Feasibility planner, Statistician, Ethics officer and Journal matcher use the fast tier. The pre-lock Devil’s advocate, Claim checker and each of the three manuscript reviewers use the strong tier. Each paper receives two independent screening passes. Disagreement requests a strong-tier adjudication under the same gateway limits. Forecast scoring runs locally on saved observations.

Each AI turn passes through the same gateway as the existing single-call features. The gateway supplies the agent’s registered function schemas and a checked transcript, sets `store: false`, and returns tool calls to EvoLab for local execution. The parent run and specialist share a spending limit in addition to the workspace and pilot limits. [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling)

In Write, the Claim checker reads claims from the selected saved draft, compares them with pinned analysis evidence and checks passages in cited papers. The methods, domain and relevance reviewers can inspect anchored draft excerpts and individual sections. Journal matching reads the manuscript’s article type and screened publication IDs through `journal_search_profile`. The matcher selects public MeSH terms from a verified PubMed anchor for `search_journal_studies`. A search sends only public terms, study filters and citation IDs to PubMed. Each suggested venue cites a comparable original study.

Journal-specific guidance in the matcher was checked against the publishers’ author instructions on 2026-11-26. Annals of Palliative Medicine specifies a 200–450 word structured abstract for Original Articles and lists STROBE for observational studies. The PLOS One entry records its word-count policy and distinguishes observational reporting standards from its encouragement to follow ARRIVE for animal studies. The JAMA entry covers main-text length for Original Investigations and STROBE for cohort and case-control studies. For other venues the matcher identifies the reporting guideline for the study design and labels the journal’s word limit unverified. [Annals of Palliative Medicine author guidelines](https://apm.amegroups.org/pages/view/guidelines-for-authors) · [PLOS One submission guidelines](https://journals.plos.org/plosone/s/submission-guidelines) · [JAMA instructions for authors](https://jamanetwork.com/journals/jama/pages/instructions-for-authors)

Run `python scripts/run_agent_evals.py` to replay all benchmarks offline. Use `--suite claims`, `--suite panel` or `--suite journals` for the writing benchmarks. The other suite names are `summary`, `search`, `novelty`, `extraction`, `feasibility`, `design`, `ethics`, `qa`, `audit` and `interpretation`. An explicit `--live` outside CI runs the configured provider with a default USD 2 total ceiling. [Evaluation runner](../scripts/run_agent_evals.py)

OpenAI requests explicitly select the standard service tier. The built-in rates for GPT-4.1 mini are $0.40 per million input tokens and $1.60 per million output tokens. Check model availability and rates before enabling the provider. [Model pricing](https://developers.openai.com/api/docs/models/gpt-4.1-mini) · [Responses service tiers](https://developers.openai.com/api/reference/resources/responses/methods/create)
