"use strict";

const measurementKinds = {
  source_only:"Figure or table reference", arms:"Group means, animal SDs and counts",
  effect:"Effect on the selected scale", percent_change:"Reported relative change (%)",
  fold_change:"Reported fold change",
};
const measurementScales = {percentage_points:"Percentage points", percent_change:"Relative change (%)", log2_fold:"Log₂ fold change"};
const measurementNumeric = ["day","dose_mg_kg","control_mean","control_sd","control_n","treated_mean","treated_sd","treated_n","value","se","n"];
const measurementText = ["pmid","record_type","locator","endpoint","exposure","comparator","coexposure","unit","strain","sex","cohort_id","scale","dose_status"];

function measurementField(key, labelText, numeric = false, required = false) {
  const count = ["n","control_n","treated_n"].includes(key);
  const allowNegative = ["treated_mean","control_mean","value"].includes(key);
  return '<label>' + escapeHTML(labelText) + '<input name="' + key + '"' +
    (numeric ? ' type="number" step="' + (count ? '1' : 'any') + '"' +
      (!allowNegative ? ' min="' + (count ? '2' : '0') + '"' : '') : ' maxlength="' + (key === "locator" ? 500 : 250) + '"') +
    (required ? ' required' : '') + '></label>';
}

function measurementRecord(rec) {
  const parts = [rec.exposure,rec.comparator ? "vs " + rec.comparator : "",rec.coexposure,rec.strain,rec.sex,
    rec.dose_mg_kg == null ? (rec.dose_status === "not applicable" ? "Dose not applicable" : "") : rec.dose_mg_kg + " mg/kg cumulative"].filter(Boolean);
  const line = [rec.by,rec.locator,rec.day == null ? rec.time_point : "Day " + rec.day].filter(Boolean).join(" · ");
  const source = /^\d+$/.test(rec.pmid || "") ? citationChips([rec.pmid]) : escapeHTML(rec.pmid || "");
  const group = key => '<p>' + (key === "control" ? 'Control' : 'Treated') + ' · mean ' + escapeHTML(rec[key + "_mean"]) +
    ' ' + escapeHTML(rec.unit) + ' · SD ' + escapeHTML(rec[key + "_sd"]) + ' · n = ' + escapeHTML(rec[key + "_n"]) + '</p>';
  const estimate = rec.effect == null ? (rec.direction ? '<p>Reported direction · ' + escapeHTML(rec.direction) + '</p>' : '') :
    '<p>Effect · ' + escapeHTML(rec.effect) + ' ' + escapeHTML(measurementScales[rec.scale] || rec.scale) +
    ' · ' + (rec.variance == null ? 'Sampling variance unavailable' : 'Sampling variance ' + escapeHTML(rec.variance)) + '</p>';
  return '<li><strong>' + escapeHTML(rec.endpoint) + '</strong> ' + source + '<p>' + escapeHTML(line) + '</p>' +
    (parts.length ? '<p>' + escapeHTML(parts.join(" · ")) + '</p>' : '') +
    (rec.record_type === "arms" ? group("control") + group("treated") : '') + estimate +
    (rec.quote ? '<blockquote>' + escapeHTML(rec.quote) + '</blockquote>' : '') + '</li>';
}

function measurementList(title, items) {
  if (!items.length) return "";
  return '<details class="lc-disclosure"><summary>' + title + ' (' + items.length + ')</summary><ul class="lc-list">' +
    items.map(measurementRecord).join("") + '</ul></details>';
}

function renderMeasurementPanel(rows, records) {
  const saved = records.measurement_sources || [], quantified = records.quantitative || [], direction = records.direction_only || [];
  const ids = new Set(records.eligible_pmids || [...quantified,...direction,...saved].map(r => r.pmid));
  const papers = rows.filter(r => ids.has(r.pmid));
  const arm = (key,name) => '<fieldset><legend>' + name + '</legend><div class="lc-fields">' +
    measurementField(key + "_mean","Group mean",true,true) + measurementField(key + "_sd","Animal-level SD",true,true) +
    measurementField(key + "_n","Animals measured",true,true) + '</div></fieldset>';
  const editor = papers.length ? '<form id="m2-measurement">' +
    (saved.length ? '<label>Publication entry<select data-measure-edit><option value="">New entry</option>' +
      saved.map((r,i) => '<option value="' + i + '" data-measure-row="' + escapeHTML(JSON.stringify(r)) + '">' +
        escapeHTML([r.pmid,r.endpoint,r.locator,r.exposure,r.comparator].filter(Boolean).join(" · ")) + '</option>').join("") + '</select></label>' : '') +
    '<label>Included mouse paper<select name="pmid" required><option value="">Choose a paper</option>' +
    papers.map(r => '<option value="' + escapeHTML(r.pmid) + '">' + escapeHTML("PMID " + r.pmid + " · " + r.title) + '</option>').join("") +
    '</select></label><label>Entry type<select name="record_type">' + Object.entries(measurementKinds).map(([v,label]) =>
      '<option value="' + v + '">' + label + '</option>').join("") + '</select></label>' +
    '<div class="lc-fields">' + measurementField("locator","Figure, table or passage",false,true) +
    measurementField("endpoint","Measured endpoint",false,true) + measurementField("day","Exact observation day",true,true) +
    measurementField("unit","Measurement unit") + measurementField("exposure","Exposure") +
    measurementField("comparator","Comparator") + measurementField("coexposure","Additional exposure") +
    measurementField("dose_mg_kg","Cumulative dose in mg/kg",true) +
    '<label>If the cumulative dose is blank<select name="dose_status"><option value="unreported">Dose unreported</option>' +
    '<option value="not applicable">Dose does not apply to this exposure</option></select></label>' + measurementField("strain","Strain") +
    measurementField("sex","Sex") + measurementField("cohort_id","Shared cohort identifier, if known") + '</div>' +
    '<label>Effect scale<select name="scale"><option value="">Infer from the endpoint</option>' +
    Object.entries(measurementScales).map(([v,label]) => '<option value="' + v + '">' + label + '</option>').join("") + '</select></label>' +
    '<fieldset data-measure-kind="arms" hidden disabled><legend>Independent groups</legend>' + arm("control","Control") + arm("treated","Treated") + '</fieldset>' +
    '<fieldset data-measure-kind="contrast" hidden disabled><legend>Reported contrast</legend><div class="lc-fields">' +
    measurementField("value","Reported effect or fold change",true,true) +
    measurementField("se","Standard error on the reported scale",true) + measurementField("n","Reported animal count",true) +
    '</div></fieldset><p class="form-error" role="alert"></p><button type="submit" class="secondary">Save publication entry</button></form>' :
    '<p>Include a mouse publication in Know to add a figure or report its measurements.</p>';
  const extracted = quantified.filter(r => !r.id || !saved.some(entry => entry.id === r.id));
  return '<details class="lc-disclosure m2-measurements" id="m2-measurements"><summary>Publication measurements</summary>' +
    measurementList("Saved figure and table entries",saved) + measurementList("Other quantitative records",extracted) +
    measurementList("Directional findings",direction) + editor + '</details>';
}

function measurementFormMode(form) {
  const kind = form.elements.record_type.value;
  for (const block of form.querySelectorAll("[data-measure-kind]")) {
    const show = block.dataset.measureKind === (kind === "arms" ? "arms" : kind === "source_only" ? "" : "contrast");
    block.hidden = !show;
    block.disabled = !show;
  }
  for (const k of ["exposure","comparator"]) form.elements.namedItem(k).required = kind !== "source_only";
  form.elements.namedItem("unit").required = kind === "arms";
}

document.addEventListener("change", event => {
  const form = event.target.closest("#m2-measurement");
  if (!form) return;
  if (event.target.matches("[data-measure-edit]")) {
    const row = JSON.parse(event.target.selectedOptions[0].dataset.measureRow || "{}");
    for (const k of [...measurementText,...measurementNumeric]) {
      const defaultValue = {record_type:"source_only",dose_status:"unreported"}[k] || "";
      form.elements.namedItem(k).value = k === "dose_status" && row[k] !== "not applicable" ? "unreported" : (row[k] ?? defaultValue);
    }
    form.dataset.revision = row.revision || "";
    form.dataset.measurementId = row.id || "";
  }
  if (event.target.name === "record_type" || event.target.matches("[data-measure-edit]")) measurementFormMode(form);
});

function readMeasurement(form) {
  const data = {species:"mouse"};
  for (const k of measurementText) data[k] = form.elements.namedItem(k).value.trim();
  for (const k of measurementNumeric) {
    const field = form.elements.namedItem(k);
    if (!field.matches(":disabled") && field.value.trim()) data[k] = field.valueAsNumber;
  }
  if (form.dataset.revision) {
    data.revision = form.dataset.revision;
    data.id = form.dataset.measurementId;
  }
  if (data.dose_mg_kg != null) delete data.dose_status;
  return data;
}
