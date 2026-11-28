"use strict";

const labKinds = {continuous:"Continuous measurements", qpcr:"qPCR Ct values", western:"Western blot densitometry"};
const assayFiles = {continuous:"continuous measurement", qpcr:"qPCR", western:"western blot"};
const labSources = {real:"Observed lab data", synthetic:"SYNTHETIC – practice data", simulated:"SIMULATED – virtual mouse"};
const labEffectScales = {percentage_points:"percentage points", percent_change:"percent change", log2_fold:"log₂ fold change"};
const labDecimal = new Intl.NumberFormat("en", {minimumFractionDigits:1, maximumFractionDigits:1, useGrouping:false});

function labKitKind(filename) {
  return /^run-kit-[0-9a-f]{16}-(continuous|qpcr|western)(?: \([1-9]\d*\))?\.(?:csv|xlsx)$/.exec(filename)?.[1] || "";
}

function labChoice(value, label, selected) {
  return '<option value="' + escapeHTML(value) + '"' + (value === selected ? " selected" : "") + '>' +
    escapeHTML(label) + '</option>';
}

function labStamp(kind) {
  return '<span class="lab-stamp" data-source="' + escapeHTML(kind) + '">' + escapeHTML(labSources[kind]) + '</span>';
}

function labButton(action, text, value = "", classes = "secondary") {
  return '<button type="button" class="' + classes + '" data-lab-action="' + action + '" value="' + escapeHTML(value) +
    '">' + escapeHTML(text) + '</button>';
}

async function labEncode(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let encoded = "";
  for (let offset = 0; offset < bytes.length; offset += 32768) {
    encoded += String.fromCharCode(...bytes.subarray(offset, offset + 32768));
  }
  return btoa(encoded);
}

function labUploadFiles(drafts) {
  return drafts.map(({filename, data, kind, sheet, mapping, labels}) => {
    const file = {filename, data, kind};
    if (sheet) file.sheet = sheet;
    if (mapping) {
      const clean = {};
      for (const {field, source, target} of labels) {
        if (!source.trim() || !target) throw new Error("Fill in both sides of each label mapping or remove the row.");
        clean[field] ||= Object.create(null);
        if (Object.hasOwn(clean[field], source.trim())) throw new Error("Map each source label only once.");
        clean[field][source.trim()] = target;
      }
      file.mapping = {...mapping, labels:clean};
    }
    return file;
  });
}

function labMappedFile(file, draft, schema, index) {
  const mapping = draft.mapping || file.mapping;
  const fields = schema.fields[draft.kind];
  const labelSets = {group:schema.groups, time_point:schema.time_points};
  const outcomes = Object.entries(schema.outcomes).filter(([,item]) => item.kind === draft.kind);
  if (draft.kind !== "continuous") labelSets.outcome = outcomes.map(([name]) => name);
  const sheet = file.sheets?.length > 1 ?
    '<label>Excel worksheet<select data-lab-sheet="' + index + '">' +
    file.sheets.map(name => labChoice(name, name, draft.sheet || file.sheet)).join("") + '</select></label>' : '';
  if (draft.sheet && draft.sheet !== file.sheet) {
    return '<div class="lab-mapping-body">' + sheet + '<p>Inspect the selected sheet to see its columns.</p></div>';
  }
  const columns = fields.map(field => '<label>' + escapeHTML(field.label) + (field.required ? ' <small>Required</small>' : '') +
    '<select data-lab-source="' + index + '" data-lab-column="' + escapeHTML(field.key) + '">' +
    labChoice("", "Unmapped", mapping.columns[field.key]) +
    file.columns.map(column => labChoice(column, column, mapping.columns[field.key])).join("") + '</select></label>').join("");
  const units = outcomes.map(([name, item]) => '<label>' + escapeHTML(name) + ' units' +
    '<input maxlength="80" data-lab-source="' + index + '" data-lab-unit="' + escapeHTML(name) + '" value="' +
    escapeHTML(mapping.units[name] || "") + '" placeholder="' + escapeHTML(item.unit || "Enter if missing from the file") +
    '"></label>').join("");
  if (file.run_kit_id) {
    return '<p>Matched to the locked run-kit template.</p>' +
      (units ? '<details><summary>Supply units missing from the file</summary><div class="lab-fields">' + units +
        '</div></details>' : '');
  }
  const names = {group:"Group", time_point:"Time point", outcome:"Outcome"};
  const aliases = Object.entries(labelSets).map(([field, values]) =>
    '<div class="lab-alias"><strong>' + names[field] + ' labels</strong>' +
    draft.labels.map((row, rowIndex) => row.field === field ?
      '<div class="lab-alias-row" data-lab-label-row="' + rowIndex + '" data-lab-source="' + index + '">' +
      '<label>Label in file<input data-lab-alias="source" value="' + escapeHTML(row.source) + '"></label>' +
      '<label>Locked label<select data-lab-alias="target">' + labChoice("", "Choose a label", row.target) +
      values.map(value => labChoice(value, value, row.target)).join("") + '</select></label>' +
      labButton("remove-alias", "Remove", index + "/" + rowIndex, "quiet") + '</div>' : '').join("") +
    labButton("alias", "Add " + names[field].toLowerCase() + " label", index + "/" + field, "quiet") + '</div>').join("");
  return '<details class="lab-mapping" open><summary>Match columns and check units</summary><div class="lab-mapping-body">' +
    sheet + '<div class="lab-fields">' + columns + '</div>' +
    (units ? '<details><summary>Supply units missing from the file</summary><div class="lab-fields">' + units + '</div></details>' : '') +
    '<details' + (draft.labels.length ? ' open' : '') + '><summary>Match different group, time or outcome labels</summary>' +
    '<p>Enter the label exactly as it appears in the file, then choose its name in the design.</p>' + aliases +
    '</details></div></details>';
}

function labIssues(preview, acknowledged, dirty) {
  if (!preview) return "";
  const errors = preview.issues.filter(issue => issue.severity === "error");
  const warnings = preview.issues.filter(issue => issue.severity === "warning");
  const issue = item => '<p>' + escapeHTML(item.message) + '</p>' + (item.file || item.sample_rows?.length ?
    '<small>' + escapeHTML([item.file, item.sample_rows?.length ? "Rows " + item.sample_rows.join(", ") : ""]
      .filter(Boolean).join(" · ")) + '</small>' : '');
  const blocked = dirty || errors.length || warnings.some(item => !acknowledged.has(item.id));
  return '<div class="lab-review" data-lab-reviewed><h3 tabindex="-1">Review this upload</h3><p>' + preview.row_count +
    (errors.length ? ' measurements read in this preview.</p>' : ' measurements ready for review.</p>') +
    (preview.run_kit_id && !errors.length ? '<p>These measurements will be linked to the run kit.</p>' : '') +
    (errors.length ? '<div class="lab-issues lab-errors"><h4>Fix before saving</h4><ul>' +
      errors.map(item => '<li>' + issue(item) + '</li>').join("") + '</ul></div>' : '') +
    (warnings.length ? '<div class="lab-issues"><h4>Review and acknowledge</h4><ul>' +
      warnings.map(item => '<li><label><input type="checkbox" data-lab-warning="' + escapeHTML(item.id) + '"' +
        (acknowledged.has(item.id) ? ' checked' : '') + '><span>' + issue(item) + '</span></label></li>').join("") + '</ul></div>' : '') +
    '<p data-lab-dirty' + (dirty ? "" : " hidden") + '>Review the updated mapping before saving.</p>' +
    '<button type="button" class="primary" data-lab-action="confirm"' + (blocked ? ' disabled' : '') + '>Save confirmed measurements</button></div>';
}

function labImport(base, version, drafts, preview, kind, observedAt, acknowledged, dirty) {
  const schema = version.fields;
  const kinds = Object.keys(schema.fields);
  const files = drafts.map((draft, index) => {
    const file = preview?.files[index];
    return '<div class="lab-file"><div class="lab-file-title"><strong>' + escapeHTML(draft.filename) + '</strong>' +
      labButton("remove", "Remove", index, "quiet") + '</div><label>Measurement type<select data-lab-kind="' + index + '">' +
      labChoice("", "Choose measurement type", draft.kind) +
      kinds.map(value => labChoice(value, labKinds[value], draft.kind)).join("") + '</select></label>' +
      (file?.kind === draft.kind ? labMappedFile(file, draft, schema, index) : '') + '</div>';
  }).join("");
  return lcPanel("Bring in your measurements",
    '<p>Start from the locked design template or map your own CSV or Excel columns. Files must total 8 MiB or less.</p>' +
    '<div class="lab-tools">' + kinds.map(value =>
      '<a class="secondary" href="' + base + '/template/' + value + '" download>' + escapeHTML(labKinds[value]) + ' template</a>').join("") +
    '</div><fieldset class="lab-import-controls"><legend>Measurement files</legend>' +
    '<div class="lab-fields"><label>Data source<select data-lab-data-kind><option value="">Choose the source</option>' +
    ["real","synthetic"].map(value => labChoice(value, labSources[value], kind)).join("") + '</select></label>' +
    '<label' + (kind === "real" ? "" : " hidden") + '>Earliest collection in this upload (optional)<input type="datetime-local" data-lab-observed value="' +
    escapeHTML(observedAt) + '"><small>Calibration checks forecasts saved before any of these measurements were collected.</small></label></div>' +
    '<label class="lab-picker">Choose CSV, TSV or Excel files<input type="file" data-lab-files accept=".csv,.tsv,.xlsx" multiple></label>' +
    files + '<div class="lab-tools">' + labButton("inspect", preview ? "Review updated mapping" : "Inspect files", "", preview ? "secondary" : "primary") +
    '</div>' + labIssues(preview, acknowledged, dirty) + '</fieldset>');
}

function labDate(value) {
  return value ? new Date(value).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"}) : "";
}

function labSaved(state) {
  if (!state.datasets.length && !state.runs.length) return "";
  const describe = item => {
    const rows = Number.isInteger(item.row_count) ? item.row_count + (item.row_count === 1 ? ' row' : ' rows') : 'Row count unavailable';
    return '<div>' + labStamp(item.data_kind) + '<strong>' + escapeHTML(item.files?.join(", ") || "File name unavailable") +
      '</strong><small>' + escapeHTML([rows, labDate(item.created), item.run_kit_id && 'Run-kit template'].filter(Boolean).join(' · ')) + '</small></div>';
  };
  const datasets = state.datasets.map(item => '<li>' + describe(item) +
    labButton("run", "Run locked analysis", item.id, "primary") + '</li>').join("");
  const runs = state.runs.map(item => '<li>' + describe(item) +
    labButton("result", "View results", item.id) + '</li>').join("");
  return lcPanel("Saved measurements and analyses",
    (datasets ? '<h3>Confirmed measurements</h3><ul class="lab-saved">' + datasets + '</ul>' : '') +
    (runs ? '<h3>Previous analyses</h3><ul class="lab-saved">' + runs + '</ul>' : ''));
}

function labAddSaved(items, item) {
  return items.some(saved => saved.id === item.id) ? items :
    [item, ...items].sort((a, b) => b.created.localeCompare(a.created));
}

function labNumber(value) {
  return Number.isFinite(value) ? String(value) : "Unavailable";
}

function labEffect(value) {
  if (!Number.isFinite(value)) return labNumber(value);
  const decimal = labDecimal.format(value);
  if (Math.abs(Number(decimal)) >= 100) return String(Number(value.toPrecision(3)));
  return Number(decimal) === 0 ? "0.0" : decimal;
}

function labPValue(value, adjusted = false) {
  if (!Number.isFinite(value)) return "";
  const label = adjusted ? "Adjusted p" : "p";
  return value < 0.001 ? label + " < 0.001" : label + " = " + value.toFixed(3).replace(/0$/, "");
}

function labInterval(value) {
  return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite);
}

function labStats(test, showReadout, effectUnit) {
  const ci = interval => Array.isArray(interval) && interval.length === 2 ? interval.map(labNumber).join(" to ") : "Unavailable";
  const effect = test.effect_size;
  const context = test.interaction_context;
  const unit = effectUnit ? ' ' + escapeHTML(effectUnit) : '';
  const strata = context ? '<div><dt>Without ' + escapeHTML(context.factor_b) + '</dt><dd>' +
    labNumber(context.without) + unit + '</dd></div><div><dt>With ' + escapeHTML(context.factor_b) + '</dt><dd>' +
    labNumber(context.with) + unit + '</dd></div>' : '';
  const intervalLabel = test.interval_adjustment ? "95% " + test.interval_adjustment + " confidence interval" : "95% confidence interval";
  return '<li><strong>' + escapeHTML(test.label) + '</strong>' +
    (showReadout && test.text ? '<p>' + escapeHTML(test.text) + '</p>' : '') + '<p>' + escapeHTML(test.test) +
    (test.time_point ? " · " + escapeHTML(test.time_point) : "") + '</p><dl class="lab-stats">' +
    '<div><dt>p-value</dt><dd>' + labNumber(test.p) + '</dd></div>' +
    (Number.isFinite(test.p_adjusted) ? '<div><dt>Adjusted p-value</dt><dd>' + labNumber(test.p_adjusted) + '</dd></div>' : '') +
    (Number.isFinite(test.statistic) ? '<div><dt>Test statistic</dt><dd>' + labNumber(test.statistic) + '</dd></div>' : '') +
    (Number.isFinite(test.effect) ? '<div><dt>Effect</dt><dd>' + labNumber(test.effect) +
      unit + '</dd></div><div><dt>' + escapeHTML(intervalLabel) +
      '</dt><dd>' + ci(test.interval) + '</dd></div>' : '') + strata +
    (effect ? '<div><dt>' + escapeHTML(effect.name) + '</dt><dd>' + labNumber(effect.value) +
      '</dd></div><div><dt>Effect size interval</dt><dd>' + ci(effect.interval) + '</dd></div>' : '') + '</dl>' +
    (test.adjustment ? '<p>' + escapeHTML(test.adjustment) + '</p>' : '') +
    (test.reason ? '<p>' + escapeHTML(test.reason) + '</p>' : '') +
    (effect?.method ? '<p>' + escapeHTML(effect.method) + '</p>' : '') + '</li>';
}

function labNotes(items) {
  const rows = !items ? [] : Array.isArray(items) ? items : [items];
  const notes = rows.map(row => typeof row === "string" ? row :
    [row.animal_id, row.exclude_reason || row.message || row.reason || row.description || row.detail,
      row.time_point].filter(Boolean).join(" · ")).filter(Boolean);
  return notes.length ? '<ul class="lc-list">' + notes.map(note => '<li>' + escapeHTML(note) + '</li>').join("") + '</ul>' : '';
}

function labAssumptions(checks = {}) {
  const normality = checks.normality, reference = checks.reference_gene, flagged = checks.influential_points || [];
  if (!normality && !reference && !flagged.length && !checks.mixed_model) return "";
  const normalityCheck = normality ? '<p>' + escapeHTML(normality.test) +
    (Number.isFinite(normality.p) ? ' · p = ' + labNumber(normality.p) : '') +
    (Number.isFinite(normality.n) ? ' · n = ' + labNumber(normality.n) : '') + '</p><p>' + escapeHTML(normality.note) + '</p>' : '';
  const variance = checks.zero_variance_cell ? '<p>At least one group and visit has zero measured variance.</p>' :
    (Number.isFinite(checks.variance_ratio) ? '<p>Largest to smallest variance ratio ' + labNumber(checks.variance_ratio) + '.</p>' : '');
  const influential = flagged.length ? '<details class="lc-disclosure"><summary>' + flagged.length +
    ' flagged animal measurements</summary><p>' + escapeHTML(checks.flag_rule) + '</p><ul class="lc-list">' +
    flagged.map(point => '<li>' + escapeHTML(point.animal_id) + ' · ' + escapeHTML(point.group) + ' · ' +
      escapeHTML(point.time_point) + '<p>Value ' + labNumber(point.value) + ' · Mean shift if left out ' +
      labNumber(point.leave_one_out_mean_change) + '</p></li>').join("") + '</ul></details>' :
    '<p>No influential measurements were flagged by the available checks.</p>';
  const gene = reference ? '<details class="lc-disclosure"' + (reference.warning ? ' open' : '') +
    '><summary>Reference gene stability</summary><p>Exploratory p-value ' + labNumber(reference.p) + '</p>' +
    (reference.warning ? '<p>' + escapeHTML(reference.warning) + '</p>' : '') +
    (reference.note ? '<p>' + escapeHTML(reference.note) + '</p>' : '') +
    '<ul class="lc-list">' + Object.entries(reference.group_means || {}).map(([name, value]) =>
      '<li>' + escapeHTML(name) + ' · Mean reference Ct ' + labNumber(value) + '</li>').join("") + '</ul></details>' : '';
  return '<section class="lab-assumptions"><h4>Assumption checks</h4>' + normalityCheck + variance + influential + gene +
    (checks.mixed_model ? '<p>' + escapeHTML(checks.mixed_model) + '</p>' : '') + '</section>';
}

function labMethods(methods = {}) {
  if (!methods.locked_test) return "";
  const values = [methods.comparison, methods.assessment_time, Number.isFinite(methods.alpha) ? "α " + methods.alpha : "",
    methods.multiplicity].filter(Boolean);
  return '<h4>Methods</h4><p><strong>' + escapeHTML(methods.locked_test) + '</strong></p><p>' +
    escapeHTML(values.join(" · ")) + '</p>' + (methods.transformation ? '<p>' + escapeHTML(methods.transformation) + '</p>' : '') +
    (methods.longitudinal ? '<p>Trajectory test · ' + escapeHTML(methods.longitudinal.test) + '</p>' : '');
}

function labOutcomeReadout(outcome, test) {
  if (outcome.assay_uploaded === false) return "No " + (assayFiles[outcome.assay] || "measurement") + " file uploaded";
  const adjusted = Boolean(test?.adjustment) || Number.isFinite(test?.p_adjusted);
  const p = adjusted ? test.p_adjusted : test?.p;
  const pText = labPValue(p, adjusted);
  const thresholdP = test?.adjustment ? test.p_adjusted : test?.p;
  const inconclusive = Number.isFinite(thresholdP) && thresholdP >= outcome.methods?.alpha ?
    " The result is inconclusive at the locked threshold." : "";
  const reason = outcome.unavailable_reason || test?.unavailable_reason;
  const missingP = reason || "The locked test could not estimate a p-value. Check group coverage and measurement variation.";
  if (outcome.assay === "qpcr") {
    const fold = outcome.fold_change_readout;
    if (!fold?.estimates?.length) return reason || "Fold change could not be estimated. Check the target and reference Ct values.";
    const estimates = fold.estimates.map(({value, label}) => {
      const rounded = labEffect(value);
      const direction = rounded === "1.0" && value !== 1 ? (value < 1 ? " (slightly lower)" : " (slightly higher)") : "";
      const ratio = value < .05 ? "less than 0.1×" : rounded + "×" + direction;
      return label ? ratio + " " + label : ratio;
    });
    const values = estimates.length > 1 ? estimates.slice(0, -1).join(", ") + " and " + estimates.at(-1) : estimates[0];
    const comparison = fold.comparison.startsWith("relative to ") ? " " + fold.comparison : " for " + fold.comparison;
    const visit = fold.visit ? " at " + fold.visit : "";
    return "Estimated fold change" + comparison + visit + " was " + values + "." +
      (pText ? " " + pText + "." : " " + missingP) + inconclusive;
  }
  if (!test || (!pText && !Number.isFinite(test.effect) && !test.interaction_context)) return missingP;
  const context = test.interaction_context;
  const unit = outcome.effect_unit ? " " + outcome.effect_unit : "";
  let readout = test.label + ".";
  if (context) {
    const {factor_a, factor_b, without, with:withFactor} = context;
    const visit = test.time_point ? "At " + test.time_point + ", " : "In these measurements, ";
    const change = without * withFactor < 0 ? "changed direction" : "was " +
      (Math.abs(withFactor) > Math.abs(without) ? "larger" : Math.abs(withFactor) < Math.abs(without) ? "smaller" : "the same size");
    readout = visit + "the estimated effect of " + factor_a + " " + change + " with " + factor_b + ". " +
      "The effect was " + labEffect(without) + unit + " without " + factor_b + " and " +
      labEffect(withFactor) + unit + " with it.";
  }
  if (Number.isFinite(test.effect)) readout += " Estimated difference " + labEffect(test.effect) + unit + ".";
  if (labInterval(test.interval)) {
    const label = test.interval_adjustment ? test.interval_adjustment + " " : "";
    readout += " " + (test.confidence_level ?? 95) + "% " + label + "confidence interval " +
      test.interval.map(labEffect).join(" to ") + ".";
  }
  return readout + (pText ? " " + pText + "." : " " + missingP) + inconclusive;
}

function labOutcome(outcome) {
  const primary = outcome.tests.find(test => test.contrast === "interaction") ||
    outcome.tests.find(test => test.prespecified) || outcome.tests.find(test => test.role === "primary" || test.role === "secondary_outcome");
  const readout = labOutcomeReadout(outcome, primary);
  const lead = '<article class="lab-outcome"><h3>' + escapeHTML(outcome.outcome) + '</h3><p>' + escapeHTML(readout) + '</p>';
  if (outcome.assay_uploaded === false) return lead + '</article>';
  const issues = labNotes(outcome.issues?.filter(issue => issue !== outcome.unavailable_reason));
  const exclusions = labNotes(outcome.exclusions), methods = labMethods(outcome.methods);
  const flagged = outcome.assumptions?.influential_points?.length || 0;
  const cautions = [flagged ? flagged + (flagged === 1 ? " measurement flagged for review." : " measurements flagged for review.") : "",
    outcome.assumptions?.reference_gene?.warning || ""].filter(Boolean);
  const showQuartiles = outcome.summary_statistic === "median_iqr";
  const summaries = outcome.group_summaries.map(row =>
    '<li><strong>' + escapeHTML(row.group) + '</strong> · ' + escapeHTML(row.time_point) + '<p>n = ' + labNumber(row.n) +
    ' · Mean ' + labNumber(row.mean) + ' · SD ' + labNumber(row.sd) +
    (showQuartiles ? ' · Median ' + labNumber(row.median) + ' · IQR ' + labNumber(row.q1) + '–' + labNumber(row.q3) : '') +
    '</p></li>').join("");
  return lead +
    (issues ? '<div class="lab-issues"><h4>Measurement issues</h4>' + issues + '</div>' : '') +
    (cautions.length ? '<p class="lab-brief-check">' + escapeHTML(cautions.join(" ")) + '</p>' : '') +
    '<details class="lc-disclosure"><summary>Show statistics and checks</summary>' +
    labAssumptions(outcome.assumptions) +
    (summaries ? '<h4>Group summaries' + (outcome.plot_unit ? ' · ' + escapeHTML(outcome.plot_unit) : '') +
      '</h4><ul class="lc-list">' + summaries + '</ul>' : '') +
    (outcome.tests.length ? '<h4>Planned tests</h4><ul class="lc-list">' +
      outcome.tests.map(test => labStats(test, test !== primary, outcome.effect_unit)).join("") + '</ul>' : '') +
    (exclusions ? '<h4>Researcher-confirmed exclusions</h4>' + exclusions : '') +
    methods + '</details></article>';
}

function labFigureURL(base, source, identifier, format, selected, annotate, preview = false) {
  const query = new URLSearchParams();
  for (const name of selected) query.append("outcome", name);
  if (annotate) query.set("annotate", "1");
  if (format === "svg" && preview) query.set("preview", "1");
  return base + "/figure/" + source + "/" + encodeURIComponent(identifier) + "/" + format + "?" + query;
}

function labFigurePanel(base, source, identifier, outcomes, kind) {
  const selected = outcomes.slice(0, 4);
  if (!selected.length) return "";
  return '<div class="lab-figure" data-lab-figure="' + source + '" data-id="' + escapeHTML(identifier) + '" data-kind="' +
    escapeHTML(kind) + '"><fieldset><legend>Figure 1 panels</legend><p>Choose up to four outcomes. Panels follow the list order.</p>' +
    '<div class="lab-panel-choices">' + outcomes.map(name => '<label><input type="checkbox" data-lab-figure-outcome value="' +
      escapeHTML(name) + '"' + (selected.includes(name) ? ' checked' : '') + '> ' + escapeHTML(name) + '</label>').join("") + '</div>' +
    (source === "lab" ? '<label class="lab-inline"><input type="checkbox" data-lab-annotate> Show a planned p-value when available</label>' : '') +
    '</fieldset><div class="lab-tools">' + labButton("figure", "Preview figure") +
    '<span data-lab-figure-error class="form-error" role="alert"></span></div><div data-lab-figure-output></div></div>';
}

function labComparisonStats(values, unit) {
  const rows = values.filter(([, value]) => Number.isFinite(value) || labInterval(value));
  if (!rows.length) return "";
  return '<details class="lc-disclosure"><summary>Show comparison statistics</summary><dl class="lab-stats">' +
    rows.map(([label, value]) => '<div><dt>' + escapeHTML(label) + '</dt><dd>' +
      (Array.isArray(value) ? value.map(labNumber).join(" to ") : labNumber(value)) +
      (unit ? ' ' + escapeHTML(unit) : '') + '</dd></div>').join("") + '</dl></details>';
}

function labCompare(result, projectId) {
  const comparisons = result.comparisons || [];
  const withoutForecast = (result.outcomes || []).filter(outcome => !comparisons.some(item => item.outcome === outcome.outcome));
  const eligible = comparisons.some(item => item.eligible);
  const coverage = result.calibration?.checked ?
    '<p>' + result.calibration.covered + ' of ' + result.calibration.checked + ' previously checked effects fell inside their prediction intervals.</p>' : '';
  const positions = {inside:"Inside the forecast range", below:"Below the forecast range", above:"Above the forecast range"};
  const rows = comparisons.map(item => {
    const unit = labEffectScales[item.scale] || item.scale;
    const score = result.forecast_scores?.find(s => s.forecast_id === item.forecast_id && s.arm === item.group);
    return '<li><strong>' + escapeHTML(item.outcome) + ' · ' +
      escapeHTML(item.visit) + '</strong><p>' + escapeHTML(item.group) + ' versus ' + escapeHTML(item.control) +
      ' · ' + escapeHTML(positions[item.position] || "Forecast comparison") + '</p><p>' +
      (result.data_kind === "synthetic" ? 'Synthetic effect ' : 'Observed effect ') + labEffect(item.effect) + ' ' +
      escapeHTML(unit) + ' · Predicted ' + labEffect(item.predicted) + ' (' +
      item.interval.map(labEffect).join(" to ") + ')</p>' +
      (item.effect_basis ? '<p>' + escapeHTML(item.effect_basis) + '</p>' : '') +
      (score ? '<p>Forecast scored · Absolute error ' + labEffect(score.absolute_error) + ' ' + escapeHTML(unit) +
        ' · Direction ' + (score.direction_correct ? 'matched' : 'differed') + '.</p>' : '') +
      (item.position === "inside" ? '<p>This effect agrees with the size and uncertainty of the saved forecast.</p>' :
        '<p>This effect ' + (item.position === "below" ? "falls below" : "exceeds") +
        ' the saved prediction interval. Review the treatment, measurements and forecast assumptions.</p>') +
      (item.calibration_note ? '<small>' + escapeHTML(item.calibration_note) + '</small>' : '') +
      labComparisonStats([["Measured effect", item.effect], ["Forecast effect", item.predicted],
        ["Prediction interval", item.interval]], unit) + '</li>';
  }).join("");
  return lcPanel("Compare with the virtual mouse",
    (rows ? '<ul class="lc-list">' + rows + '</ul>' :
      '<p>Save a supported forecast for the checked groups, outcome and visit to compare with these measurements.</p>' +
      (projectId ? '<a class="secondary" href="' + lcHref(projectId, "simulate") + '">Open Simulate</a>' : '')) +
    (comparisons.length && withoutForecast.length ? '<p>No matching interval forecast for ' +
      withoutForecast.map(outcome => escapeHTML(outcome.outcome)).join(", ") + '.</p>' : '') +
    coverage + (eligible ? labButton("calibrate", "Add these measurements to future evidence estimates", result.id) : '') +
    '<p data-lab-calibration-status role="status"></p>');
}

function labLink(url, title) {
  return typeof url === "string" && url.startsWith("https://") ?
    '<a href="' + escapeHTML(url) + '" target="_blank" rel="noopener noreferrer">' + escapeHTML(title) + uiIcon("arrow-up-right") + '</a>' :
    escapeHTML(title);
}

function labRunKitComparison(result) {
  const kit = result.run_kit_comparison;
  if (!kit) return "";
  const supported = entry => labInterval(entry.prediction_interval) || Number.isFinite(entry.model_forecast?.effect);
  const entries = kit.entries || [];
  const missing = entries.filter(entry => !supported(entry));
  const count = kit.unavailable_count ?? missing.length;
  const reasons = kit.unavailable_reasons || missing.map(entry => entry.reason);
  const why = [...new Set(reasons.filter(Boolean).map(reason => reason.replace(/[.!?]$/, "")))].join(" · ") ||
    "the saved evidence does not support these settings";
  const unavailable = count ? '<p>No prediction available for ' + count +
    (count === 1 ? ' comparison (' : ' comparisons (') + escapeHTML(why) + ')</p>' : '';
  const rows = entries.filter(supported).map(entry => {
    const scale = labEffectScales[entry.scale] || entry.scale || "";
    const unit = escapeHTML(scale);
    const observed = entry.observed ? '<p><strong>' + labEffect(entry.observed.effect) + ' ' + unit +
      '</strong></p><small>' + labNumber(entry.observed.group_n) + ' in ' + escapeHTML(entry.group) +
      ' · ' + labNumber(entry.observed.control_n) + ' in ' + escapeHTML(entry.comparator) + '</small>' :
      '<p>' + escapeHTML(entry.observed_note || "No comparable measurements for this visit.") + '</p>';
    const model = entry.model_forecast, check = model?.validation;
    const hasModel = Number.isFinite(model?.effect);
    const fitted = hasModel ? '<p><strong>' + labEffect(model.effect) + ' ' + unit + '</strong><br>Fitted point forecast</p>' +
      (Number.isInteger(model.training_studies) ? '<p>Point estimate from ' + model.training_studies +
        (model.training_studies === 1 ? ' training study.</p>' : ' training studies.</p>') : '') +
      (Number.isFinite(check?.mae) ? '<p>Held-out mean absolute error was <strong>' + labEffect(check.mae) +
        ' EF points</strong>' + (Number.isFinite(check.null_mae) ? ' versus ' + labEffect(check.null_mae) +
          ' assuming no effect' : '') + (Number.isInteger(check.visits) && Number.isInteger(check.studies) ?
          ' across ' + check.visits + ' visits in ' + check.studies + (check.studies === 1 ? ' external study' : ' external studies') : '') +
        '.</p>' : '') + '<p>Prediction interval unavailable for the fitted model.</p>' +
      (entry.forecast_note ? '<p><small>' + escapeHTML(entry.forecast_note) + '</small></p>' : '') : '';
    const intervalEffect = entry.interval_effect ?? (hasModel ? undefined : entry.predicted);
    const intervalLabel = entry.case === "additive" ? "Conditional 95% prediction interval" : "95% prediction interval";
    const interval = labInterval(entry.prediction_interval) ? '<p><strong>' +
      entry.prediction_interval.map(labEffect).join(' to ') + ' ' + unit + '</strong><br>' +
      (hasModel ? 'Pooled evidence · ' : '') + intervalLabel + '</p>' +
      (Number.isFinite(intervalEffect) ? '<p>Estimated effect ' + labEffect(intervalEffect) + ' ' + unit + '</p>' : '') +
      [entry.assumption, ...(entry.warnings || [])].filter(Boolean).map(note => '<p><small>' + escapeHTML(note) + '</small></p>').join("") :
      '';
    const stats = labComparisonStats([["Measured effect", entry.observed?.effect],
      ["Fitted forecast", model?.effect], ["Held-out mean absolute error", check?.mae], ["No-effect mean absolute error", check?.null_mae],
      ["Pooled effect", intervalEffect], ["Pooled prediction interval", entry.prediction_interval]], scale);
    return '<li><strong>' + escapeHTML(entry.outcome) + ' · ' + escapeHTML(entry.visit) + '</strong><p>' +
      escapeHTML(entry.group) + ' versus ' + escapeHTML(entry.comparator) + '</p><div class="lab-fields"><div>' +
      labStamp(result.data_kind) + observed + '</div><div>' + labStamp("simulated") + fitted + interval +
      '</div></div>' + stats + '</li>';
  }).join("");
  const timing = kit.timing_note ? '<p>' + escapeHTML(kit.timing_note) + '</p>' : '';
  return lcPanel("Compare with the run kit dry run", timing + (rows ? '<ul class="lc-list">' + rows + '</ul>' : '') +
    (unavailable || (!rows && kit.reason ? '<p>' + escapeHTML(kit.reason) + '</p>' : '')));
}

function labTranslation(translation) {
  if (!translation) return "";
  const meta = translation.metadata || {};
  const results = (translation.outcomes || []).map(item => {
    const pair = item.ortholog;
    const evidence = (item.evidence || []).map(record => '<li>' + labLink(record.url, record.title) +
      '<p>' + escapeHTML([record.kind, record.direction, record.consistency].filter(Boolean).join(" · ")) + '</p>' +
      (record.by ? '<small>' + escapeHTML(record.by) + '</small>' : '') + '</li>').join("");
    return '<article class="lab-outcome"><h3>' + escapeHTML(item.outcome) + '</h3>' +
      (pair ? '<p>Mouse <strong>' + escapeHTML(pair.mouse) + '</strong> maps to human <strong>' +
        escapeHTML(pair.human) + '</strong> · ' + escapeHTML(pair.mgi) + ' · ' + escapeHTML(pair.hgnc) + '</p>' : '') +
      (evidence ? '<ul class="lc-list">' + evidence + '</ul>' : '<p>No matching human evidence was saved in Know.</p>') + '</article>';
  }).join("");
  return lcPanel("Check the human evidence", '<p>Consistency check, not proof. This uses the human evidence already saved in Know.</p>' +
    results + '<details class="lc-disclosure"><summary>Orthology source and date</summary><p>' +
    labLink(meta.source, meta.publisher || "MGI orthology report") +
    (meta.retrieved ? ' · Retrieved ' + escapeHTML(meta.retrieved.slice(0, 10)) : '') + '</p>' +
    labButton("orthology", "Refresh from MGI") + '</details>');
}

function labResult(base, result, projectId) {
  if (!result) return "";
  const review = labNotes(result.reviewer?.findings || result.reviewer);
  const verdicts = {reject:"Blocking concerns", "accept with caveats":"Concerns to review", accept:"No major concerns flagged"};
  const outcomes = result.outcomes || [];
  const names = outcomes.filter(outcome => {
    const visits = new Set((outcome.plot_points || []).filter(point => Number.isFinite(point.value)).map(point => point.time_point));
    return visits.has(outcome.assessment_time) || (outcome.assay === "continuous" && visits.size > 1);
  }).map(outcome => outcome.outcome);
  const sealedForecasts = result.run_kit_comparison && !result.comparisons?.length ? "" : labCompare(result, projectId);
  return '<section data-lab-result data-agent-analysis="' + escapeHTML(result.id || "") + '" tabindex="-1">' +
    lcPanel("Results from the locked plan", labStamp(result.data_kind) +
      (names.length ? '<div class="lab-tools">' + labButton("figure-section", "Build a figure") + '</div>' : '') +
      outcomes.map(labOutcome).join("") +
      (result.reviewer ? '<details class="lc-disclosure"><summary>Reviewer 2 checks</summary>' +
        '<p>' + escapeHTML([verdicts[result.reviewer.verdict], result.reviewer.by].filter(Boolean).join(" · ")) + '</p>' + review + '</details>' : '')) +
    (names.length ? '<div data-lab-figure-section tabindex="-1">' +
      lcPanel("Build and export a figure", labFigurePanel(base, "lab", result.id, names, result.data_kind)) + '</div>' : '') +
    labRunKitComparison(result) + sealedForecasts + labTranslation(result.translation) + '</section>';
}

function labConsentCard(projectId) {
  return lcPanel("Before your first lab upload",
    '<p>When you confirm a lab upload, hippo saves the checked measurements, filename and column mapping privately in your account on an encrypted server. Keep your original spreadsheet. Other researchers cannot open your account. Authorised service operators can access stored data when maintaining the server and its encrypted backups.</p>' +
    '<p>When you request AI help, it may see your results (averages and statistics), never your rows.</p>' +
    '<p><a href="#data-flow/' + encodeURIComponent(projectId) + '" target="_blank" rel="noopener">Where your data goes</a></p>' +
    '<div class="lab-tools">' + labButton("consent", "Continue", "", "primary") + labButton("practice", "Use practice data") + '</div>');
}

async function openLabStage(p, live) {
  const base = lcPath(p.id, "/analyse");
  let state = await api(base);
  if (!live()) return;
  if (!state.version) {
    content.innerHTML = lcHeader(p, "Lock your design before bringing in measurements.", "analyse") +
      lcPanel("Prepare your study template", '<p>A locked design defines the groups, visits and outcomes in your template.</p>' +
        '<a class="primary" href="' + lcHref(p.id, "design") + '">Open Design</a>');
    return;
  }
  content.innerHTML = lcHeader(p, "Turn your measurements into study results.", "analyse") +
    '<div id="lab-stage"><p class="lab-status" role="status"></p><p class="form-error" role="alert"></p>' +
    '<div data-lab-workspace></div></div>';
  const host = document.querySelector("#lab-stage"), workspace = host.querySelector("[data-lab-workspace]");
  const status = host.querySelector("[role=status]"), error = host.querySelector("[role=alert]");
  const drafts = [], acknowledged = new Set();
  let kind = "", observedAt = "", preview = null, result = null, busy = false, dirty = false;
  let revision = 0;

  function paint() {
    const {version, virtual} = state;
    workspace.innerHTML = '<p class="lab-design-reference">Locked design ' + version.version + ' · ' +
      escapeHTML(version.title) + '</p>' +
      (state.lab_consent_required === true ? (p.demo ? "" : labConsentCard(p.id)) : state.can_upload === true ? labImport(base, version, drafts, preview, kind, observedAt, acknowledged, dirty) :
        lcPanel("Lab measurements", '<p>Use demo or public data in this pilot. Lab file uploads are closed.</p>' +
          '<a class="secondary" href="#tour">Open the practice tour</a>')) +
      labSaved(state) + labResult(base, result, p.id) +
      (virtual ? lcPanel("Preview a figure with virtual data", labStamp("simulated") +
        '<p>These points come from the saved virtual cohort.</p>' +
        labFigurePanel(base, "virtual", virtual.id, [virtual.outcome], "simulated")) : '');
  }

  function confirmReady() {
    const button = host.querySelector("[data-lab-action=confirm]");
    if (button) button.disabled = dirty || preview.issues.some(item =>
      item.severity === "error" || !acknowledged.has(item.id));
  }

  function markDirty(repaint = false) {
    revision++;
    dirty = true;
    acknowledged.clear();
    if (repaint) paint();
    else {
      const notice = host.querySelector("[data-lab-dirty]");
      if (notice) notice.hidden = false;
      host.querySelectorAll("[data-lab-warning]").forEach(box => { box.checked = false; });
      confirmReady();
    }
  }

  async function work(message, operation) {
    if (busy) return;
    busy = true;
    const controls = workspace.querySelector(".lab-import-controls");
    if (controls) controls.disabled = true;
    host.setAttribute("aria-busy", "true");
    status.textContent = message;
    error.textContent = "";
    try {
      await operation();
    } catch (problem) {
      if (live()) {
        status.textContent = "";
        error.textContent = problem.message;
      }
    } finally {
      busy = false;
      if (controls) controls.disabled = false;
      host.removeAttribute("aria-busy");
    }
  }

  function uploadPayload() {
    if (state.can_upload !== true) throw new Error("Lab file uploads are closed in this pilot.");
    if (!kind) throw new Error("Choose observed lab data or synthetic practice data.");
    if (!drafts.length) throw new Error("Choose a CSV, TSV or Excel measurement file.");
    if (drafts.some(file => !file.kind)) throw new Error("Choose a measurement type for each file.");
    return {fingerprint:state.version.fingerprint, data_kind:kind, files:labUploadFiles(drafts)};
  }

  async function inspect() {
    const started = revision;
    const reviewed = await api(base + "/inspect", uploadPayload());
    if (!live() || started !== revision) {
      if (live()) status.textContent = "The mapping changed. Review the current choices.";
      return;
    }
    preview = reviewed;
    dirty = false;
    acknowledged.clear();
    for (const [index, file] of preview.files.entries()) {
      if (!drafts[index].mapping) {
        drafts[index].mapping = {columns:file.mapping.columns, units:file.mapping.units};
      }
    }
    status.textContent = "Check the mappings and measurement issues.";
    paint();
    host.querySelector("[data-lab-reviewed] h3")?.focus();
  }

  async function confirm() {
    if (!preview || dirty) return;
    const data = uploadPayload();
    if (kind === "real" && observedAt) {
      const date = new Date(observedAt);
      if (!Number.isFinite(date.getTime())) throw new Error("Enter a valid collection date and time.");
      data.observed_at = date.toISOString();
    }
    const saved = await api(base + "/confirm", {...data, digest:preview.digest, acknowledged:[...acknowledged]});
    if (!live()) return;
    drafts.length = 0;
    preview = null;
    dirty = false;
    state.datasets = labAddSaved(state.datasets, saved);
    status.textContent = "Measurements confirmed. Choose the saved dataset to run its locked analysis.";
    paint();
    host.querySelector('[data-lab-action="run"][value="' + saved.id + '"]')?.focus();
  }

  function figure(button) {
    const panel = button.closest("[data-lab-figure]");
    const selected = [...panel.querySelectorAll("[data-lab-figure-outcome]:checked")].map(box => box.value);
    const problem = panel.querySelector("[data-lab-figure-error]");
    if (!selected.length || selected.length > 4) {
      problem.textContent = "Choose one to four outcomes.";
      return;
    }
    const annotation = Boolean(panel.querySelector("[data-lab-annotate]")?.checked);
    const url = (format, preview = false) =>
      labFigureURL(base, panel.dataset.labFigure, panel.dataset.id, format, selected, annotation, preview);
    const previewPane = panel.querySelector("[data-lab-figure-output]");
    const links = [["svg","Editable SVG"], ["png","PNG at 300 dpi"], ["pdf","PDF"], ["legend","Figure legend"]];
    problem.textContent = "";
    previewPane.innerHTML = '<figure><img src="' + escapeHTML(url("svg", true)) + '" alt="' +
      escapeHTML(labSources[panel.dataset.kind] + " figure for " + selected.join(", ")) +
      '"><figcaption>' + escapeHTML(labSources[panel.dataset.kind]) + '</figcaption></figure>' +
      '<div class="lab-tools">' + links.map(([format,label]) =>
        '<a class="secondary" href="' + escapeHTML(url(format)) + '" download>' + label + '</a>').join("") + '</div>';
    previewPane.querySelector("img")?.addEventListener("error", () => {
      problem.textContent = "This preview could not be drawn. Check the outcome selection and try again.";
    }, {once:true});
  }

  host.addEventListener("change", event => {
    const field = event.target;
    if (field.matches("[data-lab-files]")) {
      const files = [...field.files];
      if (!files.length) return;
      work("Reading measurement files…", async () => {
        const max = 8 * 1024 * 1024;
        const size = drafts.reduce((sum, file) => sum + file.size, 0) + files.reduce((sum, file) => sum + file.size, 0);
        if (drafts.length + files.length > 12 || size > max || files.some(file => !file.size)) {
          throw new Error("Choose up to twelve nonempty files totalling 8 MiB or less.");
        }
        const choices = Object.keys(state.version.fields);
        const added = await Promise.all(files.map(async file => ({filename:file.name, size:file.size,
          kind:labKitKind(file.name) || (choices.length === 1 ? choices[0] : ""),
          data:await labEncode(file), mapping:null, labels:[]})));
        if (!live()) return;
        drafts.push(...added);
        preview = null;
        status.textContent = drafts.some(file => !file.kind) ?
          "Set the measurement type for each file and inspect the upload." : "Inspect the files to check your upload.";
        markDirty(true);
      });
    } else if (field.matches("[data-lab-data-kind]")) {
      kind = field.value;
      host.querySelector("[data-lab-observed]").closest("label").hidden = kind !== "real";
      markDirty();
    } else if (field.matches("[data-lab-observed]")) {
      observedAt = field.value;
    } else if (field.matches("[data-lab-kind]")) {
      const draft = drafts[Number(field.dataset.labKind)];
      Object.assign(draft, {kind:field.value, sheet:null, mapping:null, labels:[]});
      markDirty(true);
    } else if (field.matches("[data-lab-sheet]")) {
      const draft = drafts[Number(field.dataset.labSheet)];
      Object.assign(draft, {sheet:field.value, mapping:null, labels:[]});
      markDirty(true);
    } else if (field.matches("[data-lab-column]")) {
      const draft = drafts[Number(field.dataset.labSource)];
      if (!draft.mapping) return;
      if (field.value) draft.mapping.columns[field.dataset.labColumn] = field.value;
      else delete draft.mapping.columns[field.dataset.labColumn];
      markDirty();
    } else if (field.matches("[data-lab-warning]")) {
      if (field.checked) acknowledged.add(field.dataset.labWarning);
      else acknowledged.delete(field.dataset.labWarning);
      confirmReady();
    } else if (field.matches("[data-lab-figure-outcome],[data-lab-annotate]")) {
      field.closest("[data-lab-figure]").querySelector("[data-lab-figure-output]").innerHTML = "";
    }
  });

  host.addEventListener("input", event => {
    const field = event.target;
    if (field.matches("[data-lab-unit]")) {
      const draft = drafts[Number(field.dataset.labSource)];
      if (!draft.mapping) return;
      draft.mapping.units[field.dataset.labUnit] = field.value;
      markDirty();
    } else if (field.matches("[data-lab-alias]")) {
      const row = field.closest("[data-lab-label-row]");
      const draft = drafts[Number(row.dataset.labSource)];
      draft.labels[Number(row.dataset.labLabelRow)][field.dataset.labAlias] = field.value;
      markDirty();
    }
  });

  host.addEventListener("click", event => {
    const button = event.target.closest("button[data-lab-action]");
    if (!button || busy || button.disabled) return;
    const action = button.dataset.labAction;
    if (action === "consent") {
      work("Saving your consent…", async () => {
        await api("/api/privacy/lab-consent", {consent:true});
        state = await api(base);
        if (!live()) return;
        status.textContent = "Your lab upload consent was recorded.";
        paint();
        host.querySelector("[data-lab-data-kind]")?.focus();
      });
    } else if (action === "practice") {
      work("Opening synthetic practice data…", async () => {
        const practice = await api("/api/research-projects/demo", {});
        if (live()) location.hash = lcHref(practice.id, "analyse");
      });
    } else if (action === "remove") {
      drafts.splice(Number(button.value), 1);
      preview = null;
      markDirty(true);
    } else if (action === "alias" || action === "remove-alias") {
      const [index, field] = button.value.split("/");
      const draft = drafts[Number(index)];
      if (!draft.mapping) return;
      if (action === "alias") draft.labels.push({field, source:"", target:""});
      else draft.labels.splice(Number(field), 1);
      markDirty(true);
      if (action === "alias") {
        host.querySelector('[data-lab-label-row="' + (draft.labels.length - 1) + '"][data-lab-source="' + index + '"] input')?.focus();
      }
    } else if (action === "inspect") work("Inspecting measurements…", inspect);
    else if (action === "confirm") work("Saving checked measurements…", confirm);
    else if (action === "figure-section") {
      const section = host.querySelector("[data-lab-figure-section]");
      section.scrollIntoView({block:"start"});
      section.focus({preventScroll:true});
    }
    else if (action === "figure") figure(button);
    else if (action === "run" || action === "result") {
      work(action === "run" ? "Running the locked analysis…" : "Opening saved results…", async () => {
        const loaded = action === "run" ? await api(base + "/run", {fingerprint:state.version.fingerprint, dataset_id:button.value}) :
          await api(base + "/result/" + encodeURIComponent(button.value));
        if (!live()) return;
        result = loaded;
        if (action === "run") {
          void globalThis.evoStageTrigger?.(p.id, "analyse", "analysis_saved", loaded.id);
          if (p.journey) void refreshLifecycleJourney(p, "analyse", live);
          const dataset = state.datasets.find(item => item.id === loaded.dataset_id);
          state.runs = labAddSaved(state.runs, {id:loaded.id, data_kind:loaded.data_kind, created:loaded.created,
            run_kit_id:loaded.run_kit_id, files:dataset?.files, row_count:dataset?.row_count});
        }
        status.textContent = "Results are ready.";
        paint();
        host.querySelector("[data-lab-result]")?.focus();
      });
    } else if (action === "calibrate") {
      work("Adding observed measurements…", async () => {
        const coverage = await api(base + "/calibrate/" + encodeURIComponent(button.value), {});
        if (!live()) return;
        const recorded = coverage.checked > result.calibration.checked;
        result = {...result, calibration:coverage, comparisons:result.comparisons.map(item => ({...item, eligible:false}))};
        const message = recorded ? "Observed measurements added to the evidence." : "These animals already contributed to the evidence.";
        status.textContent = "";
        paint();
        host.querySelector("[data-lab-calibration-status]").textContent = message;
      });
    } else if (action === "orthology") {
      work("Refreshing the orthology table from MGI…", async () => {
        await api(base + "/orthology/refresh", {});
        const loaded = await api(base + "/result/" + encodeURIComponent(result.id));
        if (!live()) return;
        result = loaded;
        status.textContent = "Orthology table refreshed.";
        paint();
      });
    }
  });
  paint();
}
