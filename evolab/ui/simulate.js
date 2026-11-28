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

function predictionIntervalLabel(mode) {
  return mode === "additive" ? "Conditional 95% prediction interval" : "95% prediction interval";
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
  const supported = forecasts.filter(([,p],i) => states[i] === "available" || p.model_forecast).length;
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
      else if (p.model_forecast) status = "Fitted point forecast";
      else if (p.status === "outside the evidence") status = "Outside observed range";
      else if (p.status === "predicted") status = "Estimate unavailable";
      const range = state === "available" ? '<p><strong>' + mouseNumber(p.effect) + ' ' + escapeHTML(scale) + '</strong> · ' + predictionIntervalLabel(p.case) + ' ' +
        p.prediction_interval.map(mouseNumber).join(" to ") + '</p><div class="m2-range" aria-hidden="true"><i style="left:' +
        pos(p.prediction_interval[0]) + '%;width:' + (pos(p.prediction_interval[1])-pos(p.prediction_interval[0])) +
        '%"></i><b style="left:' + pos(p.effect) + '%"></b></div>' +
        (p.confidence_interval ? '<p>95% confidence interval for the pooled mean ' + p.confidence_interval.map(mouseNumber).join(" to ") + '</p>' : '') +
        (Number.isFinite(p.tau2) ? '<p>Between-study variance (τ²) ' + mouseNumber(p.tau2) +
          ' · Heterogeneity (I²) ' + mouseNumber(p.i2) + '%</p>' : '') :
        (p.model_forecast ? simFittedForecast(p.model_forecast, run.data_kind) : '');
      return '<li class="m2-sim-forecast" data-state="' + state + '"><div class="m2-sim-forecast-head"><h4>' +
        escapeHTML(groupLabel) + '</h4><span class="m2-sim-state">' + escapeHTML(status) + '</span></div>' +
        (groupDetails.length ? '<p>' + escapeHTML(groupDetails.join(' · ')) + '</p>' : '') + range +
        (!sharedReason && !p.model_forecast && p.reason ? '<p>' + escapeHTML(p.reason) + '</p>' : '') +
        (p.assumption ? '<p>' + escapeHTML(p.assumption) + '</p>' : '') +
        (p.warnings || []).map(w => '<p>' + escapeHTML(w) + '</p>').join("") +
        forecastMethod(p,scale) + forecastMeasurements(p,scale) + '</li>';
    }).join("") + '</ul>';
}

function mouseCurve(points, mode) {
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
  return '<h4>Effect by observation day</h4><p class="sim-stamp">SIMULATED – virtual mouse</p><svg class="m2-curve" viewBox="0 0 460 142" role="img" aria-label="Simulated effects and ' +
    predictionIntervalLabel(mode).toLowerCase() + 's by study day">' +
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
  const curve = mouseCurve(run.time_course || [], selected?.[1].case);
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
    '<details class="lc-disclosure"><summary>How studies were matched</summary>' + (rule ? '<p>' + escapeHTML(rule) + '</p>' : '') +
    '<p>A direct forecast requires at least two independent mouse studies with comparable exposures, outcomes and sampling uncertainty. Each shared cohort contributes once. Changing the group, dose or day changes which studies qualify. Group size and seed only enter after the forecast is calculated.</p></details>');
}

function simDefaultSettings(version) {
  const {design, fingerprint} = version;
  const combined = design.arms.findIndex((arm, index) => index > 0 && arm.intervention && arm.coexposure);
  const arm = combined > 0 ? combined : 1;
  const [day] = design.time_points.map(designDay).filter(Number.isFinite).sort((a, b) => b - a);
  return {fingerprint, arm, endpoint: design.primary_outcome, day,
    dose: design.arms[arm].cumulative_dose_mg_kg, include_coexposure: Boolean(design.arms[arm].coexposure)};
}

function mouseControls(version) {
  const {design} = version;
  const settings = simDefaultSettings(version);
  const arm = design.arms[settings.arm];
  return '<form id="m2-run" class="sim-form" novalidate><div class="sim-control-row">' +
    '<label>Study group<select name="arm">' + design.arms.slice(1).map((item, index) =>
      '<option value="' + (index + 1) + '"' + (index + 1 === settings.arm ? ' selected' : '') + '>' +
        escapeHTML(item.name) + '</option>').join("") + '</select></label>' +
    '<label>Outcome<select name="endpoint">' + [design.primary_outcome, ...design.secondary_outcomes].map(endpoint =>
      '<option>' + escapeHTML(endpoint) + '</option>').join("") + '</select></label></div>' +
    '<details class="sim-settings"><summary>Change day, dose or co-exposure</summary><div class="sim-control-row">' +
    '<label>Observation day<input required name="day" type="number" min="0" max="100000" step="any" value="' +
      escapeHTML(settings.day ?? "") + '"></label>' +
    '<label>Cumulative dose (mg/kg)<input name="dose" type="number" min="0" max="10000000" step="any" value="' +
      escapeHTML(settings.dose ?? "") + '"><small>Leave blank to use the locked dose.</small></label></div>' +
    '<label class="sim-coexposure"' + (arm.coexposure ? '' : ' hidden') + '><input name="coexposure" type="checkbox"' +
      (settings.include_coexposure ? ' checked' : ' disabled') + '><span>Include ' +
      escapeHTML(arm.coexposure) + '</span></label>' +
    '<button type="submit" class="secondary">Check these settings</button></details>' +
    '<div class="sim-tool-row"><button type="button" class="quiet" data-sim-evo>Ask Hippo to check</button></div>' +
    '<p class="form-error" role="alert"></p>' +
    '<details class="sim-cohort" hidden><summary>Generate a simulated cohort</summary><div class="sim-control-row">' +
    '<label>Virtual animals per group<input name="n" type="number" min="2" max="500" required value="' +
      escapeHTML(Math.max(2, Math.min(design.n_per_group || 8, 500))) + '"></label>' +
    '<label>Random seed<input name="seed" type="number" min="0" max="4294967295" required value="1"></label></div>' +
    '<button type="button" class="secondary" data-sim-run>Generate simulated data</button></details></form>';
}

function simToolInputs(form, version) {
  const fields = form.elements;
  return {fingerprint: version.fingerprint, arm: Number(fields.arm.value), endpoint: fields.endpoint.value,
    day: fields.day.valueAsNumber, dose: fields.dose.value ? fields.dose.valueAsNumber : null,
    include_coexposure: fields.coexposure.checked};
}

function simObservationPair(observed, records) {
  if (!observed.pmid || !observed.cohort_id || !observed.comparator || !observed.coexposure ||
      observed.record_type !== "arms" ||
      ![observed.control_mean, observed.control_n, observed.control_sd].every(Number.isFinite)) return null;
  const same = (a, b) => String(a || "").trim().toLowerCase() === String(b || "").trim().toLowerCase();
  const context = ["pmid", "cohort_id", "day", "dose_mg_kg", "dose_status", "species", "scale",
    "strain", "sex", "unit", "control_mean", "control_n", "control_sd"];
  const matches = records.filter(row => row.record_type === "arms" && Number.isFinite(row.effect) && !row.coexposure &&
    context.every(key => row[key] === observed[key]) &&
    same(row.endpoint, observed.endpoint) && same(row.exposure, observed.exposure) && same(row.comparator, observed.comparator));
  const distinctEffects = new Set(matches.map(row => row.effect));
  return distinctEffects.size === 1 ? matches[0] : null;
}

function simSigned(value, scale) {
  const number = scale === "percentage_points" && Math.abs(value) >= .1 ?
    value.toLocaleString(undefined, {maximumFractionDigits: 1, signDisplay: "exceptZero"}) : signedMeasurement(value);
  return number.replace(/^-/,"−");
}

function simVisitLabel(day, dose) {
  return "day " + mouseNumber(day) + (Number.isFinite(dose) ? " at " + mouseNumber(dose) + " mg/kg" : "");
}

function simOptions(options, requestedDose) {
  const buttons = options.slice(0, 3).map((option, index) => {
    const number = option.studies;
    const day = "Try day " + mouseNumber(option.day);
    const dose = Number.isFinite(option.dose) && option.dose !== requestedDose ?
      " at " + mouseNumber(option.dose) + " mg/kg" : "";
    return '<button type="button" class="' + (index ? 'secondary' : 'primary') + '" data-sim-option="' + index +
      '">' + day + dose + ' (' + (option.kind === "fitted" ? 'fitted model' : number + (number === 1 ? ' study' : ' studies')) + ')</button>';
  });
  return buttons.length ? '<div class="sim-nearby">' + buttons.join("") + '</div>' : '';
}

function simPublishedView(rows, endpoint, matchingRecords, papers) {
  const observations = rows.filter(record => Number.isFinite(record.effect));
  if (!observations.length) return {html: "", receipts: ""};
  const pair = observations.length === 1 ? simObservationPair(observations[0], matchingRecords) : null;
  const measurements = pair ? [observations[0], pair] : observations;
  const seenPapers = [...new Map(observations.map(row => [row.pmid, row])).values()];
  const source = row => {
    const paper = papers.find(item => item.pmid === row.pmid);
    return paper && /^\d+$/.test(row.pmid) ? '<a href="https://pubmed.ncbi.nlm.nih.gov/' + row.pmid +
      '/" target="_blank" rel="noopener noreferrer">' + escapeHTML(paper.citation || "PMID " + row.pmid) +
      '</a>' : playbackSource(row);
  };
  const sourceCount = seenPapers.length === 1 ? 'One published study' : seenPapers.length + ' published studies';
  const html = '<div class="sim-observed"><p class="sim-stamp">Observed · ' + sourceCount + '</p>' +
    '<p><b>' + escapeHTML("D" + simVisitLabel(observations[0].day, observations[0].dose_mg_kg).slice(1)) +
    '</b>' + (pair ? ' · Each group compared with ' + escapeHTML(observations[0].comparator) : '') +
    '</p><dl class="sim-observed-values">' +
    measurements.map(row => '<div><dt>' + escapeHTML(simExposure(row.exposure, row.coexposure) || endpoint) +
      (!pair && row.comparator ? ' vs ' + escapeHTML(row.comparator) : '') + '</dt><dd>' +
      escapeHTML(simSigned(row.effect, row.scale)) + ' <small>' +
      escapeHTML((measurementScales[row.scale] || row.scale || "").toLowerCase()) + '</small></dd></div>').join("") +
    '</dl><p class="sim-small">' + seenPapers.map(source).filter(Boolean).join(" · ") + '</p></div>';
  const receipts = measurements.map(row => sourceCalculation({control: row.comparator}, {
    displayName: endpoint, scaleKey: row.scale, scale: measurementScales[row.scale] || row.scale || "", exposure: row.exposure,
  }, {...row, paired: row.record_type === "arms" ? row : null})).join("");
  return {html, receipts};
}

function simForecastBars(effect, interval, scale, mode) {
  const min = Math.min(0, effect, interval[0]);
  const max = Math.max(0, effect, interval[1]);
  const at = value => max === min ? 50 : 100 * (value - min) / (max - min);
  return '<p><strong>' + escapeHTML(signedMeasurement(effect)) + ' ' + escapeHTML(scale) + '</strong></p>' +
    '<p>' + predictionIntervalLabel(mode) + ' ' + escapeHTML(interval.map(signedMeasurement).join(' to ')) + '</p>' +
    '<div class="sim-range" aria-hidden="true" style="--range-left:' + at(interval[0]) + '%;--range-width:' +
    (at(interval[1]) - at(interval[0])) + '%;--range-center:' + at(effect) + '%;--range-zero:' + at(0) + '%"><span></span></div>';
}

function simFittedForecast(model, stamp, comparator) {
  const error = value => value.toLocaleString(undefined, {maximumFractionDigits: 1});
  const check = model.validation;
  return '<div class="sim-forecast"><p class="sim-stamp">' + escapeHTML(stamp || "SIMULATED – virtual mouse") + '</p>' +
    '<p><strong>' + escapeHTML(simSigned(model.effect, "percentage_points")) + ' EF points</strong>' +
    (comparator ? ' versus ' + escapeHTML(comparator) : '') + '</p>' +
    '<p>Fitted drug-only group estimate from ' + model.training_studies + ' training studies.</p>' +
    '<p>Held-out mean absolute error was <b>' + error(check.mae) + ' EF points</b> versus <b>' + error(check.null_mae) +
    '</b> assuming no effect, across ' + check.visits + ' visits in ' + check.studies +
    (check.studies === 1 ? ' external study.' : ' external studies.') + '</p>' +
    '<p>This point estimate assumes a persistent drug effect. Between-study uncertainty and individual animal variability are unknown.</p></div>';
}

function simFittedSources(model, detailHref) {
  return '<details class="lc-disclosure"><summary>Fitted model sources</summary><p>Administration days ' +
    model.administration_days.map(mouseNumber).join(", ") + ' after the first dose.</p><ul>' +
    model.sources.map(source => '<li>' + efSource(source) + '</li>').join("") +
    '</ul><p>Held-out comparison ' + efSource(model.validation.source) + '</p>' +
    '<a href="' + escapeHTML(detailHref) + '">Explore the dose curve and held-out visits</a></details>';
}

function simPreviewView(preview, state, papers) {
  const {prediction, endpoint, day} = preview;
  const dose = prediction.query?.dose_mg_kg ?? null;
  const forecast = forecastState(prediction) === "available";
  const fitted = !forecast && prediction.model_forecast;
  const options = (preview.options || []).filter(option => option.day !== day || option.dose !== dose);
  const nearest = options[0];
  const nearby = options.find(item => item.observations.length && (item.day !== day || item.dose !== dose));
  const current = preview.observations || [];
  const shown = current.length || forecast || fitted ? current : nearby?.observations || [];
  const observed = simPublishedView(shown, endpoint, state.records.quantitative, papers);
  const blockedText = !forecast && !fitted && (observed.html ?
    (current.length ? "The measured groups tell us what happened in this study. This setting has too little comparable evidence for a forecast." :
      "We can’t forecast " + simVisitLabel(day, dose) + ". The nearest measured setting is " +
      simVisitLabel(nearby.day, nearby.dose) + ".") :
    prediction.reason || "The reviewed papers have too little comparable evidence for this setting.");
  const scale = (measurementScales[prediction.scale] || prediction.scale || "").toLowerCase();
  const title = forecast ? "Forecast of " + simSigned(prediction.effect, prediction.scale) + " " + scale + " on day " + mouseNumber(day) + "." :
    fitted ? "Fitted forecast of " + simSigned(fitted.effect, "percentage_points") + " EF points on day " + mouseNumber(day) + "." :
    current.length ? "Published measurements at " + simVisitLabel(day, dose) + "." :
    nearest ? (nearest.kind === "measured" ? "Nearest measured setting is " : "Nearest setting with a forecast is ") +
      simVisitLabel(nearest.day, nearest.dose) + "." : "Add measurements to check this setting.";
  const context = '<p class="sim-requested">Checking ' + escapeHTML(simVisitLabel(day, dose)) + ' · ' +
    escapeHTML(preview.arm_name) + '</p>';
  const forecastHtml = forecast ? '<div class="sim-forecast"><p class="sim-stamp">' + escapeHTML(preview.data_kind) + '</p>' +
    '<div data-sim-forecast-frame>' + simForecastBars(prediction.effect, prediction.prediction_interval,
      scale, prediction.case) + '</div>' +
    (prediction.assumption ? '<p>' + escapeHTML(prediction.assumption) + '</p>' : '') + '</div>' :
    (fitted ? simFittedForecast(fitted, preview.data_kind, prediction.query?.comparator) : '');
  const alternate = forecast || fitted ? '' : simOptions(options, dose);
  const addEvidence = !forecast && !fitted && !alternate ? (state.records.eligible_pmids?.length ?
    '<button type="button" class="primary" data-sim-measurements>Add a publication measurement</button>' :
    '<a class="primary" href="' + lcHref(state.id, "know") + '">Review the papers in Know</a>') : '';
  const limits = prediction.warnings?.length ? '<details class="lc-disclosure"><summary>Forecast limits</summary><ul>' +
    prediction.warnings.map(warning => '<li>' + escapeHTML(warning) + '</li>').join("") + '</ul></details>' : '';
  const caption = forecast || fitted ? preview.arm_name + (prediction.query?.comparator ? " versus " + prediction.query.comparator : "") :
    shown.length === 1 ? "One published study · day " + mouseNumber(shown[0].day) +
      " · " + simExposure(shown[0].exposure, shown[0].coexposure) : "";
  return {title, caption, forecast, fitted: Boolean(fitted), dose, html: context + forecastHtml +
    (blockedText ? '<p class="sim-why">' + escapeHTML(blockedText) + '</p>' : '') +
    alternate + observed.html + (!forecast && !fitted && preview.model_note ? '<p>' + escapeHTML(preview.model_note) + '</p>' : '') +
    addEvidence, receipts: (observed.receipts || "") +
    (fitted ? simFittedSources(fitted, lcHref(state.id, "simulate/dose-response")) : '') + limits +
    forecastMethod(prediction, measurementScales[prediction.scale] || prediction.scale || "") +
    forecastMeasurements(prediction, measurementScales[prediction.scale] || prediction.scale || "")};
}

function simSavedResult(project, run, version, records) {
  if (!run) return "";
  const model = playbackModel(run, version, records);
  const samples = model.groups.filter(group => group.sample.length).map(group => '<p><b>' +
    escapeHTML(group.displayName) + '</b> · ' + group.sample.map(mouseNumber).join(", ") + ' ' +
    escapeHTML(group.unit) + '</p>').join("");
  const figure = model.groups.some(group => group.forecast || group.observations.length) ?
    '<details class="lc-disclosure"><summary>Saved effect plot</summary>' + playbackFigure(model) + '</details>' : '';
  return mouseRunView(project, run, version) + figure + (run.cohort_count ? '<details class="lc-disclosure">' +
    '<summary>SIMULATED · First available virtual outcomes</summary>' + samples + '</details>' : '');
}

function forecastAccuracy(calibration) {
  const groups = Object.values(calibration?.performance || {});
  if (!groups.length) return '<p>No frozen forecasts have been scored against prospective observed measurements in this workspace yet.</p>';
  return '<ul class="lc-list">' + groups.map(g => '<li><strong>' + escapeHTML(g.outcome) + ' · ' +
    escapeHTML(g.model_name) + '</strong><p>' + g.covered + ' of ' + g.checked +
    ' observed effects were within the frozen forecast range. Direction matched for ' + g.direction_correct +
    ' of ' + g.checked + '.</p><p>Mean absolute error ' + mouseNumber(g.mean_absolute_error) + ' ' +
    escapeHTML(measurementScales[g.scale] || g.scale) +
    (g.width_factor > 1 ? ' · Future interval width ×' + mouseNumber(g.width_factor) : '') + '</p></li>').join("") + '</ul>';
}

async function openSimulationStage(p, live, showReceipts = false) {
  const base = lcPath(p.id, "/simulate");
  const [initialState, rows] = await Promise.all([api(base), api(lcPath(p.id, "/evidence"))]);
  if (!live()) return;
  let state = {...initialState, id: p.id};
  const version = state.version;
  const title = version ? "Check what your design might show." : "Lock a design to start the virtual lab.";
  const designHref = lcHref(p.id, "design");
  content.innerHTML = lcHeader(p, title, "simulate") + '<div id="m2-sim-stage"></div>';
  const host = content.querySelector("#m2-sim-stage");
  if (!version) {
    host.innerHTML = lcPanel("Virtual mouse", '<p>A locked design gives Hippo the group, outcome and visits to check.</p>' +
      '<a class="primary" href="' + designHref + '">Open Design</a>');
    return;
  }
  host.innerHTML = '<section class="panel sim-lab" aria-labelledby="sim-lab-title">' +
    '<header class="sim-banner"><h2 id="sim-lab-title">Virtual mouse</h2><a href="' + designHref +
    '">Locked design v' + escapeHTML(version.version) + uiIcon("arrow-up-right") + '</a></header>' +
    '<div class="sim-workbench"><div class="sim-result" data-sim-preview aria-live="polite"></div>' +
    '<div class="sim-visual" data-sim-visual></div></div>' + mouseControls(version) +
    '<section aria-label="Workspace forecast accuracy"><h3>Workspace forecast accuracy</h3>' + forecastAccuracy(state.calibration) + '</section>' +
    '<details class="sim-receipts"><summary>Show the receipts</summary><div data-sim-sources></div>' +
    '<div id="m2-source-panel">' + renderMeasurementPanel(rows, state.records) + '</div>' +
    '<details class="lc-disclosure"><summary>Observed measurements added to the evidence</summary><p>' +
    (state.calibration.checked ? state.calibration.covered + ' of ' + state.calibration.checked +
      ' independent observed effects fell inside their frozen prediction intervals.' :
      'No observed lab measurements have been added to future evidence estimates.') +
    '</p></details><details class="lc-disclosure" data-sim-history' + (state.last_run ? '' : ' hidden') +
    '><summary>Last saved simulation</summary><div id="m2-run-result">' + simSavedResult(p, state.last_run, version, state.records) +
    '</div></details></details></section>' + simBenchmarkCard(state.benchmark, lcHref(p.id, "simulate/dose-response"));

  const form = host.querySelector("#m2-run");
  const fields = form.elements;
  const heading = content.querySelector(".lc-header h1");
  const caption = content.querySelector("[data-lc-caption]");
  const error = form.querySelector(".form-error");
  const previewSlot = host.querySelector("[data-sim-preview]");
  const visual = host.querySelector("[data-sim-visual]");
  const receipts = host.querySelector("[data-sim-sources]");
  const cohort = host.querySelector(".sim-cohort");
  const benchmark = host.querySelector(".sim-benchmark");
  let activeOption = [], request = 0, busy = false;
  if (showReceipts) {
    host.querySelector(".sim-receipts").open = true;
    host.querySelector("[data-sim-history]").open = true;
  }

  function clearPreview(message, retry = false) {
    cohort.open = false;
    cohort.hidden = true;
    activeOption = [];
    heading.textContent = title;
    if (caption) caption.textContent = p.question;
    previewSlot.innerHTML = '<p>' + escapeHTML(message) + '</p>' +
      (retry ? '<button type="button" class="primary" data-sim-retry>Check evidence again</button>' : '');
    visual.replaceChildren();
    receipts.replaceChildren();
    if (benchmark) benchmark.hidden = false;
    const reply = content.querySelector(".evo-reply");
    if (reply) reply.hidden = true;
  }

  function refreshReadout() {
    const sequence = ++request;
    error.textContent = "";
    if (fields.day.value === "" || !fields.day.validity.valid || !fields.dose.validity.valid) {
      form.querySelector(".sim-settings").open = true;
      previewSlot.removeAttribute("aria-busy");
      clearPreview("Choose a valid observation day and dose to check.", true);
      return;
    }
    clearPreview("Checking published measurements…");
    previewSlot.setAttribute("aria-busy", "true");
    const settings = simToolInputs(form, version);
    return api(base + "/what-if", settings).then(preview => {
      if (!live() || request !== sequence) return;
      const result = simPreviewView(preview, state, rows);
      activeOption = (preview.options || []).filter(option => option.day !== preview.day || option.dose !== result.dose);
      heading.textContent = result.title;
      if (caption) caption.textContent = result.caption || p.question;
      previewSlot.innerHTML = result.html;
      receipts.innerHTML = result.receipts;
      mountVirtualMouse(visual, preview, version, previewSlot.querySelector("[data-sim-forecast-frame]"));
      cohort.hidden = !result.forecast;
      if (benchmark) benchmark.hidden = result.fitted;
    }).catch(problem => {
      if (live() && request === sequence) {
        clearPreview(problem.message || "The evidence check did not finish.", true);
      }
    }).finally(() => {
      if (live() && request === sequence) {
        previewSlot.removeAttribute("aria-busy");
      }
    });
  }

  form.addEventListener("change", event => {
    if (event.target === fields.arm) {
      const arm = version.design.arms[Number(fields.arm.value)];
      fields.dose.value = arm.cumulative_dose_mg_kg ?? "";
      fields.coexposure.disabled = !arm.coexposure;
      fields.coexposure.checked = Boolean(arm.coexposure);
      fields.coexposure.closest("label").hidden = !arm.coexposure;
      fields.coexposure.nextElementSibling.textContent = "Include " + arm.coexposure;
    }
    if ([fields.arm, fields.endpoint, fields.coexposure].includes(event.target)) refreshReadout();
  });
  form.addEventListener("input", event => {
    if ([fields.day, fields.dose].includes(event.target)) {
      request++;
      previewSlot.removeAttribute("aria-busy");
      clearPreview("Check the edited settings to update the result.", true);
      error.textContent = "";
    }
  });
  form.addEventListener("submit", event => {
    event.preventDefault();
    refreshReadout();
  });
  host.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button || button.disabled) return;
    if (button.hasAttribute("data-sim-option")) {
      const option = activeOption[Number(button.dataset.simOption)];
      if (option) {
        fields.day.value = option.day;
        fields.dose.value = option.dose ?? "";
        await refreshReadout();
        if (live()) fields.arm.focus({preventScroll: true});
      }
    } else if (button.hasAttribute("data-sim-retry")) {
      await refreshReadout();
      if (live()) fields.arm.focus({preventScroll: true});
    } else if (button.hasAttribute("data-sim-measurements")) {
      const details = host.querySelector("#m2-measurements");
      host.querySelector(".sim-receipts").open = details.open = true;
      details.querySelector("summary").focus();
    } else if (button.hasAttribute("data-sim-evo") || button.hasAttribute("data-sim-run")) {
      const askEvo = button.hasAttribute("data-sim-evo");
      const needed = askEvo ? [fields.day, fields.dose] : [fields.day, fields.dose, fields.n, fields.seed];
      const invalid = needed.find(field => !field.validity.valid);
      if (invalid) {
        invalid.closest("details").open = true;
        invalid.reportValidity();
        return;
      }
      if (busy || (!askEvo && cohort.hidden)) return;
      busy = button.disabled = true;
      error.textContent = "";
      const sequence = request;
      try {
        const inputs = simToolInputs(form, version);
        if (askEvo) {
          await askEvoWhatIf(p, inputs, () => live() && request === sequence);
        } else {
          const run = await api(base + "/run", {...inputs, n: fields.n.valueAsNumber, seed: fields.seed.valueAsNumber});
          if (!live()) return;
          const history = host.querySelector("[data-sim-history]");
          history.querySelector("#m2-run-result").innerHTML = simSavedResult(p, run, version, state.records);
          history.hidden = false;
          host.querySelector(".sim-receipts").open = history.open = true;
          history.querySelector("summary").focus();
          if (run.cohort_count && run.scenario?.preregistered && run.endpoint === version.design.primary_outcome) {
            stampStageDone("simulate");
          }
          mountEvo(p, "simulate", live);
          if (p.journey) void refreshLifecycleJourney(p, "simulate", live);
        }
      } catch (problem) {
        if (live() && request === sequence) error.textContent = problem.message;
      } finally {
        busy = button.disabled = false;
      }
    }
  });
  host.addEventListener("submit", async event => {
    const measurement = event.target;
    if (measurement.id !== "m2-measurement") return;
    event.preventDefault();
    const submit = measurement.querySelector('[type="submit"]');
    if (submit.disabled) return;
    const feedback = measurement.querySelector(".form-error");
    submit.disabled = true;
    feedback.textContent = "";
    try {
      await api(base + "/measurement", readMeasurement(measurement));
      if (p.journey) void refreshLifecycleJourney(p, "simulate", live);
      const updated = await api(base);
      if (!live()) return;
      state = {...updated, id: p.id};
      const source = host.querySelector("#m2-source-panel");
      source.innerHTML = '<p role="status">Source measurement saved.</p>' + renderMeasurementPanel(rows, state.records);
      source.querySelector("#m2-measurements").open = true;
      source.querySelector("summary").focus();
      if (state.last_run) host.querySelector("#m2-run-result").innerHTML = simSavedResult(p, state.last_run, version, state.records);
      await refreshReadout();
    } catch (problem) {
      if (live()) feedback.textContent = problem.message;
    } finally {
      submit.disabled = false;
    }
  });
  await refreshReadout();
}
