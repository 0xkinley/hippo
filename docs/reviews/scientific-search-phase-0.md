# Scientific literature search audit and baseline

The first delivery establishes a reproducible baseline for Ask → Know and defines how to qualify a replacement. It uses existing Hippo retrieval code in a disposable evaluation workspace. The clinical, population, laboratory, and genomic reference sets are independent of Hippo's ranking, with the limitations below.

## Current architecture and verified failure modes

| Component | What the code does now | Consequence |
| --- | --- | --- |
| Research intent and protocol | Ask stores the researcher's structured fields and exact PubMed query together as a versioned review. The default query builder joins the supplied exposure, outcome, species, and population groups with `AND`. It preserves grouped alternatives entered by the researcher. | Long eligibility descriptions become mandatory retrieval terms. The outcome, intervention, and population can each contain incidental words that PubMed requires. Comparison and time-frame fields are omitted independently, but timing written within another field still enters retrieval. [Ask implementation](../../evolab/lifecycle.py#L135) · [Term conversion](../../evolab/search_concepts.py#L74) |
| Vocabulary and query compilation | The built-in conversion groups and cleans text. PubMed may apply Automatic Term Mapping to untagged terms. Search Strategist asks a language model for PubMed and Europe PMC query strings. | The built-in path does not plan controlled-vocabulary and free-text variants. The Strategist validates request shape, limits, and duplicates. It has no common structured compiler for database-specific syntax, so the same free-form generation can change operator scope or overconstrain a variant. [Strategist variants](../../evolab/agents/search_strategy.py#L85) · [E-utilities adapter](../../evolab/agents/literature.py#L89) · [PubMed query translation](https://pubmed.ncbi.nlm.nih.gov/help/) |
| Know retrieval | The normal Know job fetches the exact confirmed PubMed query with the API's default order. It saves a checkpoint for ESearch and batches of up to 100 EFetch records. Know also looks for trials with posted results in ClinicalTrials.gov and datasets in GEO and a bundled OpenML catalog. | Only PubMed feeds the default article search. The other sources answer different questions. Above PubMed's 9,999-result ceiling, the current review errors and asks the researcher to narrow the query. The baseline did not hit that ceiling. [Know job](../../evolab/know_job.py#L301) · [PubMed checkpoints and ceiling](../../evolab/pubmed_review.py#L148) |
| Strategist retrieval | The optional Strategist runs three to six variants. Each gets up to 100 PubMed Best Match IDs, 20 PubMed title previews, and 10 Europe PMC records. Each variant reports counts and limits. Its results enter Know through a researcher action. | The existing adapters and receipts are reusable. Extra pages and repeatable lexical coverage are absent from the normal path. A nonempty first search can still miss a key synonym or study. [Strategist yield](../../evolab/agents/search_strategy.py#L101) · [Europe PMC adapter](../../evolab/agents/literature.py#L118) · [Handoff](../../evolab/ui/evo.js#L266) |
| Candidate identity and ranking | The Strategist matches available PMID and PMCID aliases, counts overlap, then converts the pooled PMIDs to a sorted set. On import, new records are fetched by sorted ID and appended to the baseline snapshot. | Source positions and variant contributions do not survive as a reading order. Database duplication can be detected for some records. Linked records, report versions, and multiple publications from one study need distinct treatment. [Identity and yield](../../evolab/agents/search_strategy.py#L115) · [Import](../../evolab/agents/search_strategy.py#L349) · [Merge](../../evolab/pubmed_review.py#L127) |
| Stopping and coverage | Strategist uses new-record yield, overlap, uncovered meanings, and caps to guide further variants. The last variant's overlap acts as a saturation signal. Know treats a valid empty PubMed response as a completed snapshot and uses it again on resume. | A completed request and successful discovery have different meanings. A candidate overlap signal is insufficient to infer coverage. Same-version resume preserves reproducibility. A new search attempt needs explicit retry or versioning for empty, capped, or failed retrieval. [Yield limits](../../evolab/agents/search_strategy.py#L139) · [Know resume](../../evolab/know_job.py#L84) · [Snapshot reuse](../../evolab/know_job.py#L301) |
| Cache and provenance | Strategist caches public reads by provider arguments under the project, with a one-day default TTL. Know persists the original query, translation, timestamp, and records. The public review keeps decisions tied to record digests and the confirmed query. | Existing caches are appropriate for data reuse and recovery. A multi-strategy run also needs a plan and budget fingerprint, per-source receipts, candidate ranks, and explicit retry state. Keep rank/provenance metadata outside screening record digests. [Strategist cache](../../evolab/agents/literature.py#L34) · [Review record consistency](../../evolab/pubmed_review.py#L98) |
| Citation and semantic discovery | The repository has public abstract and full-text readers and a model reranking experiment outside Hippo. Know and Search Strategist do not use a live citation-graph frontier or independent vector corpus for this article search. | A full-text reader can verify a known result. Citation traversal and independent semantic search would widen discovery and need separate incremental-recall measurements. A reranker can only reorder records it receives. [Literature tools](../../evolab/agents/literature.py#L155) · [MedCPT paper](https://doi.org/10.1093/bioinformatics/btad651) |
| Privacy and evaluation | Egress allowlists endpoints and parameters, validates public search terms under a scoped context, and limits public metadata reads. The older agent evaluation scores known papers anywhere in the Strategist's candidate set and requires a completed report. | Extend the existing policy for any new endpoint. Keep the public terms and opaque record IDs as data. Treat search ranking, candidate acquisition, final agent report, and downstream screening as separate measurements. [Egress policy](../../evolab/egress.py#L49) · [Search scope](../../evolab/ai_gateway.py#L425) · [Existing agent evaluation](../../scripts/eval_search_strategy.py#L101) |

The search failure classes are query construction, vocabulary coverage, candidate depth and provider coverage, rank preservation, and completion reporting. The benchmark measures the first two in combination. It isolates the one-query sort effect. A production replay with expanded terminology and multiple sources will be needed to attribute gains to each remaining class.

## Benchmark and method

- The corpus has 48 distinct scientific questions and two deterministic zero controls. It covers 12 clinical or pharmacology questions, 12 population or prevention questions, six animal or cell/lab questions, and 18 NIST topics in molecular oncology and genomic medicine. Twelve population questions also have alternate wording and structured fields. See the [benchmark data](../../evals/literature/README.md).
- Reference labels come from published reviews/guidelines and checked original articles, or from NIST's pooled clinician judgments. One NIST topic has partial relevance labels and no definitely relevant label, so it remains in the corpus and is omitted from direct-reference recall. Eligibility in the manually curated sets is an annotation with a rationale. NIST labels are abstract relevance judgments and supply no eligibility verdict.
- The two public splits contain 22 development cases including two controls and 28 validation cases. They share no positive PMIDs. The entire NIST family is in validation. These public cases were visible during Phase 0. An independently blinded set remains outstanding.
- The live baseline calls the repository's Ask field compiler and Know's retrieval function with the original ESearch parameters. The compiler is given pre-structured fields reflecting what researchers could confirm. This holds intent extraction fixed and measures the actual production query compiler and ID retrieval, with the existing egress gate in an empty workspace. It excludes AI drafting, EFetch, screening, and later stages.
- A controlled comparison sends the same queries with PubMed's `sort=relevance` parameter. Candidate limits, source and scoring stay fixed. The exact provider count, translation, warnings, IDs in provider order, fixture hashes, statuses, latency, and per-reference ranks are in the run logs. No reference ID informs a query.
- Recall and reciprocal rank use known direct references. The pooled NIST nDCG gives unjudged results zero gain for that calculation and reports judgment coverage. It does not infer irrelevance. Output without a known direct reference is a proxy for poor first-screen coverage. A real precision estimate needs independent judgments of sampled top results.
- The current PubMed index is newer than the 2018 NIST corpus. NIST's historical, pooled judgments and the selective positive sets in other categories measure recovery of known references. Neither estimates exhaustive recall. Measured time covers ESearch identifier retrieval under the benchmark conditions.

## Alternatives and order of work

| Method | Evidence and recommendation |
| --- | --- |
| Exact search with PubMed Best Match | The matched comparison isolates ranking. Keep an exact-search control for researcher-supplied Boolean syntax. |
| Complementary free-text and controlled-vocabulary search | First candidate for the normal path. Use the confirmed question and fields, classify which concepts carry search intent, and compile broader and focused variants. Include precise timing, population, or outcome terms where they improve one variant. Test standard spelling, normalized terms, and trusted controlled vocabulary independently. Cochrane likewise distinguishes sensitive searching from screening. [Cochrane search guidance](https://www.cochrane.org/authors/handbooks-and-manuals/handbook/current/chapter-04) |
| PubMed plus Europe PMC | Reuse the existing adapters behind a small common result interface. Compare incremental retrieval against an equal-budget PubMed-only run. Keep per-source limits, failures, ranks, and alias mappings. Fuse ranked lists with deterministic ties and monitor duplicate votes from near-identical queries. |
| Citation discovery | Test related articles and references from a fixed number of top retrieved seeds under the same candidate and request budgets. Report unique eligible or relevant additions, including cases where citations did not help. |
| Independent semantic discovery | Evaluate against a separately versioned corpus after measuring lexical and citation coverage. Record the corpus date, sizes, model revision, storage/RAM, index build and update costs, and marginal recall before any adoption. |
| Cross-encoder reranking | A prior four-question same-pool pilot put 5 of 8 references in the first ten with MedCPT and 6 of 8 with rank fusion. It substantially improved particular ranks in a deeper pool. Keep it an optional comparison. |

The next implementation phase should build an isolated query planner and compiler around the existing protocol, ESearch, and Europe PMC code. Capture planned and executed queries, warnings, ranks, counts, and stopping status before considering a change to Know. Run separate comparisons for core query selection, vocabulary expansion, multiple variants, source coverage, and rank fusion. Use the same limits per comparison and report latency and candidate count alongside recall.

Once the lexical candidate approach qualifies on validation, test bounded paging and zero-result recovery with successful, empty, interrupted, capped, and partially unavailable providers. Reuse Know's checkpoint pattern and place rank and query provenance alongside the existing article records so screening and evidence use their current contracts. This scope excludes edits to matrix calculations, research opportunities, Frame, analysis, simulation, and writing.

### Semantic corpus feasibility

NCBI's example searches a one-million-article PubMed shard with 768-dimensional vectors and the matching MedCPT Query Encoder. At FP32, that is about 3.1 GB of raw vectors per million articles, before index overhead, metadata, or a temporary build copy. The README provides a shard example and compatible encoders. It leaves the corpus date range, update cadence, and checksums to be verified. Publication dates and coverage need a publisher manifest or a data-only audit of the PMID lists. Verify redistribution terms for article content separately from model licensing. A useful pilot would report embedding coverage by benchmark and publication year, incremental direct-reference recall at a fixed candidate depth, measured query latency, and an update plan. Phase 0 used the published documentation and downloaded no vectors or packages. [NCBI's retrieval example](https://github.com/ncbi/MedCPT#searching-pubmed-with-medcpt)

## Measured results

Both live runs completed 62 PubMed requests. This includes 48 original research questions, 12 paraphrases and two controls. Both controls returned zero. PubMed returned exactly the same candidate IDs per question under both sort orders. No request failed or hit the provider limit during these runs. The median original question returned zero candidates. Each question used one free public ESearch request, with no AI calls.

| Metric over original research questions | Current Know | PubMed Best Match only |
| --- | ---: | ---: |
| Returned no candidates | 31 / 48 | 31 / 48 |
| Had a known direct reference anywhere | 6 / 47 | 6 / 47 |
| Had a known direct reference in top 10 | 4 / 47 | 6 / 47 |
| Macro recall at 5 | 1.1% | 5.4% |
| Macro recall at 10 | 2.2% | 5.4% |
| Macro recall at 20 | 2.2% | 6.5% |
| Macro recall at 50 and at 100 | 6.5% | 6.5% |
| Macro recall across all returned candidates | 6.5% | 6.5% |
| Mean reciprocal rank | 0.036 | 0.082 |
| Pooled nDCG at 10 across NIST topics | 0.015 | 0.015 |
| Median ESearch latency | 1.03 s | 0.97 s |
| 95th-percentile ESearch latency | 1.23 s | 1.24 s |

The alternate wording changed whether results were empty on 5 of 12 pairs. The run logs distinguish reference papers absent from the candidate set and reference papers present at a lower rank. Sort alone put a known reference in the first ten on two more questions. The number of empty queries and total known papers recovered stayed fixed.

| Research category | Questions | Empty results | Questions with known direct reference in top 10, current → Best Match |
| --- | ---: | ---: | ---: |
| Clinical diagnostics | 4 | 3 | 0 → 0 |
| Clinical pharmacology | 3 | 2 | 0 → 1 |
| Clinical prevention | 4 | 2 | 1 → 1 |
| Retrospective clinical | 2 | 1 | 0 → 0 |
| Surgery | 3 | 3 | 0 → 0 |
| Epidemiology | 3 | 3 | 0 → 0 |
| Public health | 5 | 3 | 0 → 0 |
| Animal research | 4 | 0 | 1 → 2 |
| Cell and molecular lab | 2 | 1 | 0 → 0 |
| Genomic medicine | 8 | 5 | 0 → 0 |
| Molecular oncology | 10 | 8 | 2 → 2 |

Surgery and epidemiology had no retrieved papers. Genomic medicine has three nonempty results and no known direct reference in those results. These are small groups. Keep all of them in the next evaluation. [Per-question baseline](../../evals/literature/results/README.md) (`baseline-2026-11-29.json`) · [Matched rank comparison](../../evals/literature/results/README.md) (`best-match-2026-11-29.json`)

Verification passed 790 Python tests, 188 JavaScript tests, and all three existing Search Strategist replays. Four evaluator tests cover faithful rank capture, direct-reference scoring, distinguishing zero from a capped or failed request, and reporting paraphrases separately. The original regression replays exercise recorded provider responses. The new live benchmark compares the production compiler and PubMed ID retrieval using public data.

Retain the [hip-fracture regression](../../evals/literature/regressions/hip-fracture.json), the existing heart-failure and blood-pressure agent replays, and the suites for retrieval interruptions, versioned protocols and egress. Exact search is also a control for legacy results and explicitly supplied PubMed expressions. Use query and source logs informed by the [PRISMA-S checklist](https://doi.org/10.1186/s13643-020-01542-z).

## Independent qualification

A curator outside implementation should hold at least 20 new source-reviewed topic families and references outside the workspace. Select different review families and time periods, include difficult and routine queries across the same research domains, and keep related questions, paraphrases and reports of one study in a single split. Freeze the implementation revision and parameters, then give the evaluator the natural-language inputs. Test both the full researcher flow and the fixed-field comparison. Score the outputs after the run, without sending reference identifiers to the retrieval system. Independently adjudicate pooled first-page results and retain reasons for uncertain eligibility. Keep a held-out set for a single qualification run. Use a new set to qualify subsequent tuning.

Proposed thresholds set after baseline measurement and before tuning the replacement:

- Gain at least **10 percentage points in macro recall at 100** and **5 points at 10** versus the matched Best Match baseline on public validation and on the external holdout. Compute paired changes by topic and report uncertainty. Compare all systems under the same cap on candidates presented for ranking.
- Put a directly relevant reference in the top ten on at least **half of holdout questions** that have one. Report graded judgments of pooled first-page candidates alongside known-reference metrics. A category that loses more than 10 percentage points at either depth requires further investigation before release. List individual regressions, even when averages increase.
- Recover at least half of original baseline-empty reference questions by retrieving a known direct reference within 100. Both zero controls must still return zero. Capability tests must correctly distinguish zero, partial, capped, denied, failed, interrupted, and completed searches, including replay from checkpoints.
- Measure latency with the same providers and input set. For the initial interactive configuration, test a maximum of four strategy queries, 100 ranked candidates, and a ten-second 95th-percentile target for identifier discovery. Report any later trade-off if a larger budget is evaluated. The complete review queue can use its separately documented retrieval budget.
- Require a passing regression suite, unchanged researcher-confirmed eligibility, and preserved screening record identities. No dependency, hosted service, or model promotion is needed to test the lexical approach.
