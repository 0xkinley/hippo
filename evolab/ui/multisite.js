"use strict";

const repForm = document.querySelector("#replication-form");
const rep = id => document.querySelector("#rep-" + id);
let repParent = null;
let repMapping = null;
let repPlan = null;
let repVersion = 0;

function clearReplication(resetMapping) {
  repVersion++;
  repPlan = null;
  rep("start").disabled = true;
  rep("protocol").textContent = "";
  rep("error").textContent = "";
  if (resetMapping) {
    repMapping = null;
    rep("mapping").innerHTML = "";
  }
  rep("lock").disabled = !document.querySelector("#rep-confirm")?.checked;
}

async function openReplication() {
  repParent = project;
  clearReplication(true);
  const initial = repParent.plan.basket?.sources.map(s => s.dataset) || [repParent.plan.dataset];
  rep("parent").textContent = repParent.verification.winner + " versus baseline · " + repParent.plan.features.columns.join(", ") +
    ". Both configurations come from your completed study.";
  rep("sources").textContent = "Loading attached sources…";
  rep("mode").value = "both";
  document.querySelector("#replication-dialog").showModal();
  try {
    const sources = await api("/api/research/sources");
    sources.sort((a,b) => (initial.includes(a.dataset) ? initial.indexOf(a.dataset) : Infinity) -
      (initial.includes(b.dataset) ? initial.indexOf(b.dataset) : Infinity) || a.name.localeCompare(b.name));
    rep("sources").innerHTML = sources.map(s => '<label class="checkbox"><input type="checkbox" data-source="' +
      escapeHTML(s.dataset) + '"' + (initial.includes(s.dataset) ? ' checked' : '') +
      (s.dataset === initial[0] ? ' disabled' : '') + '> ' + escapeHTML(s.name) + '</label>').join('');
  } catch (err) { rep("error").textContent = err.message; }
}

function renderReplicationMapping() {
  const spec = repMapping;
  const keys = [...repParent.plan.features.columns, repParent.plan.target];
  rep("mapping").innerHTML = '<h3>Confirm the shared measurements</h3>' + spec.mapping.map((m,i) => {
    const fields = spec.fields[i];
    return '<details class="basket-plan"><summary>' + escapeHTML(spec.sources[i].name) + ' · ' + spec.sources[i].rows + ' rows</summary>' +
      '<div class="match-grid">' + keys.map(key => '<label>' + escapeHTML(key) +
        (i === 0 ? '<b>' + escapeHTML(m.columns[key]) + '</b>' :
          '<select data-rep-column="' + escapeHTML(key) + '" data-site="' + i + '"><option value="">choose…</option>' +
          Object.keys(fields).map(v => '<option' + (v === m.columns[key] ? ' selected' : '') + '>' + escapeHTML(v) + '</option>').join('') + '</select>') + '</label>').join('') + '</div>' +
      '<p>Outcome coding</p><div class="match-grid">' + (fields[m.columns[spec.target]]?.labels || []).map(l => '<label>' + escapeHTML(l) +
        '<input data-rep-label="' + escapeHTML(l) + '" data-site="' + i + '" value="' + escapeHTML(m.labels[l] || '') + '"></label>').join('') + '</div>' +
      m.warnings.map(w => '<p>' + escapeHTML(w) + '</p>').join('') + '</details>';
  }).join('') + '<label class="checkbox"><input type="checkbox" id="rep-confirm"> I confirm the predictor mappings and outcome coding for every source.</label>' +
    '<label class="checkbox"><input type="checkbox" id="rep-people"' + (repParent.personal_data ? ' checked' : '') + '> These data describe people.</label>';
}

function repPayload() {
  return {parent:repParent.id, mode:rep("mode").value, personal_data:rep("people")?.checked,
    basket:{datasets:repMapping.sources.map(s => s.dataset), confirmed:rep("confirm").checked,
      mapping:repMapping.mapping.map(({dataset,columns,labels}) => ({dataset,columns,labels}))}};
}

rep("match").onclick = async () => {
  clearReplication(true);
  const version = repVersion;
  const datasets = [...rep("sources").querySelectorAll("input:checked")].map(el => el.dataset.source);
  try {
    const result = await api("/api/research/mapping", {datasets,target:repParent.plan.target,use_ai:false});
    if (version !== repVersion) return;
    // Retain explicit mappings from the parent, including author edits.
    for (const m of result.mapping) {
      const saved = repParent.plan.basket?.mapping.find(p => p.dataset === m.dataset);
      if (saved) { m.columns = {...saved.columns}; m.labels = {...saved.labels}; }
    }
    repMapping = result;
    renderReplicationMapping();
  } catch (err) { if (version === repVersion) rep("error").textContent = err.message; }
};
repForm.addEventListener("change", e => {
  const el = e.target;
  if (el.dataset.source) { clearReplication(true); return; }
  if (el.dataset.repColumn) {
    const i = Number(el.dataset.site), m = repMapping.mapping[i];
    m.columns[el.dataset.repColumn] = el.value;
    if (el.dataset.repColumn === repMapping.target) {
      m.labels = Object.fromEntries((repMapping.fields[i][el.value]?.labels || []).map(v => [v,v]));
    }
    renderReplicationMapping();
  }
  clearReplication(false);
});
repForm.addEventListener("input", e => {
  if (e.target.dataset.repLabel == null) return;
  repMapping.mapping[Number(e.target.dataset.site)].labels[e.target.dataset.repLabel] = e.target.value;
  rep("confirm").checked = false;
  clearReplication(false);
});
rep("lock").onclick = async () => {
  const version = repVersion;
  try {
    const plan = await api("/api/research/multisite",repPayload());
    if (version !== repVersion) return;
    repPlan = plan;
    rep("protocol").textContent = 'Two locked models · ' + plan.basket.sources.length + ' sources · ' + plan.seconds +
      ' s. ' + (plan.mode !== 'pool' ? 'Separate fits use five folds plus the original split. ' : '') +
      (plan.mode !== 'repeat' ? 'Each pooled fit holds out an entire source. ' : '') + plan.success;
    rep("start").disabled = false;
  } catch (err) { rep("error").textContent = err.message; }
};
repForm.onsubmit = async e => {
  e.preventDefault();
  if (!repPlan || rep("start").disabled) return;
  rep("start").disabled = true;
  try {
    const state = await api("/api/projects", {...repPayload(),study:"multisite",fingerprint:repPlan.fingerprint});
    projects.unshift(state);
    select(state.id);
    document.querySelector("#replication-dialog").close();
    location.hash = "overview";
    render(true);
    await refresh();
  } catch (err) { rep("error").textContent = err.message; rep("start").disabled = false; }
};

const repGain = n => n == null ? "—" : (n < 0 ? "−" : "+") + Math.abs(n).toFixed(n !== 0 && Math.abs(n) < .0005 ? 4 : 3);
const repCI = v => v.interval ? v.interval.map(repGain).join(" to ") : "Unavailable";
const siteName = name => name.replace(/^UCI heart disease · /,"");
const repArm = {repeat:"Trained locally", pool:"Hospital held out"};

function replicationTable(result) {
  const modes = Object.keys(repArm).filter(k => result[k]);
  const max = Math.max(.05,...result.sites.flatMap(s => modes.flatMap(m => s[m].interval.map(Math.abs)))) * 1.06;
  const percent = v => 50 + 50*v/max;
  const designs = [result.repeat && '“Trained locally” means the model learned from other patients at the same hospital.',
    result.pool && '“Hospital held out” means the model learned entirely at other hospitals.'].filter(Boolean).join(' ');
  return '<section class="panel rep-panel"><div class="panel-head"><div><h2>What happened at each hospital?</h2><p>' + designs +
    ' Each dot shows the AUROC gain over logistic regression. The line shows its 95% uncertainty interval. The dashed mark is zero, where the models tie.</p></div></div>' +
    '<div class="rep-chart" role="table" aria-label="AUROC gain by hospital and training design"><div class="rep-chart-head" role="row"><strong>Hospital</strong>' +
    modes.map(m => '<strong>' + repArm[m] + '</strong>').join('') + '</div>' + result.sites.map(s =>
    '<div class="rep-site" role="row"><div role="rowheader"><b>' + escapeHTML(siteName(s.name)) + '</b><small>' + s.n +
    ' patients · ' + (s.n-s.positive) + ' negative</small></div>' + modes.map(m => {
      const v = s[m];
      return '<div role="cell" class="rep-value"><span class="rep-mobile">' + repArm[m] + ' </span><b>' + repGain(v.gain) +
        '</b> <small>' + repCI(v) + '</small><div class="rep-axis ' + m + '" aria-hidden="true"><i style="left:' +
        percent(v.interval[0]) + '%;width:' + (percent(v.interval[1])-percent(v.interval[0])) + '%"></i><em style="left:' +
        percent(v.gain) + '%"></em></div></div>';
    }).join('') + '</div>').join('') + '</div></section>';
}

function replicationMethods() {
  const p = project.plan, sources = p.basket.sources;
  return '<section class="panel"><div class="panel-head"><h2>What was locked?</h2></div><div class="panel-body"><p>Winner <b>' +
    escapeHTML(p.winner) + '</b> from the <a href="/?project=' + escapeHTML(p.parent) + '#overview">original study</a>. Predictors: ' +
    escapeHTML(p.features.join(', ')) + '. Outcome: ' + escapeHTML(p.positive) + '. No new candidate search.</p>' +
    p.methods.map(x => '<p>' + escapeHTML(x) + '</p>').join('') + '<p>' + escapeHTML(p.success) + '</p>' +
    sources.map((s,i) => {
      const m = p.basket.mapping[i];
      return '<details class="basket-plan"><summary>' + escapeHTML(siteName(s.name)) + ' mapping and source</summary><p>' +
        [...p.features,p.target].map(k => escapeHTML(k)+' from '+escapeHTML(m.columns[k])).join(' · ') +
        '</p><p>Outcome coding · ' + Object.entries(m.labels).map(([k,v]) => escapeHTML(k)+' to '+escapeHTML(v)).join(', ') +
        '</p><p>' + escapeHTML(s.source?.citation || s.filename) + ' · ' + escapeHTML(s.source?.licence || 'Workspace upload') + '</p></details>';
    }).join('') + '</div></section>';
}

function replicationActivity() {
  return '<section class="panel"><div class="panel-head"><h2>Run timeline</h2></div><ol class="recent panel-body">' + project.events.map(e =>
    '<li><span>' + escapeHTML(e.message) + '</span><time>' + escapeHTML(formatTime(e.at)) + '</time></li>').join('') + '</ol></section>';
}

function comparisonModels() {
  const names = {knn: "kNN", logistic: "logistic regression"};
  const {candidate, baseline} = project.plan.configs;
  return [candidate, baseline].map(c => names[c.model] || c.model);
}

function delongDirection(interval) {
  if (!interval) return "unavailable";
  return interval[0] > 0 ? "candidate" : interval[1] < 0 ? "baseline" : "unclear";
}

function delongFindings(sites, mode, models) {
  const groups = {candidate: [], baseline: [], unclear: [], unavailable: []};
  for (const site of sites) groups[delongDirection(site[mode].interval)].push(siteName(site.name));
  const list = names => new Intl.ListFormat("en").format(names);
  const findings = [];
  for (const [index, key] of ["candidate", "baseline"].entries()) {
    const subject = models[index] === "logistic regression" ? "Logistic regression" : models[index];
    if (groups[key].length) findings.push(subject + " ranked patients better in " + list(groups[key]) + ".");
  }
  if (groups.unclear.length) findings.push(groups.unclear.length === sites.length
    ? "No hospital showed a clear ranking advantage for either model."
    : "The comparison was inconclusive in " + list(groups.unclear) + ".");
  if (groups.unavailable.length) findings.push("DeLong uncertainty could not be estimated for " + list(groups.unavailable) + ".");
  return escapeHTML(findings.join(" "));
}

function delongTable(sites, mode, models) {
  const labels = {candidate: models[0] + " ahead", baseline: models[1] + " ahead", unclear: "No clear difference", unavailable: "Unavailable"};
  const pValue = p => p == null ? "unavailable" : p < .0001 ? "&lt; 0.0001" : "= " + p.toFixed(4);
  return '<div class="dl-scroll" tabindex="0" aria-label="Hospital results"><table class="dl-table"><caption class="sr-only">' +
    repArm[mode] + ' · paired AUROC comparisons</caption><thead><tr><th scope="col">Hospital</th><th scope="col">AUROC gain</th>' +
    '<th scope="col">DeLong 95% interval</th><th scope="col">Bootstrap 95% interval</th></tr></thead><tbody>' + sites.map(site => {
      const v = site[mode];
      return '<tr><th scope="row">' + escapeHTML(siteName(site.name)) + '<small>' + site.n + ' patients · ' + (site.n-site.positive) +
        ' negative</small></th><td><b>' + repGain(v.gain) + '</b><small>' + v.candidate.toFixed(3) + ' vs ' + v.baseline.toFixed(3) +
        '</small></td><td><b>' + escapeHTML(labels[delongDirection(v.interval)]) + '</b><span>' + repCI(v) +
        '</span><small>' + (v.reason ? escapeHTML(v.reason) : 'p ' + pValue(v.p) + ' · Holm p ' + pValue(v.p_holm)) +
        '</small></td><td><b>' + escapeHTML(labels[delongDirection(v.bootstrap_interval)]) + '</b><span>' +
        repCI({interval:v.bootstrap_interval}) + '</span></td></tr>';
    }).join('') + '</tbody></table></div>';
}

function delongSection(sites, mode, models) {
  const agreeing = sites.filter(s => s[mode].interval &&
    delongDirection(s[mode].interval) === delongDirection(s[mode].bootstrap_interval)).length;
  const adjusted = sites.filter(s => s[mode].p_holm != null && s[mode].p_holm < .05);
  const holm = adjusted.length ? 'The difference still clears that threshold in ' +
    new Intl.ListFormat("en").format(adjusted.map(s => siteName(s.name))) + '.' : 'No hospital clears that threshold.';
  return '<p class="dl-finding">' + delongFindings(sites, mode, models) + '</p><p>' +
    'The two methods give the same verdict at ' + agreeing + ' of ' + sites.length + ' hospitals.</p>' +
    delongTable(sites, mode, models) + '<p>Checking ' + sites.length + ' hospitals gives more chances to see a difference by chance. ' +
    'Holm’s correction accounts for those comparisons at a 5% threshold. ' + escapeHTML(holm) + '</p>';
}

function delongView() {
  const models = comparisonModels(), data = project.delong;
  const title = 'Did ' + escapeHTML(models[0]) + ' beat ' + escapeHTML(models[1]) + '?';
  const start = '<article class="dl-view"><header class="rep-intro"><div class="eyebrow">Paired DeLong test · Cross-hospital study</div><h1>' +
    title + '</h1></header>';
  if (!data) return start + '<section class="panel dl-panel"><h2>Compare the saved predictions</h2><p>Check how the two models ranked the same patients at each hospital. hippo will verify the saved scores and show both uncertainty estimates side by side.</p>' +
    '<button type="button" class="primary" data-delong-run>Run paired DeLong test</button><p role="status" data-delong-status></p></section></article>';
  const sites = data.sites, pool = Boolean(sites[0].pool);
  const small = sites.filter(s => Math.min(s.n - s.positive, s.positive) < 10).map(s => {
    const negative = s.n - s.positive;
    return siteName(s.name) + ' had only ' + Math.min(negative, s.positive) +
      (negative <= s.positive ? ' negative' : ' positive') + ' cases. A few patients can shift that estimate substantially.';
  });
  const local = 'Each patient was scored in a held-out fold at their own hospital. The five fits share training patients. These intervals describe the saved scores and can understate uncertainty from retraining.';
  return start + '<section class="panel dl-panel"><h2>' + (pool ? 'When the hospital was held out' : 'When the models trained locally') +
    '</h2><p>' + (pool ? 'Both models learned from the other hospitals before scoring anyone at the hospital shown.' : local) +
    '</p>' + delongSection(sites, pool ? "pool" : "repeat", models) +
    (small.length ? '<p class="dl-caution">' + escapeHTML(small.join(' ')) + '</p>' : '') + '</section>' +
    (pool && sites[0].repeat ? '<details class="panel dl-panel"><summary>What happened when the models trained locally?</summary><p>' +
      local + '</p>' + delongSection(sites, "repeat", models) + '</details>' : '') +
    '<section class="panel dl-panel"><h2>How to read the numbers</h2><p>AUROC measures how often a model ranks a positive case above a negative case, counting a tie as half. A gain of +0.10 means about 10 more correctly ordered pairs per 100. Positive gains favour ' +
    escapeHTML(models[0]) + ' and negative gains favour ' + escapeHTML(models[1]) + '.</p>' +
    '<p>Both methods compare the same two scores for each patient. DeLong estimates uncertainty from the paired rankings. The original bootstrap resampled patients within each outcome group ' +
    data.bootstrap_draws + ' times. An interval that includes zero leaves the winner uncertain. The intervals and initial verdicts are per hospital. A smaller p-value gives stronger evidence against equal ranking performance under the test assumptions. The Holm p-values account for testing several hospitals.</p>' +
    '<p>This follow-up uses the verified predictions with both models held fixed. The original study’s success rule still applies.</p>' +
    '<div class="hero-actions"><a href="' + artifact("delong.json") + '" target="_blank" rel="noopener">Analysis and input hashes' + uiIcon("arrow-up-right") + '</a> ' +
    '<a href="https://pubmed.ncbi.nlm.nih.gov/3203132/" target="_blank" rel="noopener">DeLong et al. (1988)' + uiIcon("arrow-up-right") + '</a></div></section></article>';
}

document.addEventListener("click", async e => {
  const button = e.target.closest("[data-delong-run]");
  if (!button || button.disabled) return;
  const id = project.id;
  button.disabled = true;
  const status = button.parentElement.querySelector("[data-delong-status]");
  status.textContent = "Verifying the scores and comparing paired rankings…";
  try {
    const result = await api("/api/projects/" + id + "/delong", {});
    if (project?.id === id) { project.delong = result; render(true); }
  } catch (err) {
    status.textContent = err.message;
    button.disabled = false;
  }
});

function replicationView(page, detail) {
  const r = project.verification, p = project.plan;
  if (page === "workflow") return replicationMethods();
  if (page === "timeline" || !r) return '<h1>' + escapeHTML(project.title) + '</h1>' + replicationActivity();
  if (page === "experiments" && detail === "delong") return delongView();
  const comparisonLink = '<a class="secondary" href="#experiments/delong">' +
    (project.delong ? 'See DeLong and bootstrap results' : 'Compare DeLong and bootstrap') + uiIcon("arrow-right") + '</a>';
  const evidence = '<section class="panel"><div class="panel-head"><h2>Study evidence</h2></div><div class="panel-body hero-actions">' +
    comparisonLink + [["report.md","Read the report"],["plan.json","Locked plan"],["verification.json","Verification"],["predictions.json","Paired predictions"],["package.zip","Download evidence"]].map(([f,t]) =>
      '<a class="secondary" href="' + artifact(f) + '" target="_blank" rel="noopener">' + t + uiIcon("arrow-up-right") + '</a>').join('') + '</div></section>';
  if (page === "evidence") return evidence + replicationMethods();
  const modes = Object.keys(repArm).filter(k => r[k]);
  const details = '<section class="panel"><div class="panel-head"><h2>Model scores and original split</h2></div><div class="panel-body">' +
    r.sites.map(s => '<details class="basket-plan"><summary>' + escapeHTML(siteName(s.name)) + '</summary>' +
      modes.map(m => '<p>' + repArm[m] + ' · selected model ' + s[m].candidate.toFixed(4) + ' vs baseline ' + s[m].baseline.toFixed(4) + ' AUROC.</p>').join('') +
      (s.original_split ? '<p>Original split · gain ' + repGain(s.original_split.gain) + ' on ' + s.original_split.test + ' test rows, including ' + s.original_split.controls + ' negative outcomes.</p>' : '') +
      '</details>').join('') + '</div></section>';
  if (page === "experiments") return comparisonLink + replicationTable(r) + details;
  const positive = r.pool ? r.sites.filter(s => s.pool.gain > 0).length : null;
  const diag = r.source_check;
  const model = p.configs.candidate.model === 'knn' ? p.configs.candidate.k + '-nearest-neighbour model' : p.configs.candidate.model + ' model';
  const comparison = 'The ' + model + ' and logistic regression used ' +
    p.features.map(f => f === 'cp' && p.basket.sources[0].source?.id === 194 ? 'chest-pain type' : f).join(', ') + '.';
  const wins = r.pool ? r.sites.filter(s => s.pool.interval[0] > 0).map(s => siteName(s.name)) : [];
  const losses = r.pool ? r.sites.filter(s => s.pool.interval[1] < 0).map(s => siteName(s.name)) : [];
  const difference = wins.length && losses.length ? ' The held-out comparison favoured the selected model in ' +
    wins.join(', ') + ' and logistic regression in ' + losses.join(', ') + '.' : '';
  const sparse = r.sites.filter(s => Math.min(s.positive, s.n - s.positive) < 10);
  const caution = sparse.map(s => siteName(s.name) + ' had only ' + Math.min(s.positive, s.n - s.positive) +
    (s.positive < s.n - s.positive ? ' positive' : ' negative') + ' cases, so its estimate is especially sensitive to individual patients.').join(' ');
  return '<div class="rep-overview"><section class="rep-intro"><div class="eyebrow">Cross-hospital validation · ' + r.rows + ' patients</div><h1>' +
    escapeHTML(project.title) + '</h1><p><b>' + escapeHTML(r.conclusion) + '</b>' + escapeHTML(difference) + ' ' +
    (positive != null && !difference ? 'The selected model scored higher at ' + positive + ' of ' + r.sites.length + ' held-out hospitals.' : '') +
    '</p>' + comparisonLink + '</section>' + heartStudyBrief(projects.find(s => s.id === p.parent), project) + '<div class="metrics rep-metrics">' +
    modes.map(m => metric(m === 'repeat' ? 'Separate fits · combined gain' : 'Pooled fit · mean held-out gain', repGain(r[m].gain),
      r[m].interval ? '95% interval ' + repCI(r[m]) : r[m].reason)).join('') +
    (r.repeat?.i2 != null ? metric('Between-hospital variation · I²',r.repeat.i2.toFixed(0)+'%','Only ' + r.sites.length + ' local estimates contribute') : '') +
    '</div>' + replicationTable(r) +
    (diag ? '<section class="panel"><div class="panel-head"><h2>Could hospital identity explain the score?</h2></div><div class="panel-body"><p>' +
      escapeHTML(diag.message) + ' Shuffling predictions within each hospital gave AUROC ' + diag.within_site_shuffled.toFixed(3) +
      ', compared with ' + diag.overall.toFixed(3) + ' before shuffling. Hospital ID was used only to split and audit the data.</p></div></section>' : '') +
    '<section class="panel"><div class="panel-head"><h2>How to read this result</h2></div><div class="panel-body"><p>' +
    (r.difference ? 'Giving each hospital equal weight, switching to pooled training changed the model’s gain by ' +
      repGain(r.difference.gain) + ' AUROC (95% interval ' + repCI(r.difference) + '). ' : '') +
    escapeHTML(comparison) + ' ' + escapeHTML(caution) + ' The intervals describe uncertainty in these patients with the fitted predictions held fixed. The original study used some of these same patients. Every model prediction matched on replay.</p></div></section>' +
    details + evidence + '</div>';
}
