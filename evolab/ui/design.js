"use strict";

const designLayouts = {
  two_group: "Two independent groups", one_way: "Three or more independent groups",
  factorial_2x2: "Two factors with two levels each", repeated: "Repeated measurements",
};

function designChoices(matrix) {
  const groups = {explore: [], check: [], defer: []};
  for (const row of matrix?.rows || []) {
    row.cells.forEach((cell, col) => {
      const review = cell.review;
      if (cell.count || !review?.plan_id || !review.related_pmids.length || !groups[review.priority]) return;
      groups[review.priority].push({id: review.plan_id, endpoint: matrix.columns[col], row, pmids: review.related_pmids, reason:review.reason});
    });
  }
  return groups;
}

function initialDesignChoice(gaps, state, job, requestedPlan) {
  const ids = new Set(gaps.map(g => g.id));
  const runningPlan = job.status === "running" ? job.plan_id : null;
  const latest = state.versions.at(-1)?.design;
  const selected = [runningPlan, requestedPlan, state.draft?.plan_id, latest?.plan_id, gaps[0]?.id]
    .find(id => ids.has(id));
  let editing = state.draft?.plan_id === selected ? state.draft : null;
  if (!editing && requestedPlan && requestedPlan === selected) {
    editing = latest?.plan_id === selected ? latest : state.candidates.find(d => d.plan_id === selected);
  }
  const linkedPlan = requestedPlan || state.draft?.plan_id;
  const stale = linkedPlan && !ids.has(linkedPlan);
  return {selected, editing: editing || null, feedback: stale ? "This comparison has changed. Choose a gap from the current evidence map." : ""};
}

function designLimits(d, showProgress = false) {
  const rows = d.arrive.map(item => '<li><strong>' + escapeHTML(item.item) + '</strong> · ' +
    escapeHTML(item.status) + '<p>' + escapeHTML(item.detail) + '</p></li>').join("");
  const missing = d.arrive.filter(item => item.status === "missing").length;
  let summary = 'ARRIVE Essential 10 · ' + missing + ' missing';
  if (showProgress) {
    const counts = status => d.arrive.filter(item => item.status === status).length;
    const segments = d.arrive.map(item => '<i data-status="' + escapeHTML(item.status) + '" title="' +
      escapeHTML(item.item + ' · ' + item.status) + '"></i>').join("");
    summary = '<strong>ARRIVE Essential 10</strong><span class="m2-progress-strip" aria-hidden="true">' + segments +
      '</span><span class="m2-progress-key">' + counts("planned") + ' planned · ' + missing +
      ' missing · ' + counts("pending") + ' due after the study</span><small class="m2-checklist-note">Save your edits to update these checks.</small>';
  }
  return '<details class="lc-disclosure' + (showProgress ? ' m2-arrive-summary' : '') + '"><summary>' + summary + '</summary>' +
    '<ul class="lc-list">' + rows + '</ul><a href="https://arriveguidelines.org/arrive-guidelines" target="_blank" rel="noopener noreferrer">ARRIVE reporting guidelines ↗</a></details>';
}

function designAnalysis(d) {
  return '<details class="lc-disclosure"><summary>Planned analysis by outcome</summary><ul class="lc-list">' +
    d.analysis_plan.map(row => '<li><strong>' + escapeHTML(row.outcome) + '</strong> · ' + escapeHTML(row.role) +
      '<p>' + escapeHTML(row.comparison) + ' · ' + escapeHTML(row.assessment_time || "") + '</p><p>' + escapeHTML(row.test) + ' · α ' + escapeHTML(row.alpha) +
      ' · ' + escapeHTML(row.multiplicity) + '</p>' + (row.follow_up ? '<p>' + escapeHTML(row.follow_up) + '</p>' : '') +
      (row.transformation ? '<p>' + escapeHTML(row.transformation) + '</p>' : '') +
      '</li>').join("") + '</ul></details>';
}

function designBasis(d) {
  return '<details class="lc-disclosure"><summary>Basis for this design</summary><p class="lc-by">' +
    escapeHTML(d.original_by) + (d.by !== d.original_by ? ' · ' + escapeHTML(d.by) : '') + '</p>' +
    (d.gap.reason ? '<p>' + escapeHTML(d.gap.reason) + '</p>' : '') + '<ul class="lc-list">' +
    d.choice_sources.map(item => '<li><b>' + escapeHTML(item.choice) + '</b><p>' + escapeHTML(item.detail) +
      '</p>' + citationChips(item.pmids) + '</li>').join("") + '</ul>' +
    d.source_records.map(r => '<p>' + escapeHTML(r.title || "Study record") + ' ' + citationChips([r.pmid]) + '</p>').join("") + '</details>';
}

function designJustification(p, d) {
  return '<p><a href="' + lcHref(p.id, "know/" + encodeURIComponent(d.plan_id)) + '">Open the linked evidence gap</a> · ' +
    escapeHTML(d.gap.endpoint) + '</p>' + designBasis(d);
}

function designInput(key, labelText, value, type = "text") {
  const attrs = type === "number" ? ' type="number" step="any" min="0"' : ' maxlength="1000"';
  return '<label>' + escapeHTML(labelText) + '<input name="' + key + '"' + attrs + ' value="' +
    escapeHTML(value ?? "") + '"></label>';
}

function designText(key, labelText, value, maxLength) {
  return '<label>' + escapeHTML(labelText) + '<textarea name="' + key + '" rows="2"' +
    (maxLength ? ' maxlength="' + maxLength + '"' : '') + '>' +
    escapeHTML(value ?? "") + '</textarea></label>';
}

function designAssays(outcomes, methods) {
  return [...new Set(outcomes.filter(Boolean))].map(name => '<label>' + escapeHTML(name) + '<select data-assay="' +
    escapeHTML(name) + '">' + [["continuous","Continuous measurement"],["qpcr","qPCR"],["western","Western blot"]].map(([value,label]) =>
      '<option value="' + value + '"' + (methods[name] === value ? ' selected' : '') + '>' + label + '</option>').join("") + '</select></label>').join("");
}

function designArmFields(arm, i) {
  const levels = (key, name) => '<label>' + name + '<select name="' + key + '">' +
    [["", "Unspecified"], ["0","Absent"], ["1","Present"]].map(([v,label]) =>
      '<option value="' + v + '"' + (String(arm[key] ?? "") === v ? ' selected' : '') + '>' + label + '</option>').join("") + '</select></label>';
  return '<details class="lc-disclosure m2-group" data-design-arm><summary><span class="m2-group-position">' +
    (i === 0 ? 'Reference' : 'Group ' + (i + 1)) + '</span> <strong data-design-arm-name>' +
    escapeHTML(arm.name || "Unnamed group") + '</strong></summary><div class="lc-fields">' +
    designInput("name", "Group name", arm.name) + designInput("intervention", "Intervention", arm.intervention) +
    designInput("coexposure", "Co-exposure", arm.coexposure) + designInput("dose_mg_kg", "Dose per administration (mg/kg)", arm.dose_mg_kg, "number") +
    designInput("cumulative_dose_mg_kg", "Cumulative dose (mg/kg)", arm.cumulative_dose_mg_kg, "number") +
    designInput("route", "Route", arm.route) + designInput("schedule", "Administration or control schedule", arm.schedule) +
    designInput("stressor_protocol", "Stressor or co-exposure protocol", arm.stressor_protocol) +
    levels("factor_a", "Factor A level in a factorial study") + levels("factor_b", "Factor B level in a factorial study") +
    '</div><button type="button" class="quiet" data-design-remove-arm>Remove group</button></details>';
}

const designPages = [
  {key:"question", name:"Question", title:"Define the question"},
  {key:"groups", name:"Groups", title:"Set up the study groups"},
  {key:"outcomes", name:"Outcomes", title:"Choose what to measure"},
  {key:"review", name:"Review", title:"Review the study plan"},
];

function designQuestion(d) {
  return designText("title","Design title",d.title,1000) + designText("question","Research question",d.question) +
    '<label>Study design<select name="layout">' + Object.entries(designLayouts).map(([k,v]) =>
      '<option value="' + k + '"' + (k === d.layout ? ' selected' : '') + '>' + v + '</option>').join("") + '</select></label>' +
    '<div data-design-contrast' + (d.layout === "factorial_2x2" ? '' : ' hidden') +
    '><label>Primary factorial contrast<select name="factorial_contrast">' +
    [["interaction","Interaction between factors A and B"],["main_a","Main effect of factor A, averaged over B"],
      ["main_b","Main effect of factor B, averaged over A"]].map(([value,label]) => '<option value="' + value + '"' +
      ((d.factorial_contrast || "interaction") === value ? ' selected' : '') + '>' + label + '</option>').join("") + '</select></label></div>';
}

function designGroups(d) {
  const animals = [["species","Species"], ["strain","Strain"], ["sex","Sex"], ["age","Age"], ["experimental_unit","Experimental unit"]];
  const bias = [["randomisation","Randomisation plan"], ["blinding","Blinding plan"], ["exclusions","Eligibility and exclusion criteria"],
    ["humane_endpoints","Humane endpoints"]];
  return '<div class="m2-field-block"><h4 data-design-arm-count>Groups and interventions (' + d.arms.length + ')</h4>' +
    '<div data-design-arms>' + d.arms.map(designArmFields).join("") + '</div>' +
    '<button class="secondary" type="button" data-design-add-arm' + (d.arms.length >= 24 ? ' disabled' : '') + '>Add group</button></div>' +
    '<details class="lc-disclosure"><summary>Animals and experimental unit</summary><div class="lc-fields">' +
    animals.map(([k,v]) => designInput(k,v,d[k])).join("") + '</div></details>' +
    '<details class="lc-disclosure"><summary>Randomisation, blinding and welfare</summary>' +
    bias.map(([k,v]) => designText(k,v,d[k])).join("") + '</details>';
}

function designOutcomes(d) {
  return '<div class="lc-fields">' + designInput("primary_outcome","Primary outcome",d.primary_outcome) +
    designInput("alpha","Significance level (alpha)",d.alpha,"number") + '</div>' +
    designText("secondary_outcomes","Secondary outcomes, one per line",d.secondary_outcomes.join("\n")) +
    designText("time_points","Assessment times in order, one per line",d.time_points.join("\n")) +
    '<details class="lc-disclosure"><summary>Measurement methods and assay controls</summary><div class="lc-fields" data-design-assays>' +
    designAssays([d.primary_outcome,...d.secondary_outcomes], d.assays || {}) + '</div>' +
    designInput("reference_control","Reference gene or loading control, if applicable",d.reference_control) + '</details>';
}

function designReview(d, state, pmids) {
  return designLimits(d,true) +
    designPowerFields(d) + '<p role="status" data-design-power-note></p>' + designAnalysis(d) + designBasis(d) +
    '<details class="lc-disclosure"><summary>Supporting citations</summary>' +
    pmids.map(id => '<label><input type="checkbox" name="design_pmid" value="' + escapeHTML(id) + '"' +
      (d.pmids.includes(id) ? ' checked' : '') + '> PMID ' + escapeHTML(id) + '</label>').join("") + '</details>' +
    (state.versions.length ? designText("reason","Reason for changing the locked design",state.draft?.candidate_id === d.candidate_id ? state.draft_reason : "") : '');
}

function designGroupMap(count, layout) {
  let style = '';
  if (count > 4) style = ' m2-many-groups';
  else if (layout === "factorial_2x2" && count === 4) style = ' m2-factorial';
  return '<span aria-hidden="true" class="m2-arm-map-art' + style + '">' +
    '<span></span>'.repeat(count) + '</span><small>' + count + (count === 1 ? ' group' : ' groups') + '</small>';
}

function designEditor(p, d, state, gapPapers) {
  const version = state.versions.findLast(v => v.design === d);
  const origin = state.draft === d ? 'Saved draft' : version ? 'Revising version ' + version.version : 'Proposed design';
  const fields = [designQuestion(d), designGroups(d), designOutcomes(d), designReview(d,state,gapPapers || d.pmids)];
  return '<section class="panel m2-builder" aria-labelledby="m2-title"><form id="m2-design-form" data-active-page="question">' +
    '<header class="m2-builder-head" tabindex="-1"><div class="m2-builder-intro"><span class="m2-editor-state">' + origin +
    '</span><h2 id="m2-title">Design editor</h2><a class="m2-gap-link" href="' + lcHref(p.id,"know/" + encodeURIComponent(d.plan_id)) +
    '">Evidence gap · ' + escapeHTML(d.gap.endpoint) + ' ↗</a></div><button type="button" class="m2-arm-map" data-design-go="groups" aria-controls="m2-page-groups" title="Edit study groups">' +
    designGroupMap(d.arms.length,d.layout) + '</button></header><nav class="m2-checkpoints" aria-label="Design checkpoints">' +
    designPages.map(({key,name},i) => '<button type="button" class="m2-checkpoint" data-design-go="' + key +
      '" aria-controls="m2-page-' + key + '"' + (i === 0 ? ' aria-current="step"' : '') + '><span class="m2-node" aria-hidden="true">' +
      (i+1) + '</span><span class="m2-check-name">' + name + '</span></button>').join("") + '</nav>' +
    designPages.map(({key,title},i) => '<section class="m2-page" id="m2-page-' + key + '" data-design-page="' + key +
      '" aria-labelledby="m2-heading-' + key + '"' + (i ? ' hidden' : '') + '><div class="m2-page-head"><span class="m2-step-label">Checkpoint ' +
      (i+1) + ' of ' + designPages.length + '</span><h3 id="m2-heading-' + key + '" tabindex="-1">' + title + '</h3></div>' + fields[i] + '</section>').join("") +
    '<footer class="m2-builder-footer"><p role="status" data-design-edit-note></p><p class="form-error" data-design-error role="alert"></p>' +
    '<div class="m2-save-row"><button type="submit" class="secondary" value="save">Save draft</button>' +
    '<button type="button" class="primary m2-next" data-design-next data-design-go="groups">Next · Groups →</button>' +
    '<button type="submit" class="primary m2-next" value="lock" hidden>Lock design</button></div></footer></form></section>';
}

function showDesignPage(form, key, focus = false) {
  const index = designPages.findIndex(page => page.key === key);
  if (index < 0) return;
  form.dataset.activePage = key;
  for (const panel of form.querySelectorAll("[data-design-page]")) panel.hidden = panel.dataset.designPage !== key;
  for (const button of form.querySelectorAll(".m2-checkpoint")) {
    if (button.dataset.designGo === key) button.setAttribute("aria-current","step");
    else button.removeAttribute("aria-current");
  }
  const next = designPages[index+1], forward = form.querySelector("[data-design-next]");
  forward.hidden = !next;
  if (next) {
    forward.dataset.designGo = next.key;
    forward.textContent = "Next · " + next.name + " →";
  }
  form.querySelector('[value="lock"]').hidden = Boolean(next);
  if (focus) form.querySelector("#m2-heading-" + key).focus();
}

function readStudyDesign(form, base) {
  const data = {...base};
  for (const key of ["title","question","layout","species","strain","sex","age","experimental_unit","primary_outcome",
    "reference_control","randomisation","blinding","exclusions","humane_endpoints"]) data[key] = form.elements.namedItem(key).value.trim();
  data.alpha = form.elements.alpha.valueAsNumber;
  if (data.layout === "factorial_2x2") data.factorial_contrast = form.elements.factorial_contrast.value;
  else delete data.factorial_contrast;
  for (const key of ["secondary_outcomes","time_points"]) {
    data[key] = form.elements.namedItem(key).value.split("\n").map(item => item.trim()).filter(Boolean);
  }
  data.pmids = [...form.querySelectorAll('[name="design_pmid"]:checked')].map(el => el.value);
  data.assays = Object.fromEntries([...form.querySelectorAll("[data-assay]")].map(el => [el.dataset.assay,el.value]));
  data.arms = [...form.querySelectorAll("[data-design-arm]")].map(group => {
    const arm = {};
    for (const input of group.querySelectorAll("input,select")) {
      arm[input.name] = ["factor_a","factor_b","dose_mg_kg","cumulative_dose_mg_kg"].includes(input.name) ?
        (input.value ? Number(input.value) : null) : input.value.trim();
    }
    return arm;
  });
  return data;
}

function lockedDesignView(p, state) {
  if (!state.versions.length) return "";
  const last = state.versions.at(-1);
  return lcPanel("Locked designs", '<p>Version ' + last.version + ' · ' + escapeHTML(last.design.primary_outcome) + '</p>' +
    '<div class="split-line"><a class="primary" data-design-simulate href="' + lcHref(p.id,"simulate") + '">Open simulation</a>' +
    '<button type="button" class="secondary" data-design-revise>' +
    (state.draft?.candidate_id === last.design.candidate_id ? 'Continue saved revision' : 'Revise latest version') + '</button></div>' +
    [...state.versions].reverse().map(v => '<details class="lc-disclosure"><summary>Version ' + v.version + ' · ' +
      escapeHTML(v.design.title) + '</summary><p>' + escapeHTML(v.design.question) + '</p><p>' +
      escapeHTML(designLayouts[v.design.layout]) + ' · ' + escapeHTML(v.design.arms.map(a => a.name).join(", ")) + '</p><p>' +
      escapeHTML(v.design.time_points.join(" · ")) + '</p><p>' +
      (v.design.n_per_group ? escapeHTML(v.design.n_per_group + " per group · " + v.design.sample_size_source) : 'Sample size pending a power calculation.') +
      '</p><p>Locked ' + escapeHTML(v.locked_at) + '</p>' + (v.reason ? '<p>Protocol deviation · ' + escapeHTML(v.reason) + '</p>' : '') +
      '<p class="lc-source-text">Fingerprint · ' + escapeHTML(v.fingerprint) + '</p>' +
      designJustification(p,v.design) + designAnalysis(v.design) + designLimits(v.design) +
      '<details class="lc-disclosure"><summary>Full locked record</summary><pre class="m2-raw">' + escapeHTML(JSON.stringify(v.design,null,2)) +
      '</pre></details></details>').join(""));
}

async function openDesignStage(p, live, requestedPlan) {
  const base = lcPath(p.id,"/design");
  if (p.stages.know.status !== "done" && p.stages.design.status === "not started") {
    content.innerHTML = lcHeader(p,"Design") + lcPanel("Choose an evidence gap",
      '<p>Finish the evidence review to select a comparison for study design.</p><a class="secondary" href="' +
      lcHref(p.id,"know") + '">Open Know</a>');
    return;
  }
  let [state,map,job] = await Promise.all([api(base),api(lcPath(p.id,"/gap")),api(base + "/job")]);
  if (!live()) return;
  const groups = designChoices(map.matrix), gaps = Object.values(groups).flat();
  const forms = new Map(), formKeys = new WeakMap(), lastEdited = new Map();
  let {selected, editing, feedback} = initialDesignChoice(gaps,state,job,requestedPlan);
  let busy = false;
  content.innerHTML = lcHeader(p,"Design") + '<div id="m2-design-stage"></div>';
  const host = document.getElementById("m2-design-stage");

  // A locked revision and its original proposal share a candidate ID but have different fields.
  function formKey(design) {
    if (!formKeys.has(design)) {
      const version = state.versions.find(v => v.design === design);
      formKeys.set(design,version ? "version-" + version.version : design.candidate_id);
    }
    return formKeys.get(design);
  }

  function setBusy(value) {
    busy = value;
    for (const control of host.querySelectorAll("#m2-gap,[data-design-revise],[data-design-pick]")) control.disabled = value;
    const propose = host.querySelector("[data-design-propose]");
    if (propose) propose.disabled = value || p.stages.know.status !== "done";
    const form = host.querySelector("#m2-design-form");
    if (form) form.inert = value;
  }

  function render() {
    if (!live()) return;
    const selectedGap = gaps.find(g => g.id === selected);
    const knowDone = p.stages.know.status === "done";
    const gapPanel = gaps.length ? '<label>Comparison to investigate<select id="m2-gap">' +
      Object.entries(groups).filter(([,items]) => items.length).map(([tier,items]) => '<optgroup label="' + reviewTiers[tier] + '">' +
        items.map(g => '<option value="' + g.id + '"' + (selected === g.id ? ' selected' : '') + '>' +
          escapeHTML([g.endpoint,g.row.species,contextLine(g.row)].join(" · ")) + '</option>').join("") + '</optgroup>').join("") +
      '</select></label>' + (selectedGap?.reason ? '<p>' + escapeHTML(selectedGap.reason) + '</p>' : '') +
      '<div class="split-line"><button type="button" class="primary" data-design-propose' +
      (!knowDone || busy ? ' disabled' : '') + '>Propose designs with OpenAI</button>' +
      (selectedGap ? '<a href="' + lcHref(p.id,"know/" + selectedGap.id) + '">Review this comparison</a>' : '') + '</div>' +
      '<p>OpenAI receives the selected comparison and its related public abstracts.</p>' :
      '<p>No empty comparisons with linked publications are available in this evidence map.</p><a href="' + lcHref(p.id,"know") + '">Review the evidence map</a>';
    const visible = state.candidates.filter(c => c.plan_id === selected);
    const chooser = visible.length ? lcPanel("Candidate designs", '<div class="m2-candidates">' +
      visible.map(c => '<article><h3>' + escapeHTML(c.title) + '</h3><p>' + escapeHTML(c.arms.map(a => a.name).join(" · ")) +
        '</p><p class="lc-by">' + escapeHTML(c.original_by) + '</p><button class="secondary" type="button" data-design-pick="' +
        c.candidate_id + '">' + (editing && formKey(editing) === c.candidate_id ? 'Editing this design' : 'Edit this design') + '</button></article>').join("") + '</div>') : '';
    const editorGap = gaps.find(g => g.id === editing?.plan_id);
    const editor = editing ? designEditor(p,editing,state,editorGap?.pmids) : '';
    host.innerHTML = editor + lcPanel("Choose an evidence gap", gapPanel + '<p role="status" id="m2-design-status">' +
      escapeHTML(feedback || state.notice || "") + '</p>') + (state.versions.length && !editing ? lockedDesignView(p,state) : '') +
      chooser + (editing ? lockedDesignView(p,state) : '');
    if (editing && forms.has(formKey(editing))) {
      host.querySelector("#m2-design-form").replaceWith(forms.get(formKey(editing)));
    }
    setBusy(busy);
  }

  function keepEdits() {
    const form = host.querySelector("#m2-design-form");
    if (form && editing) {
      forms.set(formKey(editing),form);
      lastEdited.set(editing.plan_id,editing);
    }
  }

  function showMessage(text) {
    feedback = text;
    const line = host.querySelector("#m2-design-status");
    if (line) line.textContent = text;
  }

  function markEdited(form) {
    if (form.dataset.dirty) return;
    form.dataset.dirty = "true";
    form.querySelector(".m2-editor-state").textContent = "Unsaved changes";
    form.querySelector("[data-design-edit-note]").textContent = "Save the draft to refresh its analysis plan and ARRIVE checklist.";
  }

  function updateGroups(form) {
    markEdited(form);
    const names = [...form.querySelectorAll("[data-design-arm]")].map((group,i) => {
      const name = group.querySelector('[name="name"]').value.trim() || "Unnamed group";
      group.querySelector("[data-design-arm-name]").textContent = name;
      group.querySelector(".m2-group-position").textContent = i === 0 ? "Reference" : "Group " + (i+1);
      return name;
    });
    form.querySelector(".m2-arm-map").innerHTML = designGroupMap(names.length,form.elements.layout.value);
    form.querySelector("[data-design-add-arm]").disabled = names.length >= 24;
    form.querySelector("[data-design-arm-count]").textContent = "Groups and interventions (" + names.length + ")";
    const order = form.querySelector("[data-design-group-order]");
    if (order) order.textContent = "Group order · " + names.join(" → ");
    const mode = form.elements.namedItem("power_mode");
    if (mode?.value) {
      mode.value = "";
      for (const name of ["means","sds","source","correlation"]) {
        const field = form.elements.namedItem("power_" + name);
        if (field) field.value = "";
      }
      form.querySelector("[data-design-power-note]").textContent = "The study design changed. Review the power assumptions for the updated groups before calculating a new sample size.";
    }
  }

  async function waitForProposals() {
    while (live() && job.status === "running") {
      showMessage(job.message || "OpenAI is reviewing the selected comparison and related papers.");
      await new Promise(resolve => setTimeout(resolve,1200));
      if (!live()) return;
      job = await api(base + "/job");
    }
    if (!live()) return;
    if (job.status === "error") throw new Error(job.message || "Could not generate proposals.");
    state = await api(base);
    if (!live()) return;
    const proposed = state.candidates.find(c => c.plan_id === selected);
    editing = proposed || (state.draft?.plan_id === selected ? state.draft : null);
    feedback = state.notice || (proposed ? "Candidate designs are ready to review." : "");
  }

  async function trackJob() {
    setBusy(true);
    render();
    try { await waitForProposals(); }
    catch (error) { feedback = error.message; }
    finally { busy = false; render(); }
  }

  render();
  host.addEventListener("input", event => {
    const form = event.target.closest("#m2-design-form");
    if (form) markEdited(form);
  });
  host.addEventListener("invalid", event => {
    const field = event.target, page = field.closest("[data-design-page]"), form = field.form;
    if (!page || field !== form.querySelector("input:invalid,select:invalid,textarea:invalid")) return;
    showDesignPage(form,page.dataset.designPage);
    for (let el = field.parentElement; el !== page; el = el.parentElement) {
      if (el.tagName === "DETAILS") el.open = true;
    }
  }, true);
  host.addEventListener("change", event => {
    if (event.target.name === "layout") event.target.form.querySelector("[data-design-contrast]").hidden = event.target.value !== "factorial_2x2";
    if (event.target.closest("[data-design-arm]") || ["layout","factorial_contrast"].includes(event.target.name)) updateGroups(event.target.form);
    if (["primary_outcome","secondary_outcomes"].includes(event.target.name)) {
      const form = event.target.form;
      const d = readStudyDesign(form,editing);
      form.querySelector("[data-design-assays]").innerHTML = designAssays([d.primary_outcome,...d.secondary_outcomes],d.assays);
    }
    if (event.target.id !== "m2-gap") return;
    keepEdits();
    selected = event.target.value;
    editing = lastEdited.get(selected) || (state.draft?.plan_id === selected ? state.draft : null) ||
      state.candidates.find(c => c.plan_id === selected) || null;
    feedback = "";
    render();
  });
  host.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button || busy) return;
    if (button.hasAttribute("data-design-go")) {
      showDesignPage(button.form,button.dataset.designGo,true);
    } else if (button.hasAttribute("data-design-propose")) {
      keepEdits();
      setBusy(true);
      showMessage("Starting design proposals…");
      try {
        job = await api(base + "/propose",{revision:state.revision,plan_id:selected});
        if (!live()) return;
        await trackJob();
      } catch (error) { if (live()) { setBusy(false); showMessage(error.message); } }
    } else if (button.matches("[data-design-pick],[data-design-revise]")) {
      keepEdits();
      const candidate = button.hasAttribute("data-design-revise") ? state.versions.at(-1).design :
        state.candidates.find(c => c.candidate_id === button.dataset.designPick);
      editing = state.draft?.candidate_id === candidate.candidate_id ? state.draft : candidate;
      selected = editing.plan_id;
      render();
      host.querySelector(".m2-builder-head").focus();
    } else if (button.hasAttribute("data-design-add-arm")) {
      const arms = button.parentElement.querySelector("[data-design-arms]");
      arms.insertAdjacentHTML("beforeend",designArmFields({},arms.children.length));
      updateGroups(button.form);
      arms.lastElementChild.open = true;
      arms.lastElementChild.querySelector("input").focus();
    } else if (button.hasAttribute("data-design-remove-arm")) {
      const arm = button.closest("[data-design-arm]"), list = arm.parentElement;
      arm.remove();
      updateGroups(list.closest("form"));
      list.parentElement.querySelector("[data-design-add-arm]").focus();
    }
  });
  host.addEventListener("submit", async event => {
    const form = event.target;
    if (form.id !== "m2-design-form") return;
    event.preventDefault();
    if (busy) return;
    const action = event.submitter?.value || "save";
    const errorLine = form.querySelector('[data-design-error]');
    errorLine.textContent = "";
    setBusy(true);
    try {
      const d = readStudyDesign(form,editing);
      const power = readDesignPower(form,d);
      state = await api(base + "/" + action,{revision:state.revision,design:d,
        power_inputs:power,clear_power:power === null,reason:form.elements.namedItem("reason")?.value || ""});
      if (!live()) return;
      if (action === "lock") { forms.clear(); lastEdited.clear(); }
      else { forms.delete(formKey(editing)); forms.delete(d.candidate_id); lastEdited.delete(d.plan_id); }
      editing = state.draft;
      feedback = action === "lock" ? "Locked version " + state.versions.at(-1).version + "." : "Draft saved.";
      setBusy(false);
      render();
      if (action === "lock") {
        host.querySelector('[data-design-simulate]')?.focus();
        mountEvo(p, "design", live);
      }
      else {
        showDesignPage(host.querySelector("#m2-design-form"),form.dataset.activePage);
        const saved = host.querySelector('[data-design-edit-note]');
        saved.textContent = editing.power ? "Draft saved. Power analysis gives " + editing.n_per_group + " animals per group." : "Draft saved.";
        saved.tabIndex = -1;
        saved.focus();
      }
    } catch (error) {
      errorLine.textContent = error.message;
      if (error.message === "Describe why the design changed after locking.") {
        setBusy(false);
        showDesignPage(form,"review");
        form.elements.reason?.focus();
      }
    }
    finally { if (live()) setBusy(false); }
  });
  if (job.status === "running") await trackJob();
  else if (job.status === "error") showMessage(job.message);
}
