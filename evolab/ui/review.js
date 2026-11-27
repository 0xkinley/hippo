"use strict";

let currentFit = null, fitTimer, fitVersion = 0;
const reviewCache = new Map();
const activeReviews = new Set();

function fitHTML(fit, editable) {
  if (!fit?.sources?.length) return "";
  const rows = fit.sources.map(s => '<li><b>' + escapeHTML(s.name) + '</b> · ' + s.rows.toLocaleString() +
    ' rows<p>' + escapeHTML(s.reason) + '</p></li>').join("");
  const groups = editable ? fit.groups.map((g,i) => '<button class="secondary" type="button" data-fit-group="' +
    i + '">Use the ' + g.ids.length + ' sources measuring ' + escapeHTML(g.outcome) + '</button>').join("") : "";
  const age = fit.age_summary;
  const comparison = age ? '<h4>What can all these files tell us?</h4><p>Across all ' + age.rows.toLocaleString() +
    ' records, ' + age.n.toLocaleString() + ' have a recorded age. Their median age is <b>' + age.median +
    ' years</b>.</p><ul>' + age.sources.map(s =>
      '<li>' + escapeHTML(s.name) + ' · median ' + s.median + ' years (' + s.n + ' of ' + s.rows +
      ' recorded, column ' + escapeHTML(s.column) + ')</li>').join('') +
    '</ul><p>Each record contributes once. This describes the people in these files. It does not estimate a treatment effect.</p>' : '';
  return '<section class="source-fit"><h3>Can these datasets work together?</h3><p>' + escapeHTML(fit.message) +
    '</p><ul>' + rows + '</ul>' + comparison + (fit.sources.length > 1 && !age ? '<p><b>Predictors matched across every file</b> · ' +
      (fit.shared.length ? fit.shared.map(escapeHTML).join(', ') + '. Check their definitions and units.' :
        'None confirmed from the headers or known mappings. Numbered columns need a data dictionary.') + '</p>' : '') + groups + '</section>';
}

function scheduleFit() {
  const version = ++fitVersion, box = document.querySelector("#basket-fit");
  clearTimeout(fitTimer);
  currentFit = null;
  box.textContent = basketSources.length ? "Checking what these sources measure…" : "";
  if (!basketSources.length) return;
  fitTimer = setTimeout(async () => {
    try {
      const fit = await api("/api/research/source-fit", {datasets: basketSources.map(p => p.dataset),
        question: researchForm.elements.question.value, target: researchForm.elements.target.value});
      if (version !== fitVersion) return;
      currentFit = fit;
      box.innerHTML = fitHTML(fit, true);
      updateResearchButton();
      if (!asksForEvidence(researchForm.elements.question.value) && !fit.unusable && basketSources.length > 1 && !proposedMapping && researchForm.elements.target.value) {
        await proposeMapping(document.querySelector('#basket-mapping [data-action="match"]'), false);
      }
    } catch (error) { if (version === fitVersion) box.textContent = error.message; }
  }, 220);
}

function paperLink(pmid, title, source) {
  if (!/^[0-9]+$/.test(pmid)) {
    const [prefix, ref] = String(pmid).includes(":") ? String(pmid).split(":") :
      [source || (/^PPR\d+$/.test(pmid) ? "PPR" : /^PMC\d+$/.test(pmid) ? "PMC" : ""), pmid];
    return /^[A-Z]{2,8}$/.test(prefix) && /^[a-zA-Z0-9._-]{1,40}$/.test(ref) ?
      '<a href="https://europepmc.org/article/' + prefix + '/' + encodeURIComponent(ref) +
      '" target="_blank" rel="noopener noreferrer">' + escapeHTML(title) + uiIcon("arrow-up-right") + '</a>' : escapeHTML(title);
  }
  return '<a href="https://pubmed.ncbi.nlm.nih.gov/' + encodeURIComponent(pmid) + '/" target="_blank" rel="noopener noreferrer">' +
    escapeHTML(title) + uiIcon("arrow-up-right") + '</a>';
}

function publicationURL(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : "";
  } catch (_) { return ""; }
}

function trialCell(value, row) {
  if (value.value == null) return 'Not reported';
  const count = row.stat === 'COUNT_OF_PARTICIPANTS' || /^number of patients/i.test(row.unit);
  let display = escapeHTML(value.value);
  if (value.participants != null) display += count ? ' of ' + escapeHTML(value.participants) :
    '<small>n = ' + escapeHTML(value.participants) + '</small>';
  if (value.lowerLimit != null && value.upperLimit != null) {
    display += '<small>' + escapeHTML(row.spread || 'Range') + ' ' + escapeHTML(value.lowerLimit) + ' to ' + escapeHTML(value.upperLimit) + '</small>';
  }
  return display;
}

function trialResultsHTML(trial) {
  const rows = trial.rows.map(r => '<tr><th scope="row">' + escapeHTML(r.title) + (r.category ? ' · ' + escapeHTML(r.category) : '') +
    '<small>' + escapeHTML(r.type.toLowerCase() + ' · ' + r.time) + '</small><small>' +
    escapeHTML(r.stat.toLowerCase().replaceAll('_',' ') + ' · ' + r.unit) + '</small></th>' +
    r.values.map(v => '<td>' + trialCell(v,r) + '</td>').join('') + '</tr>').join('');
  return '<section class="trial-comparison"><h3>' + escapeHTML(trial.title) + '</h3><p class="form-hint">' +
    escapeHTML(trial.arms.join(' vs ')) + '. Numbers as posted by the trial team; hippo does not re-analyse them.</p>' +
    '<details open><summary>Posted outcomes (' + trial.rows.length + ')</summary><div class="scroll"><table><thead><tr><th scope="col">Outcome</th>' +
    trial.arms.map(name => '<th scope="col">' + escapeHTML(name) + '</th>').join('') + '</tr></thead><tbody>' + rows +
    '</tbody></table></div></details><p class="form-hint">Group results posted ' + escapeHTML(trial.posted) +
    ' · Saved ' + escapeHTML(trial.imported.slice(0,10)) + ' · <a target="_blank" rel="noopener noreferrer" href="' +
    escapeHTML(trial.url) + '">ClinicalTrials.gov ' + escapeHTML(trial.id) + uiIcon("arrow-up-right") + '</a></p></section>';
}

async function useTrialResults(button) {
  const slot = button.closest('.data-card').querySelector('.trial-result-slot');
  button.disabled = true;
  slot.textContent = 'Importing the posted group results…';
  try {
    const plan = await requestReviewPlan();
    const trial = await api('/api/research/review-plans/' + plan.id + '/trial-results/' + encodeURIComponent(button.dataset.importTrial), {});
    reviewCache.delete(plan.id);
    slot.innerHTML = trialResultsHTML(trial) + '<a data-open-review href="#review/' + encodeURIComponent(plan.id) + '">Open saved comparison in this review' + uiIcon("arrow-right") + '</a>';
    button.textContent = 'Added to this question';
  } catch (error) {
    slot.textContent = error.message;
    button.disabled = false;
  }
}

function screeningAttribution(row) {
  return row.producer === "hippo screening" ? row.by || "unverified" :
    [row.by, "unverified"].filter(Boolean).join(" · ");
}

function screeningAgreement(result) {
  if (!result?.paired) return "";
  const kappa = Number.isFinite(result.kappa) ? result.kappa.toFixed(2) : "undefined for these decisions";
  return '<p>Independent screeners agreed on ' + escapeHTML(result.agreed) + ' of ' + escapeHTML(result.paired) +
    ' records. Cohen’s kappa: ' + escapeHTML(kappa) + '.</p>';
}

function manualScreenButtons(row, action, busy) {
  if (!row.manual_screening) return "";
  const choices = [["included", "Include"], ["excluded", "Exclude"], ["uncertain", "Needs full text"], ["pending", "Clear decision"]];
  const buttons = choices.filter(([status]) => status !== row.status).map(([status, name]) =>
    '<button type="button" class="secondary" ' + action + ' data-pmid="' + escapeHTML(row.pmid) +
    '" data-digest="' + escapeHTML(row.digest) + '" data-status="' + status + '" data-prior="' + escapeHTML(row.status) +
    '"' + (busy ? ' disabled' : '') + '>' + name + '</button>').join(' ');
  return '<div class="lc-screen-action">' + buttons + '<p class="form-error" role="alert"></p></div>';
}

function screenGroup(result, key, label, controls) {
  const rows = result.rows.filter(r => r.status === key);
  if (!rows.length) return "";
  return '<details class="screen-group" data-screen-group="' + escapeHTML(key) + '"' +
    (key === "included" ? ' open' : '') + '><summary>' + label + ' (' + rows.length +
    ')</summary><ol>' + rows.map(r => {
      const original = controls && r.producer === "hippo researcher inclusion" && r.original_decision;
      const automated = original || r;
      return '<li data-screen-pmid="' + escapeHTML(r.pmid) + '"><small>' +
      escapeHTML([r.author, r.journal, r.date, r.group, r.design, r.population].filter(Boolean).join(" · ")) +
      '</small><h3>' + paperLink(r.pmid, r.title, r.source) + '</h3>' +
      (r.needs_adjudication ? '<p><strong>Researcher screening decision needed</strong></p>' : '') + '<p>' +
      (controls && r.status === 'excluded' ? '<strong>Why excluded?</strong> ' : '') + escapeHTML(r.reason) + '</p>' +
      (r.manual_screening && r.abstract ? '<details><summary>Read the abstract</summary><p>' + escapeHTML(r.abstract) + '</p></details>' : '') +
      (r.status !== 'pending' ? '<small>' +
        escapeHTML(original ? r.by : screeningAttribution(r)) + '</small>' : '') +
      (original ? '<div class="lc-original-screen"><strong>Original screening decision · ' +
        escapeHTML(original.status) + '</strong><p>' + escapeHTML(original.reason) +
        '</p><small>' + escapeHTML(screeningAttribution(original)) + '</small></div>' : '') +
      (automated.ai_by ? '<details><summary>Original AI decision</summary><p>' + escapeHTML(automated.ai_status) + ' · ' +
        escapeHTML(automated.ai_reason) + '</p><small>' + escapeHTML(automated.ai_by) + '</small></details>' : '') +
      (publicationURL(r.source) ? '<a href="' + escapeHTML(publicationURL(r.source)) + '" target="_blank" rel="noopener noreferrer">Source' + uiIcon("arrow-up-right") + '</a>' : '') +
      (controls ? controls(r) : manualScreenButtons(r, 'data-standalone-screen="' + escapeHTML(result.id) + '"', false)) + '</li>';
    }).join('') + '</ol></details>';
}

function studyComparisonHTML(rows) {
  const studies = rows.filter(r => r.status === 'included' && r.comparison);
  const reference = studies.find(r => r.comparison.category === 'reference');
  if (!reference) return '';
  const categories = [...new Set(studies.filter(r => r !== reference).map(r => r.comparison.category))];
  const groups = categories.map(key => {
    const members = studies.filter(r => r.comparison.category === key);
    return '<details class="screen-group"><summary>' + escapeHTML(label(key || 'Other comparisons')) + ' (' + members.length + ')</summary>' +
      '<ol>' + members.map(r => {
        const c = r.comparison;
        return '<li><h4>' + escapeHTML(r.author + ' · ' + r.date) + '</h4><p>' +
          escapeHTML(c.population) + '. ' + escapeHTML(c.comparator) + '</p><p><b>Finding</b> · ' +
          escapeHTML(c.result) + '</p><p><b>Comparison with the trial</b> · ' + escapeHTML(c.fit) +
          '</p><p>' + paperLink(r.pmid, r.title) + (publicationURL(c.source) ? ' · <a target="_blank" rel="noopener noreferrer" href="' +
          escapeHTML(publicationURL(c.source)) + '">Publisher’s report' + uiIcon("arrow-up-right") + '</a>' : '') + '</p></li>';
      }).join('') + '</ol></details>';
  }).join('');
  const anchor = reference.comparison;
  return '<section class="comparison-studies"><h2>Which studies can we compare?</h2><p class="form-hint">Imported comparison notes · unverified</p><p><b>Reference study</b> · ' +
    paperLink(reference.pmid, reference.author + ' ' + reference.date) + '</p><p>' +
    escapeHTML(anchor.population) + '. ' + escapeHTML(anchor.comparator) + ' ' + escapeHTML(anchor.result) +
    '</p><p class="form-hint">' + escapeHTML(anchor.fit) + '</p>' +
    (anchor.coverage ? '<p>' + escapeHTML(anchor.coverage) + '</p>' : '') + groups +
    '<p class="form-hint">Expand a group to inspect its notes and sources.</p></section>';
}

function reviewHTML(result, busy) {
  const run = '<button type="button" class="secondary" data-pubmed-run="' + escapeHTML(result.id) + '"' +
    (busy ? ' disabled' : '') + '>' + (busy ? 'Searching PubMed…' : result.searched_at ? 'Refresh PubMed search' : 'Run PubMed review') + '</button>';
  const query = '<p><b>Exact PubMed query</b></p><p class="lc-source-text">' + escapeHTML(result.query) + '</p>';
  const method = '<details class="screen-group"><summary>Search and eligibility</summary><p>' + escapeHTML(result.criteria) +
    '</p>' + query +
    (result.method ? '<p>' + escapeHTML(result.method) + '</p>' : '') + '</details>';
  const intro = '<article class="pubmed-results"><header class="rep-intro"><div class="eyebrow">Research results</div><h1>' +
    escapeHTML(result.question) + '</h1></header>';
  const trial = (result.trial_results || []).map(trialResultsHTML).join('') +
    '<div class="trial-finder"><button type="button" class="secondary" data-find-trials="' + escapeHTML(result.id) + '">' + uiIcon("search") + 'Find registered trials with results</button>' +
    '<span class="data-id"><input data-trial-id placeholder="NCT01234567" aria-label="ClinicalTrials.gov ID"><button type="button" class="secondary" data-add-trial="' +
    escapeHTML(result.id) + '">add trial</button></span><div class="trial-found" aria-live="polite"></div></div>';
  const needsSummary = result.searched_at && !result.counts.pending && result.counts.included > 0 && !result.summary?.length;
  const screen = result.searched_at && (result.counts.pending || needsSummary) ? '<button type="button" class="primary" data-screen-review="' + escapeHTML(result.id) + '"' +
    (busy ? ' disabled' : '') + '>' + (needsSummary ? 'Request AI summary' : 'Screen pending papers with AI') + '</button>' : '';
  const provenance = result.searched_at ? '<p class="form-hint provenance">Screening by: ' + escapeHTML((result.screened_by || []).join('; ') || 'not screened yet') +
    (result.summary_by ? ' · Summary by: ' + escapeHTML(result.summary_by) : '') + '</p>' : '';
  const gaps = (result.gaps || []).length ? '<section><h3>What no included study answers</h3><ul>' +
    result.gaps.map(g => '<li>' + escapeHTML(g) + '</li>').join('') + '</ul></section>' : '';
  if (!result.searched_at) return intro + query + run + trial + fitHTML(result.fit, false) + '</article>';
  const summary = (result.summary || []).map(s => '<section><h3>' + escapeHTML(s.title) + '</h3><p>' + escapeHTML(s.text) +
    '</p><small>' + s.pmids.map(id => {const r=result.rows.find(x=>x.pmid===id); return paperLink(id,r ? r.author+' '+r.date : id);}).join(' · ') + '</small></section>').join('') + gaps;
  const comparisons = summary && result.rows.every(r => r.status !== 'included' || r.comparison) ?
    studyComparisonHTML(result.rows) : '';
  const synthesis = summary ? '<div class="panel review-summary"><h2>' +
    (comparisons ? 'What the studies say together' : 'What the evidence says') + '</h2>' + summary + '</div>' :
    '<p>' + (result.screening_notice ? escapeHTML(result.screening_notice) + ' ' : '') +
    (result.counts.pending ? 'Read each abstract to record your own decision, or request AI screening.' :
      result.counts.included ? 'Included papers are listed below. You can request a summary.' : 'Review your saved citations below.') + '</p>' + screen;
  const retained = summary && result.screening_notice ? '<p role="status">' + escapeHTML(result.screening_notice) +
    ' Your saved summary is shown.</p>' : '';
  return intro + retained + screeningAgreement(result.agreement) + '<p class="section-sub">Literature search · ' + escapeHTML(result.searched_at.slice(0,10)) + ' · ' + result.total +
    ' records · ' + result.counts.included + ' included · ' + result.counts.excluded + ' excluded' +
    (result.counts.uncertain ? ' · ' + result.counts.uncertain + ' need full text' : '') +
    (result.counts.pending ? ' · ' + result.counts.pending + ' await screening' : '') + '</p>' + provenance +
    (comparisons ? synthesis + comparisons + trial + fitHTML(result.fit, false) : trial + fitHTML(result.fit, false) + synthesis) +
    '<h2>Which papers counted?</h2>' + screenGroup(result,"included","Included") +
    screenGroup(result,"excluded","Excluded and why") + screenGroup(result,"uncertain","Need full text") +
    screenGroup(result,"pending","Awaiting screening") + method + run + '</article>';
}

async function openReviewResults(id, run=false) {
  if (!/^[0-9a-f]{64}$/.test(id || "")) { content.textContent = "Choose a saved research question from My research."; return; }
  const key = '#review/' + id;
  const paint = html => { if (location.hash === key) content.innerHTML = html; };
  if (activeReviews.has(id)) return;
  if (reviewCache.has(id)) {
    paint(reviewHTML(reviewCache.get(id), run));
    if (!run) return;
  } else paint('<p role="status">Loading your research question…</p>');
  activeReviews.add(id);
  try {
    const result = await api('/api/research/review-plans/' + id + '/pubmed', run ? {} : undefined);
    reviewCache.set(id, result);
    paint(reviewHTML(result, false));
  } catch (error) {
    paint((reviewCache.has(id) ? reviewHTML(reviewCache.get(id), false) : '') +
      '<p role="alert">' + escapeHTML(error.message) + '</p>');
  } finally { activeReviews.delete(id); }
}

document.addEventListener("click", async e => {
  const button = e.target.closest("[data-pubmed-run]");
  if (button) openReviewResults(button.dataset.pubmedRun, true);
  const manual = e.target.closest("[data-standalone-screen]");
  if (manual) {
    const id = manual.dataset.standaloneScreen;
    manual.disabled = true;
    try {
      const review = await api('/api/research/review-plans/' + id + '/manual-screen/' + encodeURIComponent(manual.dataset.pmid),
        {status: manual.dataset.status, previous_status: manual.dataset.prior, digest: manual.dataset.digest});
      reviewCache.set(id, review);
      await openReviewResults(id);
    } catch (error) {
      manual.disabled = false;
      manual.closest('.lc-screen-action').querySelector('.form-error').textContent = error.message;
    }
    return;
  }
  const screen = e.target.closest("[data-screen-review]");
  if (screen) {
    const id = screen.dataset.screenReview;
    screen.disabled = true;
    screen.textContent = 'Screening the abstracts… keep this tab open';
    try {
      await api('/api/research/review-plans/' + id + '/screen', {});
      reviewCache.delete(id);
      await openReviewResults(id);
    } catch (error) { screen.disabled = false; screen.textContent = error.message; }
  }
  const find = e.target.closest("[data-find-trials]");
  if (find) {
    const slot = find.closest('.trial-finder').querySelector('.trial-found');
    slot.textContent = 'Searching ClinicalTrials.gov for trials with posted results…';
    try {
      const found = await api('/api/research/review-plans/' + find.dataset.findTrials + '/trials');
      slot.innerHTML = found.trials.length ? '<ul class="data-list">' + found.trials.map(t => '<li class="data-card"><div><b>' + escapeHTML(t.title) +
        '</b><small>' + escapeHTML([t.id, t.phase, t.status, t.enrolled ? t.enrolled + ' enrolled' : ''].filter(Boolean).join(' · ')) +
        '</small></div><div class="data-actions"><a href="' + escapeHTML(t.url) + '" target="_blank" rel="noopener noreferrer">registry' + uiIcon("arrow-up-right") + '</a>' +
        '<button type="button" class="primary" data-add-trial="' + escapeHTML(find.dataset.findTrials) + '" data-nct="' + escapeHTML(t.id) + '">add results</button></div></li>').join('') + '</ul>' :
        '<p>No registered trials with posted results matched "' + escapeHTML(found.terms) + '".</p>';
    } catch (error) { slot.textContent = error.message; }
  }
  const add = e.target.closest("[data-add-trial]");
  if (add) {
    const nct = add.dataset.nct || add.closest('.trial-finder').querySelector('[data-trial-id]').value.trim();
    add.disabled = true;
    try {
      await api('/api/research/review-plans/' + add.dataset.addTrial + '/trial-results/' + encodeURIComponent(nct), {});
      reviewCache.delete(add.dataset.addTrial);
      openReviewResults(add.dataset.addTrial);
    } catch (error) { add.disabled = false; add.textContent = error.message; }
  }
});
