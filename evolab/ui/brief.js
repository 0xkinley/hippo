"use strict";

const briefRoutes = {
  public_data:"Reanalyse published data", user_data:"Reanalyse your own data", chart_review:"Review existing patient records",
  animal_experiment:"Run a prospective animal experiment", trial:"Run a prospective trial", survey_registry:"Use a survey or registry",
};
const briefStandards = ["ARRIVE 2.0", "STROBE", "CONSORT", "PRISMA", "SPIRIT"];

function briefQuestionFields(project, state = {}) {
  const fields = project.study_flow.question_fields;
  return state.lens === "public_health" ? {...fields, population:"Population", exposure:"Exposure or policy",
    comparison:"Comparison group or setting", setting:"Setting", population_scale:"Population scale"} : fields;
}

function briefFields(project, state) {
  return [
    {title:"Study question", fields:[
      ["title", "Brief title", "text", 120], ["route", "Study route", "route"],
      ...Object.entries(briefQuestionFields(project, state)).map(([field, label]) => ["question." + field, label, "text", 300]),
      ["hypothesis", "What you expect to find", "area"], ["what_it_can_show", "What this study can show", "area"],
    ]},
    {title:"Outcomes and measurements", fields:[
      ["primary_outcome.name", "Primary outcome", "text"], ["primary_outcome.definition", "Outcome definition", "area"],
      ["primary_outcome.measurement", "How it is measured", "area"], ["primary_outcome.timing", "When it is measured", "text"],
      ["smallest_meaningful_difference.value", "Smallest meaningful difference", "number"],
      ["smallest_meaningful_difference.unit", "Unit of the difference", "text"],
      ["smallest_meaningful_difference.unknown", "Unknown, will estimate in Design", "check"],
      ["secondary_outcomes", "Secondary outcomes, one per line", "lines"],
    ]},
    {title:"Sources, risks and resources", fields:[
      ["prior_evidence", "Prior evidence", "evidence"], ["known_pitfalls", "Known pitfalls", "pitfalls"],
      ["data_or_resources_needed", "Data or resources, one per line", "lines"], ["feasibility.time", "Time", "text"],
      ["feasibility.cost_band", "Cost band", "text"], ["feasibility.sample_size", "Sample size", "text"],
      ["feasibility.receipts", "Feasibility receipts", "receipts"], ["approvals", "Approvals needed, one per line", "lines"],
      ["reporting_standard", "Reporting standard", "standard"], ["why_this_brief", "Why this brief fits", "area"],
      ["risks", "Risks to investigate", "risks"],
    ]},
  ];
}

function briefGet(value, path) {
  return path.split(".").reduce((current, key) => current?.[key], value);
}

function briefSet(value, path, replacement) {
  const keys = path.split(".");
  const parent = keys.slice(0, -1).reduce((current, key) => current[key] ||= {}, value);
  parent[keys.at(-1)] = replacement;
}

function briefIsEdited(item, path) {
  return (item.edited_fields || []).some(field => field === path || field.startsWith(path + ".") || path.startsWith(field + "."));
}

function briefEditedLabel(item, path) {
  return briefIsEdited(item, path) ? '<small class="brief-mark">Edited by you</small>' : "";
}

function briefRouteTitle(route, state) {
  const supported = state.routes?.find?.(item => item.id === route);
  return (briefRoutes[route] || route || "Choose a study route") +
    (supported && supported.available === false ? " · outside hippo" : "");
}

function briefSelect(options, value, attrs) {
  return '<select' + attrs + '>' + options.map(([key, label]) => '<option value="' + escapeHTML(key) + '"' +
    (key === value ? ' selected' : '') + '>' + escapeHTML(label) + '</option>').join("") + '</select>';
}

function briefReceiptText(receipt) {
  const tools = {feasibility_calc:"Feasibility calculation",power:"Power calculation",frame_saved_evidence:"Evidence from Know"};
  const call = tools[receipt.tool] || String(receipt.tool || "").replaceAll("_", " ");
  return [...new Set([receipt.source, receipt.title || call || "Saved check", receipt.location].filter(Boolean))].join(" · ");
}

function briefReceiptsList(state, ids) {
  const wanted = new Set(ids || []);
  return frameReceipts(state.receipts || [], [...wanted]);
}

function briefReceiptChoices(state, selected, feasibility = false) {
  const receipts = (state.receipts || []).filter(item => !feasibility || !item.source && ["feasibility_calc", "power"].includes(item.tool));
  const options = receipts.map(item => [item.id, briefReceiptText(item)]);
  for (const id of selected) if (!options.some(([key]) => key === id)) options.push([id, "Earlier saved receipt"]);
  return options.length ? '<fieldset class="brief-receipt-choices"><legend>Supporting receipts</legend>' +
    options.map(([id, label]) => '<label><input type="checkbox" data-brief-receipt value="' + escapeHTML(id) + '"' +
      (selected.includes(id) ? ' checked' : '') + '> ' + escapeHTML(label) + '</label>').join("") + '</fieldset>' : '';
}

function briefPublications(state) {
  const pairs = new Map();
  for (const receipt of state.receipts || []) {
    if (receipt.source && receipt.quote && receipt.quote.length <= 1800) {
      const key = JSON.stringify([receipt.source, receipt.quote]);
      if (!pairs.has(key)) pairs.set(key, receipt);
    }
  }
  return [...pairs.values()];
}

function briefPassagePreview(source, quote) {
  return source && quote ? frameSourceLink(source) + '<blockquote>' + escapeHTML(quote) + '</blockquote>' : '';
}

function briefPassageInput(value, state) {
  const options = briefPublications(state);
  const selected = options.find(item => item.source === value.source && item.quote === value.quote);
  const earlier = value.source && !selected;
  const option = item => [item.id, briefReceiptText(item) + ' · ' + item.quote.slice(0, 78)];
  return '<label>Saved publication passage' + briefSelect([["", "Choose a passage from the saved evidence"],
    ...(earlier ? [["earlier", "Earlier saved passage"]] : []), ...options.map(option)], selected?.id || (earlier ? "earlier" : ""),
    ' data-brief-passage' + (earlier ? ' data-earlier-source="' + escapeHTML(value.source) + '" data-earlier-quote="' + escapeHTML(value.quote) + '"' : '')) +
    '</label><input type="hidden" data-brief-row-field="source" value="' + escapeHTML(value.source) +
    '"><input type="hidden" data-brief-row-field="quote" value="' + escapeHTML(value.quote) +
    '"><div class="brief-passage" data-brief-passage-preview>' + briefPassagePreview(value.source, value.quote) + '</div>';
}

function briefRow(type, value, state) {
  const text = (key, label, limit) => '<label>' + label + '<textarea data-brief-row-field="' + key + '" maxlength="' + limit +
    '" rows="2">' + escapeHTML(value[key]) + '</textarea></label>';
  const details = type === "evidence" ? briefPassageInput(value, state) :
    text("reason", type === "risks" ? "Risk" : "Pitfall", 500) + (type === "risks" ?
      '<label>Severity' + briefSelect([['low','Low'],['moderate','Moderate'],['high','High']], value.severity || "moderate",
        ' data-brief-row-field="severity"') + '</label>' : '') + briefReceiptChoices(state, value.receipts || []);
  return '<div class="brief-record" data-brief-row>' + details +
    '<button type="button" class="quiet" data-brief-action="remove-row">Remove entry</button></div>';
}

function briefInput(description, item, state) {
  const [path, label, type, limit] = description;
  const value = briefGet(item.brief, path);
  const mark = briefEditedLabel(item, path);
  const attrs = ' name="' + path + '"';
  if (["evidence", "pitfalls", "risks"].includes(type)) {
    return '<fieldset class="brief-record-set" data-brief-array="' + path + '" data-brief-type="' + type + '"><legend>' + label +
      mark + '</legend><div data-brief-records>' + (value || []).map(row => briefRow(type, row, state)).join("") + '</div>' +
      (type === "evidence" && !briefPublications(state).length ? '<p>No publication passages have been saved for this brief.</p>' :
        '<button type="button" class="quiet" data-brief-action="add-row">' + (type === "evidence" ? 'Add a saved passage' : 'Add entry') + '</button>') + '</fieldset>';
  }
  if (type === "receipts") return '<div data-brief-receipts="' + path + '">' + (briefReceiptChoices(state, value || [], true) ||
    '<p>No feasibility calculations or power estimates are saved for this brief.</p>') + mark + '</div>';
  if (type === "check") return '<label class="brief-toggle"><input type="checkbox"' + attrs + (value === true ? ' checked' : '') +
    '> ' + label + mark + '</label>';
  const help = path.endsWith(".value") ? ' ' + tip("The smallest difference you would consider important. Use the same units as your outcome.") : '';
  let field;
  if (type === "route") field = briefSelect([["", "Choose a route"], ...Object.keys(briefRoutes).map(key => [key, briefRouteTitle(key, state)])], value, attrs);
  else if (type === "standard") field = briefSelect([["", "Choose a standard"], ...briefStandards.map(key => [key, key])], value, attrs);
  else if (type === "area" || type === "lines") field = '<textarea' + attrs + ' maxlength="' + (limit || 1200) + '" rows="3">' +
    escapeHTML(Array.isArray(value) ? value.join("\n") : value) + '</textarea>';
  else field = '<input' + attrs + (type === "number" ? ' type="number" min="0" step="any"' : ' maxlength="' + (limit || 500) + '"') +
    ' value="' + escapeHTML(value) + '">';
  return '<label>' + label + help + mark + field + '</label>';
}

function briefRead(form, project, state) {
  const values = {};
  for (const [path, , type] of briefFields(project, state).flatMap(section => section.fields)) {
    const control = form.elements.namedItem(path);
    const text = control?.value?.trim() || "";
    let value;
    if (type === "check") value = control.checked;
    else if (type === "number") value = text ? Number(text) : null;
    else if (type === "lines") value = text.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
    else if (type === "receipts") value = [...form.querySelectorAll('[data-brief-receipts="' + path + '"] [data-brief-receipt]:checked')].map(node => node.value);
    else if (["evidence", "pitfalls", "risks"].includes(type)) {
      value = [...form.querySelectorAll('[data-brief-array="' + path + '"] [data-brief-row]')].map(row => {
        const entry = Object.fromEntries([...row.querySelectorAll("[data-brief-row-field]")].map(node => [node.dataset.briefRowField, node.value.trim()]));
        if (type !== "evidence") entry.receipts = [...row.querySelectorAll("[data-brief-receipt]:checked")].map(node => node.value);
        return entry;
      }).filter(entry => entry.source || entry.quote || entry.reason);
    } else value = text;
    briefSet(values, path, value);
  }
  if (values.smallest_meaningful_difference.unknown) Object.assign(values.smallest_meaningful_difference, {value:null, unit:""});
  return values;
}

function briefReadOnlyValue(value, type, state) {
  if (type === "route") return escapeHTML(briefRouteTitle(value, state));
  if (type === "check") return value ? "Yes" : "";
  if (!Array.isArray(value)) return escapeHTML(value);
  if (!value.length) return "";
  if (type === "receipts") return briefReceiptsList(state, value);
  return '<ul class="lc-list">' + value.map(item => '<li>' + (type === "evidence" ?
    frameSourceLink(item.source) + '<blockquote>' + escapeHTML(item.quote) + '</blockquote>' : typeof item === "string" ?
      type === "catalog" ? briefCatalogResource(item) : escapeHTML(item) :
      '<p>' + (item.severity ? '<strong>' + escapeHTML(item.severity) + ' severity</strong> · ' : '') + escapeHTML(item.reason) + '</p>' +
      briefReceiptsList(state, item.receipts)) + '</li>').join("") + '</ul>';
}

function briefCatalogResource(value) {
  const locator = /\bOpenML\s*#\s*(\d+)\b|^https:\/\/www\.openml\.org\/d\/(\d+)\/?$/i.exec(value);
  return escapeHTML(value) + (locator ? ' <a class="lc-cite" href="https://www.openml.org/d/' + (locator[1] || locator[2]) +
    '" target="_blank" rel="noopener noreferrer">OpenML catalog</a>' : '');
}

function briefRows(project, item, state, others = []) {
  const question = item.brief.question || {};
  const lens = item.based_on?.lens || ("setting" in question || "population_scale" in question ? "public_health" : state.lens);
  const fields = briefFields(project, {lens}).flatMap(section => section.fields);
  return '<dl class="brief-facts">' + fields.filter(([path]) => path !== "title").map(([path, label, type]) => {
    const value = briefGet(item.brief, path);
    const shown = briefReadOnlyValue(value, path === "data_or_resources_needed" && item.brief.route === "public_data" ? "catalog" : type, state);
    if (!shown) return "";
    const different = others.some(other => JSON.stringify(briefGet(other.brief, path)) !== JSON.stringify(value));
    return '<div' + (different ? ' data-brief-difference' : '') + '><dt>' + label + briefEditedLabel(item, path) + '</dt><dd>' + shown + '</dd></div>';
  }).join("") + '</dl>';
}

function briefOptions(project, state) {
  const different = path => state.variants.some(item => !briefEqual(briefGet(item.brief, path), briefGet(state.variants[0].brief, path)));
  const fact = (path, label, value) => '<p' + (different(path) ? ' data-brief-difference' : '') + '><strong>' + label + '</strong><br>' + escapeHTML(value) + '</p>';
  return state.variants?.length ? (state.variants.length > 1 ? '<p class="brief-swipe">Swipe to compare study briefs.</p>' : '') +
    '<div class="brief-alternatives" role="region" aria-label="Study brief alternatives" tabindex="0">' +
    state.variants.map(item => '<article class="brief-alternative"><h3>' + escapeHTML(item.brief.title || "Untitled study brief") + '</h3>' +
      '<p class="lc-by">' + escapeHTML(item.by || "Unverified") + '</p>' + fact("route", "Study route", briefRouteTitle(item.brief.route, state)) +
      (item.brief.primary_outcome?.name ? fact("primary_outcome.name", "Primary outcome", item.brief.primary_outcome.name) : '') +
      (different("question.population") ? fact("question.population", "Population", item.brief.question?.population || "Still to define") : '') +
      (different("question.comparison") ? fact("question.comparison", "Comparison", item.brief.question?.comparison || "Still to define") : '') +
      '<details class="lc-disclosure"><summary>Read this alternative</summary>' + briefRows(project, item, state, state.variants) + '</details>' +
      '<div class="frame-actions"><button type="button" class="secondary" data-brief-action="start" data-brief-variant="' + escapeHTML(item.id) + '"' +
      (state.draft && !state.inputs_changed ? ' disabled' : '') + '>Edit this brief</button><button type="button" class="quiet" data-brief-action="discard" data-brief-variant="' +
      escapeHTML(item.id) + '">Discard alternative</button></div></article>').join("") + '</div>' : '';
}

function briefHistory(project, state) {
  if (!state.versions?.length) return "";
  return lcPanel("Brief history", state.versions.slice().reverse().map(item => '<details class="lc-disclosure" data-brief-version="' +
    escapeHTML(item.fingerprint) + '"><summary>Brief v' + escapeHTML(item.n) + ' · ' + escapeHTML(item.brief.title) + '</summary>' +
    '<p class="lc-by">' + escapeHTML(item.by || "Unverified") + '</p>' + (item.locked_at ? '<p>Locked ' +
      escapeHTML(lcJourneyDate(item.locked_at)) + '</p>' : '') + briefRows(project, item, {...state, receipts:item.receipts || []}) + '</details>').join(""));
}

function briefReasonField(guard, label, saved = "") {
  return guard?.required ? '<p class="lc-journey-warning">' + escapeHTML(guard.warning) + '</p><label>' + label +
    '<textarea name="reason" rows="3" maxlength="1000" required>' + escapeHTML(saved) + '</textarea></label>' : '';
}

function briefCombine(project, state) {
  const options = (state.variants || []).filter(item => item.id !== state.draft.variant_id);
  if (!options.length) return "";
  const fields = briefFields(project, state).flatMap(section => section.fields).map(([path, label]) => [path, label]);
  return '<details class="lc-disclosure" data-brief-combine><summary>Combine with another alternative</summary>' +
    '<form class="brief-form" data-brief-form="combine"><label>Copy from' +
    briefSelect(options.map(item => [item.id, item.brief.title || "Untitled study brief"]), options[0].id, ' name="variant_id"') + '</label>' +
    '<label>Field to copy' + briefSelect(fields, fields[0][0], ' name="field"') + '</label>' +
    (!state.draft.amendment_post_data ? briefReasonField(state.guard, "Reason for changing the brief") : '') +
    '<button class="secondary" type="submit">Copy field into this draft</button></form></details>';
}

function briefEditor(project, state, preview = false) {
  const item = state.draft;
  return lcPanel("Edit your study brief", '<p class="lc-by">' + escapeHTML(item.by || "Unverified") + '</p>' +
    '<form class="brief-form" data-brief-form="edit">' + briefFields(project, state).map((section, index) =>
      '<details class="lc-disclosure"' + (index ? '' : ' open') + '><summary>' + section.title + '</summary><div class="brief-editor-fields">' +
      section.fields.map(description => briefInput(description, item, state)).join("") + '</div></details>').join("") +
    (!item.amendment_post_data ? briefReasonField(state.guard, "Reason for changing the brief", item.pending_reason) : '') +
    '<div class="frame-actions"><button class="secondary" type="submit" value="save">Save edits</button>' +
    '<button class="primary" type="submit" value="review">Review lock checklist</button></div></form>' + (preview ? '' :
    '<div data-brief-combine-slot>' + briefCombine(project, state) + '</div>' +
    '<div class="frame-actions"><button class="quiet" type="button" data-brief-action="discard">Discard this draft</button></div>'));
}

function briefLockChecklist(state) {
  const checks = state.checks || {};
  const guard = state.guard;
  const proceed = (checks.items || []).some(item => item.field === "gap_verdict" && !item.passed);
  const issueCheck = (checks.items || []).some(item => item.field === "high_severity" && !item.passed);
  const issues = issueCheck ? (checks.issues || []).filter(issue => issue.severity === "high") : [];
  const blocker = (checks.items || []).some(item => !item.passed && !["gap_verdict", "high_severity"].includes(item.field));
  const hold = !state.selection || state.inputs_changed || !state.draft?.brief.title || blocker ||
    issueCheck && !issues.length || !(checks.items || []).length;
  const rows = (checks.items || []).map(item => '<li data-brief-check="' + escapeHTML(item.field) + '"><strong>' +
    (item.passed ? "Ready" : "Needs attention") + '</strong><p>' + escapeHTML(item.message) + '</p></li>').join("");
  const warnings = (checks.warnings || []).filter(item => item.field !== "high_severity").map(item =>
    '<p class="lc-journey-warning">' + escapeHTML(item.message) + '</p>').join("");
  return lcPanel("Lock checklist", '<ul class="lc-list brief-checks">' + rows + '</ul>' + warnings +
    (!state.draft?.brief.title ? '<p>Enter the study brief title before locking.</p>' : '') +
    '<form class="brief-form" data-brief-form="lock">' +
    (proceed ? '<label>Reason for proceeding with an already studied question<textarea name="proceed_reason" rows="3" maxlength="1000" required></textarea></label>' : '') +
    (issues.length ? '<fieldset><legend>High-severity issues to acknowledge</legend>' + issues.map(issue =>
      '<label class="brief-toggle"><input type="checkbox" name="acknowledged" value="' + escapeHTML(issue.id) + '" required> ' +
      escapeHTML(issue.reason) + '</label>' + briefReceiptsList(state, issue.receipts)).join("") + '</fieldset>' : '') +
    briefReasonField(guard, "Reason for changing the brief", state.draft?.amendment_post_data ? state.draft.amendment_reason : "") +
    '<div class="frame-actions"><button class="secondary" type="button" data-brief-action="edit-view">Back to edits</button>' +
    '<button class="primary" type="submit" data-brief-lock' + (hold ? ' disabled' : '') + '>Lock study brief</button></div></form>');
}

function briefStepGuide(project, state, step) {
  const earlier = [["Shortlist", "frame/shortlist"], ["Check the gaps", "frame/check"], ["Compare", "frame/compare"]];
  const last = [["Draft study briefs", "draft"], ["Lock one", "lock"]];
  return '<nav aria-label="Steps in Frame"><ol class="frame-steps brief-steps guide-steps">' +
    earlier.map(([label, path]) => '<li><a href="' + lcHref(project.id, path) + '">' + label + '</a></li>').join("") +
    last.map(([label, key]) => '<li' + (key === step ? ' aria-current="step"' : '') + '><button type="button" data-brief-action="' +
      (key === "draft" ? 'edit-view' : 'review') + '"' + (key === "lock" && !state.draft && !state.active ? ' disabled' : '') +
      '>' + label + '</button></li>').join("") + '</ol></nav>';
}

function briefRequestView(project, state, showFallback) {
  const running = state.job?.status === "running";
  const attempts = state.job?.remaining;
  const hasAlternatives = state.variants?.length > 0;
  const options = briefOptions(project, state);
  const message = state.job?.message;
  const generation = '<button type="button" class="' + (hasAlternatives || state.draft ? 'secondary' : 'primary') +
    '" data-brief-action="generate"' + (attempts === 0 || running ? ' disabled' : '') + '>' +
    (hasAlternatives || attempts != null && message ? "Ask for another brief" : "Ask Hippo for study briefs") + '</button>';
  const manual = state.draft && state.inputs_changed ?
    '<button type="button" class="secondary" data-brief-action="start">Start a new draft for this comparison</button>' :
    !state.draft && !showFallback ? '<button type="button" class="secondary" data-brief-action="start">Start with an editable form</button>' : '';
  return '<div data-brief-options>' + lcPanel("Draft study briefs", '<p>Explore different ways to answer the question. Pick one to edit, or start from the saved comparison.</p>' +
    (state.lens === "public_health" ? '<p>Consider whose outcomes matter, where the study applies, and whether survey, registry or other public data can answer the question.</p>' : '') +
    '<div class="frame-actions">' +
    (state.selection ? generation : '') + manual + '</div>' +
    (attempts === 0 ? '<p>You’ve used today’s brief requests for this comparison.</p>' : '') + options) + '</div>';
}

function briefLocked(project, state, item) {
  const guard = state.guard;
  const current = item.fingerprint === state.active?.fingerprint;
  const reopen = guard?.required ? '<details class="lc-disclosure"><summary>Reopen as a draft</summary>' +
    '<p class="lc-journey-warning">' + escapeHTML(guard.warning) + '</p><form class="brief-form" data-brief-form="reopen">' +
    '<label>Reason for reopening this brief<textarea name="reason" rows="3" maxlength="1000" required></textarea></label>' +
    '<button class="secondary" type="submit">Reopen as a draft</button></form></details>' :
    '<button class="secondary" type="button" data-brief-action="reopen">Reopen as a draft</button>';
  return lcPanel("Locked study brief", '<h3>Brief v' + escapeHTML(item.n) + ' · ' + escapeHTML(item.brief.title) + '</h3>' +
    '<p class="lc-by">' + escapeHTML(item.by || "Unverified") + '</p>' +
    (state.inputs_changed ? '<p>Evidence or the selected comparison has changed. Review the shortlist and the lock checklist before using this brief.</p>' : '') +
    briefRows(project, item, {...state, receipts:item.receipts || []}) + '<div class="frame-actions">' +
    (project.study_flow.design_available && current ? '<a class="primary" href="' + lcHref(project.id, "design") +
      '">Go ahead: design this study</a>' : '') + (state.selection ? '<a class="secondary" href="' + lcHref(project.id, "frame/brief/change-gap") +
    '">Change the gap this study answers</a>' : '') + '</div>' +
    (!state.draft && state.selection && item.based_on?.opportunity_ref === state.selection ? reopen : ''));
}

function briefChangeGap(project, state) {
  return lcPanel("Change the gap this study answers", '<p>Park the current comparison and choose another one from the shortlist. The saved brief and designs stay in version history.</p>' +
    '<form class="brief-form" data-brief-form="change-gap">' + (state.guard?.required ? '<p class="lc-journey-warning">' +
      escapeHTML(state.guard.warning) + '</p><label>Reason for changing the gap<textarea name="reason" rows="3" maxlength="1000" required></textarea></label>' : '') +
    '<div class="frame-actions"><button class="primary" type="submit">Park the gap and open the shortlist</button>' +
    '<a class="secondary" href="' + lcHref(project.id, "frame/brief") + '">Keep this gap</a></div></form>');
}

function briefEqual(left, right) {
  if (left === right) return true;
  if (!left || !right || typeof left !== "object" || typeof right !== "object") return false;
  return Object.keys(left).length === Object.keys(right).length && Object.entries(left).every(([key, value]) => briefEqual(value, right[key]));
}

function openBriefStage(project, live, requested = "") {
  const root = content.querySelector("#frame-stage");
  if (!root) return;
  const path = lcPath(project.id, "/frame/brief");
  root.innerHTML = '<div data-brief-status role="status" aria-live="polite">Opening the study brief…</div>' +
    '<p data-brief-error class="form-error" role="alert" tabindex="-1"></p><div data-brief-body></div>';
  const body = root.querySelector("[data-brief-body]");
  const status = root.querySelector("[data-brief-status]");
  const error = root.querySelector("[data-brief-error]");
  const current = () => live() && root.isConnected;
  let state, step = "draft", busy = false, timer, fallbackEditor = false;

  function editingItem() {
    return state.draft || (fallbackEditor ? state.fallback : null);
  }

  function showJobMessage() {
    status.textContent = state.job?.status === "running" ? state.job.message || "Drafting study brief alternatives…" : state.job?.message || "";
  }

  function paint(fromEditor) {
    if (!state.draft && !state.variants?.length && state.job?.status === "failed" && !state.guard?.required) fallbackEditor = true;
    const item = editingItem();
    const editedItem = fromEditor?.id === item?.id && fromEditor ? {...item, brief:fromEditor.brief, pending_reason:fromEditor.reason} : item;
    const view = state.draft ? {...state, draft:editedItem} : state;
    showJobMessage();
    const version = requested && state.versions?.find(item => item.fingerprint === requested);
    if (version && version.fingerprint !== state.active?.fingerprint) {
      body.innerHTML = lcPanel("Saved study brief v" + escapeHTML(version.n), '<h3>' + escapeHTML(version.brief.title) + '</h3>' +
        '<p class="lc-by">' + escapeHTML(version.by) + '</p>' + briefRows(project, version, {...view, receipts:version.receipts || []}) +
        '<a class="secondary" href="' + lcHref(project.id, "frame/brief") + '">Open the current brief</a>');
      return;
    }
    if (requested === "change-gap") { body.innerHTML = briefChangeGap(project, view); return; }
    const noBrief = !view.selection && !view.draft && !view.active;
    const last = view.active || view.versions?.at(-1);
    const archived = last ? briefLocked(project, view, last) : "";
    const lensNote = view.lens && view.display_lens && view.lens !== view.display_lens ?
      '<p>This brief keeps the checks from the ' + (view.lens === "public_health" ? 'public health' : 'clinical or lab') +
      ' lens used to draft it.</p>' : '';
    body.innerHTML = briefStepGuide(project, view, step) + lensNote + (noBrief ? lcPanel("Choose a comparison first",
      '<p>Check the gaps and choose a comparison before drafting your study brief.</p><a class="primary" href="' +
      lcHref(project.id, "frame/shortlist") + '">Open the shortlist</a>') : '') +
      (view.draft && view.inputs_changed ? '<p class="lc-journey-warning">Study inputs have changed. Check the selected comparison again before locking this brief.</p>' : '') +
      (!noBrief && !view.active && (step === "draft" || view.inputs_changed) && view.selection ? briefRequestView(project, view, fallbackEditor) : '') +
      (view.draft && (!view.selection || view.inputs_changed) ? lcPanel("Saved draft study brief", briefRows(project, view.draft, view) +
        '<p>' + (view.selection ? 'Start a new draft for this comparison to continue.' : 'Choose a comparison to continue with the draft.') +
        '</p><a class="secondary" href="' + lcHref(project.id, "frame/shortlist") + '">Open the shortlist</a>') :
        view.draft ? step === "lock" ? briefLockChecklist(view) : briefEditor(project, view) :
          editedItem && view.selection && !view.active ? briefEditor(project, {...view, draft:editedItem}, true) : archived) +
      (view.draft && archived ? '<details class="lc-disclosure"><summary>Read the currently locked brief</summary>' + archived + '</details>' : '') +
      briefHistory(project, view);
    fromEditor?.sections?.forEach((open, index) => {
      const disclosure = body.querySelectorAll('[data-brief-form="edit"] > details')[index];
      if (disclosure) disclosure.open = open;
    });
  }

  function editorSnapshot() {
    const form = body.querySelector('[data-brief-form="edit"]');
    const item = editingItem();
    return form && item ? {id:item.id, brief:briefRead(form, project, state), reason:form.elements.namedItem("reason")?.value.trim() || "",
      sections:[...form.querySelectorAll(":scope > details")].map(item => item.open)} : null;
  }

  function syncJobView() {
    showJobMessage();
    if (body.querySelector('[data-brief-form="lock"]')) return;
    const options = body.querySelector("[data-brief-options]");
    if (!options || !body.querySelector('[data-brief-form="edit"]')) {
      paint();
      return;
    }
    // Keep the editor attached so typing, selections and unsaved rows survive a background request.
    const scroll = options.querySelector(".brief-alternatives")?.scrollLeft;
    const focus = document.activeElement;
    const fromGenerate = focus?.matches('[data-brief-action="generate"]');
    if (!options.contains(focus) || fromGenerate) {
      options.outerHTML = briefRequestView(project, state, fallbackEditor);
      const scroller = body.querySelector(".brief-alternatives");
      if (scroller && scroll) scroller.scrollLeft = scroll;
      if (fromGenerate && state.job?.status !== "running") body.querySelector('[data-brief-action="generate"]')?.focus({preventScroll:true});
    }
    const combo = body.querySelector("[data-brief-combine-slot]");
    if (combo && !combo.contains(focus)) combo.innerHTML = briefCombine(project, state);
  }

  function schedule() {
    clearTimeout(timer);
    if (state.job?.status !== "running") return;
    timer = setTimeout(async () => {
      if (!current() || busy) return;
      try {
        const next = await api(path);
        if (!current() || busy) return;
        state = next;
        if (state.job?.status === "running") showJobMessage();
        else syncJobView();
      } catch (problem) {
        if (current()) error.textContent = problem.message;
      } finally {
        if (current() && !busy) schedule();
      }
    }, 1300);
  }

  async function change(action, fields = {}, nextStep = step) {
    if (busy || !state) return;
    busy = true;
    clearTimeout(timer);
    error.textContent = "";
    const working = editorSnapshot();
    const control = document.activeElement;
    if (control?.tagName === "BUTTON") control.disabled = true;
    try {
      if (action === "edit" && !state.draft && fallbackEditor) {
        state = await api(path, {action:"start", variant_id:"form", revision:state.revision});
        if (!current()) return;
        if (working) working.id = state.draft.id;
        fallbackEditor = false;
      }
      if (action === "combine" && working && !briefEqual(working.brief, state.draft.brief)) {
        state = await api(path, {action:"edit", revision:state.revision, brief:working.brief, reason:fields.reason});
        if (!current()) return;
      }
      state = action === "generate" ? await api(path + "/generate", {revision:state.revision}) :
        await api(path, {action, revision:state.revision, ...fields});
      if (!current()) return;
      if (action === "change_gap") {
        location.hash = lcHref(project.id, "frame/shortlist");
        return;
      }
      if (action === "reopen" && requested && requested !== "lock") {
        location.hash = lcHref(project.id, "frame/brief");
        return;
      }
      if (action === "start" || action === "discard" && !fields.variant_id) fallbackEditor = false;
      step = nextStep;
      if (action === "generate") syncJobView();
      else paint(action === "discard" && fields.variant_id ? working :
        working && nextStep === "draft" ? {...working, id:null} : null);
      if (["lock", "reopen", "discard"].includes(action)) {
        void refreshLifecycleJourney(project, "frame", live);
        if (action === "lock") status.textContent = "Study brief locked.";
      } else if (action === "edit" && nextStep === "draft") status.textContent = "Brief edits saved.";
    } catch (problem) {
      if (!current()) return;
      if (working && working.id === state.draft?.id) paint(working);
      error.textContent = problem.message;
      error.focus();
    } finally {
      if (control?.tagName === "BUTTON" && control.isConnected) control.disabled = false;
      busy = false;
      if (current()) schedule();
    }
  }

  function review() {
    const form = body.querySelector('[data-brief-form="edit"]');
    if (form && !form.reportValidity()) return;
    const working = editorSnapshot();
    if (working && (!state.draft || !briefEqual(working.brief, state.draft.brief))) {
      void change("edit", {brief:working.brief, reason:working.reason}, "lock");
    }
    else { step = "lock"; paint(); }
  }

  body.addEventListener("click", event => {
    const button = event.target.closest("[data-brief-action]");
    if (!button || busy || !state) return;
    const action = button.dataset.briefAction;
    if (action === "add-row") {
      const section = button.closest("[data-brief-array]");
      section.querySelector("[data-brief-records]").insertAdjacentHTML("beforeend", briefRow(section.dataset.briefType, {}, state));
      section.querySelector("[data-brief-row]:last-child :is(textarea,select)")?.focus();
    } else if (action === "remove-row") button.closest("[data-brief-row]").remove();
    else if (action === "edit-view") { step = "draft"; paint(editorSnapshot()); }
    else if (action === "review") review();
    else if (action === "start") {
      const variantId = button.dataset.briefVariant || "form";
      if (state.guard?.required && !state.draft?.amendment_post_data) {
        body.querySelector('[data-brief-form="start"]')?.remove();
        button.closest(".frame-actions").insertAdjacentHTML("afterend", '<form class="brief-form" data-brief-form="start">' +
          '<p class="lc-journey-warning">' + escapeHTML(state.guard.warning) + '</p><input type="hidden" name="variant_id" value="' +
          escapeHTML(variantId) + '"><label>Reason for changing the brief<textarea name="reason" rows="3" maxlength="1000" required>' +
          '</textarea></label><button class="secondary" type="submit">Start this draft</button></form>');
        body.querySelector('[data-brief-form="start"] textarea').focus();
      } else void change(action, {variant_id:variantId}, "draft");
    }
    else if (action === "discard") {
      if (button.dataset.briefVariant) void change(action, {variant_id:button.dataset.briefVariant}, "draft");
      else if (window.confirm("Discard your working draft? Saved alternatives and locked versions will stay available.")) void change(action, {}, "draft");
    } else void change(action, {}, "draft");
  });

  body.addEventListener("change", event => {
    const control = event.target.closest("[data-brief-passage]");
    if (!control) return;
    const row = control.closest("[data-brief-row]");
    const item = control.value === "earlier" ? {source:control.dataset.earlierSource, quote:control.dataset.earlierQuote} :
      briefPublications(state).find(entry => entry.id === control.value);
    row.querySelector('[data-brief-row-field="source"]').value = item?.source || "";
    row.querySelector('[data-brief-row-field="quote"]').value = item?.quote || "";
    row.querySelector("[data-brief-passage-preview]").innerHTML = briefPassagePreview(item?.source, item?.quote);
  });

  body.addEventListener("submit", event => {
    const form = event.target.closest("[data-brief-form]");
    if (!form || !state) return;
    event.preventDefault();
    const fields = new FormData(form);
    const reason = fields.get("reason")?.trim() || "";
    if (form.dataset.briefForm === "edit") {
      if (event.submitter?.value === "review") review();
      else void change("edit", {brief:briefRead(form, project, state), reason}, "draft");
    } else if (form.dataset.briefForm === "start") {
      void change("start", {variant_id:fields.get("variant_id"), reason}, "draft");
    } else if (form.dataset.briefForm === "combine") {
      void change("combine", {variant_id:fields.get("variant_id"), fields:[fields.get("field")], reason}, "draft");
    } else if (form.dataset.briefForm === "lock") {
      void change("lock", {confirm:true, reason, proceed_reason:fields.get("proceed_reason")?.trim() || "",
        acknowledged:fields.getAll("acknowledged")}, "lock");
    } else void change(form.dataset.briefForm.replace("-", "_"), {reason}, "draft");
  });

  void api(path).then(value => {
    if (!current()) return;
    state = value;
    step = state.active && !state.draft || requested === "lock" && state.draft ? "lock" : "draft";
    paint();
    schedule();
  }).catch(problem => {
    if (!current()) return;
    status.textContent = "";
    error.textContent = problem.message;
  });
}

function briefRecordedSource(project, design) {
  if (!design) return "";
  const artifact = project.journey?.history?.frame?.find(item => item.fingerprint === design.brief_fingerprint);
  if (!artifact) return design.brief_fingerprint ? '<p>The study brief used by this design is unavailable in the current history.</p>' :
    '<p>This saved design predates its study brief handoff.</p>';
  const href = lcHref(project.id, "frame/brief/" + encodeURIComponent(artifact.fingerprint));
  return '<p>Started from <a href="' + href + '">study brief v' + escapeHTML(artifact.version) + '</a> · ' + escapeHTML(artifact.summary) + '</p>';
}

function briefDesignSource(project, state, saved) {
  const source = state.brief;
  const differs = saved && saved.brief_fingerprint !== source?.fingerprint;
  const recorded = differs ? briefRecordedSource(project, saved) : "";
  if (!source) return recorded;
  const link = lcHref(project.id, "frame/brief/" + encodeURIComponent(source.fingerprint));
  const notes = state.brief_prefill?.notes || {};
  const labels = {population:"Population",setting:"Setting",population_scale:"Population scale",
    primary_outcome:"Primary outcome",study_period:"Study period",power:"Planning the sample size",
    approvals:"Approvals to arrange",known_pitfalls:"Pitfalls to review",secondary_analyses:"Secondary analyses",confounders:"Confounders"};
  return '<div class="brief-design-source">' + recorded + '<h3>' + (differs ? 'Available now · ' : 'Started from ') +
    '<a href="' + link + '">study brief v' + escapeHTML(source.version) +
    '</a></h3><p>' + escapeHTML(source.title) + '</p>' +
    Object.entries(notes).map(([key, value]) => '<p><strong>' + escapeHTML(labels[key] || key) + ' · from your brief</strong><br>' +
      escapeHTML(value) + '</p>').join("") +
    (state.brief_prefill?.warnings || []).map(value => '<p>' + escapeHTML(value) + '</p>').join("") +
    (state.brief_prefill?.prior_evidence?.length ? '<details class="lc-disclosure"><summary>Evidence carried from your brief</summary>' +
      briefReadOnlyValue(state.brief_prefill.prior_evidence, "evidence", {}) + '</details>' : '') +
    '<a class="secondary" href="' + lcHref(project.id, "frame/brief/change-gap") + '">Change the gap this study answers</a></div>';
}

function briefDesignGate(project) {
  return lcPanel("Start with a locked study brief", '<p>Choose a comparison in Frame, then define the study and lock your brief.</p>' +
    '<a class="primary" href="' + lcHref(project.id, "frame/brief") + '">Open Frame</a>');
}

function openBriefTabularDesign(project, state) {
  const question = state.brief.question || {};
  let plannerQuestion = state.brief.title;
  for (const [key, label] of Object.entries(briefQuestionFields(project, state.brief))) {
    if (!question[key]) continue;
    const next = plannerQuestion + ". " + label + ": " + question[key];
    if (next.length <= 500) plannerQuestion = next;
  }
  content.innerHTML = lcHeader(project, "Plan your data analysis.", "design") + lcPanel("Study brief", briefDesignSource(project, state) +
    '<p>The tabular planner carries over the question fields. Design and save your data analysis in that planner.</p>' +
    '<div class="frame-actions"><button type="button" class="primary" data-brief-tabular>Open the tabular planner</button></div>');
  content.querySelector("[data-brief-tabular]").addEventListener("click", () =>
    void openResearch({...project, question:plannerQuestion}));
}

function briefMarkDesignFields(host, fields) {
  if (!host) return;
  const badge = '<small class="brief-mark" data-brief-prefill>From your brief</small>';
  for (const [key, value] of Object.entries(fields || {})) {
    if (key === "arms") {
      const arms = [...host.querySelectorAll("[data-design-arm]")];
      value.forEach((row, index) => {
        for (const name of ["name", "intervention", "coexposure"]) {
          const control = arms[index]?.querySelector('[name="' + name + '"]');
          if (row[name] && control?.value === row[name]) control.insertAdjacentHTML("beforebegin", badge);
        }
      });
      continue;
    }
    const control = [...host.querySelectorAll("input[name],textarea[name],select[name]")].find(field => field.name === key);
    const expected = Array.isArray(value) ? value.join("\n") : String(value);
    if (control?.value.trim() === expected.trim()) control.insertAdjacentHTML("beforebegin", badge);
  }
}
