"use strict";

const frameSteps = {shortlist:"Shortlist", check:"Check the gaps", compare:"Compare"};
const frameCriteria = {
  feasible:"Feasible", interesting:"Interesting", novel:"Novel", ethical:"Ethical", relevant:"Relevant",
  certainty:"Certainty of existing evidence", equity:"Equity (PROGRESS-Plus)",
};
const frameGrades = {strong:"Strong", ok:"OK", weak:"Weak", unknown:"Unknown"};
const frameVerdicts = {
  "confirmed gap":"Gap supported by this check", "partly answered":"Partly studied",
  "already answered":"Already studied", "could not check":"Could not check",
};

function frameAction(action, title, {ref = "", primary = false, disabled = false} = {}) {
  return '<button type="button" class="' + (primary ? 'primary' : 'secondary') + '" data-frame-action="' +
    escapeHTML(action) + '"' + (ref ? ' data-frame-ref="' + escapeHTML(ref) + '"' : '') +
    (disabled ? ' disabled' : '') + '>' + escapeHTML(title) + '</button>';
}

function frameStepsView(step, state, project) {
  return '<nav aria-label="Steps in Frame"><ol class="frame-steps guide-steps' + (project ? ' brief-steps' : '') + '">' + Object.entries(frameSteps).map(([key, title]) =>
    '<li' + (key === step ? ' aria-current="step"' : '') + '><button type="button" data-frame-step="' + key + '"' +
    (key === "check" && !state.pins.length || key === "compare" && state.pins.length < 2 ? ' disabled' : '') +
    '>' + escapeHTML(title) + '</button></li>').join("") +
    (project ? '<li>' + (state.selection ? '<a href="' + lcHref(project.id, "frame/brief") + '">Draft study briefs</a>' :
      '<button type="button" disabled>Draft study briefs</button>') + '</li><li>' + (project.study_brief?.draft || project.journey?.artifacts?.frame ?
      '<a href="' + lcHref(project.id, "frame/brief/lock") + '">Lock one</a>' : '<button type="button" disabled>Lock one</button>') +
      '</li>' : '') + '</ol></nav>';
}

function frameSourceLink(source, text) {
  const value = String(source || "");
  const pmid = value.match(/^(?:PMID\s*)?(\d+)$/i);
  if (pmid) return ' <a class="lc-cite" href="https://pubmed.ncbi.nlm.nih.gov/' + pmid[1] +
    '/" target="_blank" rel="noopener noreferrer">' + escapeHTML(text || "PMID " + pmid[1]) + '</a>';
  if (/^NCT\d{8}$/.test(value)) return '<a class="lc-cite" href="https://clinicaltrials.gov/study/' + value +
    '" target="_blank" rel="noopener noreferrer">' + escapeHTML(text || value) + '</a>';
  if (/^PMC\d+$/.test(value)) return '<a class="lc-cite" href="https://pmc.ncbi.nlm.nih.gov/articles/' + value +
    '/" target="_blank" rel="noopener noreferrer">' + escapeHTML(text || value) + '</a>';
  return escapeHTML(text || value);
}

function frameReceipts(receipts, ids = null) {
  const items = (receipts || []).filter(item => ids === null || ids.includes(item.id));
  if (!items.length) return "";
  const view = item => {
    const source = typeof item.source === "string" ? item.source : "";
    const citation = /^(?:PMID\s*)?\d+$|^(?:NCT|PMC)\d+$/i.test(item.id || "") ? item.id : "";
    const id = item.pmid || item.nct_id || item.pmcid || citation || source;
    return '<li>' + (id || item.title ? frameSourceLink(id, item.title) : 'Saved check') +
      (item.location ? '<small>' + escapeHTML(item.location) + '</small>' : '') +
      (item.quote ? '<blockquote>' + escapeHTML(item.quote) + '</blockquote>' : '') +
      (!item.quote && (item.summary || item.detail) ? '<p>' + escapeHTML(item.summary || item.detail) + '</p>' : '') + '</li>';
  };
  return '<details class="frame-receipts lc-disclosure"><summary>See evidence</summary><ul class="lc-list">' +
    items.flatMap(item => item.sources?.length ? [item, ...item.sources] : [item]).map(view).join("") + '</ul></details>';
}

function framePinStatus(item) {
  if (item.status === "missing") return "No longer in the evidence map";
  if (item.status === "changed") return "Evidence changed since this was pinned";
  if (item.status === "waiting") return "Waiting for the current evidence map";
  return "";
}

function frameComparisonContext(item) {
  const {exposure, comparison, time_frame, population, species, strain, sex, setting, population_scale} = item.fields || {};
  const populationDetails = [population, species, strain, sex].filter(Boolean);
  return [exposure, comparison ? "vs " + comparison : "", time_frame, ...new Set(populationDetails), setting, population_scale]
    .filter(Boolean).join(" · ");
}

function frameComparisonLabel(item) {
  return [item.title, frameComparisonContext(item)].filter(Boolean).join(" · ");
}

function frameItemHeader(item, heading = "h3") {
  const labels = [item.source === "researcher" ? "Researcher idea (not from the evidence map)" : "",
    item.pinned_by && item.pinned_by !== "researcher" ? "AI suggested" : "", framePinStatus(item)].filter(Boolean);
  const context = frameComparisonContext(item);
  return '<' + heading + '>' + escapeHTML(item.title) + '</' + heading + '>' +
    (context ? '<p class="frame-context">' + escapeHTML(context) + '</p>' : '') +
    (labels.length ? '<p class="frame-marker-row">' + labels.map(text => '<span class="frame-marker">' +
      escapeHTML(text) + '</span>').join("") + '</p>' : '') +
    (item.pinned_by && item.pinned_by !== "researcher" ? '<p class="lc-by">' + escapeHTML(item.pinned_by) + '</p>' : '');
}

function frameItemCard(item, kind, state) {
  const parked = kind === "parked";
  const pinned = kind === "pinned";
  const note = pinned || parked ? '<details class="frame-note lc-disclosure"><summary>' + (item.note ? 'Edit note' : 'Add a note') +
    '</summary><form data-frame-form="note" data-frame-ref="' + escapeHTML(item.ref) + '"><label>Research note' +
    '<textarea name="note" rows="3" maxlength="1000">' + escapeHTML(item.note) + '</textarea></label>' +
    '<button class="secondary" type="submit">Save note</button></form></details>' : '';
  return '<article class="frame-item" data-frame-item="' + escapeHTML(item.ref) + '">' + frameItemHeader(item) +
    (item.reason ? '<p>' + escapeHTML(item.reason) + '</p>' : '') + frameReceipts(item.receipts) +
    (item.note ? '<p class="frame-context"><strong>Research note</strong> ' + escapeHTML(item.note) + '</p>' : '') +
    '<div class="frame-actions">' + (pinned ? frameAction("park", "Park", {ref:item.ref}) :
      frameAction("pin", parked ? "Pin again" : "Pin", {ref:item.ref})) +
    (pinned && frameSelected(state, item.ref) ? '<span class="frame-marker">Chosen for a brief</span>' : '') + '</div>' + note + '</article>';
}

function frameSelected(state, ref) {
  return (typeof state.selection === "string" ? state.selection : state.selection?.ref) === ref;
}

function frameQuestionFields(project, lens) {
  if (lens !== "public_health") return project.study_flow.question_fields;
  return {population:"People or population", exposure:"Exposure or policy", comparison:"Comparison group or setting",
    outcomes:"Health outcomes", time_frame:"Time frame", setting:"Setting", population_scale:"Population scale"};
}

function frameIdeaForm(project, lens) {
  const publicHealth = lens === "public_health";
  const fields = Object.entries(frameQuestionFields(project, lens)).map(([name, label]) => '<label>' + escapeHTML(label) +
    '<input name="field-' + escapeHTML(name) + '" maxlength="300"></label>').join("");
  return '<details class="frame-idea lc-disclosure"><summary>Add my own idea</summary>' +
    '<form data-frame-form="idea"><label>What would you like to study?<textarea name="title" rows="3" maxlength="500" required></textarea></label>' +
    '<details class="lc-disclosure"><summary>' + (publicHealth ? 'Add population details (PECO) ' : 'Add population, exposure, comparison or outcome ') +
    tip(publicHealth ? "PECO means population, exposure, comparison and outcome. Add the setting and population scale to say where and at what level the study applies." :
      "These optional fields describe who, what and when you want to study. Researchers often call this PICO or PECO.") +
    '</summary><div class="frame-fields">' + fields + '</div></details>' +
    '<button class="primary" type="submit">Add to the shortlist</button></form></details>';
}

function frameCoverageView(coverage) {
  if (!coverage) return '';
  if (coverage.review_scope === "exploratory" || coverage.review_scope === "comprehensive") {
    const scope = coverage.review_scope === "exploratory" ? "Exploratory review." : "Comprehensive screening of the retrieved pool.";
    const screened = Number.isInteger(coverage.screened) && Number.isInteger(coverage.discovered) ?
      ' Eligibility decisions cover ' + escapeHTML(coverage.screened) + ' of ' + escapeHTML(coverage.discovered) + ' discovered papers.' : '';
    const capped = coverage.provider_capped ? ' The provider reported additional matches beyond the retrieved pool.' : '';
    return '<p class="lc-partial-map"><strong>' + scope + '</strong>' + screened + capped +
      ' Frame uses ' + escapeHTML(coverage.verified) + ' verified extractions from ' + escapeHTML(coverage.included) +
      ' included papers.</p>';
  }
  return '<p class="lc-partial-map">Frame uses ' + escapeHTML(coverage.verified) + ' verified extractions from ' +
    escapeHTML(coverage.included) + ' included papers. Later extractions may change these opportunities.</p>';
}

function frameShortlistView(project, state, requestedPlan) {
  const occupied = [...state.pins, ...state.parked];
  const recommendations = state.recommendations.filter(item => !occupied.some(pin => pin.ref === item.ref) && item.ref !== state.focused?.ref);
  const focused = state.focused && !occupied.some(pin => pin.ref === state.focused.ref) ?
    lcPanel("Comparison from Know", frameItemCard(state.focused, "suggested", state) + '<a href="' +
      lcJourneyHref(project, "know/" + state.focused.plan_id) + '">Back to this comparison in Know</a>') :
    requestedPlan && !state.focused ? lcPanel("Comparison from Know", '<p>This comparison is no longer available to pin from this evidence map.</p>' +
      '<a href="' + lcJourneyHref(project, "know/" + requestedPlan) + '">Back to this comparison in Know</a>') : '';
  const links = '<div class="frame-actions"><a class="secondary" href="' + lcHref(project.id, "know/matrix") + '">' +
    (state.total ? 'Show all ' + escapeHTML(state.total) + ' opportunities in Know' : 'Open the evidence map') + '</a>' +
    '<a class="secondary" href="' + lcHref(project.id, "ask") + '">Review search terms in Ask</a></div>';
  return focused + lcPanel('Shortlist', '<div class="frame-section-head"><p>Choose up to five comparisons to check. Park any you want to keep for later.</p>' +
    '<span class="frame-marker">' + state.pins.length + ' of 5 pinned</span></div>' +
    '<div class="frame-items">' + (state.pins.length ? state.pins.map(item => frameItemCard(item, "pinned", state)).join("") :
      '<p>Pin a suggestion or add your own study idea.</p>') + '</div>' + frameIdeaForm(project, state.lens) +
    '<div class="frame-actions">' + frameAction("goto-check", "Go ahead: check the gaps", {primary:true, disabled:!state.pins.length}) + '</div>') +
    lcPanel('Suggestions from the evidence map', (!state.ready ? '<p>Complete the search and evidence review in Know to get suggestions.</p>' :
      state.total ? '<p>These comparisons use the order and supporting papers from Know.</p>' :
        '<p>Your evidence map found no clear gaps. Add your own idea, or go back to Ask and broaden the search.</p>') +
      (state.ready && state.total && !state.suggested ? '<div class="frame-actions">' + frameAction("suggest", "Ask Hippo for AI suggestions", {
        disabled:state.pins.length >= 5 || state.job?.status === "running"}) + '</div>' : '') +
      '<div class="frame-items">' + (recommendations.length ? recommendations.map(item => frameItemCard(item, "suggested", state)).join("") :
        state.total ? '<p>All highlighted comparisons are already pinned or parked.</p>' : '') + '</div>' + links) +
    (state.parked.length ? lcPanel('Parked comparisons', '<div class="frame-items">' +
      state.parked.map(item => frameItemCard(item, "parked", state)).join("") + '</div>') : '');
}

function frameRatingControl(check, key, ref) {
  if (!check.fingerprint) return "";
  const override = check.overrides?.[key];
  const options = Object.entries(frameGrades).map(([value,title]) => '<option value="' + value + '"' +
    ((override?.rating || check.ratings?.[key]?.rating) === value ? ' selected' : '') + '>' + title + '</option>').join("");
  return '<details class="lc-disclosure frame-override"><summary>' + (override ? 'Edit your judgement' : 'Record your judgement') +
    '</summary><form data-frame-form="override" data-frame-ref="' + escapeHTML(ref) + '" data-frame-criterion="' + key +
    '" data-frame-fingerprint="' + escapeHTML(check.fingerprint) + '"><label>Rating<select name="rating">' + options +
    '</select></label><label>Reason<textarea name="reason" rows="3" maxlength="500" required>' +
    escapeHTML(override?.reason) + '</textarea></label><button class="secondary" type="submit">Save judgement</button></form></details>';
}

function frameRating(check, key, ref, editable = false) {
  const rating = check?.ratings?.[key];
  if (!rating) return '<p class="frame-context">Awaiting a check.</p>';
  const override = check.overrides?.[key];
  const factors = key === "equity" && rating.factors?.length ?
    '<p><strong>Factors named in the cited excerpt</strong> ' + rating.factors.map(escapeHTML).join(" · ") + '</p>' +
    '<p class="frame-context">A factor mentioned in a source is a starting point for checking who is represented and whether outcomes or access differ.</p>' : '';
  return '<p class="frame-rating" data-rating="' + escapeHTML(rating.rating) + '"><strong>' +
    escapeHTML(frameGrades[rating.rating] || "Unknown") + '</strong></p><p>' + escapeHTML(rating.reason) + '</p>' +
    '<p class="lc-by">' + escapeHTML(rating.by || check.by || "Unverified") + '</p>' +
    (rating.excerpt_by ? '<p class="lc-by">Excerpt selected by ' + escapeHTML(rating.excerpt_by) + '</p>' : '') +
    factors + frameReceipts(check.receipts, rating.receipts || []) +
    (override ? '<div class="frame-judgement"><strong>Researcher judgement · ' + escapeHTML(frameGrades[override.rating] || "Unknown") +
      '</strong><p>' + escapeHTML(override.reason) + '</p></div>' : '') + (editable ? frameRatingControl(check, key, ref) : '');
}

function frameVerdict(check) {
  if (!check) return '<p class="frame-context">Awaiting a check.</p>';
  return '<p class="frame-verdict" data-frame-verdict="' + escapeHTML(check.verdict) + '"><strong>' +
    escapeHTML(frameVerdicts[check.verdict] || "Could not check") + '</strong></p>' +
    (check.verdict_reason || check.reason ? '<p>' + escapeHTML(check.verdict_reason || check.reason) + '</p>' : '') +
    '<p class="lc-by">' + escapeHTML(check.by || "Unverified") + '</p>' + frameReceipts(check.receipts, check.verdict_receipts || []);
}

function frameFeasibility(check) {
  const result = check?.feasibility;
  if (!result) return '<p class="frame-context">Awaiting a check.</p>';
  const info = [result.needs, result.questions].flat().filter(Boolean);
  return (info.length ? '<ul class="lc-list">' + info.map(row => '<li>' + escapeHTML(row) + '</li>').join("") + '</ul>' : '') +
    (result.time_band ? '<p><strong>Time</strong> ' + escapeHTML(result.time_band) + '</p>' : '') +
    (result.cost_band ? '<p><strong>Cost band</strong> ' + escapeHTML(result.cost_band) + '</p>' : '') +
    frameReceipts(check.receipts, result.receipts || []);
}

function frameEthicsQuestions(check) {
  const questions = (check?.feasibility?.ethics_questions || []).filter(item => item.detail);
  return questions.length ? '<details class="lc-disclosure"><summary>Ethics questions to resolve</summary><ul class="lc-list">' +
    questions.map(item => '<li>' + escapeHTML(item.detail) + '</li>').join("") + '</ul></details>' : '';
}

function frameCriterionKeys(state) {
  return Object.keys(frameCriteria).filter(key => key !== "equity" || state.lens === "public_health");
}

function frameEquityHelp() {
  return " " + tip("PROGRESS-Plus helps you consider differences by where people live, race or ethnicity, culture or language, work, gender or sex, religion, education, economic resources, social connections and other factors such as age or disability.");
}

function frameCheckCard(item, check, state) {
  const current = !framePinStatus(item) && !check?.stale;
  const untested = check?.why_untested || [];
  return '<article class="frame-item" aria-label="' + escapeHTML(frameComparisonLabel(item)) +
    '" data-frame-item="' + escapeHTML(item.ref) + '">' + frameItemHeader(item) +
    (!current && check ? '<p role="note">This check used earlier inputs. Check the current comparison again before using these results.</p>' : '') +
    frameVerdict(check) + (check?.verdict === "already answered" ? '<div class="frame-actions">' + frameAction("park", "Park it", {ref:item.ref}) + '</div>' : '') +
    (untested.length ? '<div><h4>Why might it be untested?</h4><ul class="lc-list">' + untested.map(entry => '<li><p>' +
      escapeHTML(entry.reason) + '</p><p class="lc-by">' + escapeHTML(entry.by || check.by || "Unverified") + '</p>' +
      frameReceipts(check.receipts, entry.receipts || []) + '</li>').join("") + '</ul></div>' : '') +
    (check ? '<dl class="frame-ratings">' + frameCriterionKeys(state).map(key => '<div data-frame-rating="' + key + '"><dt>' + frameCriteria[key] +
      (key === "equity" ? frameEquityHelp() : "") +
      '</dt><dd>' + frameRating(check, key, item.ref, current) + (key === "ethical" ? frameEthicsQuestions(check) : '') +
      '</dd></div>').join("") + '</dl><h4>Quick feasibility</h4>' +
      frameFeasibility(check) : '') + '</article>';
}

function frameChooseButton(state, item) {
  const selected = frameSelected(state, item.ref);
  return selected ? '<strong class="frame-marker">Chosen for a brief</strong>' : frameAction("choose", "Choose this to frame", {
    ref:item.ref, primary:true, disabled:Boolean(framePinStatus(item) || state.checks?.[item.ref]?.stale || !state.checks?.[item.ref]),
  });
}

function frameCheckView(state) {
  const checkable = state.pins.some(item => !framePinStatus(item));
  const cards = state.pins.map(item => frameCheckCard(item, state.checks?.[item.ref], state));
  return lcPanel('Check the gaps', '<p>Search for the exact comparisons and review how feasible and worthwhile each study may be. ' +
    'An empty evidence-map cell is a reason to check.</p>' + (state.lens === "public_health" ?
      '<p>Look for differences in health burden or access, and check which groups and settings the evidence covers.</p>' : '') + '<p>FINER ' +
    tip("FINER stands for Feasible, Interesting, Novel, Ethical and Relevant.") +
    ' <span class="frame-context">· Certainty is an informal summary of the saved evidence.</span></p>' +
    '<div class="frame-actions">' + frameAction("check", "Check the gaps", {primary:true, disabled:!checkable || state.job?.status === "running"}) +
    frameAction("goto-shortlist", "Back to shortlist") + '</div><div class="frame-items">' + cards.join("") + '</div>' +
    '<div class="frame-actions">' + (state.pins.length > 1 ? frameAction("goto-compare", "Go ahead: compare", {primary:true}) :
      state.pins.length === 1 ? frameChooseButton(state, state.pins[0]) : '') + '</div>');
}

function frameRankedIssues(challenge) {
  const severity = {high:0, moderate:1, low:2};
  return [...(challenge?.issues || [])].sort((a, b) => (severity[a.severity] ?? 3) - (severity[b.severity] ?? 3));
}

function frameCompareRows(item, state) {
  const check = state.checks?.[item.ref];
  const challenge = state.challenges?.[item.ref];
  const issues = frameRankedIssues(challenge);
  const routes = (check?.routes || []).map(route => '<li>' + escapeHTML(route.label || route.name || route) + '</li>').join("");
  return [
    ['Gap verdict', frameVerdict(check)],
    ...frameCriterionKeys(state).map(key => [frameCriteria[key], frameRating(check, key, item.ref)]),
    ['Quick feasibility', frameFeasibility(check)],
    ['Possible study routes', routes ? '<ul class="lc-list">' + routes + '</ul>' : '<p class="frame-context">Awaiting a check.</p>'],
    ['Top risk', issues.length ? '<p>' + escapeHTML(issues[0].reason) + '</p><p class="lc-by">' +
      escapeHTML(challenge.by || "Unverified") + '</p>' + frameReceipts(challenge.receipts, issues[0].receipts || []) :
      '<p class="frame-context">Ask for a challenge to explore what could go wrong.</p>'],
  ];
}

function frameChallenge(challenge) {
  if (!challenge) return "";
  const issues = frameRankedIssues(challenge);
  const content = issues.length ? '<ol class="lc-list">' + issues.map(item => '<li>' +
    (item.severity ? '<strong>' + escapeHTML(item.severity) + ' priority</strong>' : '') +
    '<p>' + escapeHTML(item.reason) + '</p>' + frameReceipts(challenge.receipts, item.receipts || []) + '</li>').join("") + '</ol>' :
    '<p>' + escapeHTML(challenge.reason || "The challenge could not be completed.") + '</p>';
  return '<details class="lc-disclosure frame-challenge"><summary>Review the challenge</summary><p class="lc-by">' +
    escapeHTML(challenge.by || "Unverified") + '</p>' +
    (challenge.stale ? '<p>This challenge used earlier inputs.</p>' : '') + content + '</details>';
}

function frameCompareView(state) {
  const count = state.pins.length;
  const canChallenge = state.pins.filter(item => !framePinStatus(item)).length >= 2 && state.job?.status !== "running";
  const cards = state.pins.map(item => {
    const rows = frameCompareRows(item, state);
    const challenge = state.challenges?.[item.ref];
    return '<article class="frame-compare-card" aria-label="' + escapeHTML(frameComparisonLabel(item)) +
      '" data-frame-item="' + escapeHTML(item.ref) + '">' +
      '<div class="frame-compare-title">' + frameItemHeader(item, "p") +
      (state.checks?.[item.ref]?.stale ? '<p class="frame-marker">Earlier gap check</p>' : '') +
      (challenge?.stale ? '<p class="frame-marker">Earlier challenge</p>' : '') + '</div>' + rows.map(([title,html]) =>
      '<div class="frame-compare-row" data-frame-row="' + escapeHTML(title) + '"><strong>' + escapeHTML(title) + '</strong>' +
      (title === frameCriteria.equity ? frameEquityHelp() : "") +
      html + '</div>').join("") +
      '<div class="frame-compare-row">' + frameChallenge(challenge) + '<div class="frame-actions">' +
      frameAction("challenge", "Challenge this", {ref:item.ref, disabled:Boolean(framePinStatus(item) || !canChallenge)}) +
      frameChooseButton(state, item) + '</div></div></article>';
  }).join("");
  return lcPanel('Compare your shortlist', '<p>Read across the same criteria, then choose the comparison worth turning into a brief.</p>' +
    '<p class="frame-swipe-note"' + (count >= 4 ? ' data-frame-many' : '') + '>Scroll sideways to see each comparison.</p>' +
    '<div class="frame-actions">' + frameAction("goto-check", "Back to gap checks") + '</div>' +
    '<div class="frame-compare" data-frame-compare' +
    (state.lens === "public_health" ? ' data-equity' : '') + ' tabindex="0" role="region" aria-label="Side-by-side comparison">' + cards + '</div>');
}

function frameJobView(job, project) {
  if (!job) return "";
  const text = {check:"Checking the gaps", challenge:"Challenging a comparison", suggest:"Suggesting shortlist pins"}[job.action];
  const caption = job.status === "running" ? text || "Working" : job.status === "done" ? "Finished" : "Review needed";
  return '<div class="frame-job" data-frame-status="' + escapeHTML(job.status) + '"><strong>' + caption + '</strong>' +
    (job.total > 1 && job.status === "running" ? '<progress max="' + escapeHTML(job.total) + '" value="' +
      escapeHTML(job.done || 0) + '" aria-label="Comparisons checked"></progress>' : '') +
    (job.message ? '<p>' + escapeHTML(job.message) + '</p>' : '') +
    '<a class="secondary" href="' + lcHref(project.id) + '">Review project activity</a></div>';
}

function frameLensView(state) {
  const publicHealth = state.lens === "public_health";
  return '<form class="frame-lens" data-frame-form="lens"><label>Review lens<select name="lens" aria-describedby="frame-lens-description"><option value="clinical_lab"' +
    (!publicHealth ? ' selected' : '') + '>Clinical / lab</option><option value="public_health"' +
    (publicHealth ? ' selected' : '') + '>Public health</option></select></label>' +
    '<button class="secondary" type="submit">Use this lens</button><p class="frame-context" id="frame-lens-description">' +
    (publicHealth ? "Focus on population health, who is represented, and what the findings could mean for policy or services." :
      "Focus on patient or animal outcomes, study design and how an exposure might affect them.") +
    ' Each lens keeps separate checks. Saved briefs keep the checks they started from.</p></form>';
}

function frameSwapView(state, candidate) {
  return '<p>Your shortlist is full (5). Choose a comparison to park.</p><p><strong>Adding</strong> ' +
    escapeHTML(frameComparisonLabel(candidate)) + '</p><form data-frame-form="swap"><fieldset><legend>Comparison to park</legend>' +
    state.pins.map(item => {
      const context = frameComparisonContext(item);
      return '<label class="frame-swap-option"><input type="radio" name="replace" value="' + escapeHTML(item.ref) +
        '" required><span><strong>' + escapeHTML(item.title) + '</strong>' +
        (context ? '<small class="frame-context">' + escapeHTML(context) + '</small>' : '') + '</span></label>';
    }).join("") + '</fieldset>' +
    '<button type="submit" class="primary">Swap and pin</button></form>';
}

function frameReasonView(guard, candidate) {
  return '<p>' + escapeHTML(frameComparisonLabel(candidate)) + '</p><p class="lc-journey-warning">' + escapeHTML(guard.warning) + '</p>' +
    '<form data-frame-form="choose"><label>Reason for choosing this comparison<textarea name="reason" rows="3" maxlength="1000" required></textarea></label>' +
    '<button class="primary" type="submit">Save this choice</button></form>';
}

function frameInteractionElements(host) {
  const siblings = new Map();
  const selectors = "details, summary, [data-frame-step], [data-frame-action], form[data-frame-form] :is(input,select,textarea,button)";
  return [...host.querySelectorAll(selectors)].map(node => {
    const item = node.closest("[data-frame-item]")?.dataset.frameItem;
    const row = node.closest("[data-frame-rating],[data-frame-row]")?.dataset;
    const form = node.closest("[data-frame-form]")?.dataset;
    const detail = node.matches("details,summary") ? node.closest("details") : null;
    const caption = detail?.matches(".frame-note,.frame-override") ? detail.className : detail?.querySelector(":scope > summary")?.textContent;
    const key = JSON.stringify([item, row?.frameRating || row?.frameRow, form?.frameForm, form?.frameCriterion, caption,
      node.tagName, node.name, node.dataset.frameStep, node.dataset.frameAction, node.dataset.frameRef]);
    const ordinal = siblings.get(key) || 0;
    siblings.set(key, ordinal + 1);
    return [key + ordinal, node];
  });
}

function frameCaptureInteraction(host) {
  const focused = document.activeElement;
  const drafts = new Map();
  const disclosure = new Map();
  let focus, selection;
  for (const [key, node] of frameInteractionElements(host)) {
    if (node === focused) {
      focus = key;
      if (typeof node.selectionStart === "number") selection = [node.selectionStart, node.selectionEnd, node.selectionDirection];
    }
    if (node.tagName === "DETAILS") disclosure.set(key, node.open);
    if (node.matches("input,textarea,select")) {
      const saved = node.tagName === "SELECT" ? [...node.options].find(option => option.defaultSelected)?.value ?? node.options[0]?.value :
        node.defaultValue;
      if (node.value !== saved) drafts.set(key, node.value);
    }
  }
  return {drafts, disclosure, focus, selection};
}

function frameRestoreInteraction(host, {drafts, disclosure, focus, selection}) {
  const controls = new Map(frameInteractionElements(host));
  for (const [key, open] of disclosure) if (controls.has(key)) controls.get(key).open = open;
  for (const [key, value] of drafts) if (controls.has(key)) controls.get(key).value = value;
  const focused = controls.get(focus);
  if (focused) {
    focused.focus({preventScroll:true});
    if (selection) focused.setSelectionRange(...selection);
  }
}

function openFrameStage(project, live, requestedStep, requestedPlan) {
  const root = content.querySelector("#frame-stage");
  if (!root) return;
  const path = lcPath(project.id, "/frame");
  const loadPath = requestedPlan ? path + "?plan_id=" + encodeURIComponent(requestedPlan) : path;
  root.innerHTML = '<div data-frame-job role="status" aria-live="polite"></div><p class="form-error" data-frame-error role="alert"></p>' +
    '<div data-frame-work><p role="status">Opening the shortlist…</p></div>' +
    '<dialog class="frame-dialog" aria-labelledby="frame-dialog-title"><header class="dialog-head"><h2 id="frame-dialog-title"></h2>' +
    '<form method="dialog"><button class="secondary">Cancel</button></form></header><div data-frame-dialog-body></div>' +
    '<p class="form-error" data-frame-dialog-error role="alert"></p></dialog>';
  const host = root.querySelector("[data-frame-work]");
  const progress = root.querySelector("[data-frame-job]");
  const error = root.querySelector("[data-frame-error]");
  const dialog = root.querySelector("dialog");
  const dialogError = dialog.querySelector("[data-frame-dialog-error]");
  let state, step = "shortlist", pending, timer, busy = false;
  const active = () => live() && root.isConnected;

  function setStep(key) {
    step = key;
    paint();
    const selected = host.querySelector('[aria-current="step"] button');
    selected?.focus({preventScroll:true});
    selected?.scrollIntoView({block:"nearest"});
  }

  function paint({preserve = false} = {}) {
    if (step === "compare" && state.pins.length < 2) step = "check";
    if (step === "check" && !state.pins.length) step = "shortlist";
    const scroller = host.querySelector("[data-frame-compare]")?.scrollLeft || 0;
    const interaction = preserve ? frameCaptureInteraction(host) : null;
    const current = step === "shortlist" ? frameShortlistView(project, state, requestedPlan) : step === "check" ? frameCheckView(state) : frameCompareView(state);
    host.innerHTML = frameCoverageView(state.coverage) + frameStepsView(step, state, project) + frameLensView(state) + current +
      (state.selection ? '<div class="frame-summary"><p role="status">Your chosen comparison is saved.</p><a class="primary" href="' +
        lcHref(project.id, "frame/brief") + '">Draft study briefs</a></div>' : '');
    const comparison = host.querySelector("[data-frame-compare]");
    if (comparison) comparison.scrollLeft = scroller;
    if (interaction) frameRestoreInteraction(host, interaction);
    progress.innerHTML = frameJobView(state.job, project);
  }

  function schedule() {
    clearTimeout(timer);
    if (state.job?.status !== "running") return;
    timer = setTimeout(async () => {
      if (!active()) return;
      try {
        const next = await api(loadPath);
        if (!active()) return;
        const running = next.job?.status === "running";
        state = next;
        if (running) progress.innerHTML = frameJobView(state.job, project);
        else paint({preserve:true});
      } catch (problem) {
        if (active()) error.textContent = problem.message;
      } finally {
        if (active()) schedule();
      }
    }, 1500);
  }

  async function submit(endpoint, payload, focusAfter = false) {
    if (busy) return;
    busy = true;
    clearTimeout(timer);
    error.textContent = "";
    dialogError.textContent = "";
    const control = document.activeElement;
    const wasDisabled = control?.disabled;
    if (control?.tagName === "BUTTON") control.disabled = true;
    try {
      const next = await api(path + endpoint, payload);
      if (!active()) return;
      const focused = state.focused;
      state = focused && state.evidence_fingerprint === next.evidence_fingerprint ? {...next, focused} : next;
      if (dialog.open) dialog.close();
      if (payload.action === "choose" && state.selection === payload.ref) {
        location.hash = lcHref(project.id, "frame/brief");
        return;
      }
      paint({preserve:payload.action === "lens" || ["/check", "/challenge", "/suggest"].includes(endpoint)});
      if (focusAfter) host.querySelector('[aria-current="step"] button')?.focus({preventScroll:true});
    } catch (problem) {
      if (active()) (dialog.open ? dialogError : error).textContent = problem.message;
    } finally {
      if (control?.tagName === "BUTTON" && control.isConnected) control.disabled = wasDisabled;
      busy = false;
      if (active()) schedule();
    }
  }

  function openPrompt(title, html, payload) {
    pending = payload;
    dialog.querySelector("h2").textContent = title;
    dialog.querySelector("[data-frame-dialog-body]").innerHTML = html;
    dialogError.textContent = "";
    dialog.showModal();
  }

  root.addEventListener("click", event => {
    const button = event.target.closest("[data-frame-step],[data-frame-action]");
    if (!button || button.disabled || !state) return;
    const {frameStep, frameAction:action, frameRef:ref} = button.dataset;
    if (frameStep || action.startsWith("goto-")) {
      setStep(frameStep || action.slice(5));
      return;
    }
    const revision = state.revision;
    if (["check", "challenge", "suggest"].includes(action)) {
      if (action === "check") setStep("check");
      void submit("/" + action, ref ? {revision, ref} : {revision});
      return;
    }
    if (action === "pin" && state.pins.length >= 5) {
      const item = [state.focused, ...state.recommendations, ...state.parked].find(row => row?.ref === ref);
      if (item) openPrompt("Swap a pinned comparison", frameSwapView(state, item), {action:"swap", revision, ref});
      return;
    }
    if (action === "choose" && state.guard?.required) {
      const item = state.pins.find(row => row.ref === ref);
      if (item) openPrompt("Confirm your choice", frameReasonView(state.guard, item), {action, revision, ref});
      return;
    }
    void submit("", {action, revision, ref}, true);
  });

  root.addEventListener("submit", event => {
    const form = event.target.closest("[data-frame-form]");
    if (!form || !state) return;
    event.preventDefault();
    const {frameForm:action, frameRef:ref, frameCriterion:criterion, frameFingerprint:fingerprint} = form.dataset;
    const fields = new FormData(form);
    const revision = state.revision;
    if (action === "override") {
      void submit("/override", {ref, criterion, fingerprint, rating:fields.get("rating"), reason:fields.get("reason")});
      return;
    }
    if (action === "swap" || action === "choose") {
      const name = action === "swap" ? "replace" : "reason";
      void submit("", {...pending, [name]:fields.get(name)}, true);
      return;
    }
    if (action === "idea") {
      const title = fields.get("title").trim();
      const question = Object.fromEntries([...fields].filter(([name,value]) => name.startsWith("field-") && value.trim()).map(
        ([name,value]) => [name.slice(6), value.trim()]));
      const payload = {action, revision, title, fields:question};
      if (state.pins.length >= 5) openPrompt("Swap a pinned comparison", frameSwapView(state, payload), payload);
      else void submit("", payload, true);
      return;
    }
    if (action === "note") void submit("", {action, revision, ref, note:fields.get("note")});
    if (action === "lens") void submit("", {action, revision, lens:fields.get("lens")});
  });

  void api(loadPath).then(value => {
    if (!active()) return;
    state = value;
    step = Object.hasOwn(frameSteps, requestedStep) ? requestedStep : {check:"check", challenge:"compare"}[state.job?.action] || "shortlist";
    paint();
    schedule();
  }).catch(problem => {
    if (!active()) return;
    host.textContent = "The shortlist could not open.";
    error.textContent = problem.message;
  });
}
