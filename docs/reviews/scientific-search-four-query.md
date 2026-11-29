# HSRE four-query PubMed prototype

## Candidate and measurement

The isolated candidate interprets natural-language questions, plans up to two initial PubMed searches, and uses the resulting counts, warnings, and overlap to decide whether to spend up to two more requests. It preserves supplied fields and keeps an explicitly provided exact query to one request. Failed search attempts count toward the limit. The candidate uses Hippo's existing literature egress policy and sends no workspace data with the public benchmark queries. [Candidate implementation](../../evolab/literature_four_query.py)

The reranker reads the titles, abstracts, publication types, and indexing terms for up to 32 leading candidates in a single PubMed metadata request. It favors papers that match the intervention and population in context, with additional weight for explicit comparison arms. The first page reuses that metadata. All retrieved IDs remain in the ranked pool. The experiment includes an ablation using the same candidate pool in its original fused order. [Reranker](../../evolab/literature_first_page.py)

The cold run compares exact Best Match, Phase 2 with structured fields and with question text, and the four-query candidate in both input modes. The harness rotates arm order, uses no application result cache or retrieval checkpoint, and requires a completed observation-file seal before opening reference judgments. The timer starts before local planning and reports discovery, final ID ranking, and first-page delivery separately. First-page delivery includes a live metadata response, parsing, and serialization. Browser loading and provider cache state are outside the measurement. [Qualification harness](../../scripts/eval_literature_qualification.py)

Known-reference hits measure recovery of preselected direct primary papers. They provide a paired measure across search arms. A separate masked audit can assess off-topic or directly relevant papers whose IDs were outside the known reference set. The standing qualification targets include a direct hit in the first ten for half the original questions, four or fewer search requests, and a ten-second p95 for ranked IDs. [Initial qualification criteria](scientific-search-phase-0.md#independent-qualification)

## Build verification

- The planner stayed within four searches in 372 offline trials spanning 62 previously published inputs and six simulated provider conditions. Both exact controls consistently used one search.
- The frozen interpreter preserved all supplied fields in the 24 earlier holdout questions. When given only the question, it extracted a population on 18, an exposure or intervention on 24, a comparator on 15, and an outcome on 15. The corresponding surgery counts were 11, 12, 11, and 11 of 12. These counts measure parsed field presence.
- The full test run passed 874 Python tests, 188 JavaScript tests, and all three existing Search Strategist replays.

The live smoke test used two old surgery topics and two old general topics selected by a fixed hash. The structured candidate used two to four searches per question and delivered all four first pages in 5.21–8.20 seconds. Structured Phase 2 used six searches per question and returned its pages in 10.49–10.95 seconds. The candidate with question wording alone returned three populated pages and one empty page. The Phase 2 question-only arm returned two populated pages. No arm surfaced a known direct paper in the first ten. The smoke test verified the live path and remains outside the fresh holdout.

## Fresh holdout

The source and configuration of the candidate and comparator were frozen at 13:43 Dubai time on 29 November 2026. Two independent automated curators prepared 12 surgery topics and 12 general topics, including diagnostics, therapy, epidemiology, public health, animal research, and cell and molecular research. They supplied four additional paraphrases of the same question families and kept judgments in separate hashed files. Both known-zero exact controls were carried over as transport and semantics checks. Independent medical review of these automated judgments remains outstanding.

On the 12 original surgery topics, structured Phase 2 used six searches each and returned 11 populated pages. The structured four-query candidate used two searches on two topics and four on ten topics, and returned nine populated pages. Cold first-page p95 fell from 11.75 to 8.56 seconds. Among populated pages the same p95s applied, with p50 falling from 10.50 to 7.50 seconds. The question-only candidate used three or four searches per surgery topic and returned eight populated pages. Its p95 was 8.44 seconds, compared with 8.76 seconds for Phase 2, which returned ten pages.

### Masked surgery audits

A third automated reviewer assessed the parser's outputs for all 12 original surgery questions using question text and parsed fields alone. The reviewer judged one interpretation sound and 11 partial. In the partial cases the main intent remained recognizable, but material concepts were combined, omitted, or assigned to the wrong role. A frequent problem was folding both procedures, an endpoint, or follow-up into the exposure field.

The same reviewer graded 26 unique title and abstract records drawn from the first three positions on three surgery topics selected by a fixed hash. Citation identifiers, search arm, and ranks were masked. The structured candidate produced one direct and five related papers across six populated positions. Structured Phase 2 produced nine related papers across nine positions. The question-only candidate produced three off-topic papers across three positions. The small sample provides a spot check of the non-reference results and has no broad precision estimate.

### Sealed cold run and reference scores

The run completed 140 paired arm attempts across 28 question forms, plus four exact-control attempts, at 14:04 Dubai time. Both exact controls returned zero results in one candidate search each. Search and metadata retrieval recorded no failures. The labels covered 70 direct and five related references, with zero positive PMID overlap with the earlier benchmark and holdout. The scores below use the 24 original question families and count a question as a hit when a preselected direct paper appears by that rank.

| Search arm | First ten, all | First ten, surgery | First 100, all | First 100, surgery | Cold first-page p50 / p95, all | Cold p95, populated pages |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Exact Best Match | 1 / 24 | 0 / 12 | 1 / 24 | 0 / 12 | 1.45 / 3.51 s | 3.69 s over 6 pages |
| Phase 2, structured | 8 / 24 | 4 / 12 | 10 / 24 | 4 / 12 | 10.51 / 11.75 s | 11.75 s over 23 pages |
| Four queries, structured | 6 / 24 | 2 / 12 | 8 / 24 | 3 / 12 | 7.56 / 8.56 s | 8.81 s over 18 pages |
| Phase 2, question only | 0 / 24 | 0 / 12 | 0 / 24 | 0 / 12 | 6.16 / 8.38 s | 8.76 s over 17 pages |
| Four queries, question only | 0 / 24 | 0 / 12 | 0 / 24 | 0 / 12 | 5.74 / 8.38 s | 8.44 s over 11 pages |

Across all 28 forms, neither new input mode exceeded four searches. On original questions the structured candidate averaged 3.75, compared with six for Phase 2. Structured discovery before metadata had a 6.47-second p95. Ranked IDs after metadata and reranking had an 8.56-second p95. The previous structured arm ranked IDs at a 9.74-second p95 before receiving its separate metadata response.

On the same candidate pool, reranking increased first-page known-reference hits from four to six overall and from one to two in surgery. No existing first-page hit was moved off the page. Pool coverage nevertheless fell from 11 to nine questions overall and from four to three in surgery compared with Phase 2. For nine of the 12 surgery topics, the new pool contained none of the known direct papers. The structured candidate lost 8.33 percentage points of macro recall at 100 against Phase 2, with a paired topic-bootstrap 95% interval of –15.28 to –2.78 points. The two question-only arms had no known direct paper for any original topic even across their full pools. On the four paraphrases, Phase 2 had one known first-page hit with structured inputs and two with question-only inputs. Neither new arm produced a known direct hit on a paraphrase.

## Qualification decision

The reranker improved the order of the new candidate pool and the prototype met the request limit and ranked-ID latency target. Search coverage and question interpretation fell short. The structured arm recovered a known paper at rank 100 on six of 18 topics for which exact Best Match was empty, below the half-recovery target. It also fell short of the standing first-page target of 12 of 24 topics. The isolated candidate was kept out of Hippo's production search path. The evidence matrix, research opportunities, and Frame were untouched.

The [frozen candidate manifest](../../evals/literature/four-query-holdout/freeze.json), [fresh question and reference fixtures](../../evals/literature/four-query-holdout/), and [scored result with query receipts and timings](../../evals/literature/results/README.md) (`four-query-2026-11-29.json`) are available for review. The scored export preserves PubMed IDs and titles and records whether abstracts were available. The raw PubMed abstracts remain in temporary test data.
