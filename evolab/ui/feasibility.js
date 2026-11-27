// The project researcher edits site assumptions here. AI tools have read-only access.
function feasibilityResult(result) {
  const esc = escapeHTML;
  const verdict = { needs_inputs: "Local inputs needed", constrained: "Resource constraints",
    within_resources: "Within confirmed resources", reachable: "Sample size reachable",
    not_reachable: "Sample size exceeds available allocation" };
  const list = items => items.length ? '<ul>' + items.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul>' : '';
  const rows = pairs => '<dl>' + pairs.map(([k, v]) => '<dt>' + esc(k) + '</dt><dd>' + esc(String(v)) + '</dd>').join('') + '</dl>';
  let details = '';
  if (result.costs_usd) {
    const dollar = n => n.toLocaleString('en-US', {style: 'currency', currency: 'USD', currencyDisplay: 'name'});
    const moneyLabels = { purchase: 'Animal purchase', housing: 'Housing', drug: 'Drug purchase', echo: 'Echo',
      qpcr: 'qPCR', western: 'Western blot', staff: 'Project staff' };
    details += rows([['Total funding needed', dollar(result.total_usd)], ['Mice', result.animals],
      ...Object.entries(result.costs_usd).map(([k, v]) => [moneyLabels[k], dollar(v)])]);
    details += '<h4>Project calendar</h4><ol>' + result.timeline.map(t => {
      const dayRange = t.start_day === t.end_day ? 'Day ' + t.start_day : 'Days ' + t.start_day + '–' + t.end_day;
      const scanner = 'scanner_days_per_session' in t ? ' · ' + (t.scanner_days_per_session === null
        ? 'No scanner capacity' : t.scanner_days_per_session + ' scanner days per assessment date') : '';
      return '<li><strong>' + esc(dayRange) + '</strong> ' + esc(t.phase) + ' · ' + esc(String(t.sessions))
        + ' scheduled dates × ' + esc(String(t.units_per_session)) + ' units' + esc(scanner) + '</li>';
    }).join('') + '</ol><h4>Staff hours per week</h4>' + rows(Object.entries(result.staff_hours_by_week).map(([w, h]) => ['Week ' + w, h]));
  }
  if ('required_charts' in result) {
    details += rows([['Target charts', result.required_charts], ...(result.required_per_group ? [['Target per group', result.required_per_group]] : []),
      ['Expected eligible charts', result.expected_eligible_charts], ['Expected exposed charts', result.expected_exposed_charts],
      ['Expected comparison charts', result.expected_comparison_charts], ['Years to target', result.years_to_required ?? 'Unreachable at the entered rate'],
      ['Staff hours for target charts', result.hours_for_target], ['Staff hours for available charts', result.hours_for_available]]);
  }
  return '<section aria-label="Feasibility result"><h4>' + esc(verdict[result.verdict]) + '</h4>' + list(result.questions)
    + details + list(result.risks || []) + list(result.changes) + '</section>';
}

function feasibilityForm(sheet) {
  const esc = escapeHTML;
  const fields = Object.entries(sheet.labels).filter(([key]) => !(key === 'animal_count' && sheet.basis.individual_unit)
    && !(key === 'single_group' && sheet.basis.target_method !== 'one_proportion')).map(([key, label]) => {
    const value = sheet.values[key];
    const choice = (v, title) => '<option value="' + v + '"' + (String(value ?? '') === v ? ' selected' : '') + '>' + title + '</option>';
    let input;
    if (key.endsWith('_available') || key === 'single_group') {
      input = '<select name="' + key + '">' + choice('', 'Unknown') + (key === 'single_group'
        ? choice('all', 'All eligible admissions') + choice('exposed', 'Exposed admissions')
        : choice('true', 'Yes') + choice('false', 'No')) + '</select>';
    } else {
      const step = ['admissions','housing_days','echo_capacity','animal_count'].includes(key) ? '1' : 'any';
      input = '<input type="number" min="0" max="' + (key === 'exposure_fraction' ? '1' : '999999') + '" step="' + step
        + '" name="' + key + '" value="' + esc(String(value ?? '')) + '">';
    }
    const seed = key in sheet.defaults ? ' <small>Reference estimate ' + esc(String(sheet.defaults[key])) + '</small>' : '';
    return '<label>' + esc(label) + seed + input + '</label>';
  }).join('');
  const schedule = Object.entries(sheet.phases).map(([key, phase]) => {
    const item = sheet.values.schedule[key];
    return '<fieldset><legend>' + esc(phase) + '</legend><label>Units per scheduled day<input type="number" min="0" max="99999" step="1" name="units_'
      + key + '" value="' + esc(String(item.units ?? '')) + '"></label><label>Project days<input name="days_' + key
      + '" value="' + esc(item.days.join(', ')) + '"></label></fieldset>';
  }).join('');
  const clinical = sheet.basis.kind === 'clinical';
  return '<details><summary>' + (clinical ? 'Hospital planning facts' : 'Project resources and schedule') + '</summary>'
    + '<form><p>' + (clinical ? 'Enter site-level planning estimates for the saved protocol.'
      : 'Confirm rates in US dollars, equipment access and staffing. Reference prices and time allowances are editable estimates.') + '</p>'
    + fields + (schedule ? '<h4>Schedule</h4><p>Enter project days separated by commas. Enter zero units for an unused activity. Leave unknown values blank.</p>' + schedule : '')
    + '<label><input type="checkbox" name="confirmed"' + (sheet.confirmed ? ' checked' : '')
    + '> I confirm the entered planning assumptions for this design revision.</label><button type="submit">Save planning sheet</button>'
    + '<p role="status"></p></form></details>' + feasibilityResult(sheet.result);
}

function feasibilityPayload(form, sheet) {
  const values = {...sheet.values};
  for (const key of Object.keys(sheet.labels)) {
    const input = form.elements.namedItem(key);
    if (!input) continue;
    const v = input.value.trim();
    values[key] = v === '' ? null : key.endsWith('_available') ? v === 'true' : key === 'single_group' ? v : Number(v);
  }
  if (Object.keys(sheet.phases).length) {
    values.schedule = {};
    for (const key of Object.keys(sheet.phases)) {
      const units = form.elements.namedItem('units_' + key).value;
      const raw = form.elements.namedItem('days_' + key).value.trim();
      if (raw && !/^\d+(?:(?:\s*,\s*|\s+)\d+)*$/.test(raw)) throw new Error('Enter whole project days separated by spaces or commas.');
      values.schedule[key] = {units: units === '' ? null : Number(units), days: raw ? raw.split(/[\s,]+/).map(Number) : []};
    }
  }
  return {revision: sheet.revision, design_revision: sheet.design_revision, confirmed: form.elements.namedItem('confirmed').checked, values};
}

async function mountFeasibility(project, host, live = () => true) {
  if (!host) return;
  const path = lcPath(project.id, '/feasibility');
  const render = (sheet, preserveEdits = false) => {
    if (!live()) return;
    const previous = preserveEdits && host.querySelector("form");
    const edits = previous ? [...previous.elements].filter(input => input.dataset.edited && input.name !== "confirmed") : [];
    host.innerHTML = feasibilityForm(sheet);
    const form = host.querySelector('form');
    form.oninput = event => { event.target.dataset.edited = "true"; };
    for (const input of edits) {
      const field = form.elements.namedItem(input.name);
      if (field) { field.value = input.value; field.dataset.edited = "true"; }
    }
    if (edits.length) {
      host.querySelector("details").open = true;
      form.elements.namedItem("confirmed").checked = false;
      form.querySelector('[role=status]').textContent = "Review and confirm your unsaved edits for the current design.";
    }
    form.onsubmit = async event => {
      event.preventDefault();
      const button = form.querySelector('button');
      button.disabled = true;
      try {
        const saved = await api(path, feasibilityPayload(form, sheet));
        if (!live()) return;
        render(saved);
        host.querySelector('details').open = true;
        host.querySelector('[role=status]').textContent = 'Planning sheet saved.';
      } catch (error) {
        if (live()) form.querySelector('[role=status]').textContent = error.message;
      } finally { button.disabled = false; }
    };
  };
  try { render(await api(path), true); }
  catch (error) { if (live()) host.textContent = error.message; }
}
