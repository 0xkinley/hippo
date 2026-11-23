"use strict";

function mouseNumber(value) {
  return Number.isFinite(value) ? value.toLocaleString(undefined,{maximumFractionDigits:3}) : "Unavailable";
}

function designDay(visit) {
  if (String(visit).trim().toLowerCase() === "baseline") return 0;
  const parts = String(visit).trim().toLowerCase().match(/^(?:(day|week)\s+(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(days?|weeks?))$/);
  if (!parts) return null;
  return Number(parts[2] || parts[3]) * ((parts[1] || parts[4]).startsWith("week") ? 7 : 1);
}

function forecastState(p) {
  if (p.status === "predicted" && Number.isFinite(p.effect) &&
      p.prediction_interval?.length === 2 && p.prediction_interval.every(Number.isFinite)) return "available";
  return p.status === "outside the evidence" || p.records?.length || p.studies?.length ? "limited" : "missing";
}

function simExposure(intervention, coexposure) {
  return [intervention,coexposure].filter(Boolean).join(" + ");
}

function forecastMethod(p, scale) {
  if (forecastState(p) !== "available") return "";
  let explanation = "";
  if (p.case === "additive") {
    const terms = (p.components || []).filter(c => Number.isFinite(c.effect)).map(c =>
      escapeHTML(c.query?.exposure || "Component") + ' (' + mouseNumber(c.effect) + ')');
    explanation = (terms.length === 2 ? '<p>' + terms.join(' + ') + ' ≈ ' + mouseNumber(p.effect) + ' ' + escapeHTML(scale) + '.</p>' : '') +
      '<p>The model adds the component forecasts on this effect scale under a no-interaction assumption. It adds the component interval half-widths before any calibration.</p>';
  } else if (p.method) {
    explanation = '<p>The forecast is a weighted mean of the matched study effects. Each study starts with weight = 1 / (sampling variance + between-study variance). A missing or different strain or sex halves the weight for each requested attribute that differs.</p>' +
      '<p>The 95% prediction interval includes uncertainty in the mean effect and variation between studies.</p><p>' + escapeHTML(p.method) + '</p>';
  }
  return explanation ? '<details class="lc-disclosure"><summary>Forecast calculation</summary>' + explanation + '</details>' : '';
}

function forecastMeasurements(p, scale) {
  const records = p.records || [], studies = p.studies || [];
  if (!records.length && !studies.length && !p.cohort_assumptions) return "";
  const source = id => /^\d+$/.test(id) ? citationChips([id]) : escapeHTML(id);
  const otherStudies = studies.filter(id => !records.some(r => r.pmid === id));
  return '<details class="lc-disclosure"><summary>Sources and measurements' +
    (studies.length ? ' · ' + studies.length + (studies.length === 1 ? ' publication' : ' publications') : '') +
    '</summary>' + (otherStudies.length ? '<p>' + otherStudies.map(source).join(' ') + '</p>' : '') +
    (records.length ? '<ul>' + records.map(r => {
      const values = [
        r.locator, Number.isFinite(r.day) ? 'Observed day ' + mouseNumber(r.day) : '',
        Number.isFinite(r.dose_mg_kg) ? mouseNumber(r.dose_mg_kg) + ' mg/kg cumulative' : '',
        Number.isFinite(r.effect) ? 'Observed effect ' + mouseNumber(r.effect) + (scale ? ' ' + scale : '') : '',
        Number.isFinite(r.variance) && r.variance > 0 ? 'Sampling SE ' + mouseNumber(Math.sqrt(r.variance)) : '',
      ].filter(Boolean);
      return '<li>' + source(r.pmid || '') + ' ' + escapeHTML(values.join(' · ')) + '</li>';
    }).join("") + '</ul>' : '') +
    (p.cohort_assumptions ? '<p>' + escapeHTML(p.cohort_assumptions) + '</p>' : '') + '</details>';
}

function forecastRows(run, forecasts = Object.entries(run.predictions || {})) {
  const states = forecasts.map(([,p]) => forecastState(p));
  const supported = states.filter(s => s === "available").length;
  const limits = forecasts.flatMap(([,p],i) => states[i] === "available" ? p.prediction_interval : []);
  const low = Math.min(0,...limits), high = Math.max(0,...limits);
  const pos = value => high === low ? 50 : 100 * (value-low) / (high-low);
  const sharedReason = !supported && forecasts.length && forecasts.every(([,p]) => p.reason === forecasts[0][1].reason)
    ? forecasts[0][1].reason : "";
  const summary = '<div class="m2-sim-result-summary"><p class="m2-sim-result-context">' +
    'Saved run · ' + (supported || run.cohort_count ? escapeHTML(run.data_kind || "SIMULATED – virtual mouse") + ' · ' : '') +
    'Design v' + escapeHTML(run.version) + ' · Forecast requested for day ' + mouseNumber(run.day) +
    '</p><h3>' + (forecasts.length ? 'Forecasts available for ' + supported +
    ' of ' + forecasts.length + (forecasts.length === 1 ? ' comparison' : ' comparisons') : 'No comparisons in this run') +
    '</h3><div class="m2-sim-coverage" aria-hidden="true">' + states.map(s => '<i data-state="' + s + '"></i>').join("") +
    '</div><p>' + escapeHTML(run.endpoint) + ' · Compared with ' + escapeHTML(run.control) + '</p>' +
    (sharedReason ? '<p>' + escapeHTML(sharedReason) + '</p>' : '') +
    (!run.cohort_count ? '<button type="button" class="secondary" data-sim-measurements>Review publication measurements</button>' : '') + '</div>';

  return summary + '<ul class="lc-list m2-predictions">' +
    forecasts.map(([arm,p],i) => {
      const state = states[i], scale = measurementScales[p.scale] || p.scale || "";
      const exposure = simExposure(p.query?.exposure,p.query?.coexposure);
      const groupLabel = exposure || arm;
      const groupDetails = [];
      if (groupLabel.toLowerCase() !== arm.toLowerCase()) groupDetails.push("Design group · " + arm);
      if (Number.isFinite(p.query?.dose_mg_kg)) groupDetails.push(mouseNumber(p.query.dose_mg_kg) + " mg/kg cumulative");
      let status = label(p.status || "unavailable");
      if (state === "available") status = p.case === "additive" ? "Conditional forecast" : "Forecast available";
      else if (p.status === "outside the evidence") status = "Outside observed range";
      else if (p.status === "predicted") status = "Estimate unavailable";
      const range = state === "available" ? '<p><strong>' + mouseNumber(p.effect) + ' ' + escapeHTML(scale) + '</strong> · 95% prediction interval ' +
        p.prediction_interval.map(mouseNumber).join(" to ") + '</p><div class="m2-range" aria-hidden="true"><i style="left:' +
        pos(p.prediction_interval[0]) + '%;width:' + (pos(p.prediction_interval[1])-pos(p.prediction_interval[0])) +
        '%"></i><b style="left:' + pos(p.effect) + '%"></b></div>' +
        (p.confidence_interval ? '<p>95% confidence interval for the pooled mean ' + p.confidence_interval.map(mouseNumber).join(" to ") + '</p>' : '') +
        (Number.isFinite(p.tau2) ? '<p>Between-study variance (τ²) ' + mouseNumber(p.tau2) +
          ' · Heterogeneity (I²) ' + mouseNumber(p.i2) + '%</p>' : '') : '';
      return '<li class="m2-sim-forecast" data-state="' + state + '"><div class="m2-sim-forecast-head"><h4>' +
        escapeHTML(groupLabel) + '</h4><span class="m2-sim-state">' + escapeHTML(status) + '</span></div>' +
        (groupDetails.length ? '<p>' + escapeHTML(groupDetails.join(' · ')) + '</p>' : '') + range +
        (!sharedReason && p.reason ? '<p>' + escapeHTML(p.reason) + '</p>' : '') +
        (p.assumption ? '<p>' + escapeHTML(p.assumption) + '</p>' : '') +
        (p.warnings || []).map(w => '<p>' + escapeHTML(w) + '</p>').join("") +
        forecastMethod(p,scale) + forecastMeasurements(p,scale) + '</li>';
    }).join("") + '</ul>';
}

function mouseCurve(points) {
  const supported = points.filter(p => p.interval && Number.isFinite(p.effect));
  if (!supported.length) return "";
  const days = points.map(p => p.day), values = supported.flatMap(p => p.interval);
  const left = Math.min(...days), right = Math.max(...days), bottom = Math.min(...values), top = Math.max(...values);
  const x = day => 25 + (right === left ? .5 : (day-left)/(right-left))*410;
  const y = value => 15 + (top === bottom ? .5 : (top-value)/(top-bottom))*100;
  let previous = null;
  const marks = points.map(p => {
    if (!p.interval) { previous = null; return ""; }
    const line = previous ? '<line x1="' + x(previous.day) + '" y1="' + y(previous.effect) + '" x2="' + x(p.day) + '" y2="' + y(p.effect) + '"/>' : '';
    previous = p;
    return line + '<line x1="' + x(p.day) + '" x2="' + x(p.day) + '" y1="' + y(p.interval[0]) + '" y2="' + y(p.interval[1]) + '"/>' +
      '<circle cx="' + x(p.day) + '" cy="' + y(p.effect) + '" r="3"/>';
  }).join("");
  return '<h4>Effect by observation day</h4><svg class="m2-curve" viewBox="0 0 460 142" role="img" aria-label="Simulated effects and 95% prediction intervals by study day">' +
    marks + '<text x="12" y="136">Day ' + mouseNumber(left) + '</text>' +
    (right !== left ? '<text x="448" y="136" text-anchor="end">Day ' + mouseNumber(right) + '</text>' : '') +
    '</svg><details class="lc-disclosure"><summary>Values by day</summary><ul>' + points.map(p =>
      '<li>Day ' + mouseNumber(p.day) + ' · ' + (p.interval ? mouseNumber(p.effect) + ' (' +
        p.interval.map(mouseNumber).join(" to ") + ')' : escapeHTML(p.status)) + '</li>').join("") + '</ul></details>';
}

function mouseRunView(p, run, version) {
  const predictions = run.predictions || {};
  let entries = Object.entries(predictions);
  const names = version && version.version === run.version ? version.design?.arms?.slice(1).map(a => a.name) : null;
  if (names?.length === entries.length && names.every(name => Object.hasOwn(predictions,name))) {
    entries = names.map(name => [name,predictions[name]]);
  }
  const selected = entries[run.arm - 1];
  const curve = mouseCurve(run.time_course || []);
  const drawInputs = Number.isFinite(run.n) && Number.isFinite(run.seed)
    ? '<p>Requested ' + mouseNumber(run.n) + ' virtual animals per group · Seed ' + mouseNumber(run.seed) + '. ' +
      (run.cohort_count ? 'These settings determine the size and random draw of the virtual cohort.' :
        'No animals were drawn with these settings.') + '</p>' : '';
  const cohort = '<div class="m2-sim-cohort"><h3>' +
    (run.cohort_count ? 'Virtual cohort ready</h3><a class="primary" download href="' +
      lcPath(p.id,"/simulate/cohort/" + encodeURIComponent(run.id)) + '">Download ' + mouseNumber(run.cohort_count) +
      ' simulated rows</a>' : 'Virtual cohort unavailable</h3><p>' +
      escapeHTML(run.cohort_message || "This run produced no virtual animal data.") + '</p>') + drawInputs + '</div>';
  const rule = selected?.[1].windows?.rule;
  return lcPanel("Simulation results", (run.sources_changed ? '<p role="status"><b>Saved result from an earlier evidence set.</b> Run the simulation again to use the current sources.</p>' : '') +
    forecastRows(run,entries) + cohort + (curve && selected ? '<h3>' +
      escapeHTML(simExposure(selected[1].query?.exposure,selected[1].query?.coexposure) || selected[0]) + '</h3>' : '') + curve +
    (run.power?.message ? '<details class="lc-disclosure"><summary>Power at this virtual group size</summary><p>' + escapeHTML(run.power.message) + '</p></details>' : '') +
    '<details class="lc-disclosure"><summary>How studies were matched</summary>' + (rule ? '<p>' + escapeHTML(rule) + '</p>' : '') +
    '<p>A direct forecast requires at least two independent mouse studies with comparable exposures, outcomes and sampling uncertainty. Each shared cohort contributes once. Changing the group, dose or day changes which studies qualify. Group size and seed only enter after the forecast is calculated.</p></details>');
}

const simSteps = [
  {key:"compare", name:"Compare", title:"Choose your comparison"},
  {key:"settings", name:"Settings", title:"Set the scenario"},
  {key:"run", name:"Run", title:"Prepare the virtual cohort"},
];

function simPage(step, body) {
  return '<section class="sim-page" data-sim-page="' + step.key + '" id="sim-page-' + step.key +
    '" aria-labelledby="sim-title-' + step.key + '"' + (step.key === "compare" ? '' : ' hidden') +
    '><div class="sim-page-head"><h3 id="sim-title-' + step.key + '" tabindex="-1">' + step.title + '</h3></div>' + body + '</section>';
}

function simScenarioSheet(d, arm, endpoint, day, dose, include) {
  const effectiveDose = dose === "" || dose == null ? arm.cumulative_dose_mg_kg : dose;
  const exposure = simExposure(arm.intervention,include ? arm.coexposure : "");
  const rows = [
    ["Comparison",(exposure || (arm.coexposure && !include ? "No exposure selected" : arm.name)) + " vs " + d.arms[0].name], ["Outcome",endpoint],
    ["Observation",day === "" || day == null ? "Choose a day" : "Day " + day],
    ["Cumulative dose",effectiveDose == null ? "Unspecified in design" : effectiveDose + " mg/kg"],
  ];
  if (arm.coexposure) rows.push(["Co-exposure",include ? arm.coexposure : "Excluded for this run"]);
  return rows.map(([key,value]) => '<div><dt>' + key + '</dt><dd>' + escapeHTML(value) + '</dd></div>').join("");
}

function simCohortSize(n, groups) {
  return Number.isInteger(n) && n >= 2 && n <= 500 ? n + ' per group × ' + groups + ' groups = ' +
    (n * groups).toLocaleString() + ' virtual animals if every group is supported.' : '';
}

function mouseControls(version, run, designHref) {
  const d = version.design, endpoints = [d.primary_outcome,...d.secondary_outcomes];
  const index = run?.arm ?? 1, arm = d.arms[index];
  const visits = [...new Set(d.time_points.map(designDay).filter(t => t != null))];
  const day = run?.day ?? visits.at(-1) ?? "", endpoint = run?.endpoint ?? d.primary_outcome;
  const dose = Object.hasOwn(run?.scenario || {},"dose") ? run.scenario.dose : arm.cumulative_dose_mg_kg;
  const include = Boolean(arm.coexposure) && run?.scenario?.include_coexposure !== false;
  const n = run?.n ?? Math.min(d.n_per_group || 8,500);
  const compare = '<div class="sim-versus"><div class="sim-arm"><small>Reference group</small><strong>' +
    escapeHTML(d.arms[0].name) + '</strong></div><b class="sim-vs">vs</b><label class="sim-arm"><small>Group to explore</small>' +
    '<select name="arm">' + d.arms.slice(1).map((a,i) => '<option value="' + (i+1) + '"' +
      (i+1 === index ? ' selected' : '') + '>' + escapeHTML(a.name) + '</option>').join("") + '</select></label></div>' +
    '<div class="sim-fields"><label>Outcome<select name="endpoint">' + endpoints.map(o => '<option' +
      (o === endpoint ? ' selected' : '') + '>' + escapeHTML(o) + '</option>').join("") + '</select></label></div>' +
    '<p class="sim-help">Choose the group whose dose or co-exposure you want to explore. Each group is checked against the same reference.</p>';
  const settings = '<div class="sim-fields"><label>Observation day<input required type="number" step="any" min="0" max="100000" name="day" value="' +
    escapeHTML(day) + '"><small>When to estimate the outcome for all groups.</small></label><label>Cumulative dose (mg/kg)' +
    '<input type="number" min="0" max="10000000" step="any" name="dose" value="' + escapeHTML(dose ?? "") +
    '"><small data-sim-dose-help>' + escapeHTML(simDoseHelp(arm)) + '</small></label></div>' +
    (visits.length ? '<div class="sim-visits" role="group" aria-label="Planned visits"><span>Planned visits</span>' +
      visits.map(t => '<button type="button" class="sim-visit" data-sim-visit="' + t + '" aria-pressed="' +
        (day !== "" && t === Number(day)) + '">Day ' + t + '</button>').join("") + '</div>' : '') +
    '<div class="sim-coexposure"' + (arm.coexposure ? '' : ' hidden') + '><label><input name="coexposure" type="checkbox"' +
      (include ? ' checked' : '') + (arm.coexposure ? '' : ' disabled') + '><span data-sim-exposure>Include ' +
      escapeHTML(arm.coexposure) + '</span></label></div>';
  const review = '<dl class="sim-sheet">' + simScenarioSheet(d,arm,endpoint,day,dose,include) + '</dl>' +
    '<div class="sim-fields"><label>Virtual animals per group<input name="n" type="number" min="2" max="500" required value="' +
    escapeHTML(n) + '"><small data-sim-cohort-size>' + simCohortSize(n,d.arms.length) + '</small></label>' +
    '<label>Random seed<input name="seed" type="number" min="0" max="4294967295" required value="' + escapeHTML(run?.seed ?? 1) +
    '"><small>The seed controls repeatable draws of virtual animals. The forecast itself comes from matching study measurements.</small></label></div>' +
    (d.power ? '<details class="lc-disclosure"><summary>Design power estimate · ' + escapeHTML(d.n_per_group) +
      ' per group</summary><p>' + escapeHTML(d.power.message) + '</p><p>' + escapeHTML(d.power.source) + '</p><p>' +
      escapeHTML(d.power.three_rs) + '</p></details>' : '');
  return '<section class="panel sim-lab" aria-labelledby="sim-lab-title"><form id="m2-run" data-active-page="compare">' +
    '<header class="sim-lab-head"><div class="sim-intro"><span class="sim-version">Locked design · v' + escapeHTML(version.version) +
    '</span><h2 id="sim-lab-title">Virtual mouse simulator</h2><p class="sim-subtitle">Explore what published measurements can predict for your study. Your changes apply only to this run.</p>' +
    (designHref ? '<a class="sim-design-link" href="' + escapeHTML(designHref) + '">' + escapeHTML(d.title) + ' ↗</a>' : '') +
    '</div><button type="button" class="sim-readout" data-sim-go="settings" aria-controls="sim-page-settings" title="Change observation day">' +
    '<small>Observation day</small><b data-sim-day>' + escapeHTML(day === "" ? "—" : day) + '</b></button></header>' +
    '<nav class="sim-steps" aria-label="Simulation steps">' + simSteps.map((s,i) => '<button type="button" class="sim-step" data-sim-go="' +
      s.key + '" aria-controls="sim-page-' + s.key + '"' + (i === 0 ? ' aria-current="step"' : '') +
      '><span class="sim-node" aria-hidden="true">' + (i+1) + '</span><span class="sim-step-name">' + s.name + '</span></button>').join("") + '</nav>' +
    simPage(simSteps[0],compare) + simPage(simSteps[1],settings) + simPage(simSteps[2],review) +
    '<footer class="sim-footer"><span class="sim-status" role="status"></span><p class="form-error" role="alert"></p><div class="sim-actions">' +
    '<button type="button" class="quiet" data-sim-view-result' + (run ? '' : ' hidden') + '>View last result ↓</button>' +
    '<button type="button" class="secondary" data-sim-back data-sim-go="compare" hidden>Back</button>' +
    '<button type="button" class="primary" data-sim-next data-sim-go="settings">Next · Settings →</button>' +
    '<button type="button" class="secondary" data-sim-evo hidden>Ask Evo to check this setting</button>' +
    '<button type="submit" class="primary" hidden>Check evidence and simulate</button></div></footer></form></section>';
}

function simToolInputs(form, version) {
  const fields = form.elements;
  return {fingerprint:version.fingerprint, arm:Number(fields.arm.value), endpoint:fields.endpoint.value,
    day:fields.day.valueAsNumber, dose:fields.dose.value ? fields.dose.valueAsNumber : null,
    include_coexposure:fields.coexposure.checked};
}

function simDoseHelp(arm) {
  return arm.cumulative_dose_mg_kg == null ? "Total dose for this group. Leave blank if unspecified." :
    "Leave blank to use the locked dose of " + arm.cumulative_dose_mg_kg + " mg/kg.";
}

function simShowPage(form, key, focus = false) {
  const index = simSteps.findIndex(step => step.key === key);
  if (index < 0) return;
  form.dataset.activePage = key;
  for (const page of form.querySelectorAll("[data-sim-page]")) page.hidden = page.dataset.simPage !== key;
  for (const button of form.querySelectorAll(".sim-step")) {
    if (button.dataset.simGo === key) button.setAttribute("aria-current","step");
    else button.removeAttribute("aria-current");
  }
  const previous = simSteps[index-1], next = simSteps[index+1];
  const back = form.querySelector("[data-sim-back]"), forward = form.querySelector("[data-sim-next]");
  back.hidden = !previous;
  if (previous) back.dataset.simGo = previous.key;
  forward.hidden = !next;
  if (next) {
    forward.dataset.simGo = next.key;
    forward.textContent = "Next · " + next.name + " →";
  }
  form.querySelector('[type="submit"]').hidden = Boolean(next);
  const evo = form.querySelector("[data-sim-evo]");
  if (evo) evo.hidden = Boolean(next);
  if (focus) form.querySelector("#sim-title-" + key).focus();
}

async function openSimulationStage(p, live, focusPlayback = false) {
  const base = lcPath(p.id,"/simulate");
  const [state, rows] = await Promise.all([api(base),api(lcPath(p.id,"/evidence"))]);
  if (!live()) return;
  content.innerHTML = lcHeader(p,"Simulate · Virtual mouse") + '<div id="m2-sim-stage"></div>';
  const host = document.getElementById("m2-sim-stage");
  const version = state.version;
  const back = '<a href="' + lcHref(p.id,"design") + '">Open Design</a>';
  let lastRun = state.last_run;
  const controls = version ? mouseControls(version,lastRun,lcHref(p.id,"design")) :
    lcPanel("Study design", '<p>Lock a design to check its arms against the reviewed mouse measurements.</p>' + back);
  const coverage = state.calibration;
  host.innerHTML = '<div id="m2-playback-slot"></div>' + controls + '<div id="m2-run-result" tabindex="-1">' + (lastRun ? mouseRunView(p,lastRun,version) : '') +
    '</div><section class="panel lc-panel"><div class="panel-head"><h2>Evidence behind the simulation</h2></div><div class="panel-body" id="m2-source-panel">' +
    renderMeasurementPanel(rows,state.records) + '</div></section>' + '<details class="lc-disclosure"><summary>Calibration against real studies</summary><p>' +
    (coverage.checked ? coverage.covered + ' of ' + coverage.checked + ' observed effects fell inside their frozen prediction intervals.' :
      'No independent real outcomes have been checked against saved forecasts yet.') + '</p></details>';
  const player = host.querySelector("#m2-playback-slot");
  const cardiacDesign = version?.design;
  const hasCardiacModel = cardiacDesign && [cardiacDesign.primary_outcome,...(cardiacDesign.secondary_outcomes || [])].some(
    endpoint => playbackEF({endpoint})) && cardiacDesign.arms.some(arm => /\bdoxorubicin\b/i.test(arm.intervention || arm.name));
  const modelLink = hasCardiacModel ? '<a class="ef-entry" href="' + lcHref(p.id,"simulate/dose-response") +
    '">Explore doxorubicin dose and ejection fraction over time →</a>' : '';
  if (!lastRun && modelLink) player.innerHTML = modelLink;
  let playbackRecords = state.records;
  function displayPlayback(run, fromStart, focus) {
    mountMousePlayback(player,run,version,fromStart,playbackRecords);
    if (modelLink) player.querySelector(".lab-heading").insertAdjacentHTML("beforeend",modelLink);
    if (focus) {
      player.firstElementChild.focus({preventScroll:true});
      player.scrollIntoView({block:"start"});
    }
  }
  if (lastRun) displayPlayback(lastRun,false,focusPlayback);

  function updateScenario(form) {
    const f = form.elements, d = version.design, arm = d.arms[Number(f.arm.value)];
    form.querySelector("[data-sim-day]").textContent = f.day.value || "—";
    form.querySelector(".sim-sheet").innerHTML = simScenarioSheet(d,arm,f.endpoint.value,f.day.value,f.dose.value,f.coexposure.checked);
    form.querySelector("[data-sim-cohort-size]").textContent = simCohortSize(f.n.valueAsNumber,d.arms.length);
    for (const button of form.querySelectorAll("[data-sim-visit]")) {
      button.setAttribute("aria-pressed",String(Number(button.dataset.simVisit) === f.day.valueAsNumber));
    }
    if (lastRun) {
      const changed = lastRun.arm !== Number(f.arm.value) || lastRun.endpoint !== f.endpoint.value ||
        lastRun.day !== f.day.valueAsNumber || lastRun.n !== f.n.valueAsNumber || lastRun.seed !== f.seed.valueAsNumber ||
        (lastRun.scenario?.dose ?? arm.cumulative_dose_mg_kg) !== (f.dose.value === "" ? arm.cumulative_dose_mg_kg : f.dose.valueAsNumber) ||
        (Boolean(arm.coexposure) && (lastRun.scenario?.include_coexposure !== false) !== f.coexposure.checked);
      form.querySelector(".sim-status").textContent = changed ? "Draft settings. Run again to update the displayed results." : "";
    }
    form.querySelector(".form-error").textContent = "";
  }
  host.addEventListener("input", event => {
    const form = event.target.form;
    if (form?.id !== "m2-run") return;
    if (event.target.name === "arm") {
      const index = Number(form.elements.arm.value);
      const arm = version.design.arms[index];
      const settings = lastRun?.arm === index ? lastRun.scenario : null;
      form.elements.dose.value = (Object.hasOwn(settings || {},"dose") ? settings.dose : arm.cumulative_dose_mg_kg) ?? "";
      form.querySelector("[data-sim-dose-help]").textContent = simDoseHelp(arm);
      form.elements.coexposure.disabled = !arm.coexposure;
      form.elements.coexposure.checked = Boolean(arm.coexposure) && settings?.include_coexposure !== false;
      form.querySelector("[data-sim-exposure]").textContent = "Include " + (arm.coexposure || "");
      form.querySelector(".sim-coexposure").hidden = !arm.coexposure;
    }
    updateScenario(form);
  });
  host.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.hasAttribute("data-sim-go")) {
      simShowPage(button.form,button.dataset.simGo,true);
    } else if (button.hasAttribute("data-sim-visit")) {
      button.form.elements.day.value = button.dataset.simVisit;
      updateScenario(button.form);
    } else if (button.hasAttribute("data-sim-view-result")) {
      host.querySelector("#m2-run-result").focus();
    } else if (button.hasAttribute("data-sim-evo")) {
      const form = button.form;
      const error = form.querySelector(".form-error");
      if (!form.elements.day.reportValidity()) return;
      error.textContent = "";
      button.disabled = true;
      try {
        await askEvoWhatIf(p, simToolInputs(form, version), live);
      } catch (problem) {
        if (live()) error.textContent = problem.message;
      } finally {
        button.disabled = false;
      }
    } else if (button.hasAttribute("data-edit-scenario")) {
      const form = host.querySelector("#m2-run");
      const index = Number(player.querySelector("[data-play-group]").value);
      if (index > 0 && version.design.arms[index] && Number(form.elements.arm.value) !== index) {
        form.elements.arm.value = String(index);
        form.elements.arm.dispatchEvent(new Event("input",{bubbles:true}));
      }
      simShowPage(form,"settings",true);
    } else if (button.hasAttribute("data-sim-measurements")) {
      const details = host.querySelector("#m2-measurements");
      if (details) {
        details.open = true;
        details.querySelector("summary").focus();
      }
    }
  });
  host.addEventListener("invalid", event => {
    const field = event.target, form = field.form;
    if (form?.id !== "m2-run" || field !== form.querySelector("input:invalid,select:invalid")) return;
    simShowPage(form,field.closest("[data-sim-page]").dataset.simPage);
  },true);
  host.addEventListener("submit", async event => {
    const form = event.target;
    if (!["m2-measurement","m2-run"].includes(form.id)) return;
    event.preventDefault();
    if (form.id === "m2-run" && form.dataset.activePage !== "run") {
      simShowPage(form,form.querySelector("[data-sim-next]").dataset.simGo,true);
      return;
    }
    const submit = form.querySelector('[type="submit"]'), error = form.querySelector(".form-error");
    if (submit.disabled) return;
    submit.disabled = true;
    error.textContent = "";
    try {
      if (form.id === "m2-measurement") {
        await api(base + "/measurement",readMeasurement(form));
        const updated = await api(base);
        if (!live()) return;
        const source = host.querySelector("#m2-source-panel");
        playbackRecords = updated.records;
        lastRun = updated.last_run;
        if (lastRun) {
          host.querySelector("#m2-run-result").innerHTML = mouseRunView(p,lastRun,version);
          displayPlayback(lastRun,false,false);
        }
        source.innerHTML = '<p role="status">Source measurement saved. Run the simulation to check the updated evidence.</p>' + renderMeasurementPanel(rows,updated.records);
        source.querySelector("#m2-measurements").open = true;
        source.querySelector("summary").focus();
      } else {
        const inputs = form.elements;
        form.inert = true;
        form.querySelector(".sim-status").textContent = "Checking the evidence for each group…";
        const run = await api(base + "/run", {...simToolInputs(form, version),
          n:inputs.n.valueAsNumber, seed:inputs.seed.valueAsNumber});
        if (!live()) return;
        const result = host.querySelector("#m2-run-result");
        lastRun = run;
        result.innerHTML = mouseRunView(p,run,version);
        form.querySelector("[data-sim-view-result]").hidden = false;
        displayPlayback(run,true,true);
        mountEvo(p, "simulate", live);
      }
    } catch (e) { if (live()) error.textContent = e.message; }
    finally {
      submit.disabled = false;
      if (form.id === "m2-run") {
        form.inert = false;
        form.querySelector(".sim-status").textContent = "";
        if (live() && error.textContent) submit.focus();
      }
    }
  });
}
