"use strict";

const chartGroups = ["exposed", "comparison"];

function chartBase(p) { return lcPath(p.id, "/clinical"); }

function chartLinks(p, links) {
  return '<div class="chart-actions">' + links.map(([path, label]) =>
    '<a class="secondary" href="' + chartBase(p) + '/template/' + path + '">' + label + '</a>').join("") + '</div>';
}

function clinicalPreparation(p, locked) {
  return lcPanel("Prepare your chart review", '<p>Protocol version ' + locked.version + ' defines the form and analysis.</p>' +
    '<div class="chart-actions"><a class="primary" href="' + lcHref(p.id, "analyse") + '">Open data collection</a>' +
    '<a class="secondary" href="' + lcHref(p.id, "simulate") + '">Expected results</a></div>' +
    '<details class="lc-disclosure"><summary>Protocol, chart pull and ethics</summary>' +
    chartLinks(p, [["protocol", "Locked protocol"], ["chart-pull", "Chart-pull checklist"], ["ethics", "Ethics draft"]]) + '</details>');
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

function chartTable(headers, rows) {
  if (!rows.length) return "";
  return '<div class="chart-table"><table role="table"><thead role="rowgroup"><tr role="row">' +
    headers.map(text => '<th role="columnheader" scope="col">' + escapeHTML(text) + '</th>').join("") + '</tr></thead><tbody role="rowgroup">' +
    rows.map(([label, ...cells]) => '<tr role="row"><th role="rowheader" scope="row">' + label + '</th>' +
      cells.map((cell, index) => '<td role="cell"><span class="chart-cell-label" aria-hidden="true">' + escapeHTML(headers[index + 1]) +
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
      '<small>' + escapeHTML(row.pmid ? 'PMID ' + row.pmid : row.nct_id) + ' · ' + escapeHTML(row.by) + '</small>' +
      '<details class="lc-disclosure"><summary>Reported count</summary><p>' + escapeHTML(row.passage) + '</p></details>';
    const label = match?.verified_match ? 'Checked for ' + chartProtocolGroup(state.protocol, match.group) :
      match ? "Used for sample-size planning" : "Group and outcome need checking";
    return [source, row.events + ' of ' + row.total + '<br><strong>' + escapeHTML(chartRate(row.rate)) + '</strong>', escapeHTML(label)];
  });
  return rows.length ? chartTable(["Publication", "Count and group size", "How it fits"], rows) :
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
    const matches = state.protocol && state.rates.length ? '<h3>Check comparisons against your protocol</h3><ul class="lc-list">' +
      state.rates.map(row => '<li><strong>' + escapeHTML(row.title) + ' · ' + row.events + ' of ' + row.total + '</strong>' +
        chartMatchForm(row, state.matches.find(item => item.id === row.id), state.protocol) + '</li>').join("") + '</ul>' : '';
    host.innerHTML = lcPanel("Published outcomes", '<p>Use the counts as context for your study. Verify that each rate reflects a comparable group, outcome and follow-up.</p>' +
      '<p role="status" tabindex="-1" data-chart-message>' + escapeHTML(message) + '</p>' + chartRatesView(state) + matches +
      '<div class="chart-actions"><a class="secondary" href="' + lcHref(p.id, "know") + '">Review sources in Know</a>' +
      '<a class="primary" href="' + lcHref(p.id, state.fingerprint ? "analyse" : "design") + '">' +
      (state.fingerprint ? 'Open data collection' : 'Open Design') + '</a></div>');
    if (message) host.querySelector("[data-chart-message]").focus();
  }
  async function save(form, remove) {
    if (form.inert) return;
    const fields = new FormData(form);
    form.inert = true;
    try {
      state = await api(base + "/match", {...Object.fromEntries(fields), checked:fields.has("checked"),
        fingerprint:state.fingerprint, rate_id:form.dataset.rate, remove});
      if (live()) render(remove ? "Match removed." : "Rate linked. Run Analyse again to use the updated comparison.");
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
  const input = field.options ? '<select' + name + '>' + clinicalOption("", field.required ? "Choose one" : "Leave blank", "") +
    field.options.map(value => clinicalOption(value, field.type === "binary" ? (value === 1 ? "Yes" : "No") : schema.group_labels[value])).join("") + '</select>' :
    '<input' + name + ' type="' + ({date:"date", number:"number", integer:"number", record_code:"text"}[field.type] || "text") + '"' +
    (field.type === "number" ? ' step="any"' : '') + (field.min == null ? '' : ' min="' + field.min + '"') +
    (field.max == null ? '' : ' max="' + field.max + '"') + (field.type === "record_code" ? ' maxlength="80" autocomplete="off"' : '') + '>';
  return '<label>' + escapeHTML(field.label) + (field.required ? ' <small>Required</small>' : '') +
    '<small class="cd-help">' + escapeHTML(help) + '</small>' + input + '</label>';
}

function chartDatasetName(data) {
  const stamp = data.data_kind === "synthetic" ? "SYNTHETIC" : "Observed";
  const created = new Date(data.created).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"});
  const source = data.filename || ({file:"Imported chart file", form:"Case form entry", demo:"Generated practice records"}[data.source] || "Chart records");
  const count = Number.isInteger(data.row_count) ? data.row_count + (data.row_count === 1 ? " row" : " rows") : "Row count unavailable";
  return [source, count, created, stamp].join(" · ");
}

function chartKind() {
  return '<label>Record type<select name="data_kind" required>' + clinicalOption("", "Choose the source of the records", "") +
    clinicalOption("real", "Observed chart records") + clinicalOption("synthetic", "SYNTHETIC demonstration") + '</select></label>';
}

function chartParent() {
  return '<label>Save into<select name="append_to"><option value="">Start a new dataset</option></select></label>';
}

function chartCollection(p, state) {
  return lcPanel("Collect patient records", '<p>Protocol version ' + state.protocol_version + ' · ' + escapeHTML(state.schema.outcome) + ' · ' +
    escapeHTML(state.schema.outcome_window) + '</p><p>Use synthetic practice records in this development workspace. This version checks records on the server. It keeps the fields in the locked form, stores days from index, and groups ages 90 and over.</p>' +
    chartLinks(p, [["csv", "CSV template"], ["xlsx", "Excel template"], ["codebook", "Codebook"], ["forms", "Google Forms layout"]]) +
    '<details class="lc-disclosure" open><summary>Import a spreadsheet</summary><form data-chart-input="file" class="chart-form">' +
    '<div class="lc-fields">' + chartKind() + chartParent() + '<label>CSV or Excel file<input name="file" type="file" accept=".csv,.xlsx" required></label>' +
    '<label>Saved filename <small class="cd-help">Optional study-level filename for the saved list. Omit patient identifiers.</small>' +
    '<input name="display_filename" maxlength="160" placeholder="chart-pull.csv" autocomplete="off"></label></div>' +
    '<button type="submit" class="primary">Check file before saving</button></form></details>' +
    '<details class="lc-disclosure"><summary>Enter one record</summary><form data-chart-input="record" class="chart-form" autocomplete="off">' +
    '<div class="lc-fields">' + chartKind() + chartParent() + state.schema.fields.map(field => chartCaseField(field, state.schema)).join("") +
    '</div><button type="submit" class="primary">Check record before saving</button></form></details>' +
    '<details class="lc-disclosure"><summary>Practise with 200 synthetic records</summary><p>Try import and analysis with generated demonstration records.</p>' +
    '<button type="button" class="secondary" data-chart-demo>Prepare synthetic records</button></details>' +
    '<div data-chart-preview></div>');
}

function chartPreview(review) {
  const issues = review.issues.map(issue => '<li><strong>' + (issue.severity === "error" ? "Fix" : "Check") + ' · Row ' + escapeHTML(issue.row) +
    ' · ' + escapeHTML(issue.field) + '</strong> ' + escapeHTML(issue.message) + '</li>').join("");
  return '<section class="chart-preview" aria-labelledby="chart-preview-title"><h3 id="chart-preview-title" tabindex="-1">' +
    (review.stamp ? escapeHTML(review.stamp) + ' · ' : '') + 'Validation results</h3><p>' + review.row_count + ' rows passed validation. ' +
    review.error_count + ' errors and ' + review.warning_count + ' warnings.</p>' +
    review.notices.map(notice => '<p>' + escapeHTML(notice) + '</p>').join("") +
    (review.age_90_plus ? '<p>Ages grouped as 90+ · ' + review.age_90_plus + '</p>' : '') +
    (issues ? '<ul class="lc-list chart-fixes">' + issues + '</ul>' : '') +
    (review.issue_count > review.issues.length ? '<p>Showing the first ' + review.issues.length + ' issues.</p>' : '') +
    (review.can_save ? '<form data-chart-confirm>' + (review.warnings_require_ack ?
      '<label class="chart-check"><input name="acknowledge_warnings" type="checkbox" required> I reviewed the warnings and confirmed the records are correct.</label>' : '') +
      '<button type="submit" class="primary">Save de-identified records</button></form>' : '<p>Fix these issues, then check the corrected records again.</p>') + '</section>';
}

function chartResults(p, result) {
  const groups = chartGroups.map(key => escapeHTML(result.group_labels[key]));
  const comparison = result.comparison;
  const effect = (label, value) => value?.estimate != null || value?.unbounded?.estimate ? '<li><strong>' + label + '</strong> ' +
    escapeHTML(value.unbounded?.estimate ? '∞' : chartRatio(value.estimate)) + ' (95% CI ' +
    escapeHTML(chartInterval(value.interval, chartRatio, value.unbounded)) + ')</li>' : '';
  const rates = chartGroups.map((key, i) => {
    const item = result.incidence[key];
    return [groups[i], item.events + ' of ' + item.total, escapeHTML(chartRate(item.rate)), escapeHTML(chartInterval(item.interval, chartRate))];
  });
  const stats = (comparison.test.method ? '<p>' + escapeHTML(comparison.test.method) + ' · ' + escapeHTML(chartP(comparison.test.p)) + '</p>' :
    '<p>' + escapeHTML(comparison.test.reason || comparison.reason) + '</p>') + '<ul class="lc-list">' +
    effect("Risk ratio", comparison.risk_ratio) + effect("Odds ratio", comparison.odds_ratio) + effect("Adjusted odds ratio", comparison.adjusted) + '</ul>' +
    (comparison.adjusted.reason ? '<p>' + escapeHTML(comparison.adjusted.reason) + '</p>' :
      '<p>Adjusted for ' + escapeHTML(comparison.adjusted.confounders.map(item => item.label).join(', ')) +
      ' · ' + comparison.adjusted.n + ' complete records.</p>');
  const t1 = result.table1.map(item => {
    const continuous = item.type !== "binary";
    const show = item.key === "age" ? value => Math.round(value).toLocaleString() : chartNumber;
    const label = escapeHTML(item.label + (item.unit ? ' (' + item.unit + ')' : ''));
    return [label + (continuous ? '<small>median (IQR)</small>' : ''), ...chartGroups.map(key => {
      const v = item.groups[key];
      if (!v.n) return "—";
      if (!continuous) return v.positive + ' of ' + v.n + ' (' + escapeHTML(chartRate(v.proportion)) + ')';
      return escapeHTML(show(v.median) + ' (' + show(v.q1) + ' to ' + show(v.q3) + ')') + ' · n=' + v.n +
        (v.age_90_plus ? ' · ' + v.age_90_plus + ' aged 90+' : '');
    })];
  });
  const hasMissing = result.missingness.some(item => chartGroups.some(key => item.groups[key].missing > 0));
  const missing = hasMissing ? '<p>' + escapeHTML(result.missing_data_plan) + '</p>' +
    chartTable(["Field", ...chartGroups.map(key => result.group_labels[key])],
      result.missingness.map(item => [escapeHTML(item.label), ...chartGroups.map(key => {
        const value = item.groups[key]; return value.missing + ' of ' + value.total;
      })])) + '<p>' + escapeHTML(result.flow.reason) + '</p>' : '<p>No missing values in any field</p>';
  const pairs = result.paired.map(item => [escapeHTML(item.followup_label + ' vs ' + item.baseline_label), escapeHTML(result.group_labels[item.group]),
    String(item.n), escapeHTML(chartNumber(item.estimate)), escapeHTML(chartP(item.p_adjusted) || item.reason)]);
  const figures = result.figures.map(item => {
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
  return lcPanel("Patient outcomes", '<p class="chart-stamp" data-kind="' + result.data_kind + '">' + escapeHTML(result.data_label) + '</p>' +
    '<p><strong>' + escapeHTML(result.outcome) + '</strong> · ' + escapeHTML(result.outcome_window) + '</p>' +
    (result.incidence_notice ? '<p>' + escapeHTML(result.incidence_notice) + '</p>' : '') +
    chartTable(["Group", "Event count", "Observed event proportion", "95% Wilson CI"], rates) +
    '<p>Interpret group proportions in light of follow-up. Use the event-free curve when follow-up varies and time-to-event was planned.</p>' + stats +
    '<p><a class="primary" href="' + lcHref(p.id, "write/" + result.id) + '">' + (result.data_kind === "synthetic" ? 'Open practice manuscript' : 'Open Write') + '</a></p>') +
    lcPanel("Table 1 · Patient characteristics", chartTable(["Characteristic", ...chartGroups.map(key => result.group_labels[key])], t1)) +
    lcPanel("Compare with published rates", '<p>' + escapeHTML(result.literature.sentence) + '</p>' +
      chartTable(["Publication", "Matched group", "Count", "Published rate", "Agreement"], sources) +
      '<ul class="lc-list">' + result.literature.caveats.map(line => '<li>' + escapeHTML(line) + '</li>').join("") + '</ul>' +
      '<a href="' + lcHref(p.id, "simulate") + '">Check or link published rates</a>') +
    (pairs.length ? lcPanel("Paired measurements", chartTable(["Measure", "Group", "Pairs", "Change", "Holm-adjusted p"], pairs)) : '') +
    lcPanel("Missing data", missing) +
    lcPanel("Figures", '<div class="chart-figures">' + figures + '</div>') +
    '<details class="panel lc-panel chart-exact"><summary>Show statistics</summary><p>' + result.caveats.map(escapeHTML).join(' ') +
    '</p><a class="secondary" href="' + chartBase(p) + '/result/' + result.id + '/statistics">Download statistics</a>' +
    '<pre>' + escapeHTML(JSON.stringify(result, null, 2)) + '</pre></details>';
}

async function openClinicalAnalyse(p, live, selectedRun) {
  const base = chartBase(p);
  let state = await api(base);
  if (!live()) return;
  if (!state.available) {
    const locked = p.clinical_design?.versions?.at(-1);
    content.innerHTML = lcHeader(p, "Collect and analyse chart records", "analyse") + lcPanel("Data collection", '<p>' +
      escapeHTML(state.reason) + '</p>' + (state.practice_tour ? '<a class="primary" href="#tour">Open the practice tour</a> ' : '') +
      '<a class="secondary" href="' + lcHref(p.id, locked ? "project" : "design") + '">' + (locked ? 'Return to project' : 'Open Design') + '</a>');
    return;
  }
  content.innerHTML = lcHeader(p, "Collect and analyse chart records", "analyse") + '<p role="status" data-chart-status tabindex="-1"></p>' +
    '<div data-chart-collection>' + chartCollection(p, state) + '</div><div data-chart-datasets></div><div data-chart-results></div>';
  const host = content.querySelector("[data-chart-collection]");
  const datasets = content.querySelector("[data-chart-datasets]");
  const resultHost = content.querySelector("[data-chart-results]");
  const status = content.querySelector("[data-chart-status]");
  const previewHost = host.querySelector("[data-chart-preview]");
  let input, checked, busy = false, inputRevision = 0;
  function refresh() {
    const current = state.datasets.filter(item => item.current);
    datasets.innerHTML = lcPanel("Run the locked analysis", current.length ? '<form data-chart-run>' +
      '<label>Saved dataset<select name="dataset_id">' + current.map(item => clinicalOption(item.id, chartDatasetName(item))).join("") + '</select></label>' +
      '<button type="submit" class="primary">Run analysis</button></form>' : '<p>Validate and save a dataset to run the analysis.</p>') +
      (state.runs.length ? '<details class="panel chart-saved"><summary>Saved analyses</summary><ul class="lc-list">' +
        state.runs.map(run => '<li><a href="' + lcHref(p.id, 'analyse/' + run.id) + '">' +
          escapeHTML(chartDatasetName(run)) + '</a></li>').join("") + '</ul></details>' : '');
    for (const form of host.querySelectorAll("[data-chart-input]")) {
      const select = form.elements.append_to;
      const choice = select.value;
      const parents = current.filter(item => item.data_kind === form.elements.data_kind.value);
      select.innerHTML = clinicalOption("", "Start a new dataset", "") + parents.map(item => clinicalOption(item.id, chartDatasetName(item), choice)).join("");
    }
  }
  function showResult(result) {
    resultHost.innerHTML = chartResults(p, result);
    const headline = content.querySelector("h1");
    headline.textContent = result.data_kind === "synthetic" ? "Synthetic chart-review results" : "Results from your chart review";
  }
  async function work(control, message, callback) {
    if (busy || !live()) return;
    busy = true;
    control.disabled = true;
    status.textContent = message;
    try { await callback(); }
    catch (error) { if (live()) { status.textContent = error.message; status.focus(); } }
    finally { control.disabled = false; busy = false; }
  }
  async function check(payload, revision = inputRevision) {
    checked = input = null;
    previewHost.replaceChildren();
    const preview = await api(base + "/preview", payload);
    if (!live()) return;
    if (revision !== inputRevision) {
      status.textContent = "Check the edited input again before saving.";
      return;
    }
    input = payload;
    checked = preview;
    status.textContent = "";
    previewHost.innerHTML = chartPreview(preview);
    previewHost.querySelector("h3").focus();
  }
  host.addEventListener("change", event => { if (event.target.name === "data_kind") refresh(); });
  host.addEventListener("input", event => {
    if (event.target.closest("[data-chart-input]")) {
      inputRevision++;
      if (!checked) return;
      checked = input = null;
      previewHost.replaceChildren();
      status.textContent = "Check the edited input again before saving.";
    }
  });
  host.addEventListener("click", event => {
    const button = event.target.closest("[data-chart-demo]");
    if (button) work(button, "Generating demonstration records…", () => check({demo:true, data_kind:"synthetic", fingerprint:state.fingerprint}));
  });
  host.addEventListener("submit", event => {
    const form = event.target;
    event.preventDefault();
    const control = event.submitter || form.querySelector("button");
    if (form.matches("[data-chart-confirm]")) {
      if (!checked) return;
      work(control, "Saving the checked records…", async () => {
        const saved = await api(base + "/confirm", {...input, preview_token:checked.preview_token,
          acknowledge_warnings:form.elements.acknowledge_warnings?.checked === true});
        if (!live()) return;
        checked = input = null;
        previewHost.replaceChildren();
        for (const entry of host.querySelectorAll("[data-chart-input]")) entry.reset();
        state = await api(base);
        if (!live()) return;
        refresh();
        datasets.querySelector('[name="dataset_id"]').value = saved.id;
        status.textContent = (saved.stamp ? saved.stamp + ' · ' : '') + saved.row_count + " de-identified records saved. Run the locked analysis below.";
        status.focus();
      });
      return;
    }
    work(control, "Checking the records…", async () => {
      const revision = inputRevision;
      const fields = new FormData(form);
      const payload = {fingerprint:state.fingerprint, data_kind:fields.get("data_kind")};
      if (fields.get("append_to")) payload.append_to = fields.get("append_to");
      if (form.dataset.chartInput === "file") {
        const file = fields.get("file");
        if (!file?.size || file.size > 8 * 1024 * 1024) throw new Error("Choose a CSV or Excel file up to 8 MB.");
        payload.filename = "chart-records." + (file.name.toLowerCase().endsWith(".xlsx") ? "xlsx" : "csv");
        payload.display_filename = fields.get("display_filename");
        payload.data = await labEncode(file);
      } else payload.records = [Object.fromEntries(state.schema.fields.map(field => [field.key, fields.get(field.key)]))];
      await check(payload, revision);
    });
  });
  datasets.addEventListener("submit", event => {
    event.preventDefault();
    const id = event.target.elements.dataset_id.value;
    work(event.submitter || event.target.querySelector("button"), "Running the locked analysis…", async () => {
      const result = await api(base + "/run", {dataset_id:id, fingerprint:state.fingerprint});
      if (!live()) return;
      state = await api(base);
      if (!live()) return;
      refresh();
      showResult(result);
      if (result.data_kind === "real") stampStageDone("analyse");
      status.textContent = "Analysis saved. Open the figures or continue to Write.";
      content.querySelector("h1").scrollIntoView({block:"start"});
      status.focus({preventScroll:true});
    });
  });
  refresh();
  const latest = selectedRun || state.runs[0]?.id;
  if (latest) {
    const result = await api(base + "/result/" + encodeURIComponent(latest));
    if (live()) showResult(result);
  }
}
