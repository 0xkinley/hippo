"use strict";

function mouseNumber(value) {
  return Number.isFinite(value) ? value.toLocaleString(undefined,{maximumFractionDigits:3}) : "Unavailable";
}

function designDay(visit) {
  if (String(visit).trim().toLowerCase() === "baseline") return 0;
  const parts = String(visit).trim().toLowerCase().match(/^(?:(days?|weeks?)\s+(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s+(days?|weeks?))$/);
  if (!parts) return null;
  return Number(parts[2] || parts[3]) * ((parts[1] || parts[4]).startsWith("week") ? 7 : 1);
}

function forecastRows(run) {
  const forecasts = Object.entries(run.predictions);
  if (forecasts.length && forecasts.every(([,p]) => p.status !== "predicted")) {
    const common = new Set(forecasts.map(([,p]) => p.reason));
    return '<p class="lc-source-text">Locked design v' + run.version + ' · Day ' + mouseNumber(run.day) +
      '</p><h3>' + escapeHTML(run.endpoint) + ' forecast unavailable</h3>' +
      (common.size === 1 ? '<p>' + escapeHTML(forecasts[0][1].reason) + '</p>' : '') +
      '<p>Each arm is compared with ' + escapeHTML(run.control) + '.</p><ul class="lc-list m2-predictions">' +
      forecasts.map(([arm,p]) => '<li><h4>' + escapeHTML(arm) + '</h4>' + (common.size > 1 ? '<p>' +
        escapeHTML(p.reason) + '</p>' : '') + (p.records?.length ? p.records.map(r =>
        '<div>Observed day ' + mouseNumber(r.day) + (Number.isFinite(r.effect) ? ' · ' + mouseNumber(r.effect) + ' ' +
        escapeHTML((measurementScales[p.scale] || p.scale).toLowerCase()) : '') + ' ' +
        (/^\d+$/.test(r.pmid) ? citationChips([r.pmid]) : escapeHTML(r.pmid)) + '</div>').join("") : '') +
        (p.assumption ? '<small>' + escapeHTML(p.assumption) + '</small>' : '') + '</li>').join("") + '</ul>';
  }
  const limits = forecasts.flatMap(([,p]) => p.prediction_interval || []);
  const rangeMin = Math.min(0, ...limits), rangeMax = Math.max(0, ...limits);
  const pos = value => rangeMax === rangeMin ? 50 : 100 * (value - rangeMin) / (rangeMax - rangeMin);
  return '<p class="lc-source-text">' + escapeHTML(run.data_kind) + ' · Version ' + run.version +
    ' · Day ' + mouseNumber(run.day) + '</p><h3>' + escapeHTML(run.endpoint) + '</h3><p>Each effect compares an arm with ' +
    escapeHTML(run.control) + '.</p><ul class="lc-list m2-predictions">' +
    forecasts.map(([arm,p]) => {
      const predicted = p.status === "predicted", scale = measurementScales[p.scale] || p.scale || "";
      const range = predicted ? '<p><strong>' + mouseNumber(p.effect) + ' ' + escapeHTML(scale) + '</strong> · 95% prediction interval ' +
        p.prediction_interval.map(mouseNumber).join(" to ") + '</p><div class="m2-range" aria-hidden="true"><i style="left:' +
        pos(p.prediction_interval[0]) + '%;width:' + (pos(p.prediction_interval[1])-pos(p.prediction_interval[0])) +
        '%"></i><b style="left:' + pos(p.effect) + '%"></b></div>' +
        (p.confidence_interval ? '<p>95% confidence interval for the pooled mean ' + p.confidence_interval.map(mouseNumber).join(" to ") + '</p>' : '') +
        (Number.isFinite(p.tau2) ?
        '<p>Between-study variance (τ²) ' + mouseNumber(p.tau2) + ' · Heterogeneity (I²) ' + mouseNumber(p.i2) + '%</p>' : '') : '';
      return '<li><h4>' + escapeHTML(arm) + '</h4><b>' + escapeHTML(label(p.status)) + '</b>' + range +
        '<p>' + escapeHTML(p.reason) + '</p>' + (p.assumption ? '<p>' + escapeHTML(p.assumption) + '</p>' : '') +
        (p.studies.length ? '<p>Study sources ' + citationChips(p.studies.filter(id => /^\d+$/.test(id))) +
          p.studies.filter(id => !/^\d+$/.test(id)).map(escapeHTML).join(", ") + '</p>' : '') +
        (p.records?.length ? '<details class="lc-disclosure"><summary>Matched measurements and assumptions</summary><ul>' +
          p.records.map(r => '<li>' + escapeHTML(r.pmid) + ' · ' + escapeHTML(r.locator) + ' · Day ' + mouseNumber(r.day) +
            (r.dose_mg_kg == null ? '' : ' · ' + mouseNumber(r.dose_mg_kg) + ' mg/kg cumulative') + '</li>').join("") + '</ul>' +
          (p.cohort_assumptions ? '<p>' + escapeHTML(p.cohort_assumptions) + '</p>' : '') + '</details>' : '') +
        p.warnings.map(s => '<p>' + escapeHTML(s) + '</p>').join("") + '</li>';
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

function mouseRunView(p, run) {
  const selected = Object.values(run.predictions)[run.arm - 1];
  return lcPanel("Simulation results", (run.sources_changed ? '<p role="status"><b>Saved result from an earlier evidence set.</b> Run the simulation again to use the current sources.</p>' : '') +
    forecastRows(run) + mouseCurve(run.time_course) +
    (run.power?.message ? '<h4>Power at this virtual group size</h4><p>' + escapeHTML(run.power.message) + '</p>' : '') +
    '<details class="lc-disclosure"><summary>How studies were matched</summary><p>' + escapeHTML(selected?.windows?.rule || "") +
    '</p><p>Effects use independent mouse studies with comparable exposures, outcomes and sampling uncertainty. Each shared cohort contributes once.</p></details>' +
    (run.cohort_count ? '<a class="primary" download href="' + lcPath(p.id,"/simulate/cohort/" + run.id) + '">Download ' +
      run.cohort_count + ' SIMULATED rows</a>' : '<p><b>Virtual cohort unavailable.</b> ' + escapeHTML(run.cohort_message) + '</p>'));
}

function mouseControls(version, run) {
  const d = version.design, options = [d.primary_outcome,...d.secondary_outcomes], last = run?.arm ?? 1;
  const visits = d.time_points.map(designDay).filter(t => t != null);
  const dose = run?.scenario.dose ?? d.arms[last].cumulative_dose_mg_kg;
  return '<form id="m2-run"><p>Locked design v' + version.version + ' · ' + escapeHTML(d.title) +
    '</p>' + (d.power ? '<details class="lc-disclosure"><summary>Design power estimate · ' + escapeHTML(d.n_per_group) +
      ' per group</summary><p>' + escapeHTML(d.power.message) + '</p><p>' + escapeHTML(d.power.source) + '</p><p>' +
      escapeHTML(d.power.three_rs) + '</p></details>' : '') + '<div class="lc-fields"><label>Outcome<select name="endpoint">' + options.map(o => '<option' +
      (o === run?.endpoint ? ' selected' : '') + '>' + escapeHTML(o) + '</option>').join("") + '</select></label>' +
    '<label>Arm to explore<select name="arm">' + d.arms.slice(1).map((a,i) => '<option value="' + (i+1) + '"' +
      (i+1 === last ? ' selected' : '') + '>' + escapeHTML(a.name) + '</option>').join("") + '</select></label>' +
    '<label>Observation day<input required type="number" step="any" min="0" max="100000" name="day" value="' +
      escapeHTML(run?.day ?? visits.at(-1) ?? "") + '"></label><label>Cumulative dose for selected arm (mg/kg)<input type="number" min="0" max="10000000" step="any" name="dose" value="' +
      escapeHTML(dose ?? "") + '"></label><label>Virtual animals per arm<input name="n" type="number" min="2" max="500" required value="' +
      escapeHTML(run?.n ?? Math.min(d.n_per_group || 8,500)) + '"></label><label>Random seed<input name="seed" type="number" min="0" max="4294967295" required value="' +
      escapeHTML(run?.seed ?? 1) + '"></label></div><label><input name="coexposure" type="checkbox"' +
      (run?.scenario.include_coexposure === false ? '' : ' checked') + (d.arms[last].coexposure ? '' : ' disabled') + '> Include the selected arm’s co-exposure</label>' +
    '<p>Changes here apply to this simulation. Virtual group size controls the draw if every arm has enough evidence.</p>' +
    '<p class="form-error" role="alert"></p><button class="primary" type="submit">Check evidence and simulate</button></form>';
}

async function openSimulationStage(p, live) {
  const base = lcPath(p.id,"/simulate");
  const [state, rows] = await Promise.all([api(base),api(lcPath(p.id,"/evidence"))]);
  if (!live()) return;
  content.innerHTML = lcHeader(p,"Simulate · Virtual mouse") + '<div id="m2-sim-stage"></div>';
  const host = document.getElementById("m2-sim-stage");
  const version = state.version;
  const back = '<a href="' + lcHref(p.id,"design") + '">Open Design</a>';
  const controls = version ? lcPanel("Explore a locked design", mouseControls(version,state.last_run) + back) :
    lcPanel("Study design", '<p>Lock a design to check its arms against the reviewed mouse measurements.</p>' + back);
  const coverage = state.calibration;
  host.innerHTML = controls + '<div id="m2-run-result" tabindex="-1">' + (state.last_run ? mouseRunView(p,state.last_run) : '') +
    '</div><section class="panel lc-panel"><div class="panel-head"><h2>Evidence behind the simulation</h2></div><div class="panel-body" id="m2-source-panel">' +
    renderMeasurementPanel(rows,state.records) + '</div></section>' + '<details class="lc-disclosure"><summary>Calibration against real studies</summary><p>' +
    (coverage.checked ? coverage.covered + ' of ' + coverage.checked + ' observed effects fell inside their frozen prediction intervals.' :
      'No independent real outcomes have been checked against saved forecasts yet.') + '</p></details>';
  host.addEventListener("change", event => {
    if (!event.target.matches('#m2-run [name="arm"]')) return;
    const arm = version.design.arms[Number(event.target.value)], form = event.target.form;
    form.elements.dose.value = arm.cumulative_dose_mg_kg ?? "";
    form.elements.coexposure.disabled = !arm.coexposure;
    form.elements.coexposure.checked = Boolean(arm.coexposure);
  });
  host.addEventListener("submit", async event => {
    const form = event.target;
    if (!["m2-measurement","m2-run"].includes(form.id)) return;
    event.preventDefault();
    const submit = form.querySelector('[type="submit"]'), error = form.querySelector(".form-error");
    submit.disabled = true;
    error.textContent = "";
    try {
      if (form.id === "m2-measurement") {
        await api(base + "/measurement",readMeasurement(form));
        const updated = await api(base);
        if (!live()) return;
        const source = host.querySelector("#m2-source-panel");
        if (updated.last_run) host.querySelector("#m2-run-result").innerHTML = mouseRunView(p,updated.last_run);
        source.innerHTML = '<p role="status">Source measurement saved. Run the simulation to check the updated evidence.</p>' + renderMeasurementPanel(rows,updated.records);
        source.querySelector("#m2-measurements").open = true;
        source.querySelector("summary").focus();
      } else {
        const inputs = form.elements;
        const run = await api(base + "/run",{fingerprint:version.fingerprint,arm:Number(inputs.arm.value),endpoint:inputs.endpoint.value,
          day:inputs.day.valueAsNumber,dose:inputs.dose.value ? inputs.dose.valueAsNumber : null,
          n:inputs.n.valueAsNumber,seed:inputs.seed.valueAsNumber,include_coexposure:inputs.coexposure.checked});
        if (!live()) return;
        const result = host.querySelector("#m2-run-result");
        result.innerHTML = mouseRunView(p,run);
        result.focus();
      }
    } catch (e) { if (live()) error.textContent = e.message; }
    finally { submit.disabled = false; }
  });
}
