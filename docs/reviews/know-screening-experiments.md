# Know screening experiments

The offline replay used the same 226 completed, source-matched paper assessments from Claude’s live `4f1581b` receipts in all arms. This measured individual-pass agreement and compared request schedules. Only the individual requests were present in the archive. Eligibility accuracy requires independent labels for the same question–paper pairs.

## Cohort and observed baseline

| Question | Retrieved | Paired assessments | Final included | Final excluded | Final uncertain |
| --- | ---: | ---: | ---: | ---: | ---: |
| SGLT2 and heart-failure hospitalisation | 78 | 78 | 18 | 60 | 0 |
| Doxorubicin and chronic psychosocial stress | 3 | 3 | 3 | 0 | 0 |
| Early mobilisation after hip fracture | 341 | 145 | 7 | 138 | 0 |
| **Total** | **422** | **226** | **28** | **198** | **0** |

The hip-fracture run stopped after partial screening. The other 196 records are outside this paired replay. Each included pair has two saved assessments with the same source digest as the retrieved record. The frozen cohort SHA-256 is `ad2eaadf0c37a8e1d55d6c94e15ffd3995d54045d8db75ae2d60a8070afcf8cc`.

| Arm | Requests on these 226 papers | Evidence |
| --- | ---: | --- |
| A. Existing individual dual assessment | **455** | Saved assessments, including three adjudications. First and second eligibility outcomes agreed on 223/226. First and final outcomes agreed on 224/226. Counts cover saved work. |
| B. One assessment, batches of three | **76** | Scheduled requests, grouping within each question. |
| C. One assessment, batches of five | **46** | Scheduled requests, grouping within each question. |
| D. One assessment, batches of ten | **24** | Scheduled requests, grouping within each question. |
| E. First assessment with selective verification | **452** | Counterfactual replay of the archived individual passes. All 226 final labels matched A. |
| F. Independent dual assessment, batches of five | **92** | Scheduled requests before adjudicating disagreements. Each pass uses its own request. |

In E, verify every exclusion, every uncertain assessment and every inclusion lacking a verbatim supporting quotation. The historical format recorded a source quotation only on three final doxorubicin decisions because the production request requires a quote for species-specific inclusion. All three first assessments could advance without a second call under this policy. Its prospective first pass asks for a quote consistently. The replay cannot measure that prompt’s effects. The agreement numbers use Hippo’s saved decisions as the comparator. Independent accuracy, false exclusions, false inclusions, uncertainty quality, scientific grounding, and live batch latency all remain unmeasured.

## Controlled execution

The experimental runner freezes the papers, source versions, question, and eligibility criteria, and sends a paper’s title, abstract and publication types under a request-local alias. Each batch must return one decision per alias. Schema errors, duplicate IDs, and missing IDs fail that batch. A validated result is checkpointed before the next request, and resume checks the cohort seal and request membership. The second reviewer sees the same sources and criteria. Only a disagreement reaches adjudication with the prior reasons. Arm A uses the existing production screening request. Arms B, C and D isolate batch size while holding their request instructions constant. Requests stay grouped within each question.

For independent scoring, freeze a representative cohort and have qualified reviewers adjudicate eligibility for every pair against the same stated criteria. Keep their labels unavailable during model collection. Include results with disputed eligibility and insufficient information, then use the same frozen order and source texts for all six arms. For evidence grounding, let reviewers independently judge a common masked sample of decision reasons against the source, with arm identity hidden. Separately count whether quoted text is present in that paper. Quote presence alone does not establish that the source supports the reason. The scorer reports the three-class confusion matrix, false exclusions and inclusions with the relevant reference denominators, exact agreement, Cohen’s kappa, and uncertainty against adjudication.

The repository’s archived retrieval relevance judgments describe whether a paper is related or directly relevant. They cannot serve as independent eligibility decisions for these questions. This replay provides no basis to switch production screening methods.

## Reproduce offline

```sh
python -m scripts.eval_know_screening replay --workspace "$saved_claude_workspace" --out /tmp/know-screening-replay.json
python -m scripts.eval_know_screening freeze --workspace "$saved_claude_workspace" --out /tmp/know-screening-cohort.json
python -m unittest discover -s tests -p 'test_know_screening_experiments.py'
```

The historical replay makes no model requests. For a new cohort, use `freeze --cases "$curated_cases"`. The input is a label-free list of cases with `id`, `question`, `criteria`, `species`, `concepts` containing `exposure` and `outcomes`, and `papers`. Each paper contains `pmid`, `title`, `abstract` as text passages, `types`, and its source `digest`.

The prospective runner is `scripts.eval_know_screening.collect_arm`. Its caller provides a governed review callable compatible with `evolab.openai_review.ask`, an arm-specific checkpoint, and an atomic checkpoint writer. The output is a decision receipt for that arm. The scorer accepts the six observation receipts as a JSON list. Eligibility entries contain `case_id`, `pmid`, `digest`, `status`, and `reviewer`. Optional grounding entries contain the same paper identifiers and reviewer plus `arm` and a boolean `supported`.

```sh
python -m scripts.eval_know_screening score --cohort "$cohort" --observations "$observations" \
  --references "$independent_eligibility" --grounding "$masked_grounding" --out /tmp/know-screening-score.json
```
