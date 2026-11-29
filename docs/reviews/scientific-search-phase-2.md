# Phase 2 federated and adaptive scientific search

This experiment tests Europe PMC and bounded query adaptation outside Know. It reuses all 62 frozen Phase 1 PubMed inputs and rankings, checks their fixture hashes, and scores each arm at the same 100 presented positions. The reference labels are used only after retrieval. Both advanced-query controls retain their original PubMed execution.

## Milestones and design

1. **Europe PMC pagination and identity.** Two complementary query variants can fetch up to two pages of ten results. The compiler keeps longer phrases and also searches for their content words across the record. The live requests enable the provider's synonym option. The benchmark reader permits the official HTTPS search endpoint, a specific checked public query, and bounded cursor parameters. It rejects redirects. The experiment caps concurrency at four workers with at least 0.4 seconds between request starts. It distinguishes valid zero results from a failed or interrupted page and retains ranks from successful pages. [Europe PMC REST API](https://europepmc.org/RestfulWebService)
2. **Paired provider comparison.** Score Europe PMC alone, the frozen PubMed results, and their union. Fuse the query rankings within each provider, then give each provider one reciprocal rank contribution. Merge records by authoritative published PMID when available. Preserve source rank, native IDs, DOI and PMCID metadata, and distinct preprints. Six unit tests covered identity and fusion. A replay reproduced every Phase 1 PubMed ranking and pool size.
3. **Adaptive query comparison.** When the initial receipts indicate few candidates, substantive translation warnings, overlapping ranked lists or truncation, the planner may propose two more PubMed queries. It reuses concepts in the original fields, shortens long descriptions, and tries another concept pairing. Supplemental PubMed requests can return 20 positions each. The planner leaves exact queries alone and skips recovery when the providers could not execute any query. It uses no model or reference labels.

An initial connectivity check produced valid Europe PMC pages and some slow or failed calls. The full comparison uses a fresh checkpoint directory, an eight-second socket timeout, and retries transient HTTP errors once. After the full first pass, one recovery pass retries failed pages and reuses successful ones from the same checkpoints. The held-out benchmark proposed in Phase 0 remains separate from this public evaluation. Baseline reference labels are PubMed IDs. A Europe PMC item without a PMID can contribute to the displayed ranking while remaining unjudged by this reference set.

## Europe PMC results

The first live pass obtained a second page for 47 Europe PMC query executions across the 48 original research questions. Twenty-two executions failed before their first page, and six failed on a later page. The recovery pass brought first-page failures down to eight and later-page failures to four. It also completed all Europe PMC requests in surgery, retrospective clinical research, and public health. There were 62 successful second pages after retry on the original questions.

- Europe PMC added one directly relevant reference absent from the entire Phase 1 PubMed candidate pool. It came from one of the ten weak-category questions. This measures incremental discovery on these queries and budgets.
- PubMed alone put a direct reference in the top ten on 16 questions. Static fusion did so on 14 questions in the first pass and 13 after retries. Fusion put a direct reference in the top 100 on 26 questions, compared with PubMed's 25.
- Europe PMC used 226 logical page requests across the 62 inputs, including recovery. Its per-question 95th-percentile total measured retrieval time was 35.28 seconds for the original research questions. The comparable PubMed measurement from Phase 1 was 6.14 seconds. This is timing from the tested network and budgets.
- When round-robin allocation gives each arm a common maximum of 100 raw positions from saved lists, static fusion achieves 28.93% macro recall at 100 versus 27.44% for PubMed alone. This is a replay of the stored result lists, with no new requests or latency measurement.

## Adaptive results

The controller ran 87 supplemental PubMed queries across the 62 inputs. On the 48 original questions it added 63 queries across 32 questions. All requests completed. The adaptive lists contributed seven direct references across six original questions that were absent from both static source pools. Two of those new references came from the weak categories.

| Weak category | Questions | Phase 1 hit in top 100 | Static federation after retry | Federation with adaptation |
| --- | ---: | ---: | ---: | ---: |
| Surgery | 3 | 0 | 0 | 0 |
| Retrospective clinical | 2 | 0 | 0 | 1 |
| Public health | 5 | 0 | 1 | 2 |
| Combined | 10 | 0 | 1 | 3 |

One public-health question also recovered a direct reference in the top ten. All three surgery questions remained without a known direct reference in the candidate pool. Public-health and retrospective improvements come from a small set and should be verified on independently selected subjects. Two exact-query controls stayed empty and made no additional requests.

The combined method put a direct reference in the top ten on the same number of questions as Phase 1, with higher macro recall at ten. It increased macro recall at 100 from 29.40% to 38.09% on the original questions. At 100 common raw positions, the approximate replay comparison was 27.44% versus 36.38%. The combined serial-path estimate, formed from the archived PubMed duration and the measured per-question Europe PMC, retry, and adaptive durations, had a 44.12-second 95th percentile. This is a workload measure across separate stages.

## PubMed-only control and comparison

The control reran the adaptive decision using only the Phase 1 PubMed receipts. It selected the same ordered queries on 58 of 62 inputs. It reused 87 exact matching PubMed replies, made five new requests at the same 20-position limit, and fused only PubMed lists. The control's timing measures additional live work. An end-to-end latency comparison for this arm remains outstanding.

| Method | Questions with a direct reference in the top 10 | Questions with a direct reference in the top 100 | Macro recall at 10 | Macro recall at 100 |
| --- | ---: | ---: | ---: | ---: |
| Phase 1 PubMed | 16 / 47 | 25 / 47 | 15.70% | 29.40% |
| Europe PMC alone, after retry | 1 / 47 | 2 / 47 | 1.06% | 3.19% |
| PubMed and Europe PMC, after retry | 13 / 47 | 26 / 47 | 15.17% | 30.65% |
| PubMed and Europe PMC with adaptation | 16 / 47 | 31 / 47 | 19.42% | 38.09% |
| PubMed with adaptation | 20 / 47 | 32 / 47 | 21.02% | 40.04% |

The PubMed-only control recovered eight direct references across seven originals outside the full Phase 1 candidate pools, and it recovered the same three weak-category questions as the adaptive federation. In public validation, it put a known direct reference in the first ten on 14 of 27 questions with direct labels, up from 10 for Phase 1. Under a common maximum of 100 raw positions, it retained 38.08% macro recall at 100. The Europe PMC federation with adaptation was 36.38% under that cap. [Per-question results, receipts, and replays](../../evals/literature/results/README.md) (`phase2-2026-11-29.json`)

PubMed with bounded adaptation is the stronger candidate for the next independent qualification. Europe PMC added one known direct reference under the tested static budget. Preserving PubMed's first ten positions in an offline replay restored the static federation's original top-ten coverage. Together with the observed latency and transport failures, this supports evaluating Europe PMC as optional supplemental discovery. The public labels and pre-structured benchmark inputs leave blind qualification and end-to-end question interpretation open. Surgery remains unresolved.

Verification passed 836 Python tests, 188 JavaScript tests, and all three existing Search Strategist replays. Four paired benchmark stages preserved the original fixtures, Phase 1 rankings, and exact-query controls. The evidence matrix, research opportunities, and Frame are outside the experiment.
