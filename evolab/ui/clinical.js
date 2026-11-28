"use strict";

const chartGroups = ["exposed", "comparison"];

function chartBase(p) { return lcPath(p.id, "/clinical"); }

function chartLinks(p, links) {
  return '<div class="chart-actions">' + links.map(([path, label]) =>
    '<a class="secondary" href="' + chartBase(p) + '/template/' + path + '">' + label + '</a>').join("") + '</div>';
}

function clinicalPreparation(p, locked) {
  return lcPanel("Prepare your chart review", '<p>Protocol version ' + locked.version + ' defines the form and analysis.</p>' +
    '<div class="chart-actions">' + (p.journey ? '' : '<a class="primary" href="' + lcHref(p.id, "analyse") + '">Open data collection</a>') +
    '<a class="secondary" href="' + lcHref(p.id, "simulate") + '">Review published rates</a></div>' +
    '<details class="lc-disclosure"><summary>Protocol, chart pull and ethics</summary>' +
    chartLinks(p, [["protocol", "Locked protocol"], ["chart-pull", "Chart-pull checklist"], ["ethics", "Ethics draft"]]) +
    (typeof runKitEthicsReviewButton === "function" ? runKitEthicsReviewButton(p.id) : "") + '</details>');
}

function chartNumber(value) {
  if (!Number.isFinite(value)) return "—";
  if (value !== 0 && Math.abs(value) < .05) return value < 0 ? ">−0.1" : "<0.1";
  const rounded = Number(value.toPrecision(3));
  return rounded.toLocaleString(undefined, {minimumFractionDigits:1, maximumFractionDigits:1});
}

function chartRatio(value) {
  if (!Number.isFinite(value)) return "—";
  if (value > 0 && value < .005) return "<0.01";
  return value.toFixed(2);
}

function chartP(value) {
  if (!Number.isFinite(value)) return "";
  return value < .001 ? "p < 0.001" : "p = " + value.toFixed(3);
}

function chartRate(value) {
  if (value > .9995 && value < 1) return ">99.9%";
  return Number.isFinite(value) ? chartNumber(value * 100) + "%" : "—";
}
function chartInterval(bounds, show = chartNumber, open = {}) {
  return bounds?.length ? bounds.map((value, index) => open[index === 0 ? "lower" : "upper"] ? "∞" : show(value)).join(" to ") : "—";
}

function chartTable(headers, rows, numericColumns = []) {
  if (!rows.length) return "";
  return '<div class="chart-table"><table role="table"><thead role="rowgroup"><tr role="row">' +
    headers.map(text => '<th role="columnheader" scope="col">' + escapeHTML(text) + '</th>').join("") + '</tr></thead><tbody role="rowgroup">' +
    rows.map(([label, ...cells]) => '<tr role="row"><th role="rowheader" scope="row">' + label + '</th>' +
      cells.map((cell, index) => '<td role="cell"' + (numericColumns.includes(index + 1) ? ' class="mono"' : '') +
        '><span class="chart-cell-label" aria-hidden="true">' + escapeHTML(headers[index + 1]) +
        '</span><span>' + cell + '</span></td>').join("") + '</tr>').join("") + '</tbody></table></div>';
}

function chartProtocolGroup(protocol, group) {
  return protocol.group_labels?.[group] || protocol[group === "exposed" ? "exposure" : "comparison"];
}

function chartMatchForm(row, match, protocol) {
  if (!protocol) return '';
  const descriptions = chartGroups.map(group => {
    const definition = protocol[group === "exposed" ? "exposure" : "comparison"];
    const label = chartProtocolGroup(protocol, group);
    return label === definition ? '' : '<p><strong>' + escapeHTML(label) + '</strong> · ' + escapeHTML(definition) + '</p>';
  }).join("");
  return '<details class="lc-disclosure"><summary>' + (match?.verified_match ? 'Edit comparison match' : 'Link to a comparison') +
    '</summary><form class="chart-match" data-rate="' + escapeHTML(row.id) + '"><label>Group in your protocol<select name="group" required>' +
    clinicalOption("", "Choose a group", match?.group) + chartGroups.map(group =>
      clinicalOption(group, chartProtocolGroup(protocol, group), match?.group)).join("") + '</select></label>' + descriptions +
    '<p>Your outcome is <strong>' + escapeHTML(protocol.outcome) + '</strong> · ' + escapeHTML(protocol.outcome_window) + '</p>' +
    [["population", "Published population", match?.verified_match ? match.population : ""],
      ["outcome", "Published outcome", match?.verified_match ? match.outcome : row.outcome],
      ["window", "Published follow-up window", match?.verified_match ? match.window : row.window],
      ["caveats", "Differences to keep in mind", match?.verified_match ? match.caveats?.join(" ") : ""]].map(([key, label, value]) =>
      '<label>' + label + '<input name="' + key + '" maxlength="400"' + (key === "caveats" ? '' : ' required') +
      ' value="' + escapeHTML(value) + '"></label>').join("") +
    '<label class="chart-check"><input type="checkbox" name="checked" required> I checked the published group, outcome and follow-up.</label>' +
    '<div class="chart-actions"><button class="primary" type="submit">Save match</button>' +
    (match?.verified_match ? '<button class="secondary" type="button" data-chart-unmatch>Remove match</button>' : '') +
    '</div><p class="form-error" role="alert"></p></form></details>';
}

function chartRatesView(state) {
  const rows = state.rates.map(row => {
    const match = state.matches.find(item => item.id === row.id);
    const source = '<a href="' + escapeHTML(row.url) + '" target="_blank" rel="noopener noreferrer">' + escapeHTML(row.title) + '</a>' +
      '<small><span class="mono">' + escapeHTML(row.pmid ? 'PMID ' + row.pmid : row.nct_id) + '</span> · ' + escapeHTML(row.by) + '</small>' +
      '<details class="lc-disclosure"><summary>Reported count</summary><p>' + escapeHTML(row.passage) + '</p></details>';
    const label = match?.verified_match ? 'Checked for ' + chartProtocolGroup(state.protocol, match.group) :
      match ? "Used for sample-size planning" : "Group and outcome need checking";
    return [source, row.events + ' of ' + row.total + '<br><strong>' + escapeHTML(chartRate(row.rate)) + '</strong>', escapeHTML(label)];
  });
  return rows.length ? chartTable(["Publication", "Count and group size", "How it fits"], rows, [1]) :
    '<p>The current review has no eligible human outcome with a published event count and a group size. ' +
    'Check included abstracts or import posted trial results in Know.</p>';
}

async function mountClinicalKnow(p, live) {
  const host = document.querySelector("[data-clinical-know]");
  if (!host) return;
  try {
    const state = await api(chartBase(p) + "/rates");
    if (live()) host.innerHTML = lcPanel("Published rates", chartRatesView(state) + '<p><a href="' + lcHref(p.id, "simulate") +
      '">Open Expected results</a></p>');
  } catch (error) {
    if (live()) host.innerHTML = lcPanel("Published rates", '<p role="alert">' + escapeHTML(error.message) + '</p>');
  }
}

async function openClinicalExpected(p, live) {
  const base = chartBase(p) + "/rates";
  let state = await api(base);
  if (!live()) return;
  content.innerHTML = lcHeader(p, "What rates did published studies report?", "simulate") + '<div id="chart-rates"></div>';
  const host = content.querySelector("#chart-rates");
  function render(message = "") {
    const matches = state.protocol && !state.protocol_notice && state.rates.length ? '<h3>Check comparisons against your protocol</h3><ul class="lc-list">' +
      state.rates.map(row => '<li><strong>' + escapeHTML(row.title) + ' · ' + row.events + ' of ' + row.total + '</strong>' +
        chartMatchForm(row, state.matches.find(item => item.id === row.id), state.protocol) + '</li>').join("") + '</ul>' : '';
    const canCollect = state.fingerprint && !state.protocol_notice;
    const action = canCollect && p.journey ? '' : '<a class="primary" href="' + lcHref(p.id, canCollect ? "analyse" : "design") + '">' +
      (canCollect ? 'Open data collection' : 'Open Design') + '</a>';
    const notice = state.protocol_notice ? '<p role="status">' + escapeHTML(state.protocol_notice) + '</p>' :
      !state.protocol ? '<p>Lock a protocol in Design to link a published rate to one of your groups.</p>' : '';
    host.innerHTML = lcPanel("Published outcomes", '<p>Published rates are optional context. Check the group, outcome and follow-up before using one.</p>' +
      '<p role="status" tabindex="-1" data-chart-message>' + escapeHTML(message) + '</p>' + chartRatesView(state) + matches +
      notice + '<div class="chart-actions"><a class="secondary" href="' + lcHref(p.id, "know") + '">Review sources in Know</a>' + action + '</div>');
    if (message) host.querySelector("[data-chart-message]").focus();
  }
  async function save(form, remove) {
    if (form.inert) return;
    const fields = new FormData(form);
    form.inert = true;
    try {
      state = await api(base + "/match", {...Object.fromEntries(fields), checked:fields.has("checked"),
        fingerprint:state.fingerprint, rate_id:form.dataset.rate, remove});
      if (live()) {
        render(remove ? "Match removed." : "Rate linked. Run Analyse again to use the updated comparison.");
        if (p.journey) void refreshLifecycleJourney(p, "simulate", live);
      }
    } catch (error) {
      if (live()) form.querySelector(".form-error").textContent = error.message;
    } finally { form.inert = false; }
  }
  host.addEventListener("submit", event => { event.preventDefault(); save(event.target, false); });
  host.addEventListener("click", event => {
    const remove = event.target.closest("[data-chart-unmatch]");
    if (remove) save(remove.form, true);
  });
  render();
}

function chartCaseField(field, schema) {
  const name = ' name="' + escapeHTML(field.key) + '"' + (field.required ? ' required' : '');
  const help = (field.unit ? field.unit + ' · ' : '') + (field.description || '');
  const choices = field.options || (field.type === "binary" ? [0, 1] : null);
  const input = choices ? '<select' + name + '>' + clinicalOption("", field.required ? "Choose one" : "Leave blank", "") +
    choices.map(value => clinicalOption(value, field.type === "binary" ? (value === 1 ? "Yes" : "No") : schema.group_labels[value])).join("") + '</select>' :
    '<input' + name + ' type="' + ({date:"date", number:"number", integer:"number", record_code:"text"}[field.type] || "text") + '"' +
    (field.type === "number" ? ' step="any"' : '') + (field.min == null ? '' : ' min="' + field.min + '"') +
    (field.max == null ? '' : ' max="' + field.max + '"') + (field.type === "record_code" ? ' maxlength="80" spellcheck="false" autocomplete="off"' : '') + '>';
  return '<label>' + escapeHTML(field.label) + (field.required ? ' <small>Required</small>' : '') +
    '<small class="cd-help">' + escapeHTML(help) + '</small>' + input + '</label>';
}

function chartRunLabel(run) {
  const date = new Date(run.created).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"});
  return (run.data_kind === "synthetic" ? "Synthetic practice" : "Observed chart review") + " · " + date;
}

function chartSavedRuns(p, runs) {
  return runs.length ? lcPanel("Saved analyses", '<ul class="lc-list">' +
    runs.map(run => '<li><a href="' + lcHref(p.id, "analyse/" + encodeURIComponent(run.id)) + '">' +
      escapeHTML(chartRunLabel(run)) + '</a></li>').join("") + '</ul>') : '';
}

const chartEngineHelp = "The browser analysis engine could not start or ran out of memory. Use a current version of Chrome, Edge, Firefox or Safari with WebAssembly and Web Workers enabled. Your records stay in this tab.";

function chartCollection(p, state) {
  const observed = state.observed_allowed;
  return lcPanel("Collect patient records", '<p>Protocol version ' + state.protocol_version + ' · ' +
    escapeHTML(state.schema.outcome) + ' · ' + escapeHTML(state.schema.outcome_window) + '</p>' +
    '<p>hippo never stores patient records. Keep this file on your hospital computer and choose it again to re-run.</p>' +
    '<p><a href="/#data-flow/' + encodeURIComponent(p.id) + '" target="_blank" rel="noopener">Where your data goes (opens in a new tab)</a></p>' +
    '<p><a href="' + lcHref(p.id, "simulate") + '" target="_blank" rel="noopener noreferrer">Review optional published rates (opens in a new tab)</a></p>' +
    chartLinks(p, [["csv", "CSV template"], ["xlsx", "Excel template"], ["codebook", "Codebook"], ["forms", "Google Forms layout"]]) +
    '<fieldset data-chart-controls disabled><legend>Data source</legend>' +
    '<label>Which records will you use?<select name="data_kind" data-chart-kind>' +
    '<option value="">Choose a source</option><option value="synthetic">Synthetic practice records</option>' +
    '<option value="real"' + (observed ? '' : ' disabled') + '>Observed chart records</option></select></label>' +
    (observed ? '' : '<p>To use observed records, lock an approval or waiver with its reference and date in <a href="' +
      lcHref(p.id, "design") + '">Design</a>. Approval also requires the committee name.</p>') +
    '<div data-chart-ethics hidden><p>' + (state.locked.protocol.ethics_status === "waiver" ? 'Waiver granted · ' : 'Approval · ') + escapeHTML([state.locked.protocol.ethics_committee,
      state.locked.protocol.ethics_approval, state.locked.protocol.ethics_date].filter(Boolean).join(" · ")) +
    '</p><label class="chart-check"><input type="checkbox" data-chart-attest> ' + escapeHTML(state.attestation_text) + '</label></div>' +
    '<button type="button" class="secondary" data-chart-demo>Practise with 200 synthetic records</button>' +
    '<fieldset data-chart-entry disabled><legend>Collect in this tab</legend>' +
    '<details open><summary>Import a spreadsheet</summary><form method="dialog" autocomplete="off" data-chart-input="file" class="chart-form">' +
    '<label>CSV or Excel file<input name="file" type="file" accept=".csv,.xlsx" required></label>' +
    '<button type="submit" class="primary">Check file in this tab</button></form></details>' +
    '<details><summary>Enter one record</summary><form method="dialog" autocomplete="off" data-chart-input="record" class="chart-form">' +
    '<div class="lc-fields">' + state.schema.fields.map(field => chartCaseField(field, state.schema)).join("") +
    '</div><button type="submit" class="primary">Add record to this tab</button></form></details></fieldset></fieldset>' +
    '<div data-chart-preview></div>');
}

function chartPreview(review) {
  const issues = review.issues.map(issue => {
    const fix = issue.severity === "error" && issue.field && Number.isInteger(issue.row) ?
      '<form method="dialog" autocomplete="off" data-chart-fix data-row="' + issue.row + '" data-field="' + escapeHTML(issue.field) +
      '"><label>Corrected value for row ' + issue.row + ', ' + escapeHTML(issue.field) +
      '<input name="value" autocomplete="off" spellcheck="false"></label>' +
      '<button class="secondary" type="submit">Apply correction</button></form>' : '';
    return '<li><strong>' + (issue.severity === "error" ? "Fix" : "Check") + ' · Row ' + escapeHTML(issue.row) +
      (issue.field ? ' · ' + escapeHTML(issue.field) : '') + '</strong> ' + escapeHTML(issue.message) + fix + '</li>';
  }).join("");
  return '<section class="chart-preview"><h3 tabindex="-1">Validation results</h3><p>' +
    escapeHTML(review.row_count) + ' records passed validation. ' + escapeHTML(review.error_count) + ' errors and ' +
    escapeHTML(review.warning_count) + ' warnings.</p>' + (review.notices || []).map(notice => '<p>' + escapeHTML(notice) + '</p>').join("") +
    (review.age_90_plus ? '<p>Ages grouped as 90+ · ' + escapeHTML(review.age_90_plus) + '</p>' : '') +
    (issues ? '<ul class="lc-list chart-fixes">' + issues + '</ul>' : '') +
    (review.issue_count > review.issues.length ? '<p>Showing the first ' + review.issues.length + ' issues.</p>' : '') +
    (review.can_save ? '<form method="dialog" data-chart-run>' + (review.warnings_require_ack ?
      '<label class="chart-check"><input name="acknowledge" type="checkbox" required> I reviewed the warnings and confirmed the records are correct.</label>' : '') +
      '<div class="chart-actions"><button type="submit" class="primary">Run the locked analysis</button>' +
      '<button type="button" class="secondary" data-chart-export>Download my de-identified records (CSV)</button></div></form>' :
      '<p>Apply a correction or choose a corrected file and check it again.</p>') + '</section>';
}

function chartResults(p, result, saved = true, canWrite = saved) {
  const groups = chartGroups.map(key => escapeHTML(result.group_labels[key]));
  const comparison = result.comparison;
  const effect = (label, value) => value?.estimate != null || value?.unbounded?.estimate ? '<li class="mono"><strong>' + label + '</strong> ' +
    escapeHTML(value.unbounded?.estimate ? '∞' : chartRatio(value.estimate)) + ' (95% CI ' +
    escapeHTML(chartInterval(value.interval, chartRatio, value.unbounded)) + ')</li>' : '';
  const rates = chartGroups.map((key, i) => {
    const item = result.incidence[key];
    const withheld = item.reason === "not shown (small numbers)" || typeof item.events === "string" || typeof item.total === "string";
    return [groups[i], escapeHTML(item.events) + ' of ' + escapeHTML(item.total),
      withheld && item.rate == null ? "Not shown (small numbers)" : escapeHTML(chartRate(item.rate)),
      withheld && item.interval == null ? "Not shown (small numbers)" : escapeHTML(chartInterval(item.interval, chartRate))];
  });
  function protectedEffect(label, item) {
    const summary = [item.direction, item.p_band].filter(Boolean);
    return '<p><strong>' + escapeHTML(label) + '</strong> · ' +
      escapeHTML(summary.length ? summary.join(" · ") : "Effect details withheld for small numbers") + '</p>';
  }
  const stats = (comparison.test.protected ? protectedEffect("Outcome in " + result.group_labels.exposed + " relative to " +
    result.group_labels.comparison, comparison.test) : comparison.test.method ? '<p>' + escapeHTML(comparison.test.method) + ' · <span class="mono">' + escapeHTML(chartP(comparison.test.p)) + '</span></p>' :
    '<p>' + escapeHTML(comparison.test.reason || comparison.reason) + '</p>') + '<ul class="lc-list">' +
    effect("Risk ratio", comparison.risk_ratio) + effect("Odds ratio", comparison.odds_ratio) + effect("Adjusted odds ratio", comparison.adjusted) + '</ul>' +
    (comparison.adjusted.protected ? protectedEffect("Adjusted odds", comparison.adjusted) :
      comparison.adjusted.reason ? '<p>' + escapeHTML(comparison.adjusted.reason) + '</p>' :
      '<p>Adjusted for ' + escapeHTML(comparison.adjusted.confounders.map(item => item.label).join(', ')) +
      ' · ' + escapeHTML(comparison.adjusted.n) + ' complete records.</p>');
  const t1 = result.table1.map(item => {
    const continuous = item.type !== "binary";
    const show = item.key === "age" ? value => Math.round(value).toLocaleString() : chartNumber;
    const label = escapeHTML(item.label + (item.unit ? ' (' + item.unit + ')' : ''));
    return [label + (continuous ? '<small>median (IQR)</small>' : ''), ...chartGroups.map(key => {
      const v = item.groups[key];
      if (!v.n) return "—";
      if (!continuous) return escapeHTML(v.positive) + ' of ' + escapeHTML(v.n) +
        (v.proportion == null ? ' · Not shown (small numbers)' : ' (' + escapeHTML(chartRate(v.proportion)) + ')');
      if (v.median == null) return 'Not shown (small numbers) · n=' + escapeHTML(v.n);
      return escapeHTML(show(v.median) + ' (' + show(v.q1) + ' to ' + show(v.q3) + ')') + ' · n=' + escapeHTML(v.n) +
        (v.age_90_plus ? ' · ' + escapeHTML(v.age_90_plus) + ' aged 90+' : '');
    })];
  });
  const hasMissing = result.missingness.some(item => chartGroups.some(key => item.groups[key].missing !== 0));
  const missing = hasMissing ? '<p>' + escapeHTML(result.missing_data_plan) + '</p>' +
    chartTable(["Field", ...chartGroups.map(key => result.group_labels[key])],
      result.missingness.map(item => [escapeHTML(item.label), ...chartGroups.map(key => {
        const value = item.groups[key]; return escapeHTML(value.missing) + ' of ' + escapeHTML(value.total);
      })]), [1, 2]) + '<p>' + escapeHTML(result.flow.reason) + '</p>' : '<p>No missing values in any field</p>';
  const pairs = result.paired.map(item => [escapeHTML(item.followup_label + ' vs ' + item.baseline_label), escapeHTML(result.group_labels[item.group]),
    escapeHTML(item.n), escapeHTML(item.protected ? item.direction || "Withheld" : chartNumber(item.estimate)),
    escapeHTML(item.protected ? item.p_band || "Withheld" : chartP(item.p_adjusted) || item.reason)]);
  const protectedCurves = chartGroups.filter(group => result.survival?.groups[group]?.protected);
  const privateEffects = comparison.test.protected || comparison.adjusted.protected ||
    result.paired.some(item => item.protected) || protectedCurves.length > 0;
  const later = chartGroups.flatMap((group, i) => {
    const interval = result.survival?.groups[group].later_followup;
    return interval ? [[groups[i], ...["from_day", "at_risk", "events", "censored"].map(key => escapeHTML(interval[key]))]] : [];
  });
  const figures = (saved ? result.figures || [] : []).map(item => {
    const base = chartBase(p) + '/figure/' + result.id + '/' + item.id + '/';
    return '<figure><h3>' + escapeHTML(item.title) + '</h3><img loading="lazy" src="' + base +'svg?preview=1" alt="' +
      escapeHTML(result.data_label + ' · ' + item.title) + '"><figcaption class="chart-actions">' +
      ["svg","png","pdf","legend"].map(ext => '<a href="' + base + ext + '">' + (ext === "legend" ? 'Legend' : ext.toUpperCase()) + '</a>').join("") + '</figcaption></figure>';
  }).join("");
  const sources = result.literature.records.map(row => {
    const citation = row.url ? '<a target="_blank" rel="noopener noreferrer" href="' + escapeHTML(row.url) + '">' +
      escapeHTML(row.title) + '</a>' : escapeHTML(row.title);
    const context = [row.population, row.outcome, row.window, ...(row.caveats || [])].filter(Boolean);
    return [citation + (context.length ? '<details class="lc-disclosure"><summary>Population and outcome context</summary>' +
      context.map(line => '<p>' + escapeHTML(line) + '</p>').join("") + '</details>' : ''), escapeHTML(result.group_labels[row.group]),
      row.events + ' of ' + row.total, escapeHTML(chartRate(row.rate)), escapeHTML(row.relationship)];
  });
  return lcPanel("Patient outcomes", '<p class="chart-stamp"' + (canWrite && result.id ? ' data-agent-analysis="' + escapeHTML(result.id) + '"' : '') + ' data-kind="' + result.data_kind + '">' + escapeHTML(result.data_label) + '</p>' +
    '<p><strong>' + escapeHTML(result.outcome) + '</strong> · ' + escapeHTML(result.outcome_window) + '</p>' +
    (result.suppression_notice ? '<p>' + escapeHTML(result.suppression_notice) + '</p>' : '') +
    (saved && result.flow.submitted === 'not reported' ?
      '<p>All estimates in this package are withheld. Reopen the original file in Analyse to calculate a new protected summary.</p>' : '') +
    (result.incidence_notice ? '<p>' + escapeHTML(result.incidence_notice) + '</p>' : '') +
    chartTable(["Group", "Event count", "Observed event proportion", "95% Wilson CI"], rates, [1, 2, 3]) +
    '<p>Interpret group proportions in light of follow-up. Use the event-free curve when follow-up varies and time-to-event was planned.</p>' + stats +
    (canWrite ? '<p><a class="primary" href="' + lcHref(p.id, "write/" + result.id) + '"' +
      (privateEffects && result.data_kind === "real" ? ' target="_blank" rel="noopener noreferrer">Open Write in a new tab' :
        '>' + (result.data_kind === "synthetic" ? 'Open practice manuscript' : 'Open Write')) + '</a></p>' : '')) +
    lcPanel("Table 1 · Patient characteristics", chartTable(["Characteristic", ...chartGroups.map(key => result.group_labels[key])], t1, [1, 2])) +
    lcPanel("Compare with published rates", '<p>' + escapeHTML(result.literature.sentence) + '</p>' +
      chartTable(["Publication", "Matched group", "Count", "Published rate", "Agreement"], sources, [2, 3]) +
      '<ul class="lc-list">' + result.literature.caveats.map(line => '<li>' + escapeHTML(line) + '</li>').join("") + '</ul>' +
      '<a href="' + lcHref(p.id, "simulate") + '">Check or link published rates</a>') +
    (pairs.length ? lcPanel("Paired measurements", chartTable(["Measure", "Group", "Pairs", "Change", "Holm-adjusted p"], pairs, [2, 3, 4])) : '') +
    (result.survival ? lcPanel("Time to event", '<p>' + escapeHTML(result.survival.caveat) + '</p>' +
      (protectedCurves.length ? '<p>Event-free probability is withheld for ' +
        protectedCurves.map(group => escapeHTML(result.group_labels[group])).join(" and ") + '.</p>' : '') +
      chartTable(["Group", "From day", "At risk", "Later events", "Later censoring"], later, [1, 2, 3, 4])) : '') +
    lcPanel("Missing data", missing) +
    (figures ? lcPanel("Figures", '<div class="chart-figures">' + figures + '</div>') : '') +
    '<details class="panel lc-panel chart-exact"><summary>Show statistics</summary><p>' + result.caveats.map(escapeHTML).join(' ') +
    '</p>' + (saved ? '<a class="secondary" href="' + chartBase(p) + '/result/' + result.id + '/statistics">Download statistics</a>' : '') +
    '<pre>' + escapeHTML(JSON.stringify(result, null, 2)) + '</pre></details>';
}

function chartLocalFigures(figures, urls) {
  const titles = {flow:"Participant flow", incidence:"Event proportions", effects:"Effects and 95% intervals",
    boxes:"Paired measurements", survival:"Event-free probability in grouped intervals"};
  const images = [];
  for (const [id, title] of Object.entries(titles)) {
    if (!figures[id]) continue;
    const url = URL.createObjectURL(new Blob([figures[id]], {type:"image/svg+xml"}));
    urls.push(url);
    images.push('<figure><figcaption>' + title + '</figcaption><img src="' + escapeHTML(url) + '" alt="' + title + '"></figure>');
  }
  return images.length ? lcPanel("Figures to save", '<div class="chart-figures" data-chart-local-figures>' + images.join("") + '</div>') : '';
}

function chartWorker(onFailure) {
  if (typeof Worker !== "function" || typeof WebAssembly === "undefined") throw new Error(chartEngineHelp);
  const worker = new Worker("/clinical-worker.js");
  const pending = new Map();
  let next = 0;
  function terminate() {
    worker.terminate();
    for (const request of pending.values()) request.reject(new Error("The records in this tab were cleared."));
    pending.clear();
  }
  function failed(event) {
    event.preventDefault?.();
    terminate();
    onFailure();
  }
  worker.onerror = worker.onmessageerror = failed;
  worker.onmessage = ({data}) => {
    if (data.fatal) { terminate(); onFailure(); return; }
    const request = pending.get(data.id);
    if (!request) return;
    pending.delete(data.id);
    if (data.error) request.reject(new Error(data.error));
    else request.resolve(data.result);
  };
  return {terminate, call(action, fields = {}, transfer = []) {
    const id = ++next;
    return new Promise((resolve, reject) => {
      pending.set(id, {resolve, reject});
      try { worker.postMessage({id, action, ...fields}, transfer); }
      catch (error) { pending.delete(id); reject(error); }
    });
  }};
}

function chartDatasetMatch(fingerprint, runs) {
  if (!runs.length || !fingerprint) return "";
  if (runs.some(run => run.dataset_fingerprint === fingerprint)) return "Same dataset as your saved analysis.";
  const date = new Date(runs[0].created).toLocaleDateString(undefined, {day:"numeric", month:"short", year:"numeric"});
  return "This file differs from the one you analysed on " + date + ".";
}

function chartDownload(data) {
  const url = URL.createObjectURL(new Blob([data], {type:"text/csv;charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "de-identified-records.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

let closeChartSession = null;

async function openClinicalAnalyse(p, live, selectedRun) {
  closeChartSession?.();
  const base = chartBase(p);
  const latest = p.clinical_design?.versions?.at(-1);
  const earlier = latest && selectedRun && p.clinical_runs?.find(run => run.id === selectedRun && run.fingerprint !== latest.fingerprint);
  if (earlier) {
    const saved = await api(base + "/result/" + encodeURIComponent(selectedRun));
    if (live()) content.innerHTML = lcHeader(p, "Earlier chart-review analysis", "analyse") +
      lcPanel("Saved analysis", '<p>This analysis used an earlier locked protocol.</p>' +
        '<a class="secondary" href="' + lcHref(p.id, "analyse") + '">Open the current analysis</a>') +
      chartResults(p, saved, true, false);
    return;
  }
  const state = await api(base);
  if (!live()) return;
  if (!state.available) {
    content.innerHTML = lcHeader(p, "Collect and analyse chart records", "analyse") + lcPanel("Data collection",
      '<p>' + escapeHTML(state.reason) + '</p><a class="primary" href="' + lcHref(p.id, "design") + '">Open Design</a>') +
      chartSavedRuns(p, state.runs);
    if (state.runs.some(run => run.id === selectedRun)) {
      const saved = await api(base + "/result/" + encodeURIComponent(selectedRun));
      if (live()) content.insertAdjacentHTML("beforeend", chartResults(p, saved, true, false));
    }
    return;
  }
  content.innerHTML = lcHeader(p, "Collect and analyse chart records", "analyse") +
    '<div class="chart-engine"><p role="status" data-chart-status tabindex="-1"></p>' +
    '<button type="button" class="secondary" data-chart-restart hidden>Prepare the engine again</button>' +
    '<button type="button" class="secondary" data-chart-forget>Forget the records in this tab</button></div>' +
    '<div data-chart-collection>' + chartCollection(p, state) + '</div><div data-chart-results></div><div data-chart-saved></div>';
  const collection = content.querySelector("[data-chart-collection]");
  const preview = collection.querySelector("[data-chart-preview]");
  const controls = collection.querySelector("[data-chart-controls]");
  const entry = controls.querySelector("[data-chart-entry]");
  const kind = controls.querySelector("[data-chart-kind]");
  const attest = controls.querySelector("[data-chart-attest]");
  const ethics = controls.querySelector("[data-chart-ethics]");
  const forget = content.querySelector("[data-chart-forget]");
  const restart = content.querySelector("[data-chart-restart]");
  const results = content.querySelector("[data-chart-results]");
  const savedList = content.querySelector("[data-chart-saved]");
  const status = content.querySelector("[data-chart-status]");
  let engine = null, proposal = null, ready = false, busy = false, hasInput = false, epoch = 0;
  const figureURLs = [];
  const listeners = new AbortController();
  function permitted() {
    return kind.value === "synthetic" || (kind.value === "real" && state.observed_allowed && attest.checked);
  }
  function sync() {
    controls.disabled = !ready || busy;
    ethics.hidden = kind.value !== "real";
    entry.disabled = !permitted();
    preview.inert = busy;
    results.querySelectorAll("[data-chart-save]").forEach(button => { button.disabled = busy || !permitted(); });
    forget.disabled = !engine;
  }
  function clearResults() {
    proposal = null;
    results.replaceChildren();
    for (const url of figureURLs.splice(0)) URL.revokeObjectURL(url);
  }
  function forgetRows(message) {
    epoch++;
    ready = busy = hasInput = false;
    engine?.terminate();
    engine = null;
    for (const form of collection.querySelectorAll("form")) form.reset();
    kind.value = "";
    attest.checked = false;
    preview.replaceChildren();
    clearResults();
    restart.hidden = false;
    status.textContent = message;
    sync();
  }
  function leave() {
    forgetRows("");
    listeners.abort();
    closeChartSession = null;
  }
  closeChartSession = leave;
  window.addEventListener("hashchange", leave, {once:true, signal:listeners.signal});
  window.addEventListener("pagehide", leave, {once:true, signal:listeners.signal});

  async function start() {
    const current = ++epoch;
    restart.hidden = true;
    status.textContent = "Preparing the analysis engine in your browser (first time takes ~15 s)";
    try {
      engine = chartWorker(() => {
        if (live() && current === epoch) forgetRows(chartEngineHelp);
      });
      sync();
      await engine.call("init", {locked:state.locked, salt:state.salt, min_cell:state.min_cell, literature:state.literature || []});
      if (live() && current === epoch) {
        ready = true;
        status.textContent = "The analysis engine is ready in this tab.";
        sync();
      }
    } catch {
      if (live() && current === epoch) forgetRows(chartEngineHelp);
    }
  }
  function showRuns() {
    savedList.innerHTML = chartSavedRuns(p, state.runs);
  }
  function showCheck(review) {
    hasInput = true;
    clearResults();
    preview.innerHTML = chartPreview(review);
    preview.querySelector("h3").focus();
    status.textContent = "";
  }
  async function work(message, callback) {
    if (!ready || busy || !live()) return;
    busy = true;
    const current = epoch;
    const active = () => live() && current === epoch;
    sync();
    status.textContent = message;
    try { await callback(active); }
    catch (error) {
      if (active()) { status.textContent = error.message; status.focus(); }
    } finally {
      if (active()) { busy = false; sync(); }
    }
  }
  async function changeSource() {
    const nextKind = kind.value;
    if (hasInput) {
      forgetRows("");
      kind.value = nextKind;
      await start();
    }
    attest.checked = false;
    sync();
  }
  kind.addEventListener("change", changeSource);
  collection.addEventListener("input", event => {
    const form = event.target.closest("[data-chart-input], [data-chart-fix]");
    if (!form) return;
    hasInput = true;
    clearResults();
    if (form.dataset.chartInput) preview.replaceChildren();
  });
  attest.addEventListener("change", () => {
    if (!attest.checked && hasInput) {
      forgetRows("Your attestation was withdrawn. The records in this tab have been cleared.");
    }
    sync();
  });
  forget.addEventListener("click", () => {
    forgetRows("The records and exact results in this tab have been cleared.");
    status.focus();
  });
  restart.addEventListener("click", start);
  collection.addEventListener("click", async event => {
    if (event.target.closest("[data-chart-demo]")) {
      if (kind.value !== "synthetic") {
        kind.value = "synthetic";
        await changeSource();
      }
      await work("Generating synthetic practice records in this tab…", async active => {
        clearResults();
        preview.replaceChildren();
        for (const form of entry.querySelectorAll("form")) form.reset();
        const review = await engine.call("demo");
        if (active()) showCheck(review);
      });
    }
    if (event.target.closest("[data-chart-export]")) {
      const form = event.target.closest("form");
      if (!permitted() || !form.reportValidity()) return;
      await work("Preparing your de-identified CSV…", async active => {
        const data = await engine.call("csv", {acknowledge_warnings:!!form.elements.acknowledge?.checked});
        if (active()) { chartDownload(data); status.textContent = "Your de-identified CSV is ready to download."; }
      });
    }
  });
  collection.addEventListener("submit", async event => {
    event.preventDefault();
    if (!permitted()) return;
    const form = event.target;
    if (form.matches("[data-chart-run]")) {
      await work("Running the locked analysis in your browser…", async active => {
        clearResults();
        const run = await engine.call("run", {attested:attest.checked, acknowledge_warnings:!!form.elements.acknowledge?.checked});
        if (!active()) return;
        proposal = run.package;
        const match = chartDatasetMatch(proposal.dataset_fingerprint, state.runs);
        results.innerHTML = '<section class="panel lc-panel chart-save"><h2 tabindex="-1">Results to save</h2>' +
          '<p>Counts below ' + escapeHTML(state.min_cell) + ' and related cells are suppressed before saving. Review the figures and tables below.</p>' +
          (match ? '<p>' + escapeHTML(match) + '</p>' : '') +
          '<button type="button" class="primary" data-chart-save>Save aggregate results</button></section>' +
          chartResults(p, run.safe, false) +
          chartLocalFigures(proposal.figures, figureURLs) +
          '<details class="panel lc-panel" data-chart-exact><summary>Exact results in this tab</summary>' +
          '<p>Visible only to you in this tab. Not saved.</p>' + chartResults(p, run.exact, false) + '</details>';
        results.querySelector("h2").focus();
        status.textContent = "Analysis complete. Review the results before saving.";
      });
      return;
    }
    const fix = form.matches("[data-chart-fix]");
    await work("Checking records in this tab…", async active => {
      clearResults();
      hasInput = true;
      if (!fix) preview.replaceChildren();
      const context = {data_kind:kind.value, attested:attest.checked};
      let review;
      if (fix) {
        review = await engine.call("fix", {row:Number(form.dataset.row), field:form.dataset.field, value:form.elements.value.value});
      } else if (form.dataset.chartInput === "file") {
        const file = form.elements.file.files[0];
        if (!file || !file.size || file.size > 8 * 1024 * 1024 || !/\.(csv|xlsx)$/i.test(file.name)) {
          throw new Error("Choose a CSV or Excel file up to 8 MB.");
        }
        const buffer = await file.arrayBuffer();
        if (!active()) return;
        review = await engine.call("file", {...context, format:file.name.toLowerCase().endsWith(".xlsx") ? "xlsx" : "csv", buffer}, [buffer]);
      } else if (form.dataset.chartInput === "record") {
        const record = Object.fromEntries(state.schema.fields.map(field => [field.key, form.elements.namedItem(field.key).value]));
        review = await engine.call("record", {...context, record});
      } else { return; }
      if (active()) {
        form.reset();
        showCheck(review);
      }
    });
  });
  results.addEventListener("click", event => {
    if (!event.target.closest("[data-chart-save]") || !proposal || !permitted()) return;
    work("Saving the protected aggregate results…", async active => {
      const saved = await api(base + "/results", {package:proposal, attested:kind.value === "real" && attest.checked});
      void globalThis.evoStageTrigger?.(p.id, "analyse", "analysis_saved", saved.id);
      if (!active()) return;
      proposal = null;
      state.runs = [saved, ...state.runs.filter(run => run.id !== saved.id)];
      showRuns();
      const exact = results.querySelector("[data-chart-exact]");
      clearResults();
      results.innerHTML = '<h2 tabindex="-1">Saved results</h2>' + chartResults(p, saved);
      if (exact) results.append(exact);
      if (saved.data_kind === "real") stampStageDone("analyse");
      if (p.journey) void refreshLifecycleJourney(p, "analyse", live);
      status.textContent = "Aggregate results saved. You can open Write or forget the records in this tab.";
      results.querySelector("h2").focus();
    });
  });
  showRuns();
  start();
  if (selectedRun || state.runs.length) {
    const current = epoch;
    const saved = await api(base + "/result/" + encodeURIComponent(selectedRun || state.runs[0].id));
    if (live() && current === epoch && !hasInput) results.innerHTML = '<h2>Saved results</h2>' + chartResults(p, saved);
  }
}
