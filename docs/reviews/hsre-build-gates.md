# HSRE search build and qualification

This build keeps generated interpretation, lexical planning, discovery adapters, ranking and qualification inside the isolated literature search path. The evidence matrix, research opportunities, Frame and existing application entry points are outside the experiment. The previous compiler comparison and its fixed starting graphs remain reproducible. [Controlled compiler comparison](hsre-graph-compilers.md)

## Acceptance evidence

| Gate | Evidence required |
| --- | --- |
| Scientific graph contract | Schema and semantic checks pass and reviewed surgery questions preserve distinct roles and attached constraints. |
| Automated graph generation | The actual generator runs on a separate annotated sample. Record graph acceptance, comparator and outcome separation, relations, constraints, uncertain claims, and elapsed time. |
| Scientific query compiler | Paired comparison uses identical validated concepts. Publish the result and an explicit relevance decision. Test the grounded lexical planner as a separate intervention. |
| PubMed retrieval | Cold independent execution records emptiness, known-reference recovery, first-screen relevance, candidate volume and query receipts. |
| Europe PMC discovery | Record overlap, unique references added and provider outcomes separately from total result counts. |
| Citation discovery | Seed expansion uses actual retrieved identifiers. Record completed paths, new references and seed and edge provenance. |
| MedCPT dense retrieval | Same-corpus lexical, independent dense and hybrid scores use a pinned model and fixed corpus, with reference availability stated. |
| Adaptive retrieval | Recovery decisions use provider signals, respect the configured discovery limit and preserve a trace. |
| Ranking | Same-pool comparison measures the initial source fusion and final metadata ordering without dropping candidates. |
| Integrated HSRE | A frozen search-only candidate runs on a fresh, independently authored question set and produces calibrated results for both accuracy and cold request-to-result performance. |

For a fresh retrieval qualification, known first-page hits on at least half the original questions and half the surgery questions are the standing relevance thresholds. The candidate has four PubMed discovery slots. Metadata or optional-source requests are counted separately. The release decision also depends on independent relevance review and how the input questions were generated and judged. The observed latency stays separate from relevance.

## Grounded planner and integrated retrieval on reviewed graphs

The same 12 reviewed graphs went through a grounded planner, adaptive PubMed wave, optional Europe PMC and backward citation discovery, source-balanced fusion and the existing first-page ranker. Graph construction was excluded from this controlled comparison. The planner preserves named concepts under scope uncertainty, unwraps generic prose, and can record provenance for equivalent vocabulary supplied by a separate resolver. It does not add a diagnosis or invent a missing comparator. [Grounded lexical planner](../../evolab/hsre_term_routes.py) · [Integrated search-only path](../../evolab/hsre_discovery.py)

| Review-set measure | Result |
| --- | ---: |
| Topics with a known direct paper in the first ten | 2 / 12 |
| Topics with a known direct paper in the first 100 | 4 / 12 |
| Topics with a known direct paper anywhere | 5 / 12 |
| Surgery with a known direct paper in the first ten / anywhere | 2 / 8 · 3 / 8 |
| PubMed searches, total | 45 |
| Early hydrated page p50 / p95 | 4.80 / 6.61 s |
| Full completion p50 / p95 | 24.24 / 68.57 s |

The three earlier compiler arms had no known direct references on these graphs. The new comparison used supplemental sources and a different ranking pipeline. The PubMed source alone contributed five known direct references across four topics. Backward citation expansion contributed one new direct reference and 176 new candidate occurrences beyond PubMed. Europe PMC contributed 37 new candidate occurrences and no new known direct reference. All 12 early pages hydrated. The initial two PubMed queries supported the early page. Adaptive search used three queries on three topics and four on nine. It recorded capped, sparse, phrase-translation or sufficient results as the reason for the second wave. The final reranking changed positions but left first-ten known-reference coverage at two topics on this set. [Scored results and receipts](../../evals/literature/results/README.md) (`hsre-reviewed-pipeline-2026-11-29.json`)

## Automatic graph fallback

The rule profile emitted structurally valid graphs for all 22 interpretation forms and marked all as incomplete. Against the separate judgments it recovered 21 of 97 entities, 20 of 99 roles and five of 57 relationships. It separated three of nine surgery comparators. The build uses the existing governed model-output boundary for structured extraction and accepts a locally injected transport. Generated concepts, values and units must have supporting text. The validated model graph requires a distinct accuracy and timing check. [Graph generation](../../evolab/hsre_graph_generation.py) · [Independent interpretation judgments](hsre-question-representation.md)

The cached, hash-verified Qwen3-4B GGUF ran offline with Metal on a fixed six-family slice of the same interpretation benchmark, including four surgical prompts. All six generations were rejected before retrieval. Three failed exact grounding, two failed graph integrity and one failed the structured-output check. Median attempt time was 38.32 seconds and the maximum was 40.59 seconds. The generator guard worked. This model configuration failed the automatic graph gate. The frozen fresh qualification uses the deterministic rule profile. [Sealed local-model measurements](../../evals/literature/results/README.md) (`hsre-automatic-graph-2026-11-29.json`)

## Fresh question-to-result qualification

The search architecture froze at 15:05 Dubai time before two independent curators chose eight surgery and eight general question families. Their runtime question files had only question text, case ID and domain. Separate reference files contained 49 direct labels with zero positive PMID overlap with the earlier fixtures. The surgery and general runs were sealed separately before scoring. This qualifies the engineering setup with automated curation. Qualified independent human review remains open. [Frozen fixtures and masked review](../../evals/literature/hsre-fresh-qualification/)

| Fresh holdout measure | Result |
| --- | ---: |
| Known direct paper on delivered final first page | 2 / 16 overall · 1 / 8 surgery |
| Known direct paper anywhere in the candidate pool | 2 / 16 overall · 1 / 8 surgery |
| Hydrated early pages | 13 / 16 overall · 7 / 8 surgery |
| Cold hydrated early page p50 / p95 | 4.85 / 5.94 s |
| Cold completion p50 / p95, including optional sources | 32.54 / 94.06 s |
| PubMed strategy requests | 37 total · at most 4 per question |
| Metadata and optional-source requests | 26 metadata · 14 Europe PMC · 13 citation |

All 16 rule graphs were marked incomplete. Two led to abstention before the provider calls. One returned a true empty search and 13 returned candidates. No PubMed search attempt failed. The annotation gate and the standing retrieval gates of 8 of 16 overall and 4 of 8 surgery first-page hits were missed. At this sample size, p95 is the slowest observed original question. Early latency uses only positively hydrated screens.

PubMed supplied three distinct known direct papers across two questions. Citation expansion supplied two additional known direct papers in one question already covered by PubMed, with 180 candidate occurrences outside the PubMed pools. Europe PMC added no new candidate occurrence on this run, with 12 complete calls and two failures. The reranker preserved the two known first-page hits present before reranking. Four sampled surgery interpretations yielded three sound and one misread judgments. Among 11 masked titles and abstracts, none was judged direct, two were related, eight were off-topic and one was uncertain. The review was automated and the sample is small. [Sealed scored receipts and delivered-page checks](../../evals/literature/results/README.md) (`hsre-fresh-qualification-2026-11-29.json`)

## Independent MedCPT and hybrid retrieval

The independent diagnostic used the publisher-distributed BEIR NFCorpus, with 3,633 fixed documents and 323 test queries. Corpus selection did not depend on PubMed results or Hippo's known reference IDs. The three arms used the same documents, a maximum retrieval depth of 100, and the same reference judgments. All 12,334 positive query-document pairs were in the corpus. The official query and article encoder weights passed the pinned SHA-256 checks. The approved runtime and assets, including binary wheels, used 997.7 MB of transfer and stayed in a temporary directory. Index and query retrieval ran offline on CPU. The scorer opened relevance judgments after retrieval was sealed. [Dense diagnostic](../../scripts/eval_hsre_dense.py) · [NCBI MedCPT](https://github.com/ncbi/MedCPT) · [Original NFCorpus](https://www.cl.uni-heidelberg.de/statnlpgroup/nfcorpus/)

| Same-corpus method | nDCG@10 | Recall@100 | Warm CPU p95 |
| --- | ---: | ---: | ---: |
| SQLite FTS5 BM25 | 0.3223 | 0.2493 | 3.45 ms |
| MedCPT exact inner product | 0.3655 | 0.3488 | 34.19 ms |
| BM25 plus MedCPT with reciprocal-rank fusion | 0.3678 | 0.3440 | 36.29 ms |

The dense arm found 362 positive top-ten query–document pairs absent from the BM25 first ten. BM25 found 237 absent from the dense first ten. The hybrid first ten added 224 such pairs relative to BM25. Encoding the index took 221.25 seconds. The query phase's peak resident memory was about 742 MB. Warm query-stage measurements exclude first model load, metadata delivery, and networking. NFCorpus tests nutrition-focused scientific retrieval. Surgical coverage and dense integration into the live PubMed candidate require an independent clinical corpus and a controlled adapter. [Sealed NFCorpus results](../../evals/literature/results/README.md) (`hsre-medcpt-nfcorpus-2026-11-29.json`)

## Gate status

| Gate | Status |
| --- | --- |
| Scientific graph contract | Complete for the isolated v0.1 contract and reviewed fixtures. |
| Automated graph generation | Implemented and measured. The verified cached model yielded zero accepted graphs and the fallback missed semantic criteria. Open for qualification. |
| Scientific query compiler | Paired comparison complete. Typed term mapping improved coverage. The grounded revision improved direct-paper recovery on the fixed reviewed graphs. |
| PubMed retrieval | Integrated and tested cold. The fresh production relevance threshold was missed. |
| Europe PMC discovery | Incremental test complete. No additional known direct paper in either current integrated run. |
| Citation discovery | Integrated and tested. It added one direct paper on the reviewed graphs and two fresh direct papers on a question already covered by PubMed. |
| MedCPT dense retrieval | Independent dense and hybrid comparison complete on NFCorpus. Surgery and integration qualification remain open. |
| Adaptive retrieval | Integrated in isolation, with recorded adaptive reasons and all fresh attempts within four PubMed searches. |
| Ranking | Integrated and tested with a same-pool comparison. Fresh first-page known-reference hits stayed at two after reranking. |
| Integrated HSRE | Search-only prototype and fresh qualification run complete. It missed the end-to-end release gate. |

Before production wiring, the interpretation result should be bound to the original question even with a custom interpreter, and a dense adapter needs a locality or data-policy boundary. Both paths were outside the frozen rule benchmark. A qualified external reviewer still needs to verify a representative sample of references, new results and interpretation judgments. No application routing, evidence matrix, research opportunities or Frame files changed in this build.

Verification passed 918 Python tests, 188 JavaScript tests and all three existing Search Strategist replays. The frozen source hashes and fixture digests were checked again after the runs. The Git index and HEAD were unchanged.
