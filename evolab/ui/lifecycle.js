"use strict";

let lifecycleProjects = [];
let lifecycleProject = null;
let lifecycleLoad = 0;
let knowTimer;
let knowJob = null;
let evidenceRows = [];
let currentMap = null;

const journey = {
  ask: ["Ask", "Define who or what you are studying and what you want to measure.", "Confirmed question and search terms"],
  know: ["Know", "Read the published evidence and see which comparisons are missing.", "Cited evidence and gap map"],
  design: ["Design", "Choose the experiment that can answer your question.", "Experiment design"],
  simulate: ["Simulate", "Explore the range of outcomes before running an experiment.", "Simulation"],
  analyse: ["Analyse", "Compare the measurements collected in your experiment.", "Analysis of lab measurements"],
  write: ["Write", "Bring the evidence, methods and findings into a manuscript.", "Manuscript draft"],
};

const askFields = {
  population: "Population or model", exposure: "Exposure or intervention",
  comparison: "Comparison group", outcomes: "Outcomes to measure",
  time_frame: "Time frame", species: "Species", strain: "Strain", sex: "Sex",
};

function lcPath(id, suffix = "") {
  return "/api/research-projects/" + encodeURIComponent(id) + suffix;
}

function lcHref(id, stage = "") {
  return "#research/" + encodeURIComponent(id) + (stage ? "/" + stage : "");
}

function lcStatus(status) {
  const tone = {"done":"good", "in progress":"warn", "needs attention":"bad"}[status] || "";
  return '<span class="badge ' + tone + '">' + escapeHTML(label(status)) + '</span>';
}

function nextStage(p) {
  return Object.keys(journey).find(key => p.stages[key].status !== "done");
}

function lifecycleMatches(p, filter) {
  return filter === "all" || (filter === "running" && Object.values(p.stages).some(s => s.status === "in progress")) ||
    (filter === "problems" && Object.values(p.stages).some(s => s.status === "needs attention"));
}

function stageStrip(p) {
  const next = nextStage(p);
  return '<span class="lc-strip">' + Object.keys(journey).map(key =>
    '<span class="' + (key === next ? "lc-current" : p.stages[key].status === "done" ? "lc-finished" : "") +
    '" title="' + escapeHTML(journey[key][0] + " · " + p.stages[key].status) + '"' +
    (key === next ? ' aria-current="step"' : '') + '>' + journey[key][0] + '</span>').join("") + '</span>';
}

function lifecycleFolder(p) {
  return '<li class="folder-slot"><a class="folder lc-folder" href="' + lcHref(p.id) + '">' +
    '<span class="folder-back"></span><span class="folder-tab">research project</span>' +
    '<span class="folder-papers" aria-hidden="true"><span></span><span></span></span>' +
    '<span class="folder-front"><span class="folder-label"><b>' + escapeHTML(p.question) + '</b>' + stageStrip(p) +
    '</span><span class="folder-pocket" aria-hidden="true"></span></span></a></li>';
}

function openLifecycleIntake() {
  const dialog = document.querySelector("#question-dialog");
  dialog.querySelector(".form-error").textContent = "";
  dialog.showModal();
  dialog.querySelector("textarea").focus();
}

document.querySelector("#question-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('[type="submit"]');
  button.disabled = true;
  try {
    const p = await api("/api/research-projects", {question: form.elements.question.value.trim()});
    form.closest("dialog").close();
    form.reset();
    lifecycleProjects.unshift(p);
    location.hash = lcHref(p.id, "ask");
  } catch (error) { form.querySelector(".form-error").textContent = error.message; }
  finally { button.disabled = false; }
});

function lcHeader(p, title) {
  const projectLink = '<a href="' + lcHref(p.id) + '">Project journey</a>';
  return '<header class="lc-header"><div class="lc-crumb"><a href="#home">My research</a>' +
    (title ? ' <span aria-hidden="true">/</span> ' + projectLink : '') + '</div>' +
    '<h1>' + escapeHTML(title || p.question) + '</h1>' + (title ? '<p>' + escapeHTML(p.question) + '</p>' : '') + '</header>';
}

function lcPanel(title, body, sub = "") {
  return '<section class="panel lc-panel"><div class="panel-head"><div><h2>' + title + '</h2>' +
    (sub ? '<p>' + sub + '</p>' : '') + '</div></div><div class="panel-body">' + body + '</div></section>';
}

function pieceRow(piece, owner) {
  const title = escapeHTML(piece.title || piece.id);
  let link;
  if (piece.kind === "review") {
    const href = piece.id === owner.review_id ? lcHref(owner.id, "screening") : "#review/" + encodeURIComponent(piece.id);
    link = '<a href="' + href + '">' + title + '</a>';
  }
  else link = '<button type="button" class="trial-button" data-lc="piece-' + (piece.kind === "study" ? "study" : "dataset") +
    '" data-piece="' + escapeHTML(piece.id) + '">' + title + '</button>';
  return '<li>' + link + '<small>' + escapeHTML(label(piece.kind)) + '</small></li>';
}

function journeyView(p) {
  const next = nextStage(p);
  const cards = Object.entries(journey).map(([key, [title, purpose, output]]) => {
    const stage = p.stages[key], available = key === "ask" || key === "know" && Boolean(p.confirmed_at);
    const action = stage.status === "done" ? "Review" : stage.status === "not started" ? "Start" : "Continue";
    return '<li class="panel lc-stage' + (key === next ? " current" : "") + '"><div><h2>' + title + '</h2>' + lcStatus(stage.status) +
      '</div><p>' + purpose + '</p><p class="lc-output"><b>Output</b> ' + escapeHTML(stage.summary || output) + '</p>' +
      (stage.by ? '<small>' + escapeHTML(stage.by) + '</small>' : '') +
      (available ? '<a class="' + (key === next ? "primary" : "secondary") + '" href="' + lcHref(p.id, key) +
        '" aria-label="' + action + ' ' + title + '">' + action + '</a>' :
        '<button type="button" class="secondary" disabled>' + (key === "know" ? "Confirm Ask first" : "Later milestone") + '</button>') + '</li>';
  }).join("");
  return lcHeader(p) + '<div class="lc-project-layout"><section><h2 class="lc-group-title">Research journey</h2>' +
    '<ol class="lc-journey">' + cards + '</ol></section><aside>' +
    lcPanel("Project pieces", (p.pieces.length ? '<ul class="recent">' + p.pieces.map(piece => pieceRow(piece, p)).join("") + '</ul>' :
      '<p>Keep related studies, datasets and reviews together here.</p>') +
      '<div class="split-line"><button class="secondary" data-lc="analyse">Analyse a dataset</button>' +
      '<button class="quiet" data-lc="link">Link existing work</button></div>') + '</aside></div>';
}

function askView(p, locked) {
  const draft = p.question_draft || {}, fields = p.question_structured || draft.fields || {};
  const by = p.question_by || draft.by;
  const readOnly = locked ? ' readonly' : '';
  return lcHeader(p, "Ask") + lcPanel("Shape the question",
    '<p>' + (locked ? 'These are the fields and terms confirmed for this search.' :
      'Fill in the fields yourself, or send your question to the OpenAI API for a draft. Leave unknown details blank.') + '</p>' +
    (by ? '<p class="lc-by">' + escapeHTML(by) + '</p>' : '') +
    (draft.reason ? '<p>' + escapeHTML(draft.reason) + '</p>' : '') +
    (!locked ? '<div class="split-line"><button type="button" class="secondary" data-lc="draft">Suggest fields with OpenAI</button></div>' : '') +
    '<form id="lc-ask"><div class="lc-fields">' + Object.entries(askFields).map(([key, title]) =>
      '<label>' + title + '<input name="' + key + '" maxlength="300" value="' + escapeHTML(fields[key]) + '"' + readOnly + '></label>').join("") +
    '</div><div class="lc-query"><label>Exact PubMed query<textarea rows="3" name="query" maxlength="1000"' + readOnly + '>' +
    escapeHTML(p.query || draft.query || "") + '</textarea></label>' +
    (locked ? '<p>Start a new project to test different search terms.</p>' :
      '<button type="button" class="secondary" data-lc="query">Build query from these fields</button><p id="lc-query-help" role="status">Review the terms before confirming. You can edit the query directly.</p>') +
    '</div><p class="form-error" role="alert"></p><div class="split-line">' +
    (locked ? '<a class="primary" href="' + lcHref(p.id, "know") + '">Review Know</a>' :
      '<button class="primary" type="submit">Confirm question and continue</button>') + '</div></form>');
}

const knowSteps = {
  PubMed: ["Find papers on PubMed", "Searching PubMed"],
  "ClinicalTrials.gov": ["Find posted trial results on ClinicalTrials.gov", "Searching ClinicalTrials.gov"],
  GEO: ["Find GEO datasets", "Searching GEO for datasets"],
  OpenML: ["Check the OpenML catalog", "Checking the local OpenML catalog"],
  Screening: ["Screen titles and abstracts", "Checking which papers meet your criteria"],
  Extraction: ["Extract and validate evidence", "Extracting evidence from the included papers"],
};

function paperReference(paper) {
  const id = String(paper.pmid || "");
  return /^[0-9]+$/.test(id) ? '<a href="https://pubmed.ncbi.nlm.nih.gov/' + id +
    '/" target="_blank" rel="noopener noreferrer">' + escapeHTML(paper.title || "PubMed record") +
    ' <span class="lc-pmid">PMID ' + id + '</span></a>' : escapeHTML(paper.title);
}

function phaseRow(phase) {
  const labels = {done:"Done", running:"In progress", pending:"Waiting", stopped:"Paused",
    blocked:"Blocked", "needs attention":"Needs attention"};
  const status = Object.hasOwn(labels, phase.state) ? phase.state : "pending";
  const issues = phase.issues || [];
  const issuesHTML = issues.length ? '<details class="lc-issues" data-know-disclosure="' + escapeHTML(phase.name) +
    '"><summary>See ' + issues.length + (issues.length === 1 ? ' paper' : ' papers') + ' needing attention</summary><ul>' +
    issues.map(issue => '<li>' + paperReference(issue) + '<p>' + escapeHTML(issue.reason) + '</p></li>').join("") +
    '</ul></details>' : '';
  return '<li class="lc-phase" data-state="' + status + '"><div class="lc-phase-top"><strong>' +
    escapeHTML(knowSteps[phase.name]?.[0] || phase.name) + '</strong><span class="lc-phase-state">' +
    labels[status] + '</span></div>' + (phase.detail ? '<p>' + escapeHTML(phase.detail) + '</p>' : '') +
    issuesHTML + '</li>';
}

function knowProgress(job) {
  if (job.status === "idle") return "";
  const phases = job.phases || [];
  const active = phases.find(phase => phase.state === "running");
  const working = job.status === "running" || job.status === "stopping";
  const titles = {done:"Search complete", stopped:"Search paused", stopping:"Stop requested",
    "needs attention":"The search needs attention"};
  const heading = titles[job.status] || knowSteps[job.step]?.[1] ||
    (job.step === "Finishing" ? "Saving the evidence map" : "Opening the saved search");
  const paper = working && job.current_paper;
  let meter = "";
  if (working && active && active.total > 0 && Number.isInteger(active.done) &&
      ["PubMed","Screening","Extraction"].includes(active.name)) {
    const unit = {PubMed:"records retrieved", Screening:"screening decisions saved", Extraction:"validated extractions saved"}[active.name];
    const caption = active.done + " of " + active.total + " " + unit;
    meter = '<div class="lc-phase-meter"><progress aria-label="' + caption + '" value="' + active.done +
      '" max="' + active.total + '"></progress><small>' + caption + '</small></div>';
  }
  const next = job.status === "running" && active ? phases.slice(phases.indexOf(active) + 1)
    .find(phase => ["pending","needs attention","blocked"].includes(phase.state)) : null;
  const eta = job.status === "running" && active && job.eta_minutes > 0 ? 'About ' + job.eta_minutes +
    (job.eta_minutes === 1 ? ' minute' : ' minutes') + ' left in this step' : '';
  const updated = Date.parse(job.updated);
  const when = Number.isFinite(updated) ? '<time datetime="' + escapeHTML(job.updated) + '">' +
    escapeHTML(new Date(updated).toLocaleString(undefined,{month:"short",day:"numeric",hour:"numeric",minute:"2-digit"})) +
    '</time>' : '';
  const needsRetry = job.status === "needs attention" && phases.find(phase => phase.name === "Extraction")?.issues?.length;
  const message = needsRetry ? needsRetry + (needsRetry === 1 ? ' paper needs' : ' papers need') +
    ' another extraction attempt. Open the paper details below to see what failed.' : job.message;
  return '<div class="lc-progress"><h3>' + escapeHTML(heading) + '</h3><p>' + escapeHTML(message) + '</p>' +
    (paper ? '<p class="lc-active-paper"><b>Current paper</b> ' + paperReference(paper) + '</p>' : '') + meter +
    (eta ? '<p class="lc-step-note">' + eta + '</p>' : '') +
    (next ? '<p class="lc-step-note">Next · ' + escapeHTML(knowSteps[next.name]?.[0] || next.name) + '</p>' : '') +
    (phases.length ? '<ol class="lc-phases" aria-label="Search activity">' + phases.map(phaseRow).join("") + '</ol>' : '') +
    (when ? '<small class="lc-updated">Last update · ' + when + '</small>' : '') + '</div>';
}

function jobActions(p, job) {
  const started = job.status !== "idle";
  let controls = "";
  if (job.status === "running") {
    const pause = ["Screening","Extraction"].includes(job.step) ? "Pause after this paper" :
      ["ClinicalTrials.gov","GEO","OpenML"].includes(job.step) ? "Pause after this source" : "Pause search";
    controls = '<button class="secondary" data-lc="stop">' + pause + '</button>';
  }
  else if (job.status === "stopping") controls = '<button class="secondary" disabled>Stopping…</button>';
  else if (job.status !== "done" && p.confirmed_at) controls = '<button class="primary" data-lc="start">' +
    (started ? "Resume search" : "Start evidence search") + '</button>';
  else if (!p.confirmed_at) controls = '<a class="primary" href="' + lcHref(p.id, "ask") + '">Confirm question first</a>';
  const errors = Object.entries(job.errors || {}).filter(([name, reason]) => {
    const phase = job.phases?.find(item => item.name === name);
    return !phase || (!phase.issues?.length && !phase.detail?.includes(reason));
  });
  return (errors.length ? '<ul class="lc-errors">' + errors.map(([name, reason]) => '<li><b>' + escapeHTML(name) +
    '</b> · ' + escapeHTML(reason) + '</li>').join("") + '</ul>' : '') +
    '<div class="split-line">' + controls + ((job.review_id || p.review_id) && started ?
      '<a class="quiet" href="' + lcHref(p.id,"screening") + '">Screening decisions and citations</a>' : '') + '</div>';
}

function jobPanel(p, job) {
  const privacy = 'Search terms go to PubMed, ClinicalTrials.gov and GEO. EvoLab checks the OpenML catalog locally. ' +
    'Screening and extraction send your question, eligibility criteria and public paper text to OpenAI. Uploaded datasets stay on this computer.';
  const started = job.status !== "idle";
  return lcPanel("Evidence search",
    '<div id="lc-job-activity">' + knowProgress(job) + '</div>' + (!started ? '<p>' + privacy + '</p>' : '') +
    '<div id="lc-job-actions">' + jobActions(p, job) + '</div><details class="lc-disclosure"><summary>' +
    (started ? 'Search terms and data sharing' : 'Search terms') + '</summary><p class="lc-source-text">' +
    escapeHTML(p.query || 'Confirm the question in Ask first.') + '</p>' + (started ? '<p>' + privacy + '</p>' : '') +
    '</details><span class="sr-only" id="lc-job-announcement" role="status"></span><p class="form-error" role="alert"></p>');
}

function updateJobPanel(p, job) {
  const activity = document.querySelector("#lc-job-activity");
  const expanded = new Set([...activity.querySelectorAll("details[open]")].map(el => el.dataset.knowDisclosure));
  const focus = activity.contains(document.activeElement) ? document.activeElement : null;
  const focusPhase = focus?.closest("details")?.dataset.knowDisclosure;
  const focusHref = focus?.closest("a")?.href;
  activity.innerHTML = knowProgress(job);
  for (const el of activity.querySelectorAll("details")) {
    el.open = expanded.has(el.dataset.knowDisclosure);
    if (!focusHref && focusPhase === el.dataset.knowDisclosure) el.querySelector("summary").focus({preventScroll:true});
  }
  if (focusHref) [...activity.querySelectorAll("a")].find(a => a.href === focusHref)?.focus({preventScroll:true});
  const actions = document.querySelector("#lc-job-actions");
  const markup = jobActions(p, job);
  if (actions.innerHTML !== markup) actions.innerHTML = markup;
  const summary = [job.message,job.current_paper?.title].filter(Boolean).join(" ");
  const announcement = document.querySelector("#lc-job-announcement");
  if (announcement.textContent !== summary) announcement.textContent = summary;
}

async function openLifecycle(id, stage) {
  const token = ++lifecycleLoad, hash = location.hash;
  clearTimeout(knowTimer);
  const live = () => token === lifecycleLoad && hash === location.hash;
  content.innerHTML = '<p class="loading" role="status">Opening research project…</p>';
  try {
    const path = lcPath(id);
    const [p, job] = await Promise.all([api(path), stage === 'ask' || stage === 'know' ? api(path + '/know') : null]);
    if (!live()) return;
    lifecycleProject = p;
    knowJob = job;
    if (stage === 'ask') content.innerHTML = askView(p, job.status !== 'idle');
    else if (stage === 'screening' && p.review_id) {
      const review = await api("/api/research/review-plans/" + encodeURIComponent(p.review_id) + "/pubmed");
      if (live()) content.innerHTML = lcHeader(p, "Screening decisions") +
        '<a class="secondary" href="' + lcHref(p.id, "know") + '">Back to the gap map</a>' +
        lcPanel("Which papers counted?", '<p class="lc-source-text">' + escapeHTML(review.query) + '</p><p>' + escapeHTML(review.criteria) + '</p>' +
          (review.searched_at ? '<p>' + review.total + ' PubMed records · ' + review.counts.included + ' included · ' +
            review.counts.excluded + ' excluded · ' + review.counts.uncertain + ' need full text · ' + review.counts.pending + ' pending</p>' +
            ["included","excluded","uncertain","pending"].map(key => screenGroup(review, key, key === "uncertain" ? "Need full text" : label(key))).join("") :
            '<p>The PubMed search has no saved results yet.</p>'));
    }
    else if (stage === 'know') {
      content.innerHTML = lcHeader(p, "Know · Evidence and gap map") + '<div id="lc-job">' + jobPanel(p, job) +
        '</div><div id="lc-results"></div>';
      if (job.status !== "idle") {
        try { await loadMap(p, live); }
        catch (error) {
          if (live()) document.querySelector("#lc-results").innerHTML = '<p role="alert">' + escapeHTML(error.message) +
            '</p><button class="secondary" data-lc="reload-map">Reload gap map</button>';
        }
        if (live() && ["running","stopping"].includes(job.status)) pollKnow(p, live);
      }
    } else content.innerHTML = journeyView(p);
  } catch (error) {
    if (live()) content.innerHTML = '<p class="form-error" role="alert">' + escapeHTML(error.message) + '</p><a href="#home">Back to my research</a>';
  }
}

function pollKnow(p, live) {
  clearTimeout(knowTimer);
  knowTimer = setTimeout(async () => {
    if (!live()) return;
    try {
      const job = await api(lcPath(p.id, "/know"));
      if (!live()) return;
      document.querySelector("#lc-job .form-error").textContent = "";
      if (JSON.stringify(job) !== JSON.stringify(knowJob)) {
        knowJob = job;
        updateJobPanel(p, job);
      }
      if (["running","stopping"].includes(job.status)) pollKnow(p, live);
      else await loadMap(p, live);
    } catch (error) {
      if (live()) {
        document.querySelector("#lc-job .form-error").textContent = error.message + " Reconnecting…";
        pollKnow(p, live);
      }
    }
  }, 1500);
}

function askData(form) {
  return Object.fromEntries(Object.keys(askFields).map(key => [key, form.elements[key].value.trim()]));
}

function selectedLifecycle() {
  return location.hash.split("/")[1] === lifecycleProject?.id ? lifecycleProject : null;
}

function lcNotice(message, origin) {
  const error = origin?.closest("dialog,form,.panel")?.querySelector(".form-error");
  if (error) error.textContent = message;
  else noticeText(message);
}

async function showPiecePicker(p) {
  const datasets = await api("/api/research/sources");
  if (selectedLifecycle()?.id !== p.id) return;
  const pieces = [...projects.map(s => ({kind:"study",id:s.id,title:s.title})),
    ...savedReviews.map(r => ({kind:"review",id:r.id,title:r.question})),
    ...datasets.map(d => ({kind:"dataset",id:d.dataset,title:d.name}))].filter(piece =>
      !p.pieces.some(old => old.id === piece.id && old.kind === piece.kind));
  document.querySelector("#detail-content").innerHTML = '<div class="dialog-head"><h2 id="detail-heading">Link existing work</h2>' +
    '<button class="close" data-close="detail-dialog" aria-label="Close">×</button></div>' + (pieces.length ?
    '<form id="lc-piece"><label>Study, review or dataset<select name="piece">' + pieces.map(piece => '<option value="' +
      escapeHTML(piece.kind + "/" + piece.id) + '">' + escapeHTML(label(piece.kind) + " · " + piece.title) + '</option>').join("") +
      '</select></label><p class="form-error" role="alert"></p><button class="primary" type="submit">Link to project</button></form>' :
    '<p>All available studies, reviews and datasets are already linked.</p>');
  detailDialog.showModal();
}

function citationChips(ids) {
  return (ids || []).map(id => '<a class="lc-cite" href="https://pubmed.ncbi.nlm.nih.gov/' + encodeURIComponent(id) +
    '/" target="_blank" rel="noopener noreferrer">PMID ' + escapeHTML(id) + '</a>').join(" ");
}

function contextLine(row) {
  return [row.derived ? "Possible combination" : "", row.intervention || "Intervention unspecified",
    row.comparator ? "vs " + row.comparator : "", row.time_point, row.cell_system].filter(Boolean).join(" · ");
}

function entryHeading(row) {
  return '<h3>' + escapeHTML(row.endpoint) + (row.species ? ' <span class="lc-tag">' + escapeHTML(row.species) + '</span>' : '') +
    '</h3><p>' + escapeHTML(contextLine(row)) + '</p>';
}

function listed(items, html, empty) {
  return items?.length ? '<ul class="lc-list">' + items.map(item => '<li>' + html(item) + '</li>').join("") +
    '</ul>' : '<p>' + escapeHTML(empty) + '</p>';
}

function matrixView(matrix) {
  if (!matrix?.columns.length || !matrix.rows.length) return '<p>A matrix appears when an included paper has an extracted endpoint and comparison.</p>';
  return (matrix.combination_limit_reached ? '<p>Showing the first 40 possible pairings of separately studied interventions.</p>' : '') +
    '<div class="lc-matrix-wrap" tabindex="0" role="region" aria-label="Evidence matrix, scroll across for more endpoints"><table class="lc-matrix">' +
    '<thead><tr><th scope="col">Comparison</th>' + matrix.columns.map(col => '<th scope="col">' + escapeHTML(col) +
    '</th>').join("") + '</tr></thead><tbody>' + matrix.rows.map((row, i) => '<tr><th scope="row">' +
      escapeHTML(contextLine(row)) + '<small>' + escapeHTML(row.species) + '</small></th>' +
      row.cells.map((cell, j) => {
        const supported = ["increase", "decrease", "mixed", "no clear difference", "unclear"];
        const dir = supported.includes(cell.direction) ? cell.direction : "empty";
        const caption = cell.count ? cell.count + " · " + dir : "0 · gap";
        return '<td><button type="button" class="lc-cell dir-' + dir.replaceAll(" ", "-") +
          (cell.count > 1 ? " multiple" : "") + '" data-lc="cell" data-row="' + i + '" data-col="' + j +
          '" aria-label="' + escapeHTML(contextLine(row) + ", " + row.species + ", " + matrix.columns[j] + ", " + caption) +
          '">' + escapeHTML(caption) + '</button></td>';
      }).join("") + '</tr>').join("") + '</tbody></table></div><div id="lc-cell-result" role="region" aria-label="Papers for the selected cell" tabindex="-1" hidden></div>';
}

function sourceURL(url) {
  try {
    const value = new URL(url);
    if (value.protocol === "https:" && ["www.ncbi.nlm.nih.gov","ncbi.nlm.nih.gov","clinicaltrials.gov","www.clinicaltrials.gov","www.openml.org","openml.org"].includes(value.hostname)) return value.href;
  } catch (_) { /* No usable source link. */ }
  return "";
}

function sourceCard(item, kind) {
  const title = item.title || item.name || item.id;
  const url = sourceURL(kind === "OpenML" ? "https://www.openml.org/d/" + encodeURIComponent(item.id) : item.url);
  const info = [kind + " " + item.id];
  if (kind === "GEO") {
    info.push("Organism · " + (item.organism || "unreported"), "Samples · " + (item.sample_count ?? "unreported"),
      "Platform · " + (item.platform || "unreported"));
  }
  return '<h3>' + (url ? '<a href="' + escapeHTML(url) + '" target="_blank" rel="noopener noreferrer">' +
    escapeHTML(title) + ' ↗</a>' : escapeHTML(title)) + '</h3><p>' + escapeHTML(info.join(" · ")) + '</p>' +
    (item.about ? '<p>' + escapeHTML(item.about) + '</p>' : '') + (item.by ? '<small>' + escapeHTML(item.by) + '</small>' : '');
}

function sourceEmpty(resources, key) {
  const names = {geo:"GEO",openml:"OpenML",trials:"ClinicalTrials.gov"};
  const name = names[key];
  if (knowJob?.errors?.[name]) return name + ' could not be searched. Resume the job to retry.';
  if (!resources.searched_at?.[key]) return 'This source search is pending.';
  return 'No matching records were returned by ' + name + '.';
}

function discoveryDetails(resources, key) {
  if (!resources.searched_at?.[key]) return '';
  const total = key === 'geo' && resources.geo_total != null ? ' · ' + resources.geo_total + ' matching records' : '';
  return '<details class="lc-disclosure"><summary>Search details</summary><p class="lc-source-text">' +
    escapeHTML(resources.terms[key]) + '</p><p>Up to ' + escapeHTML(resources.limits[key]) + ' records shown' + total + '</p></details>';
}

function humanSection(human, resources) {
  return '<h3>Mouse and human findings</h3>' + listed(human.comparisons, c => entryHeading(c) +
    '<p><b>' + escapeHTML(c.label) + '</b></p><p>Mouse ' + citationChips(c.mouse_pmids) + '</p>' +
    (c.human_pmids.length ? '<p>Human ' + citationChips(c.human_pmids) + '</p>' : ''),
    'No paired mouse and human comparisons are available in the extracted evidence.') +
    '<h3>Included human studies</h3>' + (human.pmids?.length ? citationChips(human.pmids) : '<p>No included human studies identified.</p>') +
    '<h3>Trials with posted results</h3>' + listed(human.trials, item => sourceCard(item, "ClinicalTrials.gov"), sourceEmpty(resources, "trials")) +
    discoveryDetails(resources, "trials") +
    '<h3>Human GEO datasets</h3>' + listed(human.geo, item => sourceCard(item, "GEO"), resources.geo?.length ?
      'No returned dataset records identify a human organism.' : sourceEmpty(resources, "geo"));
}

function evidenceRow(row) {
  const detail = [row.species, row.strain, row.sex, row.age, row.model, row.n != null ? "n = " + row.n : ""].filter(Boolean).join(" · ");
  return '<details class="lc-record"><summary>' + escapeHTML(row.title || "PMID " + row.pmid) + '</summary>' +
    '<p class="lc-by">' + escapeHTML(row.by || "unverified") + (row.original_by ? ' · Originally ' + escapeHTML(row.original_by) : '') + '</p>' +
    '<p>' + citationChips([row.pmid]) + ' · ' + escapeHTML(row.confidence || "unspecified") + ' confidence</p>' +
    (row.reason ? '<p>' + escapeHTML(row.reason) + '</p>' : '') + '<p>' + escapeHTML(detail) + '</p>' +
    (row.n_context ? '<p>Reported sample size</p><blockquote>' + escapeHTML(row.n_context) + '</blockquote>' : '') +
    listed(row.findings, f => entryHeading(f) + '<p>' + (row.bundled_endpoints?.includes(f.endpoint) ?
      'Unclear in the map · Split the measurements to check each direction. Original extraction: ' + escapeHTML(label(f.direction)) :
      escapeHTML(label(f.direction))) + '</p><blockquote>' + escapeHTML(f.quote) + '</blockquote>',
      'No endpoint findings were extracted.') +
    (row.key_numbers?.length ? '<h4>Reported numbers</h4>' + listed(row.key_numbers, escapeHTML, '') : '') +
    '<div class="split-line"><button class="secondary" data-lc="edit" data-pmid="' + escapeHTML(row.pmid) + '">Check or correct row</button></div></details>';
}

async function loadMap(p, live) {
  const [map, rows, resources] = await Promise.all(["/gap","/evidence","/resources"].map(suffix => api(lcPath(p.id, suffix))));
  if (!live()) return;
  const host = document.querySelector("#lc-results");
  if (!host) return;
  currentMap = map;
  evidenceRows = rows;
  const partial = knowJob?.status !== "done";
  const provenance = [...new Set(rows.map(r => r.by || "unverified"))];
  const title = '<div class="lc-map-head"><h2>Gap map</h2><p>' + (partial ? 'Partial results · ' : '') +
    'Based on ' + rows.length + ' included ' + (rows.length === 1 ? 'paper' : 'papers') + ' with extraction records.' +
    (provenance.length ? ' Sources of extraction: ' + provenance.map(escapeHTML).join(" · ") + '.' : '') + '</p></div>';
  host.innerHTML = title + lcPanel("What is established", listed(map.established, r => entryHeading(r) +
    '<p>' + escapeHTML(label(r.direction)) + '</p>' + citationChips(r.pmids),
    'No comparable finding is supported by at least two included papers.'),
    'Findings reported in the same direction by at least two papers with comparable study conditions.') +
    lcPanel("Where studies disagree", listed(map.disagree, r => entryHeading(r) +
      '<p>Increase ' + citationChips(r.increase) + '</p><p>Decrease ' + citationChips(r.decrease) + '</p>',
      'No comparable studies reported opposing directions in the extracted evidence.')) +
    lcPanel("What nobody has tested", missingComparisons(map.untested),
      'An empty cell identifies a comparison missing from this set of abstracts. Other studies may have tested it.') +
    lcPanel("Evidence matrix " + tip("Each cell counts distinct publications for one comparison and endpoint. Related papers may report the same cohort."),
      matrixView(map.matrix), 'Select a cell to see its papers. Counts and directions describe what was reported. Related papers may share a cohort.') +
    lcPanel("Human evidence", humanSection(map.human, resources),
      'Compare reported directions across species. Trial and dataset listings give leads for follow-up.') +
    lcPanel("Open datasets", '<h3>GEO expression datasets</h3>' + listed(resources.geo, item => sourceCard(item, "GEO"), sourceEmpty(resources,"geo")) +
      discoveryDetails(resources,"geo") + '<h3>OpenML catalog matches</h3>' + listed(resources.openml, item => sourceCard(item, "OpenML"), sourceEmpty(resources,"openml")) +
      discoveryDetails(resources,"openml"),
      'Dataset records show the organism and available metadata. Open the source to assess suitability.') +
    lcPanel("Reviewer 2", listed(map.reviewer, finding => '<span class="lc-tag">' + escapeHTML(label(finding.severity)) +
      '</span> ' + escapeHTML(finding.message), 'No rule-based flags for the available extraction records.')) +
    lcPanel("Extracted evidence", rows.length ? rows.map(evidenceRow).join("") : '<p>No included papers have extraction records yet.</p>',
      'Open a paper to inspect its reported findings and compare the extraction with the source.');
}

function missingComparisons(gaps) {
  const show = r => entryHeading(r) + (r.basis_pmids?.length ?
    '<p>Individual interventions reported by ' + citationChips(r.basis_pmids) + '</p>' : '');
  const first = listed(gaps.slice(0, 6), show, 'No empty combinations can be identified from the current matrix.');
  return first + (gaps.length > 6 ? '<details class="lc-disclosure"><summary>Show ' + (gaps.length - 6) +
    ' more gaps</summary>' + listed(gaps.slice(6), show, '') + '</details>' : '');
}

function showCell(button) {
  const i = Number(button.dataset.row), j = Number(button.dataset.col), row = currentMap.matrix.rows[i];
  const cell = row.cells[j];
  document.querySelectorAll(".lc-cell[aria-pressed]").forEach(b => b.removeAttribute("aria-pressed"));
  button.setAttribute("aria-pressed", "true");
  const target = document.querySelector("#lc-cell-result");
  target.hidden = false;
  target.innerHTML = '<h3>' + escapeHTML(currentMap.matrix.columns[j]) + '</h3><p>' + escapeHTML(contextLine(row)) + ' · ' + escapeHTML(row.species) +
    '</p>' + listed(cell.pmids, id => paperLink(id, evidenceRows.find(r => r.pmid === id)?.title || "PMID " + id),
      'No included papers report this combination.');
  if (!cell.count) {
    const index = currentMap.untested.findIndex(gap => gap.endpoint === currentMap.matrix.columns[j] &&
      ["intervention","comparator","time_point","species","cell_system"].every(key => gap[key] === row[key]));
    if (index >= 0) target.insertAdjacentHTML("beforeend", '<button type="button" class="secondary" data-gap-phrase="' +
      index + '">Phrase this gap with OpenAI</button><p role="status"></p>');
  }
  target.focus();
}

document.addEventListener("click", async event => {
  const button = event.target.closest("[data-gap-phrase]");
  if (!button) return;
  const project = selectedLifecycle();
  const gap = currentMap?.untested[Number(button.dataset.gapPhrase)];
  if (!project || !gap) return;
  button.disabled = true;
  const message = button.nextElementSibling;
  message.textContent = "Preparing a sentence from this comparison…";
  try {
    const result = await api(lcPath(project.id, "/gap/phrase"), {gap});
    message.textContent = result.text + " · " + result.by;
  } catch (error) { message.textContent = error.message; }
  finally { button.disabled = false; }
});

const speciesOptions = ["mouse","rat","human","cells","other","mixed","unclear"];
const directionOptions = ["increase","decrease","no clear difference","unclear"];

function selectField(key, title, value, options) {
  return '<label>' + title + '<select name="' + key + '">' + options.map(s => '<option value="' + escapeHTML(s) +
    '"' + (value === s ? ' selected' : '') + '>' + escapeHTML(s) + '</option>').join("") + '</select></label>';
}

function textField(key, title, value) {
  return '<label>' + title + '<input name="' + key + '" value="' + escapeHTML(value) + '"></label>';
}

function findingForm(f = {}) {
  return '<fieldset class="lc-finding"><legend>Endpoint finding</legend><div class="lc-fields">' +
    selectField("species","Species", f.species || "unclear",speciesOptions) +
    textField("cell_system","Cell line or primary cells, if stated", f.cell_system) +
    textField("intervention","Intervention or combination", f.intervention) + textField("comparator","Comparator", f.comparator) +
    textField("endpoint","Measured endpoint", f.endpoint) + textField("time_point","Time point", f.time_point) +
    selectField("direction","Direction of effect", f.direction || "unclear",directionOptions) + '</div>' +
    '<label>Exact supporting passage<textarea name="quote" required rows="2">' + escapeHTML(f.quote) + '</textarea></label>' +
    '<button class="quiet" type="button" data-lc="remove-finding">Remove finding</button></fieldset>';
}

function openCorrection(row) {
  document.querySelector("#detail-content").innerHTML = '<div class="dialog-head"><h2 id="detail-heading">Check extracted evidence</h2>' +
    '<button class="close" data-close="detail-dialog" aria-label="Close">×</button></div>' +
    '<h3>' + escapeHTML(row.title) + '</h3><p class="lc-by">' + escapeHTML(row.by || "unverified") + '</p>' +
    '<details class="lc-disclosure" open><summary>Title and abstract · PMID ' + escapeHTML(row.pmid) + '</summary><p>' +
    escapeHTML(row.abstract || "No abstract supplied.") + '</p></details><form id="lc-correction" data-digest="' + escapeHTML(row.digest) +
    '" data-pmid="' + escapeHTML(row.pmid) +
    '"><div class="lc-fields">' + selectField("species","Species",row.species,speciesOptions) +
    ["strain","sex","age","model"].map(key => textField(key, label(key), row[key])).join("") +
    '<label>Sample size, if stated<input name="n" type="number" min="1" step="1" value="' + escapeHTML(row.n) + '"></label>' +
    selectField("confidence","Extraction confidence", row.confidence, ["low","medium","high"]) + '</div>' +
    '<label>Passages reporting key numbers (one exact passage per line)<textarea rows="3" name="key_numbers">' +
    escapeHTML((row.key_numbers || []).join("\n")) + '</textarea></label><div class="lc-findings">' +
    (row.findings || []).map(findingForm).join("") + '</div><button type="button" class="secondary" data-lc="add-finding">Add finding</button>' +
    '<p class="form-error" role="alert"></p><div class="dialog-actions"><button class="secondary" data-close="detail-dialog" type="button">Cancel</button>' +
    '<button class="primary" type="submit">Save as checked by researcher</button></div></form>';
  detailDialog.showModal();
}

function correctionData(form) {
  const data = {};
  for (const input of form.querySelectorAll(".lc-fields input, .lc-fields select, [name=key_numbers]")) {
    if (!input.closest(".lc-finding")) data[input.name] = input.value.trim();
  }
  data.n = data.n ? Number(data.n) : null;
  data.key_numbers = data.key_numbers.split("\n").map(s => s.trim()).filter(Boolean);
  data.findings = [...form.querySelectorAll(".lc-finding")].map(fieldset =>
    Object.fromEntries([...fieldset.querySelectorAll("[name]")].map(input => [input.name, input.value.trim()])));
  return data;
}

document.addEventListener("click", async event => {
  const button = event.target.closest("[data-lc]");
  if (!button) return;
  const action = button.dataset.lc;
  if (action === "example-dataset") { studyDialog.close(); await openResearch(); return; }
  const p = selectedLifecycle();
  if (!p) return;
  const path = lcPath(p.id), hash = location.hash;
  const ownsView = () => location.hash === hash;
  const original = button.textContent;
  button.disabled = true;
  try {
    if (action === "draft") {
      button.textContent = "OpenAI is drafting…";
      const form = document.querySelector("#lc-ask");
      const controls = [...form.elements].filter(el => !el.disabled);
      controls.forEach(el => { el.disabled = true; });
      let result;
      try { result = await api(path + "/ask/draft", {}); }
      finally { controls.forEach(el => { el.disabled = false; }); }
      if (!ownsView()) return;
      lifecycleProject = {...p, question_draft:result};
      for (const [key, value] of Object.entries(result.fields)) document.querySelector("#lc-ask").elements[key].value = value;
      document.querySelector("#lc-ask").elements.query.value = result.query;
      let source = button.closest(".panel-body").querySelector(".lc-by");
      if (!source) { source = document.createElement("p"); source.className = "lc-by"; button.parentNode.before(source); }
      source.textContent = [result.by || "unverified", result.reason].filter(Boolean).join(" · ");
      lcNotice("", button);
    } else if (action === "query") {
      const form = button.form, fields = askData(form);
      const result = await api(path + "/ask/query", {fields});
      if (ownsView()) {
        form.elements.query.value = result.query;
        form.querySelector("#lc-query-help").textContent = "Built from your current fields. Review the terms before confirming.";
        lcNotice("", button);
      }
    } else if (action === "start" || action === "stop") {
      button.textContent = action === "start" ? "Starting…" : "Stopping…";
      await api(path + "/know/" + action, {});
      if (ownsView()) {
        if (p.review_id) reviewCache.delete(p.review_id);
        await openLifecycle(p.id, "know");
      }
    } else if (action === "reload-map") await openLifecycle(p.id, "know");
    else if (action === "cell") showCell(button);
    else if (action === "edit") openCorrection(evidenceRows.find(r => r.pmid === button.dataset.pmid));
    else if (action === "add-finding") button.form.querySelector(".lc-findings").insertAdjacentHTML("beforeend", findingForm());
    else if (action === "remove-finding") button.closest("fieldset").remove();
    else if (action === "link") await showPiecePicker(p);
    else if (action === "analyse") await openResearch(p);
    else if (action === "piece-study") { select(button.dataset.piece); location.hash = "overview"; }
    else if (action === "piece-dataset") {
      const profile = await api("/api/research/sources/" + encodeURIComponent(button.dataset.piece));
      if (ownsView()) { await openResearch(p); addSource(profile); }
    }
  } catch (error) { if (ownsView()) lcNotice(error.message, button); }
  finally { button.disabled = false; button.textContent = original; }
});

document.addEventListener("input", event => {
  const form = event.target.closest("#lc-ask");
  if (form && Object.hasOwn(askFields, event.target.name) && form.elements.query.value) {
    form.querySelector("#lc-query-help").textContent = "The structured fields changed. Build a new query or review the current terms below.";
  }
});

document.addEventListener("submit", async event => {
  const form = event.target;
  if (!["lc-ask","lc-correction","lc-piece"].includes(form.id)) return;
  event.preventDefault();
  const p = selectedLifecycle();
  if (!p) return;
  const button = form.querySelector('[type="submit"]'), hash = location.hash;
  button.disabled = true;
  try {
    if (form.id === "lc-ask") {
      const fields = askData(form);
      if (!form.elements.query.value.trim()) {
        const generated = await api(lcPath(p.id, "/ask/query"), {fields});
        form.elements.query.value = generated.query;
        lcNotice("Review the generated search terms, then confirm the question.", button);
        form.elements.query.focus();
        return;
      }
      await api(lcPath(p.id, "/ask/confirm"), {fields, query: form.elements.query.value.trim()});
      if (location.hash === hash) location.hash = lcHref(p.id, "know");
    } else if (form.id === "lc-correction") {
      await api(lcPath(p.id, "/evidence/" + encodeURIComponent(form.dataset.pmid)), {fields:correctionData(form), digest:form.dataset.digest});
      detailDialog.close();
      if (location.hash === hash) await loadMap(p, () => location.hash === hash);
    } else {
      const [kind,id] = form.elements.piece.value.split("/");
      await api(lcPath(p.id, "/pieces"), {kind,id});
      detailDialog.close();
      if (location.hash === hash) await openLifecycle(p.id);
    }
  } catch (error) { lcNotice(error.message, button); }
  finally { button.disabled = false; }
});
