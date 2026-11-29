# Independent HSRE qualification protocol

This packet is ready to give to study curators and qualified reviewers after the candidate seal is verified. The development questions, known-paper annotations, and raw development results remain separate from the new cohort.

## Roles and cohort

- **Curator.** An independent librarian, research methods specialist, or domain researcher defines the query families without seeing the candidate's search routes, development cases, or ranking results. Record provenance and expertise.
- **Reference team.** Independently find and adjudicate directly relevant papers before showing any candidate output. Use appropriate databases and citation checks. The candidate's search cannot nominate its own reference papers. Record the indexed identifiers and the evidence supporting the expected relationship. Preserve uncertainty where only sparse literature exists.
- **Executor.** Verify the frozen candidate and run the question-only packet without access to the reference or grading packet.
- **Scientific reviewers.** One or more qualified medical or scientific reviewers cover the relevant domains, grade the masked sample, and document disagreement. A second qualified reviewer adjudicates uncertain or disputed direct labels. Automated suggestions can help prepare a packet. The adjudicated qualification labels belong to the reviewers.

Curate at least 48 original questions, including at least 12 surgery questions and at least six each in diagnostic, therapeutic, epidemiological, public-health, laboratory or animal, and cellular or molecular research. Include comparisons, diagnostic accuracy, mechanisms, time windows, negative evidence, and questions with genuinely ambiguous scope. Prepare at least two paraphrase pairs per domain. The original and rewritten wording must express the same research relationship. Record the paraphrase mapping separately.

Identify at least one independently nominated direct paper for each original in the primary known-reference cohort, under the agreed search scope. Keep research questions with insufficient evidence in a separate documented stratum and assess what Hippo actually displays. Determine membership and any curator exclusions before running the candidate. Never discard a question because Hippo misses its reference. Screen for duplicate question families and overlap with exposed development cases before sealing.

## Packet and blinding

1. Verify the candidate and protocol SHA-256 seals. Record the model snapshot, resources, and chosen search and ranking policy. Curators then seal the question and reference files separately.
2. The question file contains only case ID, domain, form, and original wording. The reference file contains IDs, direct labels, source provenance and adjudication rationale. Keep the reference packet inaccessible to the executor until the observation receipt is sealed. Neither packet carries private participant data.
3. Run each original and paraphrase through the frozen `evolab.hsre_stabilized_search.search` entry point using an adapter for the sealed question packet and the existing governed literature scope. The development timing CLI accepts the exposed originals only. Configure `EVOLAB_OPENAI_MODEL` to the candidate's `pinned_model` value and verify the returned model in every successful usage receipt. Persist executed queries, provider receipts, the candidate pool, assessed paper counts, and both delivered page events with timestamps. Record the unranked fusion and existing-ranker orders on those same resulting pools for paired attribution. If profiling warm operation, reuse only the held plan and exact-ID metadata, and report candidate drift.
4. After sealing, sample at least 70 question–paper pairs across the cohort, including at least ten per domain, with materials from both initial and reranked pages. Include unlabelled papers, disagreements, promoted and demoted papers, and relevant tail records. Keep the sampling seed and order. IDs are retained locally for scoring. Mask rank, stage, source, system name, and nominated status for reviewers.
5. Use **direct relevance**, **related literature**, **off-topic**, and **insufficient information** as distinct final labels. Review title and abstract or full text where needed. Identify a match to the central scientific relationship rather than a checklist of unstated study characteristics. Missing information has a separate label. Report precision only for pages with sufficient adjudication and show the denominator.

## Freeze and score

The primary measure is whether the first emitted scientific ranked page contains a nominated direct paper. A missing ranked page or a fallback with zero assessed papers counts as a miss for this measure. Report the actual initial screen and fallback output separately. The known-direct minimum remains 50% overall and 50% in surgery. Report full-pool coverage, rank recall at 5, 10, 20, 50 and 100, MRR, page relevance, and per-domain results. Compare paired membership and rank movement against the frozen same-pool control. A decrease in a domain or serious mismatched scientific interpretation goes to the qualified reviewers for adjudication before any release decision.

All candidate IDs must survive reranking. This policy allows at most four PubMed discovery requests per case and at most one cold planning call plus two assessment calls. Metadata calls are counted separately. Capture actual page event times, first known direct results, completion, metadata and inference, p50 and p95, cost, resource usage, and paraphrase concordance. Times to a known direct result carry their eligible denominator. Use the operational targets in the sealed machine-readable gates and show failures as measured. [Qualification gates](/Users/aliceho/Desktop/YTD/evals/literature/hsre-qualification-preparation/gates.json)

## Release blockers

The new holdout has not been curated or run. The independent content roles need named owners who are qualified for the topics they review. Those owners must return sealed packets and the adjudication record before anyone can claim qualification. Development scores and engineering replay, including an independent code review by Claude, do not replace this step. Production integration requires separate approval after the evidence is reviewed.
