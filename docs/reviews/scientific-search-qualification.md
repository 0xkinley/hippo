# HSRE blind holdout and cold retrieval qualification

## Project status

Phases 0–2 established the PubMed baseline and built isolated concept planning, bounded retrieval, provider ranks, and recovery. The public comparison favored PubMed with adaptive query selection. Europe PMC added some coverage and slowed the tested combined path. This qualification evaluates the frozen PubMed-only candidate. The application workflow, evidence matrix, research opportunities, and Frame lie outside this change. [Phase 2 results](scientific-search-phase-2.md)

## Separation of retrieval and judgment

The candidate's module hashes and parameters were sealed before question curation at 13:18 Dubai time on 29 November 2026. An offline replay reproduced the configured search plans and ranks on all 62 previous inputs. Two separate automated curators selected new research families from public reviews and guidelines, checked individual PubMed references, and filed questions and labels separately outside the workspace. The curators sent counts and SHA-256 digests before retrieval. The implementation used the question files only after freezing, and the scorer opened the judgments only after retrieval was sealed. This provides a blinded engineering test. Human clinical adjudication remains outstanding.

The qualification runner reads question files only. It verifies hashes before and after retrieval and seals the completed observations before the scorer can open judgment files. The design is paired by question family. Four paraphrases stay outside the primary denominators. The exact-query controls are executed separately and contribute no latency or relevance statistics. PMID labels measure known-reference recovery. They cannot establish exhaustive recall or grade unjudged papers.

### Arms and timing

- **Exact Best Match.** The existing Ask compiler uses the curator-supplied structured fields. The exact query requests up to 100 PubMed IDs with Best Match.
- **Frozen adaptive PubMed with structured fields.** The Phase 2 candidate starts with up to four strategies and up to 100 IDs per strategy. It may run two additional strategies with at most 20 IDs each. Ranking fuses the PubMed lists and presents at most 100 IDs.
- **Frozen adaptive PubMed with question only.** The same candidate receives raw question wording and empty fields. This exercises the existing deterministic fallback. Hippo's normal AI-assisted Ask workflow is outside this measurement.

Arms run serially in rotated order without a checkpoint or application result cache. The clock starts before query planning and stops separately at ranked IDs and at a serialised first page. The first-page measure includes a live EFetch request and parsing up to ten papers with titles and abstracts when available. Provider-empty pages stop at the zero response. Failed hydration is reported separately. This measures an isolated request-to-result path. Browser startup, project-state writes, screening, and later research steps are outside the clock. Network and provider caches were outside the experiment's control.

A first-page audit samples the first three returned records per arm for three preselected surgery questions. Topic selection uses a fixed hash of the topic ID. Pooled unique titles and abstracts are shuffled and passed to a third reviewer under anonymous IDs without result rank, source arm, or the reference labels. The reviewer grades direct primary evidence, related evidence, off-topic results, and unresolved fit. This is an exploratory check on the sampled top positions.

The Phase 0 qualification plan sets targets of +10 percentage points macro recall at 100, +5 at 10, direct first-page hits on half the holdout, recovery of half of prior empty searches with known references, and an interactive budget of four search strategies with a 10-second p95 for ranked IDs. This qualification keeps the candidate's six-query maximum so the result measures the actual prototype. It reports how often the earlier four-query budget is exceeded. [Phase 0 qualification criteria](scientific-search-phase-0.md#independent-qualification)

## Results by milestone

**Frozen replay and fixture preparation.** The candidate reproduced all 62 Phase 2 inputs. The holdout comprises 24 original question families, 12 of them in surgery, plus four paraphrases. The curators filed 79 direct and 16 related reference labels. No positive PMID also appeared among the reference labels of the previous public benchmarks.

**Cold execution.** All three search arms completed for all 28 holdout inputs. Both exact controls returned a genuine empty result. There were no discovery or hydration failures. Expected empty searches remain in the all-attempt latency distribution, and populated first pages have a separate percentile.

| Cold latency on 24 original questions | Ranked IDs p95 | First page p50 | First page p95 | Populated first page p95 |
| --- | ---: | ---: | ---: | ---: |
| Exact Best Match | 1.78 s | 1.47 s | 3.69 s | 3.95 s over 10 pages |
| Adaptive with structured fields | 11.03 s | 10.33 s | 13.12 s | 13.12 s over 22 pages |
| Adaptive with question only | 5.63 s | 5.67 s | 7.41 s | 7.88 s over 15 pages |

**Sealed reference scoring.** Scoring began after the observations were sealed at 13:34 Dubai time. The Best Match arm returned papers on ten questions, but none matched the preselected direct PMIDs. The reference set cannot determine the relevance of all its returned records.

| Search arm | Original questions with a direct hit at 10 | Original questions with a direct hit at 100 | Surgery hit at 10 | Surgery hit at 100 |
| --- | ---: | ---: | ---: | ---: |
| Exact Best Match | 0 / 24 | 0 / 24 | 0 / 12 | 0 / 12 |
| Adaptive with structured fields | 6 / 24 | 11 / 24 | 3 / 12 | 7 / 12 |
| Adaptive with question only | 2 / 24 | 2 / 24 | 2 / 12 | 2 / 12 |

Structured adaptation gained **10.07 percentage points** in macro recall at 10, with a paired topic-bootstrap 95% interval of 3.47–18.06 points. At 100 the gain was **22.57 points**, with a 95% interval of 11.81–34.03 points. It recovered a known reference at 100 on five of 14 previously empty questions overall and three of six in surgery. The surgery pool contained a known reference on eight questions, including one where the first known reference fell below rank 100. No arm surfaced a known direct reference for the four paraphrases, even though adaptive searches returned candidates for all four.

**Blinded surgery result audit.** The third evaluator graded 17 unique title and abstract records. Across three sampled questions and up to three positions each, structured adaptation delivered nine records, including seven related papers, one off-topic paper and one uncertain match. It delivered zero direct results in those positions. Best Match delivered five records and zero direct results. The question-only arm delivered seven records, including one direct result. This audit covers three questions and cannot estimate broad precision.

## Release decision

The candidate passed the paired recall gains. It fell short of direct top-ten hits on half of the holdout and relevant recovery on half of baseline-empty questions. It also exceeded the four-strategy budget on 23 of 24 original questions and missed the ranked-ID p95 target. Surgery improved over the comparator, with 11 of 12 questions exceeding the four-strategy budget, a first-page p95 of 13.12 seconds, and nine of 12 questions still missing a known direct paper from the first ten. These results support further isolated work on rank quality, query budgeting, and question interpretation. A new blind sample should qualify any later changes. Production integration comes after qualification.

The published artifacts include the original sealed [questions and judgments](../../evals/literature/qualification/), the [scored observations and gate results](../../evals/literature/results/README.md) (`qualification-2026-11-29.json`), and the [standalone harness](../../scripts/eval_literature_qualification.py). The scored export preserves PubMed titles, IDs, query receipts, and timings. Full fetched abstracts were used for hydration and the blinded audit and stay in the temporary observations. Verification passed 840 Python tests, 188 JavaScript tests, and all three existing Search Strategist replays.
