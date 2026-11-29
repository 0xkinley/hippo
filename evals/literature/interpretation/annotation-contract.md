# Scientific interpretation benchmark annotation contract

For each input, return a graph independently from its wording alone. Extract the scientific meaning already expressed or directly licensed by the wording. Record uncertainty when an important concept cannot be resolved. A validated synonym can rename the same concept, with its original evidence span retained. Avoid guessing a treatment identity, disease, assay, or causal claim.

Use one JSON array with one object per question. Each object has `id`, `entities`, `relations`, `constraints`, and `uncertainties`. Follow this example for an unrelated question phrased as “Among adults with chronic pain, is sleep quality better with supervised exercise than with stretching at six weeks?”

```json
{
  "id": "example",
  "entities": [
    {"id":"n1","label":"adults with chronic pain","type":"population","roles":["population"],"evidence":["adults with chronic pain"]},
    {"id":"n2","label":"supervised exercise","type":"intervention","roles":["intervention"],"evidence":["supervised exercise"]},
    {"id":"n3","label":"stretching","type":"intervention","roles":["comparator"],"evidence":["stretching"]},
    {"id":"n4","label":"sleep quality","type":"measurement","roles":["outcome"],"evidence":["sleep quality"]}
  ],
  "relations": [
    {"subject":"n2","predicate":"compares_with","object":"n3"},
    {"subject":"n2","predicate":"evaluates","object":"n4"}
  ],
  "constraints": [
    {"target":"n4","kind":"temporal","operator":"eq","value":6,"unit":"week","evidence":"at six weeks"}
  ],
  "uncertainties": []
}
```

Use an atomic entity per procedure arm, outcome, named assay, and contextual concept. Treat the population and its defining diagnosis as one population entity when the question expresses them as one eligibility phrase. Record genuinely separate contextual elements separately, such as an operating context, a diagnostic reference standard, a model strain, or an adjustment variable. Account for treatment direction or negation where the question specifies it.

Preferred types are `population`, `organism`, `cell`, `condition`, `intervention`, `exposure`, `measurement`, `mechanism`, `material`, `context`, `study_design`, `assay`, and `attribute`. Preferred roles are `population`, `intervention`, `comparator`, `exposure`, `outcome`, `condition`, `reference_standard`, `mediator`, `context`, `species`, `strain`, `sex`, `study_design`, `measurement_method`, `exclusion`, and `adjustment`. Prefer the nearest category to an improvised generic label.

Preferred predicates are `compares_with`, `evaluates`, `associated_with`, `affects`, `uses_reference_standard`, `mediates`, `measured_by`, `adjusted_for`, `excludes`, `has_characteristic`, `occurs_in`, and `reported_by`. `evaluates` is a neutral question about a measure under a named intervention; `associated_with` preserves associational wording; `affects` records an explicitly asked effect, not a demonstrated result. `mediates` connects a mechanism to a named outcome and may name an upstream exposure using `via`. `compares_with` is symmetric when the question supplies no directional result. Endpoints in a comparison are attached to the first named arm in the annotation convention, and apply to the comparison as a whole.

`evidence` for an entity is a list of verbatim fragments from the question. Multiple fragments are allowed when one shared procedure name applies to two separately worded arms. For a constraint, use one verbatim supporting string. Use `numeric` or `temporal` kind, singular unit labels such as `year`, `hour`, `ppb`, and `kPa`, and an operator from `eq`, `lt`, `lte`, `gt`, `gte`, `within`, `duration`, `range`, or `season`. `range` uses `value` as the lower bound and `max` as the upper bound. Attach each constraint to the scientific entity it modifies. Include `anchor` only when the starting event is named explicitly, such as `baseline` or `surgery`. An unresolved entity may retain the given words and be listed in `uncertainties`.
