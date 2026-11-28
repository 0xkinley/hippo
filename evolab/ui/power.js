"use strict";

function briefPowerTarget(target) {
  if (!target) return "";
  const value = target.unknown ? "Estimate in Design" : Number.isFinite(target.value) && target.unit ?
    String(target.value) + " " + target.unit : "";
  return value ? '<p><strong>Smallest meaningful difference</strong> · ' + escapeHTML(value) +
    ' <span class="lc-by">From your brief</span></p>' : '';
}

function designPowerFields(design, target) {
  const receipt = design.power;
  const inputs = receipt?.inputs || {};
  const field = (name, title, value, attrs = "") => '<label>' + escapeHTML(title) + '<input name="power_' +
    name + '" value="' + escapeHTML(value ?? "") + '" ' + attrs + '></label>';
  const list = (name, title, values) => field(name, title, Array.isArray(values) ? values.join(", ") : "");
  return '<details class="lc-disclosure"><summary>Power and sample size' +
    (receipt ? ' · ' + receipt.n_per_group + ' per group' : '') + '</summary>' +
    (receipt ? '<p><strong>' + escapeHTML(receipt.message) + '</strong></p><p>' + escapeHTML(receipt.three_rs || "") + '</p>' : '') +
    '<p>Estimate the number of animals needed for the primary comparison. Enter planning assumptions from a paper or use a supported forecast.</p>' +
    briefPowerTarget(target || receipt?.brief_target) +
    '<label>Effect source<select name="power_mode">' +
      [["", "Leave sample size pending"],["manual","Published study or researcher assumption"],["forecast","Virtual mouse · central estimate"],
       ["conservative","Virtual mouse · conservative interval estimate"]].map(([v,l]) =>
        '<option value="' + v + '"' + ((inputs.mode || "") === v ? ' selected' : '') + '>' + l + '</option>').join("") +
    '</select></label><p data-design-group-order>Group order · ' + escapeHTML(design.arms.map(a => a.name).join(", ")) + '</p>' +
    '<div class="lc-fields">' + list("means","Expected means in group order",inputs.means) +
    list("sds","Within-group animal SDs in group order",inputs.sds) + '</div>' +
    field("source","Citation, table or rationale for the assumptions",inputs.source,'maxlength="1000"') +
    '<p>For repeated measures, enter the expected change from baseline to the final visit for each group, the single-visit SDs and the paired correlation.</p>' +
    '<div class="lc-fields">' +
    field("correlation","Within-animal correlation for repeated measures",inputs.correlation,'type="number" min="-0.99" max="0.99" step="any"') +
    field("target","Desired power (%)",(inputs.target_power ?? .8)*100,'type="number" min="1" max="99.9" step="any"') +
    field("attrition","Expected attrition (%)",(inputs.attrition ?? 0)*100,'type="number" min="0" max="99" step="any"') +
    field("unpowered","Alternative animals per group for the 3Rs comparison",inputs.unpowered_n,'type="number" min="2" step="1"') +
    '</div><p>Save the draft to calculate sample size and see the assumptions before locking.</p></details>';
}

function readDesignPower(form, design) {
  const mode = form.elements.power_mode.value;
  if (!mode) return null;
  const val = name => form.elements.namedItem("power_" + name).value.trim();
  const vector = name => val(name) ? val(name).split(",").map(x => x.trim() === "" ? null : Number(x.trim())) : [];
  return {mode, source: val("source"), means: vector("means"), sds: vector("sds"),
    target_power: Number(val("target")) / 100, attrition: Number(val("attrition")) / 100,
    unpowered_n: val("unpowered") ? Number(val("unpowered")) : null,
    correlation: val("correlation") ? Number(val("correlation")) : null};
}
