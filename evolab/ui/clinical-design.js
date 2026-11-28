"use strict";

const clinicalProtocolSections = [
  {title:"Patients and study period", fields:[
    ["inclusion", "Inclusion criteria", "Who qualifies for the chart review?"],
    ["exclusion", "Exclusion criteria", "Which records or patients will you leave out, and why?"],
    ["study_start", "Study start date", "", "date"],
    ["study_end", "Study end date", "", "date"],
  ]},
  {title:"Exposure, comparison and outcome", fields:[
    ["exposed_label", "Exposure group label", "A short name for tables, figures and Write.", "text", 40],
    ["comparison_label", "Comparison group label", "A short name for the reference group.", "text", 40],
    ["exposure", "Exposure definition", "Define how the exposure will be identified in the records."],
    ["comparison", "Comparison group", "Define the reference group and its index date, or state that you are describing one cohort."],
    ["outcome", "Primary outcome definition", "State the measure, units, and threshold where applicable."],
    ["outcome_window", "Outcome measurement window", "State when you will measure the outcome relative to the index date."],
  ]},
  {title:"Analysis plan", fields:[
    ["confounders", "Confounders", "List the variables you will account for and how you will identify them."],
    ["primary_analysis", "Primary analysis", "Write your planned effect measure and how you will analyse the comparison."],
    ["secondary_analyses", "Secondary analyses", "Define any additional outcomes or sensitivity analyses."],
    ["missing_data", "Missing data plan", "Explain how you will report and handle missing values."],
  ]},
  {title:"Ethics and consent", fields:[
    ["ethics_status", "Ethics review status", "", "select"],
    ["ethics_committee", "Reviewing ethics committee", "Required for approved studies.", "text"],
    ["ethics_approval", "Approval or waiver reference", "", "text"],
    ["ethics_date", "Approval or waiver date", "Enter the date the committee issued its decision.", "date"],
    ["consent_status", "Consent status", "", "select"],
    ["consent_waiver", "Consent and waiver details", "Record the waiver reference or how consent will be handled."],
  ]},
];
const clinicalProtocolChoices = {
  ethics_status:{pending:"Pending", approved:"Approved", waiver:"Waiver granted", exempt:"Earlier exemption (synthetic practice only)"},
  consent_status:{pending:"Pending", waived:"Waiver granted", required:"Consent required", not_applicable:"Not applicable"},
};
const clinicalRequiredFields = new Set(["inclusion", "exclusion", "study_start", "study_end", "exposure", "comparison",
  "outcome", "outcome_window", "confounders", "primary_analysis", "missing_data", "ethics_status", "consent_status"]);

function clinicalOption(value, label, selected) {
  return '<option value="' + escapeHTML(value) + '"' + (value === selected ? ' selected' : '') + '>' +
    escapeHTML(label) + '</option>';
}

function clinicalField([key, label, help, kind, limit = 1200], values) {
  const value = values[key] || "";
  const name = ' name="' + key + '"' + (clinicalRequiredFields.has(key) ? ' required' : '');
  let field;
  if (kind === "select") {
    field = '<select' + name + '>' + clinicalOption("", "Choose a status", value) +
      Object.entries(clinicalProtocolChoices[key]).filter(([id]) => id !== "exempt" || value === "exempt")
        .map(([id, text]) => clinicalOption(id, text, value)).join("") + '</select>';
  } else if (kind) {
    field = '<input type="' + kind + '"' + name + (kind === "text" ? ' maxlength="' + limit + '"' : '') +
      ' value="' + escapeHTML(value) + '">';
  } else {
    field = '<textarea' + name + ' rows="3" maxlength="1200">' + escapeHTML(value) + '</textarea>';
  }
  return '<label>' + label + (help ? '<small class="cd-help">' + help + '</small>' : '') + field + '</label>';
}

function clinicalChecklist(rows) {
  const labels = {planned:"Recorded", missing:"Needs detail", pending:"Later in the study"};
  return '<details class="lc-disclosure cd-checklist"><summary>STROBE planning checklist</summary><ul class="lc-list">' +
    rows.map(row => '<li><strong>' + escapeHTML(row.item) + '</strong> <span class="lc-tag">' +
      escapeHTML(labels[row.status] || row.status) + '</span><p>' + escapeHTML(row.detail) + '</p></li>').join("") + '</ul>' +
    '<a href="https://www.strobe-statement.org/checklists/" target="_blank" rel="noopener noreferrer">STROBE checklists' + uiIcon("arrow-up-right") + '</a></details>';
}

function clinicalPercent(value) {
  if (!Number.isFinite(value)) return "";
  const percent = value * 100;
  if (percent > 0 && percent < .0001) return "<0.0001%";
  if (percent < 100 && percent > 99.9999) return ">99.9999%";
  return `${new Intl.NumberFormat(undefined, {maximumFractionDigits:4}).format(percent)}%`;
}

function clinicalPowerReceipt(estimate) {
  if (!estimate) return "";
  const group = estimate.n_per_group ? ` · ${estimate.n_per_group} per group` : "";
  const rateText = estimate.method === "two_proportions" ?
    "Exposed " + clinicalPercent(estimate.rates?.a) + " · Comparison " + clinicalPercent(estimate.rates?.b) :
    clinicalPercent(estimate.rates?.a);
  const settings = estimate.method === "one_proportion" ? [clinicalPercent(estimate.confidence_level) + " confidence",
    clinicalPercent(estimate.inputs?.margin).replace(/%$/, "") + " percentage-point margin"] :
    [clinicalPercent(estimate.inputs?.alpha) + " significance level", clinicalPercent(estimate.target_power) + " target power",
      clinicalPercent(estimate.achieved_power) + " estimated power"];
  const refs = Object.entries(estimate.refs || {}).map(([group, ref]) => {
    const rate = clinicalPercent(estimate.rates?.[group]);
    const label = estimate.method === "two_proportions" ? (group === "a" ? "Exposed group" : "Comparison group") : "Study group";
    if (!ref.pmid) return '<li><strong>' + label + '</strong> · Researcher assumption · ' + escapeHTML(rate) + '<p>' + escapeHTML(ref.reason) + '</p></li>';
    const counts = Number.isInteger(ref.events) && Number.isInteger(ref.total) ? ' · ' + ref.events + ' of ' + ref.total : "";
    return '<li><strong>' + label + '</strong> · ' + citationChips([ref.pmid]) + ' · ' + escapeHTML(rate) + counts +
      (ref.passage ? '<blockquote class="cd-source-quote">' + escapeHTML(ref.passage) + '</blockquote>' : '') +
      (ref.applicability ? '<p><strong>Why this rate fits</strong> ' + escapeHTML(ref.applicability) + '</p>' : '') + '</li>';
  }).join("");
  const reference = estimate.reference;
  return '<div class="cd-estimate"><strong>' + estimate.n_total + ' patients total' + group + '</strong>' +
    (rateText ? '<p>Expected event rate · ' + escapeHTML(rateText) + '</p>' : '') +
    '<p>' + escapeHTML(settings.join(" · ")) + '</p>' +
    (estimate.reliable_normal_approximation === false ? '<p><strong>Check this estimate.</strong> The expected event counts are small for the normal approximation.</p>' : '') +
    '<details class="lc-disclosure"><summary>Planning assumptions and method</summary><p>' + escapeHTML(estimate.rationale || "") + '</p>' +
    (refs ? '<ul class="lc-list">' + refs + '</ul>' : '') +
    (estimate.warnings || []).map(text => '<p>' + escapeHTML(text) + '</p>').join("") +
    (reference?.url?.startsWith("https://") ? '<a href="' + escapeHTML(reference.url) +
      '" target="_blank" rel="noopener noreferrer">' + escapeHTML(reference.title) + uiIcon("arrow-up-right") + '</a>' : '') + '</details></div>';
}

function clinicalPowerNumber(name, label, value) {
  return '<label>' + label + '<input type="number" name="' + name + '" step="any" value="' +
    escapeHTML(Number.isFinite(value) ? Number(value.toPrecision(12)) : "") + '"></label>';
}

function clinicalRateSource(group, label, saved, rate, sources) {
  const kind = saved?.kind || "assumption";
  const paper = saved?.pmid || "";
  const paperOptions = sources.map(source => clinicalOption(source.pmid, source.title + ' · PMID ' + source.pmid, paper)).join("");
  return '<fieldset class="cd-rate" data-cd-rate="' + group + '"><legend>' + label + '</legend><div class="lc-fields">' +
    '<label class="cd-fields-wide">Rate source<select name="source_' + group + '">' + clinicalOption("assumption", "Researcher assumption", kind) +
    (sources.length || kind === "know" ? clinicalOption("know", "Check a published count in Know", kind) : '') + '</select></label>' +
    '<div class="lc-fields cd-fields-wide" data-cd-rate-assumption>' +
    clinicalPowerNumber("rate_" + group, "Expected rate (%)", Number.isFinite(rate) ? rate * 100 : undefined) +
    '<label>Reason for this estimate<input name="reason_' + group + '" maxlength="1000" value="' +
    escapeHTML(kind === "assumption" ? saved?.reason : "") + '"></label></div>' +
    '<div class="lc-fields cd-fields-wide" data-cd-rate-know hidden><label class="cd-fields-wide">Paper from Know<select name="pmid_' +
    group + '">' + clinicalOption("", "Choose a paper", paper) + paperOptions + '</select></label>' +
    '<label class="cd-fields-wide">Reported passage<select name="passage_' + group + '"></select></label>' +
    '<p class="cd-source-quote cd-fields-wide" data-cd-quote hidden></p>' +
    clinicalPowerNumber("events_" + group, "Patients with the outcome", saved?.events) +
    clinicalPowerNumber("total_" + group, "Patients in that group", saved?.total) +
    '<label class="cd-fields-wide">Why this rate fits your study<small class="cd-help">Check the outcome, patient group, and measurement window.</small>' +
    '<textarea rows="2" name="applicability_' + group + '" maxlength="1000">' + escapeHTML(saved?.applicability) +
    '</textarea></label></div></div></fieldset>';
}

function clinicalPowerPanel(estimate, inputs, sources, target) {
  const method = inputs?.method || "one_proportion";
  const alpha = inputs?.alpha ?? 0.05;
  const citeChanged = [inputs?.source_a, inputs?.source_b].some(ref => ref?.kind === "know" &&
    !sources.some(source => source.pmid === ref.pmid && source.digest === ref.digest && source.passages.includes(ref.passage)));
  return '<details class="lc-disclosure cd-power"' + (estimate ? ' open' : '') + '><summary>Plan sample size</summary>' +
    '<p class="cd-help">Calculate how many eligible records to plan for. The protocol saves the estimate and its rate sources.</p>' +
    (target ? briefPowerTarget(target) : '') +
    (citeChanged ? '<p class="cd-note">The rate citation changed in Know. Choose a current source and recalculate, or remove this estimate from the draft.</p>' : '') +
    (sources.length ? '' : '<p class="cd-help">The current Know review has no eligible human passage with a usable event count. You can enter a documented assumption.</p>') +
    '<label>Planning objective<select name="sample_method">' + clinicalOption("one_proportion", "Estimate one proportion", method) +
    clinicalOption("two_proportions", "Compare two independent proportions", method) + '</select></label>' +
    clinicalRateSource("a", "Expected event rate", inputs?.source_a, inputs?.rate_a, sources) +
    clinicalRateSource("b", "Comparison group event rate", inputs?.source_b, inputs?.rate_b, sources) +
    '<div class="lc-fields" data-cd-precision>' +
    clinicalPowerNumber("confidence", "Confidence level (%)", (1 - alpha) * 100) +
    clinicalPowerNumber("margin", "Margin of error (percentage points)", Number.isFinite(inputs?.margin) ? inputs.margin * 100 : undefined) +
    '</div><div class="lc-fields" data-cd-two-power hidden>' +
    clinicalPowerNumber("alpha", "Significance level (%)", alpha * 100) +
    clinicalPowerNumber("power", "Target power (%)", (inputs?.power ?? 0.8) * 100) + '</div>' +
    '<div class="cd-actions"><button type="button" class="secondary" data-cd-power>Calculate sample size</button>' +
    '<button type="button" class="quiet" data-cd-clear-power' + (estimate ? '' : ' hidden') + '>Remove estimate</button></div>' +
    '<p class="form-error cd-feedback" data-cd-power-error role="alert"></p>' +
    '<div data-cd-estimate aria-live="polite">' + clinicalPowerReceipt(estimate) + '</div></details>';
}

function clinicalProtocolVersion(entry, open = false) {
  const groups = clinicalProtocolSections.map(section => '<h4>' + section.title + '</h4><dl class="cd-protocol-values">' +
    section.fields.map(([key, label]) => {
      const value = entry.protocol[key];
      return value ? '<div><dt>' + label + '</dt><dd>' + escapeHTML(clinicalProtocolChoices[key]?.[value] || value) + '</dd></div>' : '';
    }).join("") + '</dl>').join("");
  return '<details class="lc-disclosure cd-version"' + (open ? ' open' : '') + '><summary>Version ' + entry.version + ' · Locked</summary>' +
    (entry.reason ? '<p><strong>Amendment reason</strong> ' + escapeHTML(entry.reason) + '</p>' : '') + groups +
    '<h4>Case form and analysis settings</h4><p>' + escapeHTML(clinicalSampling[entry.analysis_plan?.sampling || "cohort"]) +
    ' · ' + escapeHTML(clinicalComparisonTests[entry.analysis_plan?.comparison_test || "auto"]) +
    (entry.time_to_event ? ' · Time-to-event analysis' : '') + '</p>' +
    (entry.collection_fields?.length ? '<ul class="lc-list">' + entry.collection_fields.map(field =>
      '<li>' + escapeHTML(field.label) + ' · ' + escapeHTML(clinicalFieldRoles[field.role]) + '</li>').join("") + '</ul>' : '') +
    clinicalPowerReceipt(entry.power) +
    '<details class="lc-disclosure"><summary>Version record</summary><p>' + escapeHTML(entry.locked_at) + ' · ' +
    escapeHTML(entry.by) + '</p><p>Fingerprint <code>' + escapeHTML(entry.fingerprint) + '</code></p></details></details>';
}

const clinicalSampling = {cohort:"Cohort sampled by eligibility or exposure", outcome_selected:"Unmatched cases and controls sampled by outcome"};
const clinicalComparisonTests = {auto:"Pearson chi-square or Fisher for sparse cells", fisher:"Fisher’s exact test", chi_square:"Pearson chi-square"};
const clinicalFieldRoles = {confounder:"Confounder", baseline:"Paired baseline value", followup:"Paired follow-up value"};

function clinicalSettingsSelect(name, label, choices, value) {
  return '<label>' + label + '<select name="' + name + '">' + Object.entries(choices).map(([id, text]) =>
    clinicalOption(id, text, value)).join("") + '</select></label>';
}

function clinicalCollectionField(field = {}) {
  const input = (name, label, type = "text") => '<label>' + label + '<input name="' + name + '" type="' + type +
    '" value="' + escapeHTML(field[name]) + '"' + (type === "number" ? ' step="any"' : ' maxlength="70"') +
    (["key", "label"].includes(name) ? ' required' : '') + '></label>';
  return '<fieldset class="cd-collection-field"><legend>Case form field</legend><div class="lc-fields">' +
    input("key", "Column code (lowercase with underscores)") + input("label", "Field label") +
    clinicalSettingsSelect("type", "Value format", {number:"Numeric", integer:"Whole number", binary:"Yes or no"}, field.type) +
    clinicalSettingsSelect("role", "Analysis role", clinicalFieldRoles, field.role) + input("unit", "Unit") +
    input("minimum", "Minimum allowed", "number") + input("maximum", "Maximum allowed", "number") +
    input("pair", "Shared code for a paired measure") + '</div>' +
    '<button type="button" class="quiet" data-cd-remove-field>Remove field</button></fieldset>';
}

function clinicalCollectionSettings(draft) {
  const analysis = draft?.analysis_plan || {};
  const check = (name, label, checked) => '<label class="chart-check"><input type="checkbox" name="' + name + '"' +
    (checked ? ' checked' : '') + '> ' + label + '</label>';
  return '<details class="lc-disclosure cd-power"><summary>Case form and analysis settings</summary>' +
    '<p>The form always includes study group, primary outcome, age and dates. Add numeric or yes/no fields for planned confounders and paired measurements.</p>' +
    '<div class="lc-fields">' + clinicalSettingsSelect("sampling", "How records are selected", clinicalSampling, analysis.sampling) +
    clinicalSettingsSelect("comparison_test", "Event comparison", clinicalComparisonTests, analysis.comparison_test) +
    clinicalSettingsSelect("paired_test", "Paired measurements", {paired_t:"Paired t-test", wilcoxon:"Wilcoxon signed-rank test"}, analysis.paired_test) +
    '</div>' + check("adjust", "Fit logistic regression with the declared confounders", analysis.adjust !== false) +
    check("adjust_age", "Include age as a confounder", analysis.adjust_age === true) +
    check("time_to_event", "Collect event and follow-up dates for Kaplan–Meier analysis", draft?.time_to_event === true) +
    '<div data-cd-fields>' + (draft?.collection_fields || []).map(clinicalCollectionField).join("") + '</div>' +
    '<button type="button" class="secondary" data-cd-add-field>Add a case form field</button>' +
    '<p class="cd-help">For paired data use the same code, format and unit on the baseline and follow-up fields.</p></details>';
}

function clinicalLockedSettings(form) {
  const fields = new FormData(form);
  const collection_fields = [...form.querySelectorAll(".cd-collection-field")].map(block => {
    const get = key => block.querySelector('[name="' + key + '"]').value.trim();
    const field = Object.fromEntries(["key", "label", "type", "role", "unit", "pair"].map(key => [key, get(key)]));
    for (const key of ["minimum", "maximum"]) field[key] = get(key) === "" ? null : Number(get(key));
    return field;
  });
  return {collection_fields, time_to_event:fields.has("time_to_event"), analysis_plan:{sampling:fields.get("sampling"),
    comparison_test:fields.get("comparison_test"), paired_test:fields.get("paired_test"),
    adjust:fields.has("adjust"), adjust_age:fields.has("adjust_age")}};
}

function clinicalProtocolEditor(state, values, amendment) {
  const draft = state.draft || (amendment ? state.versions.at(-1) : null);
  const target = !draft || draft.brief_fingerprint === state.brief?.fingerprint ? state.brief_prefill?.power_target : null;
  const sections = clinicalProtocolSections.map(section => '<fieldset class="cd-section"><legend>' + section.title +
    '</legend><div class="lc-fields">' + section.fields.map(field => clinicalField(field, values)).join("") + '</div></fieldset>').join("");
  return '<form id="clinical-protocol-form" novalidate>' + sections +
    (amendment ? '<fieldset class="cd-section"><legend>Amendment</legend><label>Reason for the change<textarea name="amendment_reason" required rows="2" maxlength="1000">' +
      escapeHTML(state.draft?.reason) + '</textarea></label></fieldset>' : '') +
    clinicalCollectionSettings(draft) + clinicalPowerPanel(draft?.power, draft?.power_inputs, state.power_sources || [], target) + clinicalChecklist(state.checklist || []) +
    '<div class="cd-actions"><button type="submit" class="secondary">Save draft</button>' +
    '<button type="button" class="primary" data-cd-lock' + (state.can_lock ? '' : ' disabled') + '>Lock protocol</button></div>' +
    '</form><dialog class="cd-lock-dialog" aria-labelledby="cd-lock-heading"><div class="dialog-head">' +
    '<h2 id="cd-lock-heading">Lock this protocol?</h2></div><p>Locking creates a read-only planning record with the ethics and consent status you entered. Future changes are saved as amendments.</p>' +
    '<div class="cd-actions"><button type="button" class="secondary" data-cd-cancel-lock>Keep editing</button>' +
    '<button type="button" class="primary" data-cd-confirm-lock>Confirm protocol lock</button></div></dialog>';
}

function clinicalLoadPowerSources(form, inputs, sources) {
  for (const group of ["a", "b"]) {
    const saved = inputs?.["source_" + group];
    if (saved?.kind === "know" && !sources.some(source => source.pmid === saved.pmid)) {
      form.elements["pmid_" + group].insertAdjacentHTML("beforeend", clinicalOption(saved.pmid,
        "PMID " + saved.pmid + " · Earlier Know search", saved.pmid));
    }
    clinicalSourceFields(form, group, sources, saved);
  }
  clinicalPowerFields(form);
}

function clinicalSourceFields(form, group, sources, saved) {
  const rate = form.querySelector('[data-cd-rate="' + group + '"]');
  const fromKnow = form.elements["source_" + group].value === "know";
  rate.querySelector("[data-cd-rate-assumption]").hidden = fromKnow;
  rate.querySelector("[data-cd-rate-know]").hidden = !fromKnow;
  const paper = form.elements["pmid_" + group].value;
  const source = sources.find(option => option.pmid === paper);
  const passages = source?.passages || (paper === saved?.pmid && saved?.passage ? [saved.passage] : []);
  const selected = saved?.passage || (passages.length === 1 ? passages[0] : "");
  form.elements["passage_" + group].innerHTML = clinicalOption("", "Choose a counted result", "") +
    passages.map((passage, index) => clinicalOption(passage, 'Passage ' + (index + 1), selected)).join("");
  clinicalPassagePreview(form, group);
}

function clinicalPassagePreview(form, group) {
  const passage = form.elements["passage_" + group].value;
  const quote = form.querySelector('[data-cd-rate="' + group + '"] [data-cd-quote]');
  quote.textContent = passage;
  quote.hidden = !passage;
}

function clinicalPowerFields(form) {
  const compare = form.elements.sample_method.value === "two_proportions";
  form.querySelector('[data-cd-rate="a"] legend').textContent = compare ? "Exposed group event rate" : "Expected event rate";
  form.querySelector('[data-cd-rate="b"]').hidden = !compare;
  form.querySelector("[data-cd-two-power]").hidden = !compare;
  form.querySelector("[data-cd-precision]").hidden = compare;
}

function clinicalPowerInputs(fields, sources) {
  const value = name => fields[name].value;
  const numeric = name => value(name) === "" ? null : Number(value(name));
  const fraction = name => value(name) === "" ? null : Number(value(name)) / 100;
  const method = value("sample_method");
  const input = {method};
  for (const group of (method === "two_proportions" ? ["a", "b"] : ["a"])) {
    const kind = value("source_" + group);
    const pmid = value("pmid_" + group);
    if (kind === "know") {
      input["source_" + group] = {kind, pmid, passage:value("passage_" + group), applicability:value("applicability_" + group).trim(),
        digest:sources.find(source => source.pmid === pmid)?.digest, events:numeric("events_" + group), total:numeric("total_" + group)};
    } else {
      input["rate_" + group] = fraction("rate_" + group);
      input["source_" + group] = {kind, reason:value("reason_" + group).trim()};
    }
  }
  if (method === "two_proportions") {
    input.alpha = fraction("alpha");
    input.power = fraction("power");
  } else {
    const confidence = numeric("confidence");
    input.alpha = confidence === null ? null : (100 - confidence) / 100;
    input.margin = fraction("margin");
  }
  return input;
}

async function openClinicalDesign(p, live) {
  const base = lcPath(p.id, "/design");
  let state = await api(base);
  if (!live()) return;
  if (state.brief?.builder === "tabular") {
    openBriefTabularDesign(p, state);
    return;
  }
  if (!state.brief && !state.draft && !state.versions.length &&
      (p.journey?.artifacts?.know || p.frame_selection?.ref || p.study_brief?.versions?.length)) {
    content.innerHTML = lcHeader(p, "Design your chart review", "design") + briefDesignGate(p);
    return;
  }
  let amendment = Boolean(state.draft && state.versions.length);
  let power, powerInputs, powerChanged, busy = false;
  content.innerHTML = lcHeader(p, "Design your chart review", "design") + '<div id="clinical-design-stage"></div>';
  const host = document.getElementById("clinical-design-stage");
  const review = mountDesignSupport(p, host, live);

  function render(message = "") {
    const latest = state.versions.at(-1);
    const savedProtocol = state.draft || latest;
    const newBrief = state.brief && savedProtocol && savedProtocol.brief_fingerprint !== state.brief.fingerprint;
    const waitingForBrief = !state.brief && savedProtocol?.brief_fingerprint;
    const editing = !newBrief && !waitingForBrief && (!latest || amendment);
    const draft = state.draft || (amendment ? latest : null);
    const protocol = latest ? draft?.protocol || {} : {...state.prefill?.fields, ...draft?.protocol};
    power = draft?.power || null;
    powerInputs = draft?.power_inputs || null;
    powerChanged = false;
    const status = '<p class="cd-feedback" data-cd-status role="status" tabindex="-1">' + escapeHTML(message) + '</p>' +
      '<p class="form-error cd-feedback" data-cd-error role="alert" tabindex="-1"></p>';
    const note = state.know_status !== "done" ? '<div class="cd-note"><p>You can draft your protocol while the evidence review is still open.</p>' +
      '<button type="button" class="quiet" data-cd-save-know>Save draft and open Know</button></div>' : '';
    const prefill = !state.brief && !draft && state.prefill && Object.values(protocol).some(Boolean) ?
      '<p class="cd-note">Some fields start with text from your confirmed question in Ask. Refine them for the records you will review.</p>' : '';
    const ask = state.can_lock || p.confirmed_at ? '' : '<p class="cd-note">Confirm your research question in <a href="' +
      lcHref(p.id, "ask") + '">Ask</a> before locking.</p>';
    const notice = state.notice ? '<p class="cd-note">' + escapeHTML(state.notice) + '</p>' : '';
    const history = latest ? state.versions.toReversed().map(entry => clinicalProtocolVersion(entry, !editing && entry === latest)).join("") : '';
    const lockedSummary = latest && '<p class="cd-note">Version ' + latest.version + ' is the locked planning record. Ethics review · ' +
      escapeHTML(clinicalProtocolChoices.ethics_status[latest.protocol.ethics_status]) + ' · Consent · ' +
      escapeHTML(clinicalProtocolChoices.consent_status[latest.protocol.consent_status]) + '.</p>';
    const locked = latest ? lcPanel("Locked protocol versions", (latest.brief_fingerprint ? briefRecordedSource(p, latest) : '') +
      (!editing && !newBrief && !waitingForBrief ? '<div class="cd-actions"><button type="button" class="primary" ' +
      'data-cd-amend>Edit (creates version ' + (latest.version + 1) + ')</button></div>' : '') + history +
      (!editing && !state.draft ? clinicalChecklist(state.checklist || []) : '')) : '';
    const recovery = newBrief && !latest ? lcPanel("Use the current study brief", '<p>Start with the question, groups, and outcome from the current brief. Your earlier draft stays in history.</p>' +
      '<button type="button" class="primary" data-cd-start-brief>Start from current brief</button>') : waitingForBrief ? briefDesignGate(p) : '';
    const savedDraft = !editing && state.draft ? '<details class="lc-disclosure"><summary>Read the earlier protocol draft</summary><dl>' +
      clinicalProtocolSections.flatMap(section => section.fields).filter(([key]) => state.draft.protocol[key]).map(([key, label]) =>
        '<dt>' + escapeHTML(label) + '</dt><dd>' + escapeHTML(state.draft.protocol[key]) + '</dd>').join("") + '</dl></details>' : '';
    const warning = amendment && p.journey?.guard?.required ? lcJourneyWarning(p) : '';
    host.innerHTML = status + warning + (state.brief || waitingForBrief ? lcPanel("Study brief", briefDesignSource(p, state, savedProtocol)) : '') +
      recovery + designPriorEvidence(state.overlap) + savedDraft +
      (editing ? lcPanel(amendment ? "Amend your protocol" : "Chart-review protocol", note + prefill + ask + notice +
      '<p class="cd-help">Enter study-level definitions and approval details.</p>' + clinicalProtocolEditor(state, protocol, amendment)) :
      (lockedSummary || '')) + locked + (!editing && latest && (!newBrief && !waitingForBrief ||
        p.journey?.staleness?.design?.decision?.action === "keep") ? clinicalPreparation(p, latest) : '');
    const form = host.querySelector("#clinical-protocol-form");
    if (form) {
      clinicalLoadPowerSources(form, powerInputs, state.power_sources || []);
      if (state.brief && (!draft || draft.brief_fingerprint === state.brief.fingerprint)) {
        const fields = Object.entries(state.brief_prefill?.fields || {}).filter(([key, value]) => protocol[key] === value);
        briefMarkDesignFields(form, Object.fromEntries(fields));
      }
    }
    review.controls();
    if (message) host.querySelector("[data-cd-status]").focus();
  }

  function feedback(message) {
    const error = host.querySelector("[data-cd-error]");
    error.textContent = message;
    if (message) error.focus();
  }

  async function save(locking, control, goToKnow = false) {
    if (busy) return;
    const form = host.querySelector("#clinical-protocol-form");
    const fields = new FormData(form);
    const settings = clinicalLockedSettings(form);
    const protocol = Object.fromEntries(clinicalProtocolSections.flatMap(section => section.fields.map(([name]) => [name, fields.get(name) || ""])));
    const dialog = host.querySelector(".cd-lock-dialog");
    if (dialog.open) dialog.close();
    if (amendment && p.journey?.guard?.required && !fields.get("amendment_reason")?.trim()) {
      feedback("Describe why you are changing the protocol after seeing the results.");
      form.elements.amendment_reason.focus();
      return;
    }
    if (powerChanged) {
      feedback("Calculate with the changed sample size inputs, or discard those changes before saving.");
      return;
    }
    busy = control.disabled = true;
    form.inert = true;
    try {
      feedback("");
      const requestedLock = locking;
      const briefFingerprint = (state.draft || state.versions.at(-1) || state.brief)?.brief_fingerprint || state.brief?.fingerprint;
      const payload = {revision:state.revision, protocol, ...settings,
        review_id:state.review_id, question_fingerprint:state.question_fingerprint,
        ...(briefFingerprint ? {brief_fingerprint:briefFingerprint} : {}),
        reason:fields.get("amendment_reason") || "", power_inputs:powerInputs};
      if (locking) {
        const result = await review.lock(payload);
        state = result.saved;
        locking = result.locked;
      } else state = await api(base + "/save", payload);
      if (!live()) return;
      review.saved();
      amendment = Boolean(state.draft && state.versions.length);
      if (goToKnow) {
        location.hash = lcHref(p.id, "know");
        return;
      }
      if (locking) stampStageDone("design");
      render(locking ? "Protocol locked." : requestedLock ? "Draft saved for pre-lock review." : "Draft saved.");
      if (p.journey) void refreshLifecycleJourney(p, "design", live);
    } catch (error) {
      if (live()) feedback(error.message);
    } finally {
      busy = control.disabled = false;
      form.inert = false;
      review.controls();
    }
  }

  host.addEventListener("submit", event => {
    if (event.target.id !== "clinical-protocol-form") return;
    event.preventDefault();
    save(false, event.submitter || event.target.querySelector('[type="submit"]'));
  });
  host.addEventListener("input", event => {
    if (!event.target.closest(".cd-power:has([data-cd-estimate])")) return;
    if (!powerChanged) {
      host.querySelector("[data-cd-power-error]").textContent = "Calculate with these inputs to include them in the protocol.";
      const reset = host.querySelector("[data-cd-clear-power]");
      reset.hidden = false;
      reset.textContent = "Discard sample size changes";
    }
    powerChanged = true;
  });
  host.addEventListener("change", event => {
    const field = event.target;
    if (field.name === "sample_method") clinicalPowerFields(field.form);
    const source = /^(source|pmid|passage)_([ab])$/.exec(field.name || "");
    if (source && source[1] === "passage") clinicalPassagePreview(field.form, source[2]);
    if (source && source[1] !== "passage") clinicalSourceFields(field.form, source[2], state.power_sources || []);
  });
  host.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button || busy) return;
    const dialog = host.querySelector(".cd-lock-dialog");
    if (button.hasAttribute("data-cd-start-brief")) {
      busy = button.disabled = true;
      try {
        state = await api(base + "/save", {revision:state.revision, review_id:state.review_id,
          question_fingerprint:state.question_fingerprint, brief_fingerprint:state.brief.fingerprint, replace_from_brief:true});
        if (!live()) return;
        review.saved();
        render("Protocol draft started from the current brief.");
        if (p.journey) void refreshLifecycleJourney(p, "design", live);
      } catch (error) {
        if (live()) feedback(error.message);
      } finally {
        busy = button.disabled = false;
        review.controls();
      }
    } else if (button.hasAttribute("data-cd-add-field")) {
      const fields = host.querySelector("[data-cd-fields]");
      if (fields.children.length >= 20) return feedback("A case form can have up to 20 additional fields.");
      review.edited();
      fields.insertAdjacentHTML("beforeend", clinicalCollectionField());
      fields.lastElementChild.querySelector("input").focus();
    } else if (button.hasAttribute("data-cd-remove-field")) {
      button.closest(".cd-collection-field").remove();
      review.edited();
      host.querySelector("[data-cd-add-field]").focus();
    } else if (button.hasAttribute("data-cd-save-know")) await save(false, button, true);
    else if (button.hasAttribute("data-cd-amend")) {
      amendment = true;
      review.edited();
      render("Amendment opened. Give a reason before saving changes.");
    } else if (button.hasAttribute("data-cd-lock")) {
      const form = button.form;
      const ethics = form.elements.ethics_status.value;
      form.elements.ethics_approval.required = ["approved", "waiver", "exempt"].includes(ethics);
      form.elements.ethics_committee.required = ethics === "approved";
      form.elements.ethics_date.required = ["approved", "waiver"].includes(ethics);
      form.elements.consent_waiver.required = form.elements.consent_status.value === "waived";
      if (form.reportValidity()) {
        if (button.dataset.reviewMode === "review") await save(true, button);
        else dialog.showModal();
      }
    }
    else if (button.hasAttribute("data-cd-cancel-lock")) dialog.close();
    else if (button.hasAttribute("data-cd-confirm-lock")) await save(true, button);
    else if (button.hasAttribute("data-cd-clear-power")) {
      review.edited();
      if (!powerChanged) power = powerInputs = null;
      powerChanged = false;
      const form = button.form, sources = state.power_sources || [];
      const edited = state.draft || (amendment ? state.versions.at(-1) : null);
      const target = !edited || edited.brief_fingerprint === state.brief?.fingerprint ? state.brief_prefill?.power_target : null;
      button.closest(".cd-power").outerHTML = clinicalPowerPanel(power, powerInputs, sources, target);
      form.querySelector(".cd-power").open = true;
      clinicalLoadPowerSources(form, powerInputs, sources);
      host.querySelector("[data-cd-power]").focus();
    } else if (button.hasAttribute("data-cd-power")) {
      busy = button.disabled = true;
      const form = button.form;
      form.inert = true;
      const error = host.querySelector("[data-cd-power-error]");
      try {
        error.textContent = "";
        const sources = state.power_sources || [];
        const receipt = await api(base + "/power", clinicalPowerInputs(form.elements, sources));
        if (!live()) return;
        power = receipt;
        powerInputs = receipt.inputs;
        powerChanged = false;
        host.querySelector("[data-cd-estimate]").innerHTML = clinicalPowerReceipt(receipt);
        const reset = host.querySelector("[data-cd-clear-power]");
        reset.hidden = false;
        reset.textContent = "Remove estimate";
      } catch (problem) { if (live()) error.textContent = problem.message; }
      finally { busy = button.disabled = form.inert = false; }
    }
  });
  render();
}
