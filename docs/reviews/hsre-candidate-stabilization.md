# HSRE candidate stabilization

The development comparisons reuse the sealed direct-search discovery receipt, including all 24 exposed originals, four paraphrases, exact source query receipts, provider and fusion positions, candidate IDs, and 4,887 hydrated candidate records. The ranking models receive only the original question and alias-masked public title and abstract evidence. Nominated references and the separate masked development labels enter only after each measured run is sealed. The complete discovery pools stay available in every arm.

## Abstract evidence

The original head-and-tail excerpt could omit a decisive statement in the middle of an otherwise suitable abstract. The earlier molecular miss illustrates the effect. The old excerpt omitted the compound studied, and the classifier treated the paper as background. The new selector uses generic question terms and sentence positions. It restores selected sentences to source order, distinguishes a complete abstract from a partial representation, and preserves an explicit omission marker. The shared experimental instruction keeps unreported details uncertain, including details potentially omitted during excerpting. Bibliographic identifiers and the existing model-egress checks are handled separately from selection.

An offline sweep across 461 staged-slate paper occurrences retained 67.4% of normalized question terms in old excerpts, 97.9% in bounded full abstracts, 95.9% with query-aware sentences, and 90.2% with surrounding-context excerpts. These are lexical measurements. Both query-aware variants restored the previously omitted compound without using a paper-specific rule. [Offline evidence preservation](../../evals/literature/results/README.md) (`hsre-abstract-offline-evidence-2026-11-29.json`)

The live representation experiment holds the slate, paper aliases, assessment model, rank policy, and labels fixed within each question. Its ten public originals span seven domains. Surgery, epidemiology, and cell and molecular research contribute two questions each. The four modes run in salted, question-specific order. Fixed excerpts use the same explicit omission instruction as the three alternatives, so that this comparison isolates representation from instruction changes. The final ranking comparison separately retains the earlier production-candidate-style staged result as its archived baseline.

| Representation | Known direct paper on page one | Judged direct papers called direct | Exact grade agreement | Input tokens | Estimated API cost | Median summed assessment gateway time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed excerpt | 6/10 | 15/20 | 33/48 | 46,024 | $0.03485 | 12.69 s |
| Bounded full abstract | 6/10 | 19/20 | 33/48 | 84,682 | $0.05139 | 13.62 s |
| Query-aware sentences | 6/10 | 19/20 | **35/48** | **45,661** | $0.03545 | 13.00 s |
| Query-aware surrounding context | 6/10 | 19/20 | 34/48 | 46,611 | $0.03524 | 14.23 s |

All 76 calls completed, with the same 181 papers assessed in each arm. Assessment times sum calls per question and exclude rate-admission waits. Every mode surfaced all nine nominated direct papers present in the held slates. Those papers cover six questions, which is the attainable first-page coverage for this slate comparison. The 48 matched grades contain nine nominated direct papers and 39 other automated grades. Fixed excerpts correctly called seven of the nine nominated papers direct. The three new representations correctly called all nine direct. The extra two exact matches for sentence selection relative to fixed came from nominated labels. Exact agreement on the other 39 automated grades was the same.

For the molecular regression, the old staged run put a nominated paper at rank 16 and called it background. The matched fixed arm moved it to six with a related label. Full-abstract assessment moved it to two with a direct label. Both query-aware modes moved it to one with a direct label. The shared omission instruction and another model run may explain the fixed arm's improvement over the archive. The four-arm comparison isolates the representation.

Query-aware sentences advanced because they matched the best page coverage and direct agreement, had the highest exact agreement, and used 46.1% fewer input tokens than full abstracts. There was no page-coverage gain within this held-slate experiment.

[Abstract comparison scores](../../evals/literature/results/README.md) (`hsre-stabilization-evidence-2026-11-29.json`)

## Final ranking comparison

The final comparison includes the archived winning staged result, MedCPT Cross-Encoder alone at depth 50, MedCPT priority at depth 50 followed by scientific assessment of twenty papers, and full-pool deterministic priority followed by scientific assessment of twenty papers. The assisted and deterministic variants share the selected evidence representation and use the same assessment for overlapping papers. The recorded new-call cost is for their shared work and must be counted once. The prior Cross-Encoder ranking execution is reused because its verified inputs and scores are identical.

| Ranking | Known direct paper on page one | Surgery | MRR | Recall@20 | Recall@100 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A. Archived staged OpenAI | 12/24 | 5/12 | 0.328 | 24.3% | 40.6% |
| B. MedCPT Cross-Encoder at 50 | 10/24 | 4/12 | 0.252 | 26.0% | 38.5% |
| C. MedCPT priority and OpenAI | 13/24 | 4/12 | **0.462** | 26.0% | 38.5% |
| D. Deterministic priority and OpenAI with query-aware sentences | **13/24** | **5/12** | 0.415 | 24.3% | 40.6% |

Every method retained the complete candidate pool for every original and paraphrase. The frozen pools contained a nominated direct paper for 17 of 24 originals. Relative to A, D added the molecular case and retained every first-page hit. C improved overall MRR and added a diagnostics hit, while its surgery coverage was lower. D had the highest surgery MRR (0.376, versus 0.299 for C) and both forms contained a known first-page result for three of four paraphrase pairs. Domain samples outside surgery contain only two originals each. The diagnostics result for D remains 0/2.

C and D shared 52 successful new OpenAI calls on the original questions. Those calls used 122,474 input tokens and 29,122 output tokens, with estimated cost of $0.09558. The four paraphrases added 12 calls. Across all 28 forms, the 64 shared calls used 150,407 input tokens and 36,092 output tokens, with estimated cost of $0.11791. The experiment reused selected assessments from the abstract comparison. Its shared-call cost measures the comparison. The paired live run measures the selected candidate's operating cost.

D advances with deterministic full-pool priority and query-aware OpenAI assessment. It matched the best observed first-page coverage and avoided losing a previously successful question. The prior measured local Cross-Encoder added a median 4.74 seconds of CPU inference at depth 50, with 1.38 GB peak process RSS and 4.41 seconds of model startup. C's advantage in MRR warrants recording alongside those tradeoffs.

[Final frozen-pool scores](../../evals/literature/results/README.md) (`hsre-stabilization-ablation-2026-11-29.json`)

## Live delivery measurement

The isolated candidate preserves direct OpenAI planning, deterministic PubMed query compilation, graph-independent discovery, lexical fallback, complete candidate identity, and search receipts. It displays the initial page before scientific assessment. The ranked page is a separate event, so opening it does not replace papers the researcher has already begun to examine.

The cold run has no prior plan or warmed metadata. The paired warm run reuses the already generated plan and exact-ID metadata, runs the held queries again against PubMed, and makes fresh scientific assessment calls. This measures actual execution and result-delivery timestamps. Candidate drift from PubMed is recorded per pair. Time to the first known direct paper is conditional on a labelled paper appearing in an emitted page, with the number of qualifying observations stated.

Eight exposed originals span seven domains and include two surgery questions. Every run emitted both pages, preserved the complete pool, and assessed 20 papers. All 40 model calls returned `gpt-4.1-mini-2025-04-14`. Times come from delivery callbacks and stage measurements. With eight pairs, the p95 is the maximum observed for each eight-question timing metric.

| Measured time | Cold p50 | Cold p95 | Warm p50 | Warm p95 |
| --- | ---: | ---: | ---: | ---: |
| First populated screen | 10.33 s | 11.78 s | 3.01 s | 3.55 s |
| First known direct paper, 6/8 per arm | 10.04 s | 24.95 s | 2.62 s | 13.30 s |
| Scientifically ranked page | 28.35 s | 30.22 s | 16.09 s | 17.55 s |
| Full search completion | 28.35 s | 30.22 s | 16.09 s | 17.55 s |
| PubMed metadata network time, overlapping requests counted once | 7.54 s | 9.05 s | 1.29 s | 1.78 s |
| OpenAI gateway time, overlapping requests counted once | 13.83 s | 15.49 s | 8.99 s | 11.43 s |
| Local ranking CPU time | 40 ms | 50 ms | 48 ms | 61 ms |

Cold execution made 32 discovery and 37 metadata requests. Warm execution repeated all 32 discovery queries and made six metadata requests. Metadata enrichment used up to two concurrent batches of 100 records, and scientific assessment used up to two concurrent batches. These batches run after the first page has been emitted. Gateway parallelism keeps the assessment depth at twenty. The cold p50 and p95 estimated model cost per search were $0.00447 and $0.00501. For warm execution they were $0.00383 and $0.00428. Each cold search used one planning call and two assessment calls, and each warm search used the two fresh assessment calls.

The queries agreed in all eight pairs. PubMed returned identical pool membership in two pairs and changed candidate order in all eight. The median pairwise pool overlap was 96.3%. For the two pairs with matching membership, median ranked delivery was 24.17 seconds cold and 13.17 seconds warm. These measurements capture the whole warm path, including provider variation. A nominated paper appeared on the ranked page of five questions in each arm. A nominated paper appeared in the pool for seven cold questions and eight warm questions. This is a development latency measurement on a small, exposed sample.

[Live timing receipt and scores](../../evals/literature/results/README.md) (`hsre-stabilization-live-latency-2026-11-29.json`)

## Discovery misses

One metadata-only PubMed request returned all 16 nominated papers missing from the seven development pools. Every returned record was marked MEDLINE and had an abstract and MeSH headings. This establishes current PubMed coverage of those nominated papers. The earlier deeper replay recovered nominated direct papers below the original 100-candidate cutoff on two questions, with provider-order drift recorded. Five cases remain unexplained by that probe. Their receipts show a mix of literal terminology mismatches, empty or incomplete routes, and one lexical fallback. Those are indications that help prioritize a future investigation. The evidence does not isolate which rewrite would retrieve an absent paper or establish historical indexing. The audit ran no new query variants and made no change to the general query budget. [Bounded discovery audit](../../evals/literature/results/README.md) (`hsre-stabilization-discovery-gaps-2026-11-29.json`)

## Engineering replay

Run these checks from the repository root with its Python dependencies configured. Set the results directory to the [verified local archive](../../evals/literature/results/README.md). The replay scores the sealed receipts locally. The candidate manifest describes the runtime that produced those measurements. Verification flags any later runtime changes.

```sh
python -B -m unittest discover -s tests -p 'test_hsre_*.py'
hsre_results_dir=../hippo-hsre-results-2026-11-29
python -B -m scripts.freeze_hsre_qualification_candidate verify \
  --candidate evals/literature/hsre-qualification-preparation/candidate-2026-11-29.json \
  --results-dir "$hsre_results_dir"

hsre_replay=$(mktemp -d)
tar -xzf "$hsre_results_dir/hsre-ranking-replay-2026-11-29.tar.gz" -C "$hsre_replay"
tar -xzf "$hsre_results_dir/hsre-stabilization-replay-2026-11-29.tar.gz" -C "$hsre_replay"
python -B -m scripts.eval_hsre_stabilization score \
  --ranking-root "$hsre_replay" --observations "$hsre_replay/evidence.json" \
  --out "$hsre_replay/evidence-score.json"
python -B -m scripts.eval_hsre_stabilization score \
  --ranking-root "$hsre_replay" --observations "$hsre_replay/ablation.json" \
  --out "$hsre_replay/ablation-score.json"
python -B -m scripts.eval_hsre_integrated_latency score \
  --observations "$hsre_replay/live-latency.json" --out "$hsre_replay/latency-score.json"
```

The next qualification uses questions and reference papers independently curated after the candidate freeze, with scientifically qualified adjudication on a masked sample. These receipts support an engineering review and show performance on the exposed development set. [Independent qualification protocol](hsre-independent-qualification.md)

The selected isolated policy, runtime and prompt hashes, exact model snapshot, resource budgets and predeclared gates are recorded together. [Qualification candidate manifest](../../evals/literature/hsre-qualification-preparation/candidate-2026-11-29.json)
