# Scientific search benchmark

Run the current Know PubMed retrieval against the public topics from the repository root. The evaluator uses a disposable workspace and the existing literature egress controls. It measures provider IDs and ordering before abstract fetching or screening.

```sh
python3 scripts/eval_literature_retrieval.py evals/literature/*.json --out /tmp/hippo-baseline.json
python3 scripts/eval_literature_retrieval.py evals/literature/*.json --best-match --out /tmp/hippo-best-match.json
```

The [baseline](results/README.md) (`baseline-2026-11-29.json`) and [Best Match comparison](results/README.md) (`best-match-2026-11-29.json`) record the queries, translations, provider counts, IDs, ranks, and timings returned on 29 November 2026. Live PubMed results can change. `--split development` and `--split validation` select the public partitions.

- [Clinical](clinical.json), [population and prevention](population.json), and [experimental](experimental.json) contain curated questions based on public review and guideline scopes, with rationales for reference study labels. Grade 3 marks a directly relevant reference, grade 2 a related or uncertain reference. Reports without labels are unjudged.
- [Precision medicine](trec-precision-medicine-2019.json) uses even-numbered NIST topics 2–20 and topics 31–38, with all published judgments for those topics. Public de-identified synthetic topic fields are rendered into question wording. Grades 2, 1, and 0 from the NIST judgments are mapped to 3, 2, and 0. They measure relevance to the topic. [NIST topics and labels](https://trec.nist.gov/data/precmed2019.html)
- [Zero-result controls](negative-controls.json) use a synthetic sentinel and a contradiction. They test whether the system distinguishes a successful request with zero results from a failure or an interrupted search. Neither is a scientific claim of absent literature.

The split separates topics and positive reference PMIDs. The files are public validation data. Independent holdout collection and the release criteria are described in the [audit](../../docs/reviews/scientific-search-phase-0.md).

The [Phase 1 paired comparison](results/README.md) (`phase1-2026-11-29.json`) runs the isolated prototype against a fresh Best Match baseline. See the [implementation and results](../../docs/reviews/scientific-search-phase-1.md) for budgets, ranking comparisons and remaining release criteria.

The [Phase 2 comparison](results/README.md) (`phase2-2026-11-29.json`) adds Europe PMC, federation, and adaptive PubMed arms while preserving the Phase 1 comparator for all 62 inputs. The [Phase 2 report](../../docs/reviews/scientific-search-phase-2.md) includes the weak-category results and PubMed-only control.

The [blind qualification](results/README.md) (`qualification-2026-11-29.json`) compares frozen adaptive PubMed with fresh exact Best Match on 24 independently curated questions and four paraphrases. The holdout fixtures live in the [qualification directory](qualification/), outside the public tuning glob. See the [qualification report](../../docs/reviews/scientific-search-qualification.md) for surgery, cold timing and release gates.
