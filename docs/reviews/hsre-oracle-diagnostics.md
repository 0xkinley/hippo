# HSRE oracle and search-budget diagnostics

This is a diagnostic experiment on eight exposed question families, including four in surgery and one each in diagnostics, public health, animal research, and cell and molecular research. A fixed hash selected cases within those strata before the diagnostic strategies were authored. The questions and earlier structured criteria came from the four-query qualification. A separate automated annotator received only the question wording to identify scientific concepts and relationships and author four expert-style PubMed strategies per question. Formal medical librarian review remains outstanding. [Question-only inputs and plan annotations](../../evals/literature/oracles/)

| Diagnostic arm | Input or intervention | Interpretation of result |
| --- | --- | --- |
| A | Archived question-only four-query run | Baseline for natural wording |
| B | Archived same candidate with independently curated research criteria | Input-mode effect includes the queries changed by those fields |
| C | Live PubMed using compact concepts and annotated relationship pairs | Consequence of a concept-guided query compiler on these questions |
| D | Live PubMed using four separately written, expert-style strategies | Achievable retrieval from independently authored formulations at the same nominal request count as C |
| E | Nested live budgets of 2, 4, 6, 8, and 12 search requests, plus an adaptive stopping replay | Marginal discovery under one route schedule |
| F | Independent dense retrieval using a separately indexed corpus | Feasibility assessed separately, with live dense and hybrid comparisons pending a verified corpus and runtime |
| G | Interleaving and reciprocal-rank fusion over each identical recorded pool | Ordering effect without a change in pool coverage |

The 12-request sequence runs the expert-style routes first, then the concept-compiled and additional term variants. PubMed returns up to 100 positions per request. This tests additional strategies and candidate volume. A continuation page of one query would be a separate depth intervention. Adaptive replay starts with at least four requests and stops when an extra pair adds at most 12% of the cumulative set, with a floor of five new IDs and a requirement for at least 30 accumulated candidates. It uses only result overlap. The replay reuses measured request durations and made no additional provider requests.

Collection reads only questions and search annotations and rejects identifier lookup terms. The scorer opens earlier reference judgments after the observation hash is sealed. The main relevance metrics refer to known direct references. This selected, exposed sample provides diagnostics. A–B are archived searches. C–E also change formulation or strategy order, so differences between them do not identify an effect attributable to one entity or isolated synonym.

The early first screen uses the first two live routes and one metadata request for up to ten titles. The completion measurement includes the remaining searches. The budget table uses summed live search-request wall time, including pacing. It reports lexical discovery separately from progressive metadata and optional citation work. CPU and response sizes cover the isolated lexical transport and parse only. Provider infrastructure, browser rendering, concurrency, and deployment resource use require separate measurements.

## Oracle results

Natural question wording (A) found no known direct papers in the eight full candidate pools. Structured criteria (B) found a known direct paper on five questions, including three with a known paper on page one. The concept-based compiler (C) and expert-style formulations (D) each found a known direct paper on all eight and recovered 17 distinct direct papers in the full pools. At the same four requests per question, their macro recall at rank 100 was 56.25% and 79.17%, respectively. The concept compiler recovered seven distinct direct papers in surgery, versus eight for expert-style formulation. This puts a useful observable upper reference point on lexical retrieval for these inputs. It cannot guarantee that the same formulations will generalize. [Scored oracle results](../../evals/literature/results/README.md) (`architecture-oracles-2026-11-29.json`)

## Quality and request cost

Every live PubMed request completed. All fixed budgets found a known direct paper in the first 100 on all eight questions. The table further distinguishes how many known papers were returned, how many questions had one on the first screen, and what changed in the size of the combined candidate pool. With eight topics, empirical p95 is the slowest observed topic in each column.

| Requests per question | Total attempts | Distinct known direct papers in full pools | Macro recall at 100 | First-screen hits, interleave / RRF | Median unique candidates | Search p50 / p95 | Median CPU / bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 | 16 | 16 | 71.88% | 2 / 4 | 151 | 2.89 / 3.22 s | 0.08 s / 3.8 kB |
| 4 | 32 | 17 | 79.17% | 3 / 5 | 275 | 5.94 / 6.29 s | 0.16 s / 12.1 kB |
| 6 | 48 | 18 | 79.17% | 4 / 5 | 348 | 8.80 / 9.76 s | 0.24 s / 22.8 kB |
| 8 | 64 | 19 | 66.67% | 3 / 5 | 438 | 11.96 / 13.05 s | 0.32 s / 33.9 kB |
| 12 | 96 | 19 | 62.50% | 2 / 5 | 543 | 17.23 / 18.58 s | 0.47 s / 36.6 kB |
| Adaptive replay | 92 | 19 | 62.50% | 2 / 5 | 543 | 17.13 / 18.58 s | 0.47 s / 36.6 kB |

The seventh and eighth routes added one distinct known paper across the full sample. Routes 9–12 added none, even as the median union grew by 105 positions. Across the eight requests, 36.4% of raw positions repeated an ID already returned on the same topic. Surgery already had known papers on all four questions after two requests. One additional known surgery paper appeared by six, and later routes changed placement without adding a known relevant paper. This experiment cannot establish where unseen topics plateau. PubMed result caps leave deeper pages unmeasured.

The adaptive rule saved four requests across eight topics and returned the same direct papers as the 12-request run. Candidate-count growth alone rarely stopped this route schedule. On the same pools, reciprocal-rank fusion put a known paper on the first screen on five of eight topics at four through twelve requests, while unweighted interleaving varied from two to four. This compares ordering within matched pools. The original metadata reranker remains a separate same-pool result. [Prior reranking ablation](scientific-search-four-query.md)

### Progressive delivery

All eight two-route screens hydrated, with a 4.71-second p50 and 5.23-second p95. Two screens contained a known direct paper in their interleaved first ten. Completing all twelve searches plus that first metadata step took 19.22 seconds p50 and 20.60 seconds p95. Early display yielded a materially shorter wait. In this experiment the early results could still benefit from better ordering or additional routes.

### Citation increment and masked assessment

The separate citation probe used two naturally retrieved PubMed seeds per question, one page in each direction, with up to 25 links per page. It recorded the Europe PMC seed, direction, source, provider rank, and public citation ID. Of 32 calls, 17 completed. The probe contributed 201 new PubMed candidate occurrences beyond the four-route lexical pools and zero previously known direct papers. Citation work took 16.89 seconds p50 and 31.46 seconds p95 per topic with this serial protocol. The incomplete link responses and shallow seed/page depth limit the comparison. [Europe PMC API reference](https://dev.europepmc.org/RestfulWebService)

A separate masked automated reviewer assessed 14 titles across the four surgery questions. Eight early lexical titles yielded two plausibly direct, five related, and one uncertain judgment. Six citation-only titles yielded four related and two off-topic judgments. The early lexical count includes a title whose comparison was inferred. Abstract-level and medical adjudication remain open. [Masked packet, reviewer judgments, and unmasking key](../../evals/literature/oracles/)
