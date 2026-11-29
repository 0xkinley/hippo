# Phase 1 scientific literature retrieval

The candidate search stays outside Know. The experiment uses the standalone evaluator and the existing PubMed egress checks. The search contract accepts a question, confirmed research fields, and an optional exact PubMed query. The benchmark passes only these inputs to the planner. Reference judgments are used after retrieval.

## What the experiment builds

- The query planner creates complementary concept combinations in a Boolean tree. PubMed searches combine untagged terms that use Automatic Term Mapping with a title and abstract variant. The planner retains meaningful scientific names, respects explicit alternatives, and treats procedural wording and some protocol restrictions as optional search constraints. It also produces an alternate string for Europe PMC. Live federation is a later comparison.
- The PubMed adapter requests Best Match and records the translated query, warnings, provider count, original ranked IDs, and any truncation or error. Search checkpoints retain completed strategies so an interruption can resume without requesting them again. A manually supplied exact PubMed expression runs verbatim.
- Reciprocal rank fusion uses each paper's positions in distinct result lists. Identical lists supply one vote. The experiment retains the full union and evaluates 100 presented positions in both arms. The ranking applies to discovery. Eligibility and evidence processing are outside this experiment.

## Evaluation method

Both arms use live PubMed ESearch. The comparator runs Ask's current query with Best Match. The candidate runs its query portfolio under the same 100-position evaluation cutoff, with up to 100 provider results per strategy. It therefore has a larger retrieval request and raw candidate budget. The paired ablations use the same receipts to compare the core query, concatenation, round-robin interleaving, and rank fusion. The evaluator records logical requests and elapsed identifier-retrieval time. Metadata fetch, screening, and the rest of the research workflow are excluded.

The public benchmark contains 48 research questions, two exact-query controls, and 12 paraphrases. Per-case judgments cover known references. A paper lacking a label may still be relevant. The held-out qualification defined in Phase 0 requires an external curator. Public validation results measure how the prototype performs on this benchmark.

Run the comparison from the repository root with a fresh checkpoint directory for cold timings.

```sh
checkpoint_dir=$(mktemp -d /tmp/hippo-search-phase1.XXXXXX)
python3 scripts/eval_literature_phase1.py evals/literature/*.json \
  --out /tmp/hippo-search-phase1.json --checkpoints "$checkpoint_dir"
```

Using the same directory again resumes completed PubMed requests. In that run, elapsed times and request counts reflect only work performed during the resume.

[Phase 0 benchmark and thresholds](scientific-search-phase-0.md) · [PubMed Automatic Term Mapping](https://pubmed.ncbi.nlm.nih.gov/help/#automatic-term-mapping)

## Full live results

The paired run completed all 62 inputs on 29 November 2026. Both exact-query controls returned zero. Every requested strategy finished successfully. PubMed limited at least one strategy on 23 of 48 original research questions. In those cases, all returned IDs are available and the run records partial coverage. PubMed's translation warnings remain attached to individual queries. The offline replay corrected a classification error that conflated those warnings with failed retrieval. The replay verified identical queries, returned IDs, ranking, and recall scores before preserving the original request counts and timings. [Per-question results and query receipts](../../evals/literature/results/README.md) (`phase1-2026-11-29.json`)

| Metric | Exact query with Best Match | Phase 1 with rank fusion |
| --- | ---: | ---: |
| Empty original research questions | 31 / 48 | 9 / 48 |
| Questions with a known direct reference in the first ten | 6 / 47 | 16 / 47 |
| Macro known-reference recall at 10 | 5.39% | 15.70% |
| Macro known-reference recall at 100 | 6.45% | 29.40% |
| Mean reciprocal rank | 0.082 | 0.165 |
| Pooled NIST nDCG at 10 | 0.015 | 0.112 |
| Median number of ranked candidates | 0 | 72.5 |
| Median identifier-retrieval latency | 1.37 s | 5.16 s |
| 95th-percentile identifier-retrieval latency | 1.54 s | 6.14 s |
| Logical PubMed requests for 48 original research questions | 48 | 156 |

Paired gains were 10.31 percentage points at 10 (topic bootstrap 95% interval 3.60–18.50) and 22.95 points at 100 (13.83–32.79). Recall at 100 improved in seven of 11 categories. Surgery, retrospective clinical, and public-health questions still surfaced no known direct reference in the first 100. One molecular-oncology question lost its first-ten match even though oncology improved overall. The benchmark judges known references and measures no general precision rate for unjudged papers.

Of 30 baseline-empty original questions with direct-reference labels, 12 recovered one within the first 100. The split counts were 2 of 10 in development and 10 of 20 in public validation. All 12 paraphrases returned at least one candidate, up from five, and their reference ranks are recorded separately.

### What drove the gain

| Candidate approach using the same retrieved results | Recall at 10 | Recall at 100 |
| --- | ---: | ---: |
| Core query alone | 16.16% | 28.28% |
| Append later query results to the core list | 16.16% | 30.41% |
| Take one result per query in turn | 17.02% | 29.27% |
| Reciprocal rank fusion | 15.70% | 29.40% |
| Rank fusion re-scored with at most 100 raw result slots shared among queries | 15.70% | 27.44% |

The final row truncates the saved lists to equal shares of 100 slots, assigning any remainder to earlier strategies. It isolates candidate depth using the existing replies. A live request with shorter lists could have different latency. Recall still improved under this constraint. The main gain came from the reformulated core query. Round-robin ordering achieved higher macro recall at 10 than rank fusion, with the same total of 24 known direct references in the first ten across all topics.

### Qualification decision

Public validation recall at 100 rose from **1.97% to 23.40%**, exceeding the proposed ten-point gain. Recall at 10 rose from **1.97% to 6.96%**, a **4.99-point gain** against the five-point target. The 10 of 20 validation recoveries met the half-of-empty target on that split. The 12 of 30 overall recoveries fell short. No category lost more than ten points on either macro recall measure. The ten-second latency and four-query budgets held.

The prototype is ready for a further isolated search comparison. Prioritize the questions that still recover no known direct reference, including public health and clinically specific topics, and compare ranking under a fixed request and candidate budget. Production qualification requires a blind holdout and a full natural-language-to-screen test. This experiment starts from supplied structured fields. The production evidence matrix, research opportunities, and Frame were outside the change.

Verification includes nine planner tests, eight retrieval tests, and three evaluator integration tests. The full regression run passed 810 Python and 188 JavaScript tests, and the three existing Search Strategist replays passed.
