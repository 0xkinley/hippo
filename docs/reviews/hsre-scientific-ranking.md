# HSRE scientific relevance ranking

The ranking experiment reuses the direct OpenAI planner's sealed search, covering 24 exposed original questions and four paraphrases. The original wording, planner and compiler hashes, four-query cap, exact queries, provider positions, fusion order, and every candidate ID are frozen. Ranking and relevance assessment receive no reference IDs or relevance judgments. Labels enter only after collection is sealed.

PubMed EFetch returned metadata for all 4,887 distinct candidates and abstracts for 4,664. The 49 metadata requests transferred 85.95 MB in 32.85 seconds across the complete batch. Titles, abstracts, journals, and publication dates agreed wherever the earlier delivered records could be compared. No ESearch ran during metadata collection. [Frozen metadata provenance](/Users/aliceho/Desktop/YTD/evals/literature/results/hsre-ranking-metadata-2026-11-29.json)

## Why known papers missed page one

The direct planner's original pages contained a known direct paper for 8 of 24 questions. A known paper was present somewhere in the frozen pool for 17. The other nine successful pools contained 17 known direct papers, all with abstracts available for this comparison.

- Four questions had every known direct paper outside the 32-paper legacy reranking window. Across all nine questions, 11 known direct papers were outside it.
- The other five questions had at least one known direct paper in the window. All six known direct papers inside the window scored zero on the legacy content-relevance calculation. In 40 of 50 scored comparisons where a displayed competitor still ranked ahead, the fusion-position prior supplied the largest advantage. Legacy content relevance supplied the largest advantage in the other 10.

Per-paper traces preserve the discovering queries, source ranks, fusion and legacy ranks, evidence availability, and score components. [Nine-question failure analysis](/Users/aliceho/Desktop/YTD/evals/literature/results/hsre-ranking-diagnostics-2026-11-29.json)

## Independent discovery diagnosis

The seven questions with no known direct paper in their frozen pools were excluded from ranking-failure attribution and counted in all end-to-end ranking denominators. A separate diagnostic reran only the seven already executed PubMed Best Match queries that were capped across four of those questions. It used PubMed's existing allowed depth parameter and did not add query formulations.

On those reruns, the top 100 contained zero nominated direct papers. At 500, two appeared for one question. At the deepest observed cutoff, four appeared across two questions. The first 100 changed order on all seven reruns, so this demonstrates a current provider-depth effect on two cases. The archived order below position 100 remains unknown. All ranking arms still use the original pools. [Separate depth experiment](/Users/aliceho/Desktop/YTD/evals/literature/results/hsre-discovery-depth-2026-11-29.json)

## Comparison design

The source-ranking control uses the best recorded original provider position, with route and frozen order breaking ties. Reciprocal Rank Fusion reproduces the archived candidate order. The metadata control runs the existing 32-paper implementation on the same hydrated records used by the other arms. BM25 uses the original research question against titles and abstracts with pool-local statistics. The staged priority combines the BM25 and fusion order.

Deterministic sweeps test depths 20, 50, 100, 200, and the full pool. The legacy comparison remains bounded by its unchanged internal 32-paper window. The masked OpenAI pointwise and listwise methods compare the same 20-paper fusion slate. Pointwise ordinal and numeric methods use the same judgments and stable ties. The staged method selects a separate 20-paper slate from the combined lexical and fusion priority. Overlapping pointwise judgments are reused. The original question and public title and abstract excerpts reach the model under anonymous paper aliases. No rank, provider score, identifiers, or reference label is supplied. The rubric separates direct, near-direct, related, background, off-topic, and uncertain relevance and does not use abstract-level relevance as eligibility.

## Measured ranking results

| Configuration | Known direct on delivered page | Surgery | MRR | nDCG@10, nominated grades | Median ranking |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original delivered baseline | 8/24 | 3/12 | 0.137 | 0.094 | — |
| PubMed source order | 5/24 | 3/12 | 0.113 | 0.069 | <0.001 s |
| Reciprocal Rank Fusion | 6/24 | 3/12 | 0.128 | 0.081 | <0.001 s |
| Original metadata reranker, 32 slots | 8/24 | 3/12 | 0.137 | 0.094 | 0.021 s |
| BM25, 50 slots | 6/24 | 3/12 | 0.111 | 0.061 | 0.085 s |
| BM25, full pool | 4/24 | 1/12 | 0.069 | 0.041 | 0.083 s |
| Fusion and BM25, 50 slots | 9/24 | 4/12 | 0.098 | 0.082 | 0.072 s |
| MedCPT Cross-Encoder, 50 slots | 10/24 | 4/12 | 0.252 | 0.175 | 4.74 s |
| OpenAI pointwise, ordinal | 8/24 | 4/12 | 0.253 | 0.157 | 23.64 s |
| OpenAI pointwise, numeric | 8/24 | 4/12 | 0.242 | 0.155 | 23.64 s |
| OpenAI listwise with fusion fallback | 8/24 | 4/12 | 0.292 | 0.171 | 1.64 s |
| Staged priority and OpenAI pointwise | 11/24 | 5/12 | 0.269 | 0.188 | 23.71 s |
| **Staged replay with numeric ties and fixed unassessed slots** | **12/24** | **5/12** | **0.328** | **0.224** | Same judged slate |

Every arm preserves full-pool known-direct coverage of 17/24. The staged replay promoted 21 known papers and demoted 11 across the full rankings. Nine known papers entered the first page and one left. Three of four paraphrase pairs had a first-page hit on both versions, up from two with the frozen baseline. The final staged replay still had no known direct first-page hit on either diagnostics question or either cell and molecular question. Its macro recall at 5, 10, 20, 50, and 100 was 21.9%, 22.9%, 24.3%, 29.2%, and 40.6%.

The model comparison logged 108 calls for an estimated $0.2009, comprising 80 shared pointwise batches and 28 listwise requests. Seventy-nine pointwise batches and 17 listwise requests were valid. The listwise policy fell back to the unchanged fusion order for nine of 24 originals. On the 15 successfully ranked originals, it found a known direct paper on seven pages, compared with five for fusion and six for the archived pages. Shared pointwise timing includes the union of both tested slates and excludes the experimental rate-admission queue. A separate eight-question, 16-call run of just the staged arm's 20-paper slate with concurrent batches took **8.95 seconds median**, with an estimated $0.0302 in inference. Its p95 was 27.24 seconds including admission and 11.04 seconds for the longest gateway call per case.

The 20-paper fusion prefix contained a known direct paper on just 9/24 questions. Prioritizing all frozen candidates with fusion and BM25 put at least one known direct paper inside the 20-paper scientific slate on 13/24. Numeric tie-breaking within each scientific category and keeping unassessed papers in their slots improved the staged result from 11 to 12 without further inference. One known cell and molecular paper still fell off the page after its excerpt omitted the queried compound, which the full archived abstract states. This motivates a controlled evidence-length comparison before release.

| Fusion window or reranking depth | Questions with a known direct paper available inside the window | BM25 first page | Cross-Encoder first page | Cross-Encoder median |
| --- | ---: | ---: | ---: | ---: |
| 20 | 9/24 | 6/24 | 7/24 | 1.92 s |
| 50 | 15/24 | 6/24 | 10/24 | 4.74 s |
| 100 | 15/24 | 6/24 | 9/24 | 8.44 s |
| 200 | 16/24 | 4/24 | 10/24 | 14.05 s |
| Full pool | 17/24 | 4/24 | 10/24 | 14.05 s |

The Cross-Encoder ran offline on CPU in the existing reviewed runtime using NCBI-aligned weights at the approved revision and strict weights-only loading. The seven verified assets totaled 438,933,088 bytes. It assessed 5,177 question–paper pairs with 447 batches at zero API inference cost. Peak measured RSS was approximately 1.38 GB, and the initial local load took 4.41 seconds. Depth-specific latency comes from the accumulated inference batches through each prefix and excludes model startup. Fusion of Cross-Encoder and BM25 peaked at 9/24. Independent MedCPT retrieval was outside this ranking comparison. [Official pinned NCBI Cross-Encoder revision](https://huggingface.co/ncbi/MedCPT-Cross-Encoder/tree/71caf65d4927987813984f54c284405a13fcca49)

The separate automated masked review graded 130 previously unjudged question–paper pairs as 35 direct, 24 near-direct, 21 related, 15 background, 27 off-topic, and eight uncertain. Among sampled papers on the staged replay's pages, three of 46 were rated off-topic, compared with 10 of 44 on the original pages. Graded nDCG@10 with the pooled automated labels rose from 0.166 to 0.305. No page had judgments on all ten papers, so full-page precision@10 is unresolved. The review was blinded to paper ID, source, and rank and used a separate OpenAI request. Qualified human adjudication remains open. [Full scored methods, per-domain results, and review receipts](/Users/aliceho/Desktop/YTD/evals/literature/results/hsre-scientific-ranking-2026-11-29.json)

## Isolated delivery and selection

The selected configuration keeps frozen direct discovery, uses fusion and BM25 to prioritize the whole pool, then assesses only the first 20 papers for scientific relevance. The early page remains visible. A separate ranked-page event gives the researcher a choice to view the new order. In the 28-form delivery replay, the candidate reproduced the selected page and retained the full pool. The two pages shared a median of 3.5 papers across the 24 originals, so automatically replacing the early page would cause substantial churn. [Experimental delivery implementation](/Users/aliceho/Desktop/YTD/evolab/hsre_ranked_delivery.py)

Observed frozen discovery had a first populated screen at 11.23 seconds median and completion at 13.55 seconds across the 24 originals. In the eight-question operational sample, cold metadata fetched 23 EFetch batches with zero failures and took 6.54 seconds median per question. Combining each case's archived discovery time with its new cold metadata and standalone assessment measurements projects a ranked page at 30.55 seconds median and 49.75 seconds p95. With the early page retained, a known directly relevant paper was available on one of the two pages for 13/24 originals. The 24-case replay estimated a median 12.41 seconds to the first known direct result among those 13, using observed times for early hits and projected times for late hits. The combined timings are projections from separately measured phases. No live rediscovery ran for this delivery evaluation.

Advance this staged policy as the isolated relevance candidate. The Cross-Encoder at depth 50 is a measured lower-latency, zero-inference-fee alternative. Before qualification, test evidence length on relation-sensitive questions and obtain independent qualified review. These exposed experiments provide development evidence. Production search, the evidence matrix, research opportunities, and Frame were untouched, and no fresh qualification holdout was opened.

Verification passed all 974 Python tests, including 100 focused HSRE tests. The frozen discovery files matched their earlier checksums. Nothing was staged or committed.

## Reproduce the comparison

The local archive includes the frozen discovery and metadata snapshots, all method and grading receipts, standalone and delivery timings, and their seals. It includes the Cross-Encoder preparation receipt. [Local reproducibility archive](/Users/aliceho/Desktop/YTD/evals/literature/results/hsre-ranking-replay-2026-11-29.tar.gz)

After unpacking to a new isolated directory, run:

```sh
python -m scripts.eval_hsre_ranking score --freeze freeze.json \
  --metadata metadata-root.json --deterministic deterministic.json \
  --scientific scientific.json --cross cross.json --review review.json --out score.json
python -m scripts.eval_hsre_ranking_delivery --freeze freeze.json \
  --metadata metadata-root.json --results score.json --method staged_replay --out delivery.json
```
