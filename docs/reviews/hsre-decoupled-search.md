# HSRE decoupled search development evaluation

The experiment uses 24 previously exposed original questions and four existing paraphrases. The originals cover surgery, diagnostics, therapies, epidemiology, public health, animal research, and cell and molecular research. Only question wording enters the search arms. Collection seals provider observations before the scorer opens the reference judgments. The fixtures nominate direct papers. Masked automated assessment samples additional delivered papers and labels them separately.

## Controlled comparison

The four arms are the existing lexical search, existing atomic graph-first HSRE, direct OpenAI planning with lexical fallback, and the same direct plans with optional graph assistance. The PubMed arms use Best Match, up to 100 candidates per query, at most four distinct discovery requests, and the existing metadata ranking algorithm. The atomic control supplies graph-derived ranking features. The three question-first configurations use rule-derived features from the original wording. Europe PMC and citation expansion were off during this comparison.

In the graph-assisted arm, independent search can deliver a page while interpretation proceeds. A verified graph can replace one later query within the same budget. The paired run reuses the exact direct plan and replays its measured inference delay alongside a new graph request and live database calls. That controls the plan and makes graph-assisted latency a paired replay estimate. Per-case provider responses can vary across live requests.

The evaluation distinguishes the first populated screen, the final delivered first ten, and the entire ranked candidate pool. Time to first relevant paper is measured among cases with an observed hit, with the associated denominator. All-attempt completion latency includes abstentions. The masked judgments use public titles and abstracts and are automated. Qualified clinical or scientific review is required before release.

| Configuration | Populated pages | Known direct on first screen | Known direct on final page | Known direct anywhere | Surgery final page |
| --- | ---: | ---: | ---: | ---: | ---: |
| Existing lexical | 9/24 | 0/24 | 0/24 | 0/24 | 0/12 |
| Existing graph-first | 2/24 | 1/24 | 1/24 | 1/24 | 0/12 |
| Direct OpenAI planner | 24/24 | **8/24** | 8/24 | 17/24 | 3/12 |
| Direct planner with optional graph | 24/24 | 7/24 | **9/24** | 17/24 | 3/12 |

| Domain | Originals | Direct final page / pool | Optional graph final page / pool |
| --- | ---: | ---: | ---: |
| Surgery | 12 | 3 / 6 | 3 / 6 |
| Diagnostics | 2 | 0 / 2 | 0 / 1 |
| Therapies | 2 | 1 / 2 | 1 / 2 |
| Epidemiology | 2 | 1 / 1 | 1 / 2 |
| Public health | 2 | 1 / 2 | 1 / 2 |
| Animal | 2 | 1 / 2 | 2 / 2 |
| Cell and molecular | 2 | 1 / 2 | 1 / 2 |

| Configuration | Recall@10 | Recall@50 | Recall@100 | MRR | PubMed search / metadata calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| Existing lexical | 0.0% | 0.0% | 0.0% | 0.000 | 86 / 11 |
| Existing graph-first | 2.8% | 2.8% | 2.8% | 0.014 | 8 / 4 |
| Direct OpenAI planner | 12.5% | 31.2% | 38.5% | 0.137 | 86 / 44 |
| Direct planner with optional graph | 12.8% | 30.6% | 39.9% | 0.152 | 86 / 42 |

| Configuration | First populated p50 / p95 | First known direct p50 / p95 | Completion p50 / p95 |
| --- | ---: | ---: | ---: |
| Existing lexical | 6.56 / 15.72 s, n=9 | — | 5.04 / 8.31 s |
| Existing graph-first | 8.81 / 9.24 s, n=2 | 9.24 / 9.24 s, n=1 | 7.72 / 14.26 s |
| Direct OpenAI planner | 11.23 / 15.19 s, n=24 | 11.32 / 15.79 s, n=8 | 13.55 / 17.50 s |
| Direct planner with optional graph | 11.08 / 13.85 s, n=24 | 11.82 / 16.18 s, n=9 | 13.72 / 19.08 s |

The initial direct implementation fell back on all 28 forms. A live trace showed the model returned viable concept groups and query strategies, but a display-only reformulation exceeded its schema length. The corrected planner validates the response shape and applies query limits while compiling individual routes. It used direct plans on 27 of 28 forms, with one lexical fallback after all four proposed strategies failed compilation. No result from the failed implementation went into the final comparison.

The corrected direct arm found 32 distinct known direct papers in its 24 original-question pools. Seven questions had no known direct paper anywhere in the pool. Five had one within the reranking shortlist and below page one after ranking. Four had one beyond the shortlist. The direct arm had a first-page hit on both forms of two of four paraphrase pairs. It found a known direct paper in both diagnostic pools, but neither diagnostic page contained one.

The graph replaced a query on nine of the 24 originals while holding the actual query count equal on every pair. The extra final-page hit came from an animal research question. At full-pool depth, a diagnostics question lost its hit when a graph route replaced a direct query. An epidemiology question gained a hit on a repeat where no graph route ran, illustrating variation across live PubMed responses. The original-question OpenAI usage estimate was $0.0201 for direct planning and $0.0287 additional for the graph calls. The controlled graph-first arm used $0.0297.

The masked review judged 70 previously ungraded question–paper pairs across 14 questions from a balanced domain sample. It labeled 23 direct, 29 related, 14 off-topic, and four uncertain. The sampled final pages contained 17 automated direct judgments in the direct arm and 12 in the assisted arm, with overlapping papers across arms. With either a known or a sampled automated direct hit, both arms delivered an observed relevant paper for 15 of 24 questions. The median times were 11.07 seconds for direct and 10.00 seconds for assisted under the paired timing protocol. Selection was limited to up to five papers per reviewed question. These counts supplement the nominated-reference metrics. [Complete scored search, provider receipts, and masked judgments](../../evals/literature/results/README.md) (`hsre-decoupled-search-2026-11-29.json`)

## Graph construction and resilience

The original OpenAI contract rejected 19 of 22 public interpretation forms in the diagnostic replay. Ten failed grounding and nine failed structural validation. Eight structural errors referenced an unavailable entity. Seven of those put a frame identifier in an entity field. The traces record the actual rejected drafts and exact errors on the public fixtures.

With identical new model drafts, deterministic component validation preserved an admissible graph in 21 of 22 forms after three narrow local repairs, compared with 3 of 22 under atomic validation. Eight of nine surgery forms had admissible partial graphs. No form fully matched the scientific judgments. The improved partial graphs correctly separated 6 of 11 annotated comparisons, captured 50 of 97 entities and 35 of 99 roles, and matched none of the 20 temporal or six numeric attachments. Valid components can contribute to discovery, with unresolved criteria preserved separately. [Public graph diagnostics](../../evals/literature/results/README.md) (`hsre-graph-diagnostics-2026-11-29`) · [Same-draft repair replay](../../evals/literature/results/README.md) (`hsre-component-replay-2026-11-29.json`)

Offline failure injection covered graph rejection, graph timeout, invalid expansion, partial interpretation, unavailable OpenAI, malformed plans, and provider failure. It checked that unaffected routes can still deliver candidates, that unresolved criteria remain available, and that fallback or graph expansion respects the shared PubMed cap. [Resilience and planner tests](../../tests/test_hsre_independent_discovery.py) · [Component tests](../../tests/test_hsre_graph_components.py)

## Independent MedCPT

The offline trial compared BM25, MedCPT using original wording, a concise reformulation, and validated graph concepts, plus a lexical–dense hybrid. It used a fixed, previously reviewed NFCorpus index selected independently of these searches. The exposed evaluation covers 24 originals and four paraphrases. The graph query arm covers the 12 originals with reviewed graphs. The index contained **zero of 70 nominated direct references** with verifiable PubMed identities, including zero of 28 surgery references. A masked automated sample of 21 mixed-domain query–paper pairs found zero direct, nine related, and 12 off-topic. [Independent MedCPT results and receipts](../../evals/literature/results/README.md) (`hsre-independent-dense-2026-11-29.json`)

| Official 323-question nutrition split | Positive first pages | nDCG@10 | Recall@100 |
| --- | ---: | ---: | ---: |
| BM25 | 225 | 0.3223 | 0.2493 |
| MedCPT, original wording | 235 | 0.3655 | 0.3488 |
| MedCPT, compact wording | 233 | 0.3653 | 0.3483 |
| BM25 and MedCPT fusion | 237 | 0.3678 | 0.3440 |

The original wording dense arm delivered 148 positively judged query–paper pairs absent from BM25's top 100. The offline campaign used 714 local query encodes, 25.9 seconds of wall time, and 814 MB peak memory. In a single process-cold probe, the dense and hybrid methods produced a page in 2.55–2.71 seconds. The clinical blocker is an independently selected, representative title and abstract corpus with canonical identifiers and enough relevant articles to evaluate retrieval. This experiment used the already reviewed assets and incurred no downloads or API fees. The MedCPT cross-encoder stayed disabled.

In an offline comparison at common fusion depth, adding this MedCPT corpus moved direct planning from 6/24 to 4/24 first-ten hits, and graph-assisted planning from 7/24 to 4/24. Both kept their 17/24 full-pool coverage. Each fusion added 2,400 dense candidate occurrences and zero known direct papers. The complete metadata reranker could run on only one direct hybrid case and zero graph-assisted hybrid cases, so these are fixed-RRF ordering measurements. [Controlled hybrid replay](../../evals/literature/results/README.md) (`hsre-decoupled-hybrid-2026-11-29.json`)

## Separate larger-budget comparison

Eight exposed originals were stratified before scoring. The larger run kept the exact sealed direct prefixes and executed 16 supplemental PubMed searches and eight shared metadata requests. The base, up-to-six, and adaptive configurations all found a known direct paper on 1/8 pages and in 5/8 pools. The extra searches added 276 candidate occurrences and no known direct papers. The adaptive replay spent 15 of 16 extra slots for the same result. The live supplemental search and shared hydration added a 5.00-second median and 5.73-second p95. This is incremental timing atop the sealed prefixes. [Larger-budget and adaptive results](../../evals/literature/results/README.md) (`hsre-decoupled-budget-2026-11-29.json`)

## Candidate selection

Advance the direct OpenAI planner with deterministic lexical fallback as the simplest candidate for the next development comparison. It led on the first screen and recovered known direct papers in more candidate pools than either existing control. The observed graph gain was one additional final-page hit at the same request count, with a weaker first screen and an additional model call. Keep component interpretation available for uncertainty and protocol understanding. The most direct search improvement to measure next is promoting relevant papers already in the candidate pool while preserving the first screen. Clinical dense or hybrid promotion needs a representative corpus and displayable metadata.

The candidate is still an isolated development result. The questions were exposed, the graph assessment remains incomplete, and the sampled relevance review is automated. A frozen candidate and a fresh, independently judged evaluation are required for production qualification.

The isolated gateway ledger recorded 189 calls across the campaign, including diagnostic replays, planner revisions, and masked review, with an estimated $0.2032 under Hippo's existing accounting. The full Python suite passed 953 tests. The focused HSRE suite passed 79 tests.

## Reproduction

Run the collectors with Hippo's existing governed OpenAI configuration already loaded in the environment and a fresh temporary workspace. The lexical control requires only the approved PubMed connection. Each collector writes a receipt and SHA-256 seal.

```sh
python -m scripts.eval_hsre_decoupled collect --workspace /tmp/hsre-work --out /tmp/hsre-observations
python -m scripts.eval_hsre_decoupled_review --workspace /tmp/hsre-work --observations /tmp/hsre-observations --out /tmp/hsre-review.json
python -m scripts.eval_hsre_decoupled score --out /tmp/hsre-observations --review /tmp/hsre-review.json --report /tmp/hsre-score.json
```

The deterministic graph replay consumes the included sealed component receipt and requires no new model call. The independent corpus and fusion scripts accept the existing reviewed local MedCPT assets. No changes to production search, the evidence matrix, research opportunities, or Frame were made.
