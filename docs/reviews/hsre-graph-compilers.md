# HSRE question graph validation and paired compiler comparison

This isolated diagnostic uses 12 original questions from the exposed four-query holdout. A fixed hash selected eight surgery questions and one question each from diagnostics, epidemiology, animal research and cell or molecular research. The selection used question IDs and domains. The graph annotator and a separate automated scientific reviewer received only the questions, schema and source wording. They never received paper judgments or results. The reviewed graphs preserve the researcher's wording verbatim. The original protocol and Hippo workflow are outside the experiment. [Prior interpretation benchmark](hsre-question-representation.md)

## Graph validation

The v0.1 contract checks the JSON schema, exact Unicode text offsets, unique identifiers, relationship arguments and frame roles, comparator separation, and constraint targets and anchors. It rejects a swapped follow-up attachment when the evidence singles out a different endpoint. Scientifically ambiguous source wording remains subject to review. The four published example graphs and 12 validator regressions passed. The examples include multi-endpoint follow-up, numeric range and unresolved procedures. The existing 22-form interpretation benchmark replayed byte-for-byte in its separate annotation format. [Validator](../../scripts/validate_hsre_question_graph.py) · [Schema examples](../../evals/literature/interpretation/scientific-question.examples.json)

Ten of the 12 drafts passed the first structural check. The independent reviewer accepted three drafts and amended nine, including five of the eight surgery drafts. Amendments included moving tumor size from the patient population to the tumor, removing an unsupported treatment-effect direction, and recording that a second endpoint did not specify which arm should supply its rate. The contract combines direct endpoint evidence with relationship grounding when both support a shared follow-up window. A focused regression still rejects swaps in questions with distinct windows. All 12 reviewed graphs passed the final mechanical validation. They contain 68 entities, 46 relationships, 11 explicit constraints and 13 uncertainty entries. [Drafts, reviewed graphs and independent decisions](../../evals/literature/graph-compiler/)

## Controlled PubMed comparison

Each arm receives the same reviewed graph and uses the same normalized lexical terms for a graph entity. The comparison changes route selection, grouping or rendering. No reference identifiers enter the compiler or collection process.

| Arm | Input and route policy |
| --- | --- |
| Flat Phase 1 | Project the graph roles into Phase 1 fields. Run the existing route and grouping policy with the shared entity terms. |
| Typed with PubMed term mapping | Select complementary pairs of grounded concepts using the graph frames, roles and relations. Use untagged PubMed terms. |
| Typed with title and abstract fields | Execute the same typed pairs in the same order with title and abstract tags. |

Every arm has a maximum of four distinct searches and a limit of 100 Best Match candidates per search. It leaves attached time and numeric restrictions in the graph and records that discovery queries relaxed them. The two typed arms use the exact same concept pairs. The three arms use the same reciprocal-rank fusion and preserve their full unique candidate pools. Arm order rotates by question, with serial uncached provider calls. A single batched metadata fetch per question captures the first ten papers from each arm for masked review. Discovery timing ends at fused IDs and excludes that metadata fetch. The analysis compares both actual budgets and paired prefixes at the minimum number of searches used on each question. [Compiler](../../scripts/hsre_graph_compilers.py) · [Harness](../../scripts/eval_hsre_graph_compilers.py) · [PubMed search syntax](https://pubmed.ncbi.nlm.nih.gov/help/)

The test is a controlled retrospective diagnostic. It uses independently reviewed intermediate graphs as shared input and therefore bypasses automated question extraction. Known-reference scores measure recovery of previously nominated direct papers. Masked assessment of a small surgery subset provides additional evidence about first-page relevance. Qualified human clinical review and a new post-freeze qualification remain open.

## Results

All 117 PubMed searches completed without a transport or query failure. Nine questions had metadata hydrated and three had empty pools in all three arms. Discovery timing covers search and fused IDs. With 12 observations, the reported p95 is the slowest observed question per arm.

| Compiler | Topics with candidates | Surgery topics with candidates | Topics with a known direct paper anywhere in the pool | PubMed requests | Discovery p50 / p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flat Phase 1 | 4 / 12 | 1 / 8 | 0 / 12 | 41 | 5.00 / 5.85 s |
| Typed with term mapping | 9 / 12 | 6 / 8 | 0 / 12 | 38 | 5.06 / 6.23 s |
| Typed title and abstract | 2 / 12 | 1 / 8 | 0 / 12 | 38 | 4.80 / 5.44 s |

No arm recovered a known direct citation at any scored depth. The result also holds at common per-question request prefixes. Untagged typed routes gave more questions a candidate pool even though the flat arm spent more requests overall. In the same-route rendering control, field tags sharply reduced coverage. Candidate coverage alone cannot select a relevance winner. [Scored receipts](../../evals/literature/results/README.md) (`graph-compilers-2026-11-29.json`)

The masked reviewer graded 10 unique titles and abstracts drawn from the first three positions on three surgery topics selected by fixed hash. The typed term-mapping arm contributed five related and three off-topic positions. The typed title-and-abstract arm contributed one direct, one related and one off-topic position. The direct result was outside the reference set. The flat arm contributed one related and two off-topic positions. The sample is small, and articles can occupy positions in more than one arm. [Review judgments and rank key](../../evals/literature/graph-compiler/)

The validated graph keeps concepts interpretable, and the typed compiler using term mapping provides the broader discovery starting point. A further search experiment needs evidence-backed terminology and compact concept anchoring. Human review found graph errors even before compiling. That validation and the anchored recall experiment measure different parts of the search engine.
