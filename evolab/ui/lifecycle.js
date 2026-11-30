"use strict";

let lifecycleProjects = [];
let lifecycleProject = null;
let lifecycleLoad = 0;
let knowTimer;
let knowJob = null;
let evidenceRows = [];
let currentMap = null;
let knowNerdMode = false;

const askFieldKeys = ["population", "exposure", "comparison", "outcomes", "time_frame", "species", "strain", "sex"];
const askEdited = new WeakSet();

function lcPath(id, suffix = "") {
  return "/api/research-projects/" + encodeURIComponent(id) + suffix;
}

function lcHref(id, stage = "") {
  return "#research/" + encodeURIComponent(id) + (stage ? "/" + stage : "");
}

function lcStages(p) {
  return p.study_flow.stages;
}

function hasWriteAnalysis(p) {
  const clinical = p.study_type === "clinical_retrospective";
  const lock = (clinical ? p.clinical_design : p.experiment_design)?.versions?.at(-1);
  const runs = clinical ? p.clinical_runs : p.lab_runs;
  return p.study_flow.analyse_available && !!lock &&
    runs?.some(run => run.fingerprint === lock.fingerprint && (run.data_kind === "real" || run.data_kind === "synthetic"));
}

function nextStage(p) {
  const kept = key => p.journey?.staleness?.[key]?.decision?.action === "keep";
  if (p.journey) {
    const next = Object.keys(lcStages(p)).find(key =>
      p.stages[key]?.status === "needs attention" && !kept(key));
    if (next) return next;
  }
  if (p.study_type === "clinical_retrospective" && p.confirmed_at) {
    const lock = p.clinical_design?.versions?.at(-1);
    if (p.clinical_design?.draft) return "design";
    if (!lock) {
      if (p.journey?.artifacts?.know && !p.journey.artifacts.frame && p.stages.design.status === "not started") return "frame";
      return p.stages.know.status === "done" || p.stages.design.status === "in progress" ? "design" : "know";
    }
    if (p.stages.write.status === "done" && p.stages.analyse.status === "done") return undefined;
    return hasWriteAnalysis(p) ? "write" : "analyse";
  }
  if (p.demo && hasWriteAnalysis(p)) return p.stages.write?.status === "done" ? undefined : "write";
  const dataStarted = ["in progress", "done"].includes(p.stages.analyse?.status);
  return Object.keys(lcStages(p)).find(key => p.stages[key].status !== "done" && !kept(key) &&
    (key !== "frame" || !p.journey || p.stages.know.status === "done" && p.stages.design.status === "not started") &&
    (key !== "simulate" || p.study_flow.simulate && !dataStarted));
}

function stageStrip(p) {
  const next = nextStage(p);
  return '<span class="lc-strip">' + Object.entries(lcStages(p)).map(([key, stage]) =>
    '<span class="' + (key === next ? "lc-current" : p.stages[key].status === "done" ? "lc-finished" : "") +
    '" title="' + escapeHTML(stage.name + " · " + p.stages[key].status) + '"' +
    (key === next ? ' aria-current="step"' : '') + '>' + escapeHTML(stage.name) + '</span>').join("") + '</span>';
}

function lifecycleFolder(p) {
  return '<li class="folder-slot"><a class="folder lc-folder" href="' + lcHref(p.id) + '">' +
    '<span class="folder-back"></span><span class="folder-tab">research project</span>' +
    '<span class="folder-papers" aria-hidden="true"><span></span><span></span></span>' +
    '<span class="folder-front"><span class="folder-label"><b>' + escapeHTML(p.question) + '</b>' + stageStrip(p) +
    '</span><span class="folder-pocket" aria-hidden="true"></span></span></a></li>';
}

function studyTypeCards(types) {
  const pictures = {
    lab_animal:uiIcon("flask-conical", 24), clinical_retrospective:uiIcon("file-text", 24),
    survey_population:uiIcon("clipboard-list", 24), prospective_clinical:uiIcon("hospital", 24),
  };
  return types.map(type => {
    const id = escapeHTML(type.id), name = escapeHTML(type.name);
    const card = '<span class="lc-intake-picture" aria-hidden="true">' + (pictures[type.id] || uiIcon("folder", 24)) + '</span>' +
      '<span class="lc-intake-label"><strong>' + name + '</strong><span>' + escapeHTML(type.description) + '</span>' +
      (type.available ? '' : '<small>Coming soon</small>') + '</span>';
    return type.available ?
      '<button type="button" class="lc-intake-card" data-study-type="' + id + '" data-study-name="' + name + '">' + card + '</button>' :
      '<div class="lc-intake-card" data-study-preview="' + id + '">' + card + '</div>';
  }).join("");
}

async function loadStudyTypeCards(form) {
  const cards = form.querySelector(".lc-study-cards");
  cards.innerHTML = '<p role="status">Loading study types…</p>';
  const loading = cards.firstElementChild;
  try {
    const types = await api("/api/research-projects/study-types");
    if (!loading.isConnected || !form.closest("dialog").open) return;
    cards.innerHTML = studyTypeCards(types);
  } catch {
    if (loading.isConnected) cards.innerHTML = '<p role="alert">Study types could not load.</p>' +
      '<button type="button" class="secondary" data-intake-retry>Try again</button>';
  }
}

function intakeStep(form, type = "", name = "") {
  form.elements.study_type.value = type;
  form.querySelector("#study-type-step").hidden = Boolean(type);
  form.querySelector("#project-question-step").hidden = !type;
  form.querySelector("#question-heading").textContent = type ? "Start with your question" : "What kind of study is this?";
  form.querySelector("[data-intake-choice]").textContent = name;
  form.querySelector(".form-error").textContent = "";
  form.elements.question.disabled = !type;
}

function openLifecycleIntake() {
  const dialog = document.querySelector("#question-dialog");
  if (dialog.open) return;
  const form = dialog.querySelector("form");
  form.reset();
  intakeStep(form);
  dialog.showModal();
  form.querySelector("#question-heading").focus();
  loadStudyTypeCards(form);
}

document.querySelector("#question-form").addEventListener("click", event => {
  const form = event.currentTarget;
  const card = event.target.closest("button[data-study-type]");
  if (card) {
    intakeStep(form, card.dataset.studyType, card.dataset.studyName);
    form.elements.question.focus();
  } else if (event.target.closest("[data-intake-back]")) {
    const previous = [...form.querySelectorAll("button[data-study-type]")].find(card =>
      card.dataset.studyType === form.elements.study_type.value);
    intakeStep(form);
    previous?.focus();
  } else if (event.target.closest("[data-intake-retry]")) loadStudyTypeCards(form);
});

document.querySelector("#question-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget, button = form.querySelector('[type="submit"]');
  if (button.disabled || !form.elements.study_type.value) return;
  button.disabled = true;
  try {
    const p = await api("/api/research-projects", {
      question: form.elements.question.value.trim(), study_type: form.elements.study_type.value,
    });
    form.closest("dialog").close();
    form.reset();
    lifecycleProjects.unshift(p);
    location.hash = lcHref(p.id, "ask");
  } catch (error) { form.querySelector(".form-error").textContent = error.message; }
  finally { button.disabled = false; }
});

function lcHeader(p, title, route = "project", caption = p.question) {
  const stage = route === "screening" ? "know" : route;
  const stages = lcStages(p), name = stages[stage]?.name;
  const projectLink = '<a href="' + lcHref(p.id) + '"' + (route === "ask" ? ' data-stage-back>Back to Project' : '>Project') + '</a>';
  const previous = route === "screening" ? null : lcPreviousStage(p, stage);
  const back = previous ? '<a class="lc-stage-back" data-stage-back href="' + escapeHTML(previous.href) + '">' +
    uiIcon("arrow-left") + 'Back to ' + escapeHTML(previous.name) + '</a>' : '';
  return '<header class="lc-header lc-stage-hero" data-stage="' + (name ? stage : "project") + '">' +
    '<div class="lc-crumb"><a href="#home">My projects</a>' +
    (name ? ' <span aria-hidden="true">/</span> ' + projectLink : '') + back + '</div>' +
    '<div class="lc-hero-text"><div class="lc-stage-mark">' + stageSticker(name ? stage : "project", p.study_type) +
    '<span>' + escapeHTML(name || p.study_flow.name) + '</span>' +
    (name ? '<span data-stage-stamp>' + lcStageStamp(stage, p.stages[stage].status) + '</span>' : '') +
    '</div><h1' + (stage === "know" && route !== "screening" ? ' data-know-headline' : '') + '>' +
    escapeHTML(title || p.question) + '</h1>' + (caption && caption !== (title || p.question) ?
      '<p class="lc-stage-question" data-lc-caption>' + escapeHTML(caption) + '</p>' : '') + '</div></header>';
}

const stageStickers = {
  project:uiIcon("folder", 24), ask:uiIcon("message-circle-question", 24), know:uiIcon("book-open", 24),
  frame:uiIcon("target", 24),
  design:uiIcon("pencil-ruler", 24), simulate:uiIcon("rat", 24), analyse:uiIcon("chart-column", 24), write:uiIcon("pen-line", 24),
};

function stageSticker(stage, studyType) {
  const icon = stage === "simulate" && studyType === "clinical_retrospective" ? uiIcon("target", 24) : stageStickers[stage];
  return '<span class="lc-sticker" aria-hidden="true">' + icon + '</span>';
}

function lcStageStamp(stage, status, animate = false) {
  if (status !== "done") return "";
  const stamps = {ask:"Confirmed", know:"Review complete", frame:"Done", design:"Locked", simulate:"Simulation saved", analyse:"Analysed", write:"Draft ready"};
  return '<span class="lc-stage-stamp' + (animate ? ' lc-stamp-in' : '') + '">' + stamps[stage] + '</span>';
}

function stampStageDone(stage) {
  const stamp = content.querySelector('.lc-stage-hero[data-stage="' + stage + '"] [data-stage-stamp]');
  if (stamp) stamp.innerHTML = lcStageStamp(stage, "done", true);
}

function lcPanel(title, body, sub = "") {
  return '<section class="panel lc-panel"><div class="panel-head"><div><h2>' + title + '</h2>' +
    (sub ? '<p>' + sub + '</p>' : '') + '</div></div><div class="panel-body">' + body + '</div></section>';
}

function pieceRow(piece, owner) {
  const title = escapeHTML(piece.title || piece.id);
  let link;
  if (piece.kind === "review") {
    const earlier = owner.search_history?.find(search => search.review_id === piece.id);
    const href = piece.id === owner.review_id ? lcHref(owner.id, "screening") :
      earlier ? lcHref(owner.id, "screening/" + earlier.review_id) : "#review/" + encodeURIComponent(piece.id);
    link = '<a href="' + href + '">' + title + '</a>';
  }
  else link = '<button type="button" class="trial-button" data-lc="piece-' + (piece.kind === "study" ? "study" : "dataset") +
    '" data-piece="' + escapeHTML(piece.id) + '">' + title + '</button>';
  return '<li>' + link + '<small>' + escapeHTML(label(piece.kind)) + '</small></li>';
}

function journeyView(p, summary = {}) {
  const next = nextStage(p);
  const stages = lcStages(p);
  const clinical = p.study_type === "clinical_retrospective";
  const comesLater = key => (key === "analyse" || key === "write") && !p.study_flow.analyse_available || key === "design" && !p.study_flow.design_available ||
    key === "simulate" && !clinical && !p.study_flow.simulate;
  const progress = !next ? "All stages complete" : comesLater(next) ? "Next stage · " + stages[next].name + " (coming soon)" :
    "Current stage · " + stages[next].name;
  const design = p.experiment_design?.versions?.at(-1)?.design;
  const chart = p.clinical_design?.versions?.at(-1);
  const designReady = clinical ? p.confirmed_at : p.stages.know.status === "done" || p.experiment_design;
  const cards = Object.entries(stages).map(([key, {name, help}]) => {
    const coming = comesLater(key);
    const accessible = !coming && (key === "ask" || key === "know" && p.confirmed_at ||
      key === "design" && designReady ||
      key === "simulate" && (clinical ? p.confirmed_at : design) || key === "analyse" && (clinical ? chart : design) ||
      key === "write" && hasWriteAnalysis(p) || lcJourneyVisited(p, key));
    const current = key === next && !coming;
    const status = coming ? "Coming soon" : p.stages[key].status === "done" ? "Done" :
      p.stages[key].status === "needs attention" ? "Needs attention" :
      current ? "Current step" : accessible ? "Ready" : "Up next";
    const text = stageSticker(key, p.study_type) + '<span>' + escapeHTML(name) + '</span><small>' + status + '</small>';
    const node = accessible ? '<a href="' + lcHref(p.id, key) + '"' + (current ? ' aria-current="step"' : '') +
      ' title="' + escapeHTML(help) + '">' + text + '</a>' : '<span class="lc-locked-node">' + text + '</span>';
    return '<li data-stage="' + key + '"' + (current ? ' class="lc-map-current"' : '') + '>' + node + '</li>';
  }).join("");
  const finding = summary.finding;
  const receipts = finding ? '<div class="lc-project-receipt"><h2>Published evidence</h2>' +
    '<p>' + escapeHTML(findingComparison(finding)) + '</p>' +
    '<small>' + escapeHTML(finding.by || "unverified") + '</small>' +
    '<p><a href="' + lcHref(p.id, "know") + '">See the findings in Know</a></p>' +
    '<details class="lc-disclosure"><summary>Show the receipts</summary><ul class="lc-list">' +
    [finding, summary.comparison].filter(Boolean).map(findingReceipt).join("") + '</ul></details></div>' : '';
  const plan = chart ? '<div class="lc-project-receipt"><h2>Locked chart-review protocol</h2><p>' +
    escapeHTML(chart.protocol.outcome) + ' · ' + escapeHTML(chart.protocol.outcome_window) +
    '</p><a href="' + lcHref(p.id, "design") + '">Review the protocol</a></div>' :
    design ? '<div class="lc-project-receipt"><h2>Locked design</h2><p>' +
    escapeHTML(design.primary_outcome) + ' · ' + escapeHTML(design.time_points.join(", ")) + ' · ' +
    design.arms.length + (design.arms.length === 1 ? ' group' : ' groups') +
    '</p><a href="' + lcHref(p.id, "design") + '">Review the plan</a></div>' : '';
  const pieces = p.pieces.length ? '<details class="lc-disclosure lc-project-pieces"><summary>Linked research</summary><ul class="recent">' +
    p.pieces.map(piece => pieceRow(piece, p)).join("") + '</ul></details>' : '';
  return lcHeader(p, p.question, "project", progress) +
    (p.demo ? '<p class="lab-stamp" data-source="synthetic">SYNTHETIC · practice project</p>' : '') +
    '<section class="lc-level-map" data-evo-anchor aria-label="Project stages"><ol>' + cards + '</ol></section>' +
    lcPaperMeter(p) +
    (design ? '<div data-run-kit></div>' : clinical && chart ? clinicalPreparation(p, chart) : '') +
    (receipts || plan ? '<section class="lc-project-receipts" aria-label="Project findings and design">' + receipts + plan + '</section>' : '') +
    pieces + aiLogDrawer() + '<p><a class="quiet" href="#privacy/' + encodeURIComponent(p.id) + '">Project data controls</a></p>';
}

function aiLogDrawer() {
  return '<details class="lc-disclosure" data-ai-log><summary>What Hippo shared with AI</summary><div aria-live="polite"></div></details>';
}

function mountAiLog(drawer, path) {
  drawer.addEventListener("toggle", async () => {
    if (!drawer.open) return;
    const list = drawer.querySelector("div");
    list.textContent = "Loading AI activity…";
    try {
      const entries = await api(path + "/ai-log");
      if (drawer.isConnected) list.innerHTML = aiLogView(entries);
    } catch (error) { if (drawer.isConnected) list.textContent = error.message; }
  });
}

function aiLogView(entries) {
  if (!entries.length) return '<p>This project has no recorded AI requests.</p>';
  return '<ol class="lc-list">' + entries.map(entry => {
    const classes = (entry.classes || []).join(", ");
    const when = new Date(entry.time);
    const facts = [Number.isNaN(when.getTime()) ? '' : when.toLocaleString(), classes,
      Number.isFinite(entry.bytes) ? entry.bytes + ' bytes' : ''];
    const purpose = entry.purpose || (entry.rule ? "Request blocked" : "AI request");
    return '<li><strong>' + escapeHTML(purpose) + '</strong><p>' + escapeHTML(facts.filter(Boolean).join(" · ")) + '</p></li>';
  }).join('') + '</ol>';
}

function lcJourneyHref(p, route) {
  const parts = String(route || "").split("/");
  if (!parts[0] || !Object.hasOwn(lcStages(p), parts[0]) && !["history", "screening"].includes(parts[0])) return lcHref(p.id);
  return lcHref(p.id, parts.map(encodeURIComponent).join("/"));
}

function lcJourneyVisited(p, stage) {
  if (!p.journey) return false;
  if (p.journey.history?.[stage]?.length || (p.stages[stage]?.status || "not started") !== "not started") return true;
  const clinical = p.study_type === "clinical_retrospective";
  const saved = p.journey.artifacts || {};
  return Boolean({ask:true, know:p.confirmed_at, frame:saved.know,
    design:p.study_flow.design_available && (saved.frame || (clinical ? p.confirmed_at : saved.know && !saved.know.coverage)),
    simulate:clinical ? p.confirmed_at : saved.design, analyse:saved.design, write:saved.analyse}[stage]);
}

function lcPreviousStage(p, stage) {
  const stages = lcStages(p), ordered = Object.keys(stages);
  if (!stages[stage] || stage === "ask") return null;
  const clinical = p.study_type === "clinical_retrospective";
  const skipSimulation = stage === "analyse" && (clinical ?
    p.journey && !p.journey.artifacts?.simulate : !p.study_flow.simulate || p.stages.simulate?.status === "not started");
  const prior = stage === "design" && p.journey && !p.journey.artifacts?.frame &&
    ["done", "in progress"].includes(p.stages.design?.status) && !p.journey.started_from?.design?.some(source => source.stage === "frame") ? "know" :
    ordered.slice(0, ordered.indexOf(stage)).filter(key => key !== "simulate" || !skipSimulation).at(-1);
  if (!stages[prior]) return null;
  const receipt = p.journey?.started_from?.[stage]?.find(item => item.stage === prior);
  return {href:lcJourneyHref(p, receipt?.href || (prior === "frame" ? "frame/brief" : prior)), name:prior === "know" ? "Evidence" : stages[prior].name};
}

function lcJourneyDate(timestamp) {
  if (!timestamp) return "";
  const date = new Date(timestamp);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString(undefined, {day:"numeric", month:"short", year:"numeric"});
}

function lcArtifactLabel(artifact) {
  return artifact.label || (artifact.coverage ? "Partial evidence" : artifact.data_kind === "synthetic" ? "SYNTHETIC · practice data" : "");
}

function lcJourneyNav(p, stage) {
  const steps = Object.entries(lcStages(p)).map(([key, item]) => {
    const stale = p.stages[key]?.status === "needs attention";
    const text = escapeHTML(item.name) + (stale ? '<span class="sr-only"> needs attention</span>' : '');
    return '<li' + (stale ? ' data-needs-attention' : '') + '>' + (lcJourneyVisited(p, key) || key === stage || key === "ask" ?
      '<a href="' + lcHref(p.id, key) + '"' + (key === stage ? ' aria-current="step"' : '') + '>' + text + '</a>' :
      '<span>' + text + '</span>') + '</li>';
  }).join("");
  return '<nav class="lc-journey-nav" aria-label="Project stages"><ol>' + steps + '</ol></nav>';
}

function lcStartedFrom(p, stage) {
  const inputs = p.journey.started_from?.[stage] || [];
  const details = inputs.map(source => {
    const line = [source.title + ' v' + source.version, lcArtifactLabel(source), lcJourneyDate(source.created), source.by || "unverified"].filter(Boolean);
    return '<li><a href="' + escapeHTML(lcJourneyHref(p, source.href || source.stage)) + '">' + escapeHTML(line[0]) + '</a>' +
      (line.length > 1 ? '<small>' + escapeHTML(line.slice(1).join(" · ")) + '</small>' : '') + '</li>';
  }).join("");
  return '<section class="lc-started-from" aria-label="Started from"><h2>Started from…</h2>' + (details ? '<ul>' + details + '</ul>' :
    '<p>' + escapeHTML(stage === "ask" ? p.question : "Open the previous stage to check what is ready to carry forward.") + '</p>') + '</section>';
}

function lcPaperMeter(p) {
  const paper = p.journey?.paper;
  if (!paper?.parts?.length) return "";
  const parts = paper.parts.map(part => {
    const title = escapeHTML(part.title);
    const caption = part.state === "ready" ? "Source ready" : part.state === "stale" ? "Needs update" : "Waiting for source";
    const status = '<small>' + caption + '</small>';
    return '<li data-stage="' + escapeHTML(part.stage) + '" data-state="' + escapeHTML(part.state) + '">' +
      (part.state === "empty" ? '<span>' + title + status + '</span>' :
        '<button type="button" data-lc="paper-preview" data-paper-stage="' + escapeHTML(part.stage) + '" data-paper-title="' + title +
        '">' + title + status + '</button>') + '</li>';
  }).join("");
  return '<section class="lc-paper-meter" aria-label="Closer to your paper"><header><h2>Closer to your paper</h2><p>' +
    paper.ready + ' of ' + paper.total + ' parts of your paper have their source ready</p></header><ol>' + parts + '</ol></section>';
}

async function lcOpenPaperPreview(p, button) {
  const dialog = content.querySelector("[data-paper-dialog]");
  if (!dialog) return;
  const title = dialog.querySelector("h2"), body = dialog.querySelector("[data-paper-text]");
  const request = Symbol();
  body.paperRequest = request;
  title.textContent = button.dataset.paperTitle;
  body.textContent = "Loading the draft preview…";
  dialog.showModal();
  try {
    const result = await api(lcPath(p.id, "/journey/preview/" + encodeURIComponent(button.dataset.paperStage)));
    if (!dialog.isConnected || !dialog.open || body.paperRequest !== request) return;
    body.innerHTML = result.sections?.length ? result.sections.map(section => '<section><h3>' + escapeHTML(section.title) +
      '</h3>' + section.paragraphs.map(part => '<div>' + escapeHTML(part.text) +
        '<small class="lc-by">' + escapeHTML(part.by) + '</small></div>').join("") + '</section>').join("") :
      '<p>' + escapeHTML(result.reason || "There is no manuscript text to preview yet.") + '</p>';
  } catch (error) { if (dialog.isConnected && body.paperRequest === request) body.textContent = error.message; }
}

const lcJourneyNextText = {
  ask:"Know searches for papers and datasets using the question and search terms you confirmed.",
  know:"Frame is where you choose which gap to turn into a study brief.",
  frame:"Design turns the study brief into a study plan with an outcome, groups and timing.",
  design:"Simulate uses the locked design to explore possible outcomes before you collect measurements.",
  simulate:"Analyse compares your measurements using the locked study plan.",
  analyse:"Write starts from the saved analysis and its linked evidence and methods.",
  write:"Choose a download format for the accepted manuscript.",
};

function lcGoAhead(p, stage, backHref) {
  const handoff = p.journey.handoffs?.[stage];
  if (!handoff) return "";
  const artifact = p.journey.artifacts?.[stage];
  const what = artifact ? artifact.title + ' v' + artifact.version : p.stages[stage]?.summary || "";
  const next = handoff.next_stage;
  const separateTab = stage === "analyse" && next === "write" && p.study_type === "clinical_retrospective";
  const why = stage === "design" && next === "analyse" ? "The locked protocol sets up data collection and the planned analysis." :
    lcJourneyNextText[stage] + (separateTab ? " Write opens in a new tab so you can keep this analysis open." : "");
  const previous = lcPreviousStage(p, stage) || {href:lcHref(p.id), name:"Project"};
  const label = escapeHTML(handoff.next_label);
  const missing = handoff.missing?.length ? '<ul class="lc-next-missing" id="lc-next-missing">' + handoff.missing.map(reason =>
    '<li>' + escapeHTML(reason) + '</li>').join("") + '</ul>' : '';
  const action = !handoff.ready ? '<button class="primary" type="button" disabled' +
    (missing ? ' aria-describedby="lc-next-missing"' : '') + '>' + label + '</button>' :
    next ? '<a class="primary" href="' + escapeHTML(lcJourneyHref(p, handoff.href || next)) + '"' +
      (separateTab ? ' target="_blank" rel="noopener noreferrer"' : '') + '>' + label + '</a>' :
      '<button class="primary" type="button" data-lc="show-exports">' + label + '</button>';
  return '<section class="lc-next" aria-label="Go ahead"><div class="lc-next-source">' +
    (what ? '<strong>' + escapeHTML(what) + '</strong>' : '<strong>Finish this stage</strong>') +
    (artifact && lcArtifactLabel(artifact) ? '<small>' + escapeHTML(lcArtifactLabel(artifact)) + '</small>' : '') +
    (artifact?.summary && artifact.summary !== artifact.title ? '<p>' + escapeHTML(artifact.summary) + '</p>' : '') +
    '</div><div class="lc-next-step"><p>' + escapeHTML(why) + '</p>' + missing + '</div><div class="lc-next-actions">' + action +
    '<a class="lc-stage-back" data-stage-back href="' + escapeHTML(backHref || previous.href) + '">' + uiIcon("arrow-left") +
    'Back to ' + escapeHTML(previous.name) + '</a></div></section>';
}

function lcJourneyHistoryRows(p, versions) {
  return '<ol class="lc-list">' + versions.map(version => {
    const earlier = [lcArtifactLabel(version), lcJourneyDate(version.created), version.by || "unverified"].filter(Boolean).join(" · ");
    const descendants = version.downstream?.map(item =>
      '<a href="' + escapeHTML(lcJourneyHref(p, item.href || item.stage)) + '">' +
      escapeHTML((lcStages(p)[item.stage]?.name || item.title) + ' v' + item.version) + '</a>').join(", ");
    return '<li><a href="' + escapeHTML(lcJourneyHref(p, version.href)) + '"><strong>' +
      escapeHTML(version.title + ' v' + version.version) + '</strong></a><p>' + escapeHTML(earlier) + '</p>' +
      (version.summary && version.summary !== version.title ? '<p>' + escapeHTML(version.summary) + '</p>' : '') +
      (version.reason ? '<p>Reason for change · ' + escapeHTML(version.reason) + '</p>' : '') +
      (descendants ? '<p>Used by ' + descendants + '</p>' : '') + '</li>';
  }).join("") + '</ol>';
}

function lcJourneyHistory(p, stage) {
  const versions = p.journey.history?.[stage] || [];
  return '<details class="lc-disclosure lc-journey-history"><summary>Version history</summary>' +
    (versions.length ? lcJourneyHistoryRows(p, versions) : '<p>No saved versions yet.</p>') + '</details>';
}

function lcJourneyWarning(p) {
  if (!p.journey?.guard?.required) return "";
  return '<p class="lc-journey-warning" role="note">' + escapeHTML(p.journey.guard.warning) + ' ' +
    tip("HARKing means deciding what you expected to find after looking at the results. The paper shows when the plan changed and why.") + '</p>';
}

function lcJourneyAction(p, stage, action, buttonLabel, explanation, stale) {
  const artifact = p.journey.artifacts?.design;
  const needsReason = action === "keep" || p.journey.guard?.required;
  return '<details class="lc-disclosure lc-journey-action"><summary>' + buttonLabel + '</summary><p>' + explanation + '</p>' +
    (action === "keep" ? '' : lcJourneyWarning(p)) + '<form data-journey-action="' + action + '" data-journey-stage="' + stage +
    '" data-fingerprint="' + escapeHTML(artifact?.fingerprint || "") + '" data-upstream-fingerprint="' +
    escapeHTML(stale?.new_fingerprint || "") + '"><label>Reason for this choice' + (needsReason ? '' : ' (optional)') +
    '<textarea name="reason" rows="2" maxlength="1000"' + (needsReason ? ' required' : '') + '></textarea></label>' +
    '<div data-journey-find-plan></div><button class="secondary" type="submit">' + buttonLabel + '</button>' +
    '<p class="form-error" role="alert"></p></form></details>';
}

function lcJourneyChanges(p, stage) {
  const stale = p.journey.staleness?.[stage];
  if (!stale?.stale) return "";
  const decision = stale.decision;
  const kept = decision?.action === "keep";
  const resolved = decision?.action === "update" || decision?.action === "restart";
  const waitingForBrief = p.study_brief?.versions?.length && !p.journey.handoffs?.frame?.ready;
  const change = '<p>' + escapeHTML(stale.because) + '</p>' + (stale.old || stale.new ?
    '<dl><dt>Used</dt><dd>' + escapeHTML(stale.old || "Earlier version") + '</dd><dt>Available now</dt><dd>' +
    escapeHTML(stale.new || "Waiting for a current output") + '</dd></dl>' : '');
  const designChoices = stage === "design" ?
    (kept ? '<p>The locked design still uses the earlier version.' + (decision?.reason ? ' ' + escapeHTML(decision.reason) : '') + '</p>' :
      resolved ? '<p>A new draft is open. The locked design stays in your history.</p>' : '') +
    lcJourneyAction(p, stage, "keep", "Keep as is", "Keep using the earlier source and record why.", stale) +
    (waitingForBrief ? '<a class="secondary" href="' + lcHref(p.id, "frame/brief") + '">Open Frame to lock your brief</a>' :
      lcJourneyAction(p, stage, "update", "Update from the new version", "Use the newer source and carry your design into a new draft.", stale) +
      lcJourneyAction(p, stage, "restart", "Start this stage again", "Start a fresh draft and keep the locked design in version history.", stale)) : '';
  return '<section class="lc-journey-change panel" aria-label="What changed"><h2>Needs attention</h2>' + change + designChoices + '</section>';
}

function lcFrameBackbone(p, briefView = false) {
  const frame = lcHeader(p, "Choose which gap your study will answer.", "frame") + '<div id="frame-stage"></div>';
  if (briefView || p.journey.artifacts?.frame) return frame;
  const migrated = p.stages.frame?.status === "done" && !p.journey.artifacts?.frame;
  const draft = p.study_brief?.draft;
  if (!migrated && !draft) return frame;
  const body = (migrated ? '<p>Designed before Frame existed.</p>' : '') +
    (draft ? '<a class="primary" href="' + lcHref(p.id, "frame/brief") + '">Open the draft study brief</a>' :
      lcJourneyAction(p, "frame", "legacy_brief", "Create a brief from this design", "Copy the saved design into a draft study brief for review.")) +
    '<p><a class="secondary" href="' + lcHref(p.id, "design") + '">' +
    (migrated ? 'Review the locked design' : 'Open the existing Design workflow') + '</a></p>';
  return frame + lcPanel("Study brief", body);
}

function lcShowExports() {
  const downloads = content.querySelector("[data-write-downloads]");
  if (!downloads) return;
  downloads.scrollIntoView({block:"start"});
  downloads.querySelector("[data-write-export]")?.focus({preventScroll:true});
}

async function lcChooseNewPlan(p, form) {
  const map = await api(lcPath(p.id, "/gap"));
  if (!form.isConnected) return;
  const groups = designChoices(map.matrix);
  const options = Object.values(groups).flat().filter(gap => !gap.resolved);
  const place = form.querySelector("[data-journey-find-plan]");
  place.innerHTML = options.length ? '<label>Current comparison<select name="plan_id" required><option value="">Choose a comparison</option>' +
    options.map(gap => '<option value="' + escapeHTML(gap.id) + '">' + escapeHTML(gap.endpoint + ' · ' + contextLine(gap.row)) +
      '</option>').join("") + '</select></label>' : '<p><a href="' + lcHref(p.id, "know") + '">Review the comparisons in Know</a></p>';
  place.querySelector("select")?.focus();
}

async function lcSubmitJourneyAction(form, p) {
  const hash = location.hash;
  const {journeyAction, journeyStage, fingerprint, upstreamFingerprint} = form.dataset;
  const button = form.querySelector('[type="submit"]'), feedback = form.querySelector(".form-error");
  button.disabled = true;
  feedback.textContent = "";
  try {
    const planId = form.elements.plan_id?.value;
    await api(lcPath(p.id, "/journey"), {action:journeyAction, stage:journeyStage, reason:form.elements.reason.value.trim(),
      fingerprint:fingerprint || null, upstream_fingerprint:upstreamFingerprint || null, ...(planId ? {plan_id:planId} : {})});
    if (location.hash === hash) {
      const target = lcHref(p.id, journeyAction === "legacy_brief" ? "frame/brief" : journeyStage);
      if (journeyAction !== "keep" && hash !== target) location.hash = target;
      else await openLifecycle(p.id, journeyStage);
    }
  } catch (error) {
    if (location.hash !== hash) return;
    feedback.textContent = error.message;
    if (error.message === "Choose a current comparison from Know to start this design draft." && !form.elements.plan_id) {
      try { await lcChooseNewPlan(p, form); }
      catch (problem) { if (form.isConnected) feedback.textContent = problem.message; }
    }
  } finally { button.disabled = false; }
}

function mountLifecycleJourney(p, stage) {
  if (!p.journey) return;
  const header = content.querySelector(".lc-stage-hero");
  if (!header) return;
  content.querySelector("[data-journey-header]")?.remove();
  content.querySelector("[data-journey-footer]")?.remove();
  if (lcStages(p)[stage]) {
    let stageBody = content.querySelector(":scope > .lc-stage-scroll");
    if (!stageBody) {
      stageBody = document.createElement("div");
      stageBody.className = "lc-stage-scroll";
      for (const node of [...content.children]) if (node.tagName !== "DIALOG") stageBody.append(node);
      content.prepend(stageBody);
    }
    header.insertAdjacentHTML("afterend", '<div data-journey-header data-evo-anchor>' + lcJourneyNav(p, stage) + lcStartedFrom(p, stage) +
      lcPaperMeter(p) + lcJourneyChanges(p, stage) + '</div>');
    stageBody.insertAdjacentHTML("beforeend", '<div data-journey-footer>' + lcJourneyHistory(p, stage) + '</div>');
    content.querySelector(".lc-next")?.remove();
    const plan = stage === "design" && content.querySelector("#m2-design-stage")?.dataset.knowBack;
    content.insertAdjacentHTML("beforeend", lcGoAhead(p, stage, plan ? lcJourneyHref(p, "know/" + plan) : ""));
  }
  if (!content.querySelector("[data-paper-dialog]")) content.insertAdjacentHTML("beforeend",
    '<dialog class="lc-paper-dialog" data-paper-dialog aria-labelledby="lc-paper-title"><header class="dialog-head">' +
    '<h2 id="lc-paper-title"></h2><form method="dialog"><button class="secondary">Close</button></form></header>' +
    '<p>Draft preview · finalise in Write</p><div data-paper-text aria-live="polite"></div></dialog>');
}

async function refreshLifecycleJourney(p, stage, live) {
  if (!p.journey || !live()) return;
  try {
    const current = await api(lcPath(p.id));
    if (!live()) return;
    lifecycleProject = current;
    mountLifecycleJourney(current, stage);
  } catch {
    // The stage remains open, including its saved work, if the journey refresh fails.
  }
}

function lcSavedEvidenceMap(report) {
  const matrix = report?.matrix;
  if (!matrix?.rows.length) return '<p>This saved evidence map has no extracted comparisons.</p>';
  return listed(matrix.rows, row => '<details class="lc-disclosure"><summary>' +
    escapeHTML([row.species, contextLine(row)].filter(Boolean).join(" · ")) + '</summary>' +
    listed(row.cells, (cell, index) => {
      const details = cell.count ? cell.count + (cell.count === 1 ? ' paper' : ' papers') + ' · ' + label(cell.direction) :
        cell.gap_resolved ? 'Reported in full text' : 'No direct evidence';
      return '<strong>' + escapeHTML(matrix.columns[index]) + '</strong><p>' + escapeHTML(details) + '</p>' +
        (cell.review?.reason ? '<p>' + escapeHTML(cell.review.reason) + '</p>' : '') +
        citationChips(cell.count ? cell.pmids : cell.review?.related_pmids || []);
    }, 'No saved outcomes for this comparison.') + '</details>', 'No saved comparisons.');
}

function lcHistoryPage(p, stage, fingerprint, evidenceMap, error) {
  const version = p.journey.history?.[stage]?.find(entry => entry.fingerprint === fingerprint);
  const name = lcStages(p)[stage]?.name;
  const versionedDesign = (p.clinical_design || p.experiment_design)?.versions?.find(entry => entry.fingerprint === fingerprint);
  const details = stage === "know" ? (error ? '<p>' + escapeHTML(error) + '</p>' : lcSavedEvidenceMap(evidenceMap)) :
    stage === "design" && versionedDesign ? (versionedDesign.protocol ? clinicalProtocolVersion(versionedDesign, true) :
      labDesignVersion(versionedDesign, true)) : '';
  return lcHeader(p, name ? name + " version history" : "Project version history") + lcPanel("Saved version",
    (version ? lcJourneyHistoryRows(p, [{...version, href:stage}]) : '<p>This version could not be opened.</p>') +
    details +
    '<p><a class="secondary" href="' + lcJourneyHref(p, stage) + '">' + (name ? 'Open ' + escapeHTML(name) : 'Back to Project') + '</a></p>');
}

function lcClinicalAnalysisJourney(p, runId) {
  const journey = p.journey;
  if (!runId || !journey || journey.artifacts?.analyse?.id === runId) return p;
  const saved = journey.history?.analyse?.find(entry => entry.id === runId);
  if (!saved) return p;
  const design = journey.history.design.filter(entry => saved.based_on.includes(entry.fingerprint));
  const current = saved.based_on.includes(journey.artifacts.design?.fingerprint);
  const handoff = {...journey.handoffs.analyse, href:"write/" + runId};
  if (!current) {
    handoff.ready = false;
    handoff.missing = ["Open the current analysis to start or continue your manuscript."];
  }
  return {...p, journey:{...journey, started_from:{...journey.started_from, analyse:design},
    artifacts:{...journey.artifacts, analyse:saved}, handoffs:{...journey.handoffs, analyse:handoff}}};
}

function lcAskVersion(p, source, title) {
  const fields = Object.entries(p.study_flow.question_fields).filter(([key]) => source.fields?.[key]).map(([key, label]) =>
    '<dt>' + escapeHTML(label) + '</dt><dd>' + escapeHTML(source.fields[key]) + '</dd>').join("");
  const queryLabel = source.discovery ? "Saved query preview" : "Exact PubMed query";
  return '<section class="lc-ask-version"><h3>' + escapeHTML(title) + '</h3>' +
    (source.by ? '<p class="lc-by">' + escapeHTML(source.by) + '</p>' : '') +
    '<dl>' + fields + '<dt>' + queryLabel + '</dt><dd class="lc-source-text">' + escapeHTML(source.query) + '</dd></dl></section>';
}

function lcArchivedAsk(p, version) {
  const entry = p.search_history?.find(item => String(item.version) === version);
  return lcHeader(p, "Earlier question and search terms", "ask") + lcPanel("Saved version",
    (entry ? lcAskVersion(p, entry, 'Search version ' + entry.version) + '<p><a href="' +
      lcJourneyHref(p, "screening/" + entry.review_id) + '">Review its saved screening decisions</a></p>' :
      '<p>This question version could not be opened.</p>') +
    '<a class="secondary" href="' + lcHref(p.id, "ask") + '">Back to the current question</a>');
}

function askView(p, job) {
  const locked = job.operation_active || ["running", "stopping"].includes(job.status);
  const rerun = job.status !== "idle" && !locked;
  const correction = locked ? null : p.ask_correction;
  const draft = p.question_draft || {}, fields = correction?.fields || p.question_structured || draft.fields || {};
  const draftNote = [p.question_by || draft.by, draft.reason, draft.notice].filter(Boolean).join(" · ");
  const readOnly = locked ? ' readonly' : '';
  const field = ([key, title]) => '<label>' + escapeHTML(title) + '<input name="' + key +
    '" maxlength="300" value="' + escapeHTML(fields[key]) + '"' + readOnly + '></label>';
  const entries = Object.entries(p.study_flow.question_fields);
  const primary = entries.filter(([key]) => fields[key] || ["exposure", "outcomes"].includes(key));
  const extras = entries.filter(entry => !primary.includes(entry));
  const measured = !locked && p.experiment_design?.versions?.at(-1)?.design?.primary_outcome;
  const outcomeOption = measured && measured !== fields.outcomes ? '<button type="button" class="quiet" data-lc="use-outcome" value="' +
    escapeHTML(measured) + '">Use the locked outcome · ' + escapeHTML(measured) + '</button>' : '';
  const history = p.search_history?.length ? '<details class="lc-disclosure"><summary>Previous searches</summary><ul class="lc-list">' +
    p.search_history.slice().reverse().map(entry => '<li><a href="' + lcHref(p.id, "screening/" + entry.review_id) +
      '">Search version ' + entry.version + '</a><p>' + escapeHTML(entry.query) + '</p></li>').join("") + '</ul></details>' : '';
  const versioned = !locked && p.confirmed_at && p.journey;
  const version = p.search_version || 1;
  return lcHeader(p, "Shape the study question.", "ask") + lcPanel("Question and search terms",
    '<p>' + (locked ? 'Pause the active search in Know before using different terms.' : rerun ?
      'A new search version keeps the previous search and its evidence in this project.' :
      'Fill in what you know. Leave unknown details blank.') + '</p>' +
    (versioned ? lcAskVersion(p, {fields:p.question_structured, query:p.query, by:p.question_by,
      discovery:p.know_discovery_enabled}, 'Search version ' + version) +
      '<button type="button" class="secondary" data-lc="edit-question">Edit (creates version ' + (version + 1) + ')</button>' :
      p.confirmed_at ? '<p>Search version ' + version + '</p>' : '') +
    (correction ? '<p>Hippo separated the stated exposures from the outcome. Check the suggestion before searching again.</p>' : '') +
    (draftNote && !versioned ? '<p class="lc-by" role="status">' + escapeHTML(draftNote) + '</p>' : '') +
    (!p.confirmed_at ? '<div class="split-line"><button type="button" class="secondary" data-lc="draft">' +
      (draft.by && !draft.reason ? 'Suggest fields again with AI' : 'Suggest fields with AI') + '</button></div>' : '') +
    '<form id="lc-ask" data-rerun="' + rerun + '"' + (versioned ? ' hidden' : '') + '><div class="lc-fields">' + primary.map(field).join("") + '</div>' + outcomeOption +
    (extras.length ? '<details class="lc-disclosure"><summary>Add detail</summary><div class="lc-fields">' +
      extras.map(field).join("") + '</div></details>' : '') +
    '<details class="lc-query lc-disclosure" data-ask-query><summary>Show search query</summary><label>' +
    (p.know_discovery_enabled ? 'Saved query preview' : 'Exact PubMed query') +
    '<textarea rows="3" name="query" maxlength="1000"' + readOnly + '>' + escapeHTML(correction?.query || p.query || draft.query || "") +
    '</textarea></label>' + (locked ? '' : '<button type="button" class="secondary" data-lc="query">Build query from these fields</button>') +
    (p.know_discovery_enabled ? '<p>Know plans its search using your original question and confirmed fields.</p>' : '') +
    '</details><p id="lc-query-help" role="status"></p><p class="form-error" role="alert"></p><div class="split-line">' +
    (locked ? '<a class="primary" href="' + lcHref(p.id, "know") + '">Open Know</a>' :
      '<button class="primary" type="submit">' + (rerun ?
        (p.know_discovery_enabled ? 'Save new search version' : 'Re-run search with these terms') : 'Confirm question and continue') +
      '</button>') + '</div></form>' + history);
}

const knowSteps = {
  PubMed: ["Find papers on PubMed", "Searching PubMed"],
  "ClinicalTrials.gov": ["Find posted trial results on ClinicalTrials.gov", "Searching ClinicalTrials.gov"],
  GEO: ["Find GEO datasets", "Searching GEO for datasets"],
  OpenML: ["Check the OpenML catalog", "Checking the bundled OpenML catalog"],
  Screening: ["Screen titles and abstracts", "Checking which papers meet your criteria"],
  Extraction: ["Extract and validate evidence", "Extracting evidence from the included papers"],
};

function paperReference(paper) {
  const id = String(paper.pmid || "");
  if (/^(?:[A-Z]{2,8}:|(?:PPR|PMC)\d+$)/.test(id)) return paperLink(id, paper.title || id, paper.source);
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

function knowJobMessage(job) {
  if (job.coverage) return job.coverage.verified + " of " + job.coverage.included +
    " included papers have a verified extraction. You can take those papers into Frame.";
  return job.message?.startsWith("Waiting for AI rate limit") ? "Working…" : job.message || "";
}

function knowProgress(job) {
  if (job.status === "idle") return "";
  const phases = job.phases || [];
  const active = phases.find(phase => phase.state === "running");
  const working = job.status === "running" || job.status === "stopping";
  const titles = {stopped:"Search paused", stopping:"Stop requested",
    "needs attention":"The search needs attention"};
  const heading = job.coverage ? "Verified evidence is available for Frame" : titles[job.status] || knowSteps[job.step]?.[1] ||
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
  const message = knowJobMessage(job);
  return '<div class="lc-progress">' + (job.status === "done" ? '' : '<h3>' + escapeHTML(heading) + '</h3>') +
    '<p>' + escapeHTML(message) + '</p>' +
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
  else if (job.coverage && p.journey) controls = '<a class="primary" href="' + escapeHTML(lcJourneyHref(p, "frame")) +
    '">Go ahead: frame with verified papers</a><button class="secondary" data-lc="start">Retry papers needing review</button>';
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
  const privacy = 'Search terms go to PubMed, ClinicalTrials.gov and GEO. hippo checks its bundled OpenML catalog. ' +
    'If you request AI screening or extraction, the provider receives the relevant question, eligibility criteria and public paper text. Uploaded rows are excluded.';
  const started = job.status !== "idle";
  const terms = '<p class="lc-source-text">' + escapeHTML(p.query || 'Confirm the question in Ask first.') + '</p>';
  const preview = p.confirmed_at ? '<div><p><strong>Exact PubMed query</strong></p>' + terms +
    '<a href="' + lcHref(p.id, 'ask') + '">Edit search terms</a></div>' : '';
  const details = '<details class="lc-disclosure"><summary>Search terms and data sharing</summary>' +
    terms + '<p>' + privacy + '</p></details>';
  const body = '<div id="lc-job-activity">' + knowProgress(job) + '</div>' +
    (!started ? preview + '<p>' + privacy + '</p>' : '') +
    '<div id="lc-job-actions">' + jobActions(p, job) + '</div>' + (started ? details : '');
  const feedback = '<span class="sr-only" id="lc-job-announcement" role="status"></span><p class="form-error" role="alert"></p>';
  if (job.status === "done") {
    return '<details class="lc-search-history"><summary><strong>Search complete</strong> ' +
      '<span>View search activity</span></summary><div class="panel-body">' + body + '</div></details>' + feedback;
  }
  return lcPanel("Evidence search", body + feedback);
}

function updateJobPanel(p, job) {
  const host = document.querySelector("#lc-job");
  if (!host) return;
  if ((job.status === "done") !== Boolean(host.querySelector(".lc-search-history"))) {
    const hadFocus = host.contains(document.activeElement);
    host.innerHTML = jobPanel(p, job);
    if (hadFocus) host.querySelector("summary, button, a")?.focus({preventScroll:true});
    host.querySelector("#lc-job-announcement").textContent = knowJobMessage(job);
    return;
  }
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
  const summary = [knowJobMessage(job),job.current_paper?.title].filter(Boolean).join(" ");
  const announcement = document.querySelector("#lc-job-announcement");
  if (announcement.textContent !== summary) announcement.textContent = summary;
}

function screeningControls(row, busy) {
  if (row.manual_screening) {
    const buttons = manualScreenButtons(row, 'data-lc="manual-screen"', busy);
    return buttons + (row.status === "included" ? '<button type="button" class="secondary" data-lc="manual-extract" data-pmid="' +
      escapeHTML(row.pmid) + '"' + (busy ? ' disabled' : '') + '>Enter or review evidence</button>' : '');
  }
  const undo = row.status === "included" && row.producer === "hippo researcher inclusion" && row.original_decision;
  if (!row.digest || (!undo && !["excluded","uncertain"].includes(row.status))) return "";
  return '<div class="lc-screen-action"><button type="button" class="secondary" data-lc="' +
    (undo ? 'undo-inclusion' : 'include-paper') + '" data-pmid="' + escapeHTML(row.pmid) +
    '" data-digest="' + escapeHTML(row.digest) + '"' + (busy ? ' disabled' : '') + '>' +
    (undo ? 'Undo inclusion' : 'Include in this review') + '</button><p class="form-error" role="alert"></p></div>';
}

function screeningView(review, job, archived = false, separated = false) {
  const busy = job.operation_active || ["running","stopping"].includes(job.status);
  const extraction = job.phases?.find(phase => phase.name === "Extraction");
  const remaining = (extraction?.total || 0) - (extraction?.done || 0);
  let next = "";
  if (archived) next = '<p>This search version is saved for reference.</p>';
  else if (busy) {
    next = '<p>The evidence search is active. You can change a screening decision once the search pauses or finishes.</p>' +
      '<button class="secondary" type="button" data-lc="reload-screening">Refresh decisions</button>';
  } else if (!separated && remaining > 0 && job.status !== "done") {
    const otherWork = review.counts?.pending > 0 || job.phases.some(phase => phase.name !== "Extraction" && phase.state !== "done");
    next = '<div class="lc-screen-action"><p>' + remaining + (remaining === 1 ? ' included paper needs' : ' included papers need') +
      ' a validated extraction. ' + (otherWork ? 'Resuming also finishes pending searches and screening. ' : '') +
      'The AI provider receives the public paper text when extraction is requested.</p>' +
      '<button class="primary" type="button" data-lc="start-extraction">' +
      (otherWork ? 'Resume evidence search' : 'Extract pending evidence with AI') + '</button>' +
      '<p class="form-error" role="alert"></p></div>';
  }
  if (!archived && !busy && review.screening_notice) {
    next = '<p>' + escapeHTML(review.screening_notice) + ' You can read each abstract and record its eligibility.</p>' + next +
      (!separated && remaining === 0 && review.counts.pending ? '<button class="secondary" data-lc="start-extraction">Retry AI screening</button>' : '');
  }
  const querySummary = review.discovery_id ? '<p>These papers came from the saved Know discovery.</p>' :
    '<p class="lc-source-text">' + escapeHTML(review.query) + '</p>';
  return lcPanel("Which papers counted?", querySummary + '<p>' +
    escapeHTML(review.criteria) + '</p>' + (review.agreement ? screeningAgreement(review.agreement) : '') +
    (review.searched_at ? '<p>' + review.total + ' literature records · ' +
    review.counts.included + ' included · ' + review.counts.excluded + ' excluded · ' +
    review.counts.uncertain + ' need full text · ' + review.counts.pending + ' pending</p>' +
    '<p id="lc-screen-feedback" role="status" tabindex="-1"></p>' + next +
    ["included","excluded","uncertain","pending"].map(key => screenGroup(review, key,
      key === "uncertain" ? "Need full text" : label(key), row => archived ? '' : screeningControls(row, busy))).join("") :
    '<p>The PubMed search has no saved results yet.</p>'));
}

async function changeInclusion(button, p) {
  const panel = button.closest("#lc-screening");
  const include = button.dataset.lc === "include-paper";
  const pmid = button.dataset.pmid;
  const controls = [...panel.querySelectorAll('button[data-lc]:not(:disabled)')];
  controls.forEach(control => { control.disabled = true; });
  button.textContent = "Saving decision…";
  const openGroups = [...panel.querySelectorAll("details[data-screen-group][open]")].map(el => el.dataset.screenGroup);
  try {
    const job = await api(lcPath(p.id, "/screening/" + encodeURIComponent(pmid)),
      {digest:button.dataset.digest, review_id:p.review_id, ...(button.dataset.lc === "manual-screen" ?
        {status: button.dataset.status, previous_status: button.dataset.prior} : {include})});
    reviewCache.delete(p.review_id);
    let review;
    try {
      review = await api("/api/research/review-plans/" + encodeURIComponent(p.review_id) + "/pubmed");
    } catch (error) {
      throw new Error("Decision saved. Refresh this page to see the updated screening list. " + error.message);
    }
    if (!panel.isConnected) return;
    knowJob = job;
    panel.innerHTML = screeningView(review, job, false, p.know_discovery_enabled);
    const row = [...panel.querySelectorAll("[data-screen-pmid]")].find(el => el.dataset.screenPmid === pmid);
    for (const group of panel.querySelectorAll("[data-screen-group]")) {
      group.open = openGroups.includes(group.dataset.screenGroup) || group.contains(row);
    }
    const feedback = panel.querySelector("#lc-screen-feedback");
    feedback.textContent = button.dataset.lc === "manual-screen" ? "Screening decision saved for PMID " + pmid + "." : include ?
      "PMID " + pmid + " included by researcher." : "Original screening decision restored for PMID " + pmid + ".";
    if (include && panel.querySelector('[data-lc="start-extraction"]')) feedback.focus();
    else (row?.querySelector("button[data-lc]") || feedback).focus();
  } finally {
    controls.forEach(control => { control.disabled = false; });
  }
}

async function openLifecycle(id, stage) {
  const token = ++lifecycleLoad, hash = location.hash;
  const routeParts = hash.split("/");
  clearTimeout(knowTimer);
  const live = () => token === lifecycleLoad && hash === location.hash;
  content.innerHTML = '<p class="loading" role="status">Opening research project…</p>';
  try {
    const path = lcPath(id);
    const [p, job] = await Promise.all([api(path), ["ask","know","screening"].includes(stage) ? api(path + '/know') : null]);
    if (!live()) return;
    lifecycleProject = p;
    knowJob = job;
    if (stage === "history" && p.journey) {
      const [sourceStage, fingerprint] = routeParts.slice(3);
      if (sourceStage === "frame" && fingerprint) {
        location.replace(lcHref(p.id, "frame/brief/" + encodeURIComponent(fingerprint)));
        return;
      }
      const archived = sourceStage === "know" && p.journey.history.know.some(item => item.fingerprint === fingerprint) ?
        await api(path + "/journey/history/know/" + encodeURIComponent(fingerprint)).catch(error => ({error:error.message})) : {};
      if (live()) content.innerHTML = lcHistoryPage(p, sourceStage, fingerprint, archived.map, archived.error);
    }
    else if (stage === 'ask') content.innerHTML = routeParts[3] ? lcArchivedAsk(p, routeParts[3]) : askView(p, job);
    else if (stage === "frame" && p.journey) {
      const view = routeParts[3];
      content.innerHTML = lcFrameBackbone(p, view === "brief");
      if (view === "brief") openBriefStage(p, live, routeParts[4]);
      else openFrameStage(p, live, view, routeParts[4]);
    }
    else if (stage === 'screening' && p.review_id) {
      const archived = p.search_history?.find(entry => entry.review_id === hash.split("/")[3]);
      const review = await api("/api/research/review-plans/" + encodeURIComponent(archived?.review_id || p.review_id) + "/pubmed");
      if (live()) content.innerHTML = lcHeader(p, archived ? "Screening decisions from search version " + archived.version : "Screening decisions", "screening") +
        '<a class="secondary" href="' + lcHref(p.id, archived ? "ask" : "know") + '">' +
        (archived ? "Back to Ask" : p.know_discovery_enabled ? "Back to literature discovery" : "Back to the evidence map") +
        '</a><div id="lc-screening">' + screeningView(review, job, Boolean(archived), p.know_discovery_enabled) + '</div>';
      if (live() && routeParts[3] === "paper") {
        const row = [...content.querySelectorAll("[data-screen-pmid]")].find(item => item.dataset.screenPmid === routeParts[4]);
        if (row) {
          row.closest("details[data-screen-group]").open = true;
          row.tabIndex = -1;
          row.focus();
        }
      }
    }
    else if (p.study_type === "clinical_retrospective" && stage === "simulate") await openClinicalExpected(p, live);
    else if (p.study_type === "clinical_retrospective" && stage === "analyse") await openClinicalAnalyse(p, live, hash.split("/")[3]);
    else if ((stage === "design" && !p.study_flow.design_available) || (stage === "simulate" && !p.study_flow.simulate)) {
      content.innerHTML = lcHeader(p, "Start with the published evidence.", stage) + lcPanel("Study workflow",
        '<p>' + (stage === "design" ? 'Design is coming soon for this study type.' : 'Published-rate comparisons are coming soon.') + '</p>' +
        '<a class="primary" href="' + lcHref(p.id, p.confirmed_at ? "know" : "ask") + '">' +
        (p.confirmed_at ? 'Open Know' : 'Open Ask') + '</a>');
    }
    else if (stage === "design" && p.study_type === "clinical_retrospective") await openClinicalDesign(p, live);
    else if (stage === "design") await openDesignStage(p, live, hash.split("/")[3]);
    else if (stage === "simulate" && hash.split("/")[3] === "dose-response") await openDoxEF(p,live);
    else if (stage === "simulate") await openSimulationStage(p, live, hash.split("/")[3] === "playback");
    else if (stage === "know" && p.know_discovery_enabled) {
      if (routeParts[3]) {
        content.innerHTML = lcHeader(p, "Explore the verified evidence.", "know") +
          '<div class="split-line"><a class="secondary" href="' + lcHref(p.id, "know") +
          '">Back to literature discovery</a></div>' +
          (p.study_type === "clinical_retrospective" ? '<div data-clinical-know></div>' : '') + '<div id="lc-results"></div>';
        await openKnowMap(p, live, routeParts[3]);
      } else {
        content.innerHTML = lcHeader(p, "Find scientific literature.", "know") + knowDiscoveryShell(p) +
          (p.study_type === "clinical_retrospective" ? '<div data-clinical-know></div>' : '');
        const discovery = content.querySelector("[data-know-discovery]");
        if (discovery) mountKnowDiscovery(p, discovery, live);
        if (p.study_type === "clinical_retrospective") mountClinicalKnow(p, live);
      }
    }
    else if (stage === 'know') {
      content.innerHTML = lcHeader(p, "Find out what the research says.", "know") + '<div id="lc-job">' + jobPanel(p, job) +
        '</div>' + (p.study_type === "clinical_retrospective" ? '<div data-clinical-know></div>' : '') + '<div id="lc-results"></div>';
      if (p.study_type === "clinical_retrospective" && job.status === "idle") mountClinicalKnow(p, live);
      if (job.status !== "idle") {
        await openKnowMap(p, live, routeParts[3]);
        if (live() && ["running","stopping"].includes(job.status)) pollKnow(p, live);
      }
    } else if (stage === "analyse" && p.study_flow.analyse_available) {
      await openLabStage(p, live);
    } else if (stage === "write") {
      await openWriteStage(p, live, hash.split("/")[3]);
    } else if (stage === "analyse") {
      content.innerHTML = lcHeader(p, "Analysis tools are coming soon.", stage) +
        '<a class="primary" href="' + lcHref(p.id) + '">Return to your project</a>';
    } else {
      const findings = p.review_id ? await api(path + "/findings").catch(() => ({})) : {};
      if (live()) {
        content.innerHTML = journeyView(p, findings);
        mountAiLog(content.querySelector("[data-ai-log]"), path);
      }
    }
    if (live()) {
      if (p.demo) content.querySelector(".lc-crumb")?.insertAdjacentHTML("beforeend",
        '<a class="quiet" href="#tour">Back to the practice tour</a>');
      const journeyProject = stage === "analyse" && p.study_type === "clinical_retrospective" ?
        lcClinicalAnalysisJourney(p, routeParts[3]) : p;
      if (journeyProject === p && !["frame", "history"].includes(stage) && !(stage === "ask" && routeParts[3])) mountEvo(p, stage, live);
      if (content.querySelector("[data-run-kit]")) mountRunKit(p, live);
      const journeyStage = stage === "screening" && !routeParts[3] ? "know" :
        routeParts[3] && (stage === "ask" || stage === "screening") ? null : stage;
      mountLifecycleJourney(journeyProject, journeyStage);
      if (stage === "write" && routeParts[3] === "export") lcShowExports();
    }
  } catch (error) {
    if (live()) content.innerHTML = '<p class="form-error" role="alert">' + escapeHTML(error.message) + '</p><a href="#home">Back to my research</a>';
  }
}

async function openKnowMap(p, live, planId) {
  try {
    await loadMap(p, live);
    if (live() && planId === "matrix") content.querySelector('[data-map-view="matrix"]')?.click();
    else if (planId && live()) openComparisonById(planId);
  } catch (error) {
    if (live()) document.querySelector("#lc-results").innerHTML = '<p role="alert">The evidence map could not load. ' +
      escapeHTML(error.message) + '</p><button class="secondary" data-lc="reload-map">Reload evidence map</button>';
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
        if (job.status === "done" && knowJob?.status !== "done") stampStageDone("know");
        knowJob = job;
        updateJobPanel(p, job);
      }
      if (["running","stopping"].includes(job.status)) pollKnow(p, live);
      else {
        await loadMap(p, live);
        if (live()) {
          mountEvo(p, "know", live);
          void refreshLifecycleJourney(p, "know", live);
        }
      }
    } catch (error) {
      if (live()) {
        document.querySelector("#lc-job .form-error").textContent = error.retryable ?
          "Hippo lost its connection to the search. Reconnecting…" : error.message;
        if (error.retryable) pollKnow(p, live);
      }
    }
  }, 1500);
}

function askData(form) {
  return Object.fromEntries(askFieldKeys.map(key => [key, form.elements[key]?.value.trim() || ""]));
}

function askFormState(form) {
  return JSON.stringify([askFieldKeys.map(key => form.elements[key]?.value), form.elements.query.value, form.dataset.editVersion]);
}

function showAskQuery(form, message) {
  form.querySelector("[data-ask-query]").open = true;
  form.querySelector("#lc-query-help").textContent = message;
  form.elements.query.focus();
}

function selectedLifecycle() {
  return location.hash.split("/")[1] === lifecycleProject?.id ? lifecycleProject : null;
}

function lcNotice(message, origin) {
  const error = origin?.closest(".lc-screen-action,dialog,form,.panel")?.querySelector(".form-error");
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
    '<button class="close" data-close="detail-dialog" aria-label="Close">' + uiIcon("x") + '</button></div>' + (pieces.length ?
    '<form id="lc-piece"><label>Study, review or dataset<select name="piece">' + pieces.map(piece => '<option value="' +
      escapeHTML(piece.kind + "/" + piece.id) + '">' + escapeHTML(label(piece.kind) + " · " + piece.title) + '</option>').join("") +
      '</select></label><p class="form-error" role="alert"></p><button class="primary" type="submit">Link to project</button></form>' :
    '<p>All available studies, reviews and datasets are already linked.</p>');
  detailDialog.showModal();
}

function citationChips(ids) {
  return (ids || []).map(id => /^[0-9]+$/.test(id) ?
    '<a class="lc-cite" href="https://pubmed.ncbi.nlm.nih.gov/' + encodeURIComponent(id) +
    '/" target="_blank" rel="noopener noreferrer">PMID ' + escapeHTML(id) + '</a>' :
    paperReference({pmid:id, title:id})).join(" ");
}

function contextLine(row) {
  return [row.derived ? "Possible combination" : "", row.intervention || "Intervention unspecified",
    row.comparator ? "vs " + row.comparator : "", row.time_point, row.cell_system].filter(Boolean).join(" · ");
}

function entryHeading(row, heading = "h3") {
  return '<' + heading + '>' + escapeHTML(row.endpoint) + (row.species ? ' <span class="lc-tag">' + escapeHTML(row.species) + '</span>' : '') +
    '</' + heading + '><p>' + escapeHTML(contextLine(row)) + '</p>';
}

function listed(items, html, empty) {
  return items?.length ? '<ul class="lc-list">' + items.map(item => '<li>' + html(item) + '</li>').join("") +
    '</ul>' : '<p>' + escapeHTML(empty) + '</p>';
}

const reviewTiers = {explore:"Explore first", check:"Check first", defer:"Defer for now"};
const opportunitiesPerPage = 5;

function reviewPriority(review) {
  return review?.visit_alias ? "check" : review?.priority;
}

function shortlistedOpportunities(matrix) {
  const eligible = [];
  matrix.rows.forEach((row, i) => row.cells.forEach((cell, j) => {
    if (!cell.count && !cell.gap_resolved && !cell.review?.visit_alias && cell.review?.opportunity) eligible.push({row, cell, i, j});
  }));
  return eligible.sort((a, b) => Number(Boolean(b.row.derived)) - Number(Boolean(a.row.derived)) ||
    b.cell.review.related_pmids.length - a.cell.review.related_pmids.length).slice(0, opportunitiesPerPage);
}

function opportunityCards(matrix, leads, technical = false) {
  return '<ul class="lc-leads">' + leads.map(({row, cell, i, j}) => {
    const review = cell.review, tier = reviewPriority(review);
    return '<li><button class="lc-lead" type="button" data-map-cell data-row="' + i + '" data-col="' + j +
      '" aria-controls="lc-cell-result" aria-pressed="false"><span class="lc-lead-title">' +
      escapeHTML(matrix.columns[j]) + '</span>' +
      (technical ? '<span class="lc-tier tier-' + tier + '">' + (review.visit_alias ? 'Check visit labels' : reviewTiers[tier]) + '</span>' : '') +
      '<span class="lc-lead-context">' + escapeHTML([row.species, contextLine(row)].filter(Boolean).join(" · ")) +
      '</span><span class="lc-lead-cta ui-icon-label">' + (review.visit_alias ? 'Review timing' : 'View plan') + uiIcon("arrow-right") + '</span>' +
      '<span class="lc-lead-reason">' + escapeHTML(technical ? review.reason : review.opportunity) + '</span>' +
      '</button></li>';
  }).join("") + '</ul>';
}

function opportunityShortlist(matrix, project) {
  const leads = shortlistedOpportunities(matrix);
  if (leads.length) return opportunityCards(matrix, leads);
  const aliases = matrix.rows.some(row => row.cells.some(cell => cell.review?.visit_alias));
  return '<p class="lc-no-leads">This review found no clear new comparison.' +
    (aliases ? ' Some empty cells may be measurements the same paper reports under another visit label.' : '') + '</p>' +
    (project ? '<a class="primary" href="' + lcHref(project.id, 'ask') + '">Widen the search</a>' : '');
}

function opportunityList(matrix, priority = "all", page = 0) {
  const byTier = {explore:[], check:[], defer:[]};
  matrix.rows.forEach((row, i) => row.cells.forEach((cell, j) => {
    const tier = reviewPriority(cell.review);
    if (!cell.count && !cell.gap_resolved && Object.hasOwn(byTier, tier)) byTier[tier].push({row, cell, i, j});
  }));
  const all = Object.values(byTier).flat();
  const leads = priority === "started" ? all.filter(({cell}) => cell.review.completed?.length) : byTier[priority] || all;
  const lastPage = Math.max(0, Math.ceil(leads.length / opportunitiesPerPage) - 1);
  page = Math.max(0, Math.min(page, lastPage));
  const first = page * opportunitiesPerPage;
  const filters = Object.entries({all:"All priorities", ...reviewTiers}).map(([key, name]) =>
    '<option value="' + key + '"' + (priority === key ? ' selected' : '') + '>' + name + ' (' +
    (byTier[key]?.length ?? all.length) + ')</option>').join("") +
    '<option value="started"' + (priority === "started" ? ' selected' : '') + '>Started plans</option>';
  const cards = leads.slice(first, first + opportunitiesPerPage);
  return '<div class="lc-map-tools"><label for="lc-priority-filter">Review priority</label>' +
    '<select id="lc-priority-filter" data-page="' + page + '">' + filters + '</select></div>' +
    (cards.length ? opportunityCards(matrix, cards, true) :
      '<p class="lc-no-leads">' + (priority === "started" ? 'Check a step in a starting plan to find it here.' :
        priority === "all" ? 'No candidate comparisons to review yet.' :
        'No comparisons in this priority group.') + '</p>') +
    (lastPage > 0 ? '<nav class="lc-lead-pages" aria-label="Research opportunity pages">' +
      '<button type="button" class="secondary" data-map-page="' + (page - 1) + '"' + (page === 0 ? ' disabled' : '') +
      '>Previous</button><span role="status">' + (first + 1) + '–' + Math.min(first + opportunitiesPerPage, leads.length) +
      ' of ' + leads.length + '</span><button type="button" class="secondary" data-map-page="' + (page + 1) + '"' +
      (page === lastPage ? ' disabled' : '') + '>Next</button></nav>' : '');
}

function matrixTable(matrix, endpoint = "all") {
  const columns = matrix.columns.map((title, j) => ({title,j})).filter(col => endpoint === "all" || col.j === Number(endpoint));
  const options = matrix.columns.map((name, j) => '<option value="' + j + '"' + (j === Number(endpoint) ? ' selected' : '') +
    '>' + escapeHTML(name) + '</option>').join("");
  const keyLabels = {...reviewTiers, single:"1 paper", multiple:"2+ papers", fulltext:"Full-text evidence", unranked:"Unranked"};
  const visibleColors = new Set();
  const body = matrix.rows.map((row, i) => '<tr><th scope="row">' + escapeHTML(contextLine(row)) +
    '<small>' + escapeHTML(row.species) + '</small></th>' + columns.map(({title,j}) => {
      const cell = row.cells[j], tier = reviewPriority(cell.review);
      const resolved = cell.gap_resolved && !cell.count;
      const color = cell.count > 0 ? (cell.count === 1 ? "single" : "multiple") : resolved ? "fulltext" :
        (Object.hasOwn(reviewTiers, tier) ? tier : "unranked");
      visibleColors.add(color);
      const unit = cell.count === 1 ? "paper" : "papers";
      const verifyVisit = !cell.count && !resolved && cell.review?.visit_alias;
      const main = cell.count ? cell.count + " " + unit : resolved ? "Reported in full text" :
        verifyVisit ? "Possible match" : "No direct evidence";
      const hint = cell.count ? label(cell.direction) : resolved ? "" : verifyVisit ? "Check visit labels" : keyLabels[color];
      return '<td><button type="button" class="lc-cell tier-' + color +
        (cell.count || resolved ? '' : ' lc-empty-cell') + '" data-map-cell data-row="' + i + '" data-col="' + j +
        '" aria-pressed="false" aria-controls="lc-cell-result" aria-label="' +
        escapeHTML([title, contextLine(row), row.species, main + " in this review", ...(cell.count || verifyVisit ? [hint] : [])].join(", ")) +
        '"><strong>' + main + '</strong>' + (hint ? '<small' + (cell.count || verifyVisit ? '' : ' class="lc-technical"') +
        '>' + escapeHTML(hint) + '</small>' : '') + '</button></td>';
    }).join("") + '</tr>').join("");
  const key = Object.entries(keyLabels).filter(([color]) => visibleColors.has(color)).map(([color, name]) =>
    '<li' + (Object.hasOwn(reviewTiers, color) || color === 'unranked' ? ' class="lc-technical"' : '') +
    '><i class="lc-key-swatch tier-' + color + '" aria-hidden="true"></i>' + name + '</li>').join("");
  return '<div class="lc-map-tools"><label for="lc-outcome-filter">Outcome to compare</label><select id="lc-outcome-filter">' +
    '<option value="all">All outcomes</option>' + options + '</select></div>' +
    '<p class="lc-grid-note">Each filled cell shows how many publications report the comparison and the direction they found. Related publications can share a cohort.</p>' +
    '<ul class="lc-color-key" aria-label="Matrix color key">' + key + '</ul>' +
    '<div class="lc-matrix-wrap" tabindex="0" role="region" aria-label="Evidence matrix, scroll across for more outcomes"><table class="lc-matrix">' +
    '<thead><tr><th scope="col">Comparison</th>' + columns.map(({title}) => '<th scope="col">' + escapeHTML(title) +
    '</th>').join("") + '</tr></thead><tbody>' + body + '</tbody></table></div>';
}

function matrixView(matrix, partial = false, project = null, coverage = null) {
  if (!matrix?.columns.length || !matrix.rows.length) return '<p>The matrix will appear when a reviewed paper supplies an outcome and comparison.</p>' +
    (project && !partial ? '<a class="primary" href="' + lcHref(project.id, 'ask') + '">Widen the search</a>' : '');
  const notice = coverage ? 'These leads come from the verified extractions. They can change when the remaining papers are checked.' :
    'The search is still incomplete. These leads can change as more papers are checked.';
  return '<div id="lc-map-explorer">' + (partial ? '<p class="lc-partial-map">' + notice + '</p>' : '') +
    '<div id="lc-map-body">' + opportunityShortlist(matrix, partial ? null : project) + '</div>' +
    '<div class="lc-opportunity-actions" role="group" aria-label="Explore all comparisons">' +
    '<button type="button" class="quiet" data-map-view="matrix" aria-controls="lc-map-body" aria-pressed="false">See all combinations</button>' +
    '<button type="button" class="quiet lc-technical" data-map-view="plans" aria-controls="lc-map-body" aria-pressed="false">All reading plans</button></div>' +
    '<div id="lc-cell-result" role="region" aria-label="Selected comparison" tabindex="-1" hidden></div>' +
    (matrix.combination_limit_reached ? '<p class="lc-technical">Up to 40 possible pairings of separately studied interventions are shown.</p>' : '') + '</div>';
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
    escapeHTML(title) + uiIcon("arrow-up-right") + '</a>' : escapeHTML(title)) + '</h3><p>' + escapeHTML(info.join(" · ")) + '</p>' +
    (item.about ? '<p>' + escapeHTML(item.about) + '</p>' : '') + (item.by ? '<small>' + escapeHTML(item.by) + '</small>' : '');
}

function sourceEmpty(resources, key) {
  if (!resources) return 'Source search details could not load.';
  const names = {geo:"GEO",openml:"OpenML",trials:"ClinicalTrials.gov"};
  const name = names[key];
  if (knowJob?.errors?.[name]) return name + ' could not be searched. Resume the job to retry.';
  if (!resources.searched_at?.[key]) return 'This source search is pending.';
  return 'No matching records were returned by ' + name + '.';
}

function discoveryDetails(resources, key) {
  if (!resources?.searched_at?.[key]) return '';
  const total = key === 'geo' && resources.geo_total != null ? ' · ' + resources.geo_total + ' matching records' : '';
  return '<details class="lc-disclosure"><summary>Search details</summary><p class="lc-source-text">' +
    escapeHTML(resources.terms[key]) + '</p><p>Up to ' + escapeHTML(resources.limits[key]) + ' records shown' + total + '</p></details>';
}

function humanSection(human, resources) {
  const paired = [], mouseOnly = [];
  for (const finding of human.comparisons || []) {
    if (finding.human_pmids?.length) paired.push(finding);
    else mouseOnly.push(finding);
  }
  const unmatched = mouseOnly.length ? '<details class="lc-disclosure"><summary>Mouse findings without a human comparison (' +
    mouseOnly.length + ')</summary>' + listed(mouseOnly, c => entryHeading(c) + citationChips(c.mouse_pmids)) + '</details>' : '';
  return '<h3>Included human studies</h3>' +
    (human.pmids?.length ? citationChips(human.pmids) : '<p>No included human studies identified.</p>') +
    '<h3>Paired mouse and human findings</h3>' + listed(paired, c => entryHeading(c) +
      '<p><b>' + escapeHTML(c.label) + '</b></p><p>Mouse ' + citationChips(c.mouse_pmids) +
      '</p><p>Human ' + citationChips(c.human_pmids) + '</p>',
      'No paired mouse and human findings in this review.') +
    '<h3>Trials with posted results</h3>' + listed(human.trials, item => sourceCard(item, "ClinicalTrials.gov"), sourceEmpty(resources, "trials")) +
    discoveryDetails(resources, "trials") +
    '<h3>Human GEO datasets</h3>' + listed(human.geo, item => sourceCard(item, "GEO"), resources?.geo?.length ?
      'No returned dataset records identify a human organism.' : sourceEmpty(resources, "geo")) + unmatched;
}

function comparableFindings(map) {
  let findings = "";
  if (map.established?.length) {
    findings += '<h3>Where papers agree</h3><p>At least two papers reported the same direction under comparable study conditions.</p>' +
      listed(map.established, r => entryHeading(r, "h4") + '<p>' + escapeHTML(label(r.direction)) + '</p>' + citationChips(r.pmids));
  }
  if (map.disagree?.length) {
    findings += '<h3>Where studies disagree</h3>' + listed(map.disagree, r => entryHeading(r, "h4") +
      '<p>Increase ' + citationChips(r.increase) + '</p><p>Decrease ' + citationChips(r.decrease) + '</p>');
  }
  return findings || '<p class="lc-comparison-note">No matching or opposing findings across comparable papers in this review.</p>';
}

function findingComparison(finding) {
  const groups = [finding.exposure, finding.coexposure].filter(Boolean).join(" plus ");
  return groups + " versus " + finding.comparator + ".";
}

function findingStudy(finding) {
  return {mouse:"mouse study", rat:"rat study", human:"human study", cells:"cell study"}[finding.species] || "study";
}

function findingScope(finding) {
  const visit = Number.isFinite(finding.day) ? " · day " + finding.day : finding.time_point ? " · " + finding.time_point : "";
  return "One " + findingStudy(finding) + visit;
}

function knownHeadline(finding) {
  if (!finding) return "The reviewed papers have yet to answer this question.";
  const source = "One " + findingStudy(finding) + " reported ";
  const groups = [finding.exposure, finding.coexposure].filter(Boolean).join(" plus ");
  const visit = Number.isFinite(finding.day) ? " at day " + finding.day : finding.time_point ? " (" + finding.time_point + ")" : "";
  const context = visit + " with " + groups + " versus " + finding.comparator;
  if (finding.kind === "published_measurement") {
    const effect = finding.effect, endpoint = finding.endpoint;
    if (effect === 0) return source + "the same " + endpoint + context + ".";
    if (finding.scale === "log2_fold") {
      const fold = (2 ** effect).toPrecision(2);
      return source + "about " + fold + " times the " + endpoint + context + ".";
    }
    const value = Math.abs(effect).toFixed(1);
    const amount = value === "0.0" ? "less than 0.1" : "about " + value;
    const unit = finding.scale === "percentage_points" ? " percentage points" : "%";
    return source + "that " + endpoint + " was " + amount + unit +
      (effect < 0 ? " lower" : " higher") + context + ".";
  }
  const direction = finding.direction;
  if (direction === "no clear difference") {
    return source + "no clear difference in " + finding.endpoint + context + ".";
  }
  return source + (direction === "decrease" ? "lower " : "higher ") +
    finding.endpoint + context + ".";
}

function knowLead(summary = {}, question = "") {
  const {finding, comparison} = summary;
  const units = {percentage_points:"percentage points", percent_change:"percent change", log2_fold:"log₂ fold change"};
  const unit = units[finding?.scale];
  // The API supplies a companion only when the publication and reference group match.
  const paired = unit && finding.kind === "published_measurement" && comparison?.kind === "published_measurement" &&
    comparison.scale === finding.scale && Number.isFinite(finding.effect) && Number.isFinite(comparison.effect);
  if (!paired) return {title:escapeHTML(knownHeadline(finding)), caption:finding ? findingScope(finding) : question};
  const contrast = (name, value) => {
    const magnitude = Math.abs(value);
    const effect = (value < 0 ? "−" : value > 0 ? "+" : "") +
      (magnitude && magnitude < 0.1 ? magnitude.toPrecision(2) : magnitude.toFixed(1));
    return '<span class="lc-know-contrast"><span class="lc-know-group">' + escapeHTML(name) +
      '</span><strong class="lc-know-effect">' + escapeHTML(effect) + '</strong></span>';
  };
  return {
    title:escapeHTML(finding.endpoint) + ' <span class="lc-know-contrasts">' +
      contrast(comparison.exposure + " alone", comparison.effect) + ' ' +
      contrast(finding.exposure + " + " + finding.coexposure, finding.effect) + '</span>',
    caption:findingScope(finding) + ". Each difference is versus " + finding.comparator + " in " + unit + ".",
  };
}

function findingReceipt(finding) {
  return '<li>' + paperReference(finding) + '<p>' + escapeHTML(finding.locator) + '</p>' +
    (Number.isFinite(finding.dose_mg_kg) ? '<p>Cumulative dose · ' + escapeHTML(finding.dose_mg_kg) + ' mg/kg</p>' : '') +
    (finding.quote ? '<blockquote>' + escapeHTML(finding.quote) + '</blockquote>' : '') +
    '<small>' + escapeHTML(finding.by || 'unverified') + '</small></li>';
}

function sampleSizePanel(row) {
  if (!["extracted", "checked"].includes(row.status)) return "";
  if (Number.isInteger(row.n)) return '<p>Sample size · n = ' + row.n + '</p>';
  const status = row.n === "not verified" ? "not verified" : "not reported in the title or abstract";
  const result = row.full_text_sample;
  const details = result ? '<p><a href="https://pmc.ncbi.nlm.nih.gov/articles/' + encodeURIComponent(result.pmcid) +
    '/" target="_blank" rel="noopener noreferrer">Full text · ' + escapeHTML(result.pmcid) + '</a></p>' +
    (result.passages?.length ? '<p>Check which population, group or visit each count describes.</p>' : '') +
    listed(result.passages, passage => '<strong>Candidate n · ' + escapeHTML(passage.value) + '</strong> · ' +
      escapeHTML(passage.location) + '<blockquote>' + escapeHTML(passage.quote) + '</blockquote>',
      'No explicit sample size found in the retrieved passages.') :
    (/^[1-9]\d{0,8}$/.test(row.pmid) && row.digest && row.by !== "unverified" ?
      '<button type="button" class="secondary" data-lc="extract-full-text" data-pmid="' +
      escapeHTML(row.pmid) + '" data-digest="' + escapeHTML(row.digest) + '">Extract sample size from full text</button>' : '');
  return '<div class="lc-sample-size" aria-live="polite"><p>Sample size · ' + status + '</p>' + details + '</div>';
}

function evidenceRow(row) {
  const detail = [row.species, row.strain, row.sex, row.age, row.model].filter(Boolean).join(" · ");
  const pmcid = row.full_text_source?.pmcid;
  const fullText = /^PMC\d+$/.test(pmcid || "") ? '<p>Source for this extraction · <a href="https://pmc.ncbi.nlm.nih.gov/articles/' +
    pmcid + '/" target="_blank" rel="noopener noreferrer">Public full text (' + pmcid + ')</a></p>' : '';
  return '<details class="lc-record"><summary>' + escapeHTML(row.title || "PMID " + row.pmid) + '</summary>' +
    (row.screening_exception ? '<p class="lc-exception-note"><strong>Included by researcher.</strong> Original screening decision · ' +
      escapeHTML(row.screening_exception.original_status) + '.</p>' : '') +
    '<p class="lc-by">' + escapeHTML(row.by || "unverified") + (row.original_by ? ' · Originally ' + escapeHTML(row.original_by) : '') + '</p>' +
    (row.digest ? '<p class="lc-technical">Source digest <code>' + escapeHTML(row.digest) + '</code></p>' : '') +
    '<p>' + citationChips([row.pmid]) + ' · ' + escapeHTML(row.confidence || "unspecified") + ' confidence</p>' +
    fullText +
    (row.reason || row.extraction_notice ? '<p>' + escapeHTML(row.reason || row.extraction_notice) + '</p>' : '') +
    '<p>' + escapeHTML(detail) + '</p>' +
    sampleSizePanel(row) + (row.n_context ? '<blockquote>' + escapeHTML(row.n_context) + '</blockquote>' : '') +
    listed(row.findings, f => entryHeading(f) + '<p>' + (row.bundled_endpoints?.includes(f.endpoint) ?
      'Unclear in the map · Split the measurements to check each direction. Original extraction: ' + escapeHTML(label(f.direction)) :
      escapeHTML(label(f.direction))) + '</p><blockquote>' + escapeHTML(f.quote) + '</blockquote>',
      'No endpoint findings were extracted.') +
    (row.key_numbers?.length ? '<h4>Reported numbers</h4>' + listed(row.key_numbers, escapeHTML, '') : '') +
    '<div class="split-line"><button class="secondary" data-lc="edit" data-pmid="' + escapeHTML(row.pmid) + '">Check or correct row</button></div></details>';
}

function reviewFindings(map, rows, partial, summary = {}, coverage = null) {
  const reported = (map.matrix?.rows || []).reduce((total, row) => total + row.cells.filter(cell => cell.count > 0 || cell.gap_resolved).length, 0);
  const measures = [
    [map.matrix?.columns.length || 0, "Outcome mapped", "Outcomes mapped"],
    [reported, "Comparison with evidence", "Comparisons with evidence"],
  ];
  if (rows) {
    const extracted = rows.filter(row => row.by && row.by !== "unverified" && ["extracted","checked"].includes(row.status));
    measures.unshift([extracted.length, "Paper with extraction", "Papers with extractions"]);
  }
  const counts = measures.map(([count, singular, plural]) =>
    '<div><dt>' + (count === 1 ? singular : plural) + '</dt><dd>' + count + '</dd></div>').join("");
  const cautions = map.reviewer || [];
  const finding = summary.finding, comparator = summary.comparison;
  const assessedSource = summary.appraisal?.studies.find(paper => paper.pmid === finding?.pmid);
  const limitation = assessedSource?.judgements.find(judgement => judgement.risk === assessedSource.risk);
  const agreement = map.established?.[0], dispute = map.disagree?.[0];
  let comparisonScope = partial ? '<p>' + (coverage?.review_scope ? 'This comparison uses verified findings from the current review.' :
    coverage ? 'Some included papers still need an extraction review.' :
    'Screening and extraction are still in progress.') + '</p>' : '<p>This review found no pair of papers with opposing results for the same comparison.</p>';
  if (dispute) comparisonScope = '<p>Papers disagree about ' + escapeHTML(dispute.endpoint) + ' under comparable conditions.</p>';
  else if (agreement) comparisonScope = '<p>At least two papers reported the same direction for ' + escapeHTML(agreement.endpoint) + ' under comparable conditions.</p>';
  const receipts = '<details class="lc-disclosure"><summary>Show the receipts</summary>' +
    (finding ? '<ul class="lc-list">' + [finding, comparator].filter(Boolean).map(findingReceipt).join("") + '</ul>' : '') +
    comparableFindings(map) + (Number.isInteger(summary.included_count) ? '<p>' + summary.included_count +
      (summary.included_count === 1 ? ' record included' : ' records included') + (partial ? ' so far. ' : '. ') + summary.publication_count +
      (summary.publication_count === 1 ? ' publication supplied' : ' publications supplied') + ' usable extractions.</p>' : '') + '</details>';
  return '<section aria-labelledby="lc-findings-heading" class="lc-review-findings"><h2 id="lc-findings-heading" tabindex="-1">Review findings</h2>' +
    (partial ? '<p class="lc-partial-map">Partial results from the search so far.</p>' : '') +
    (finding ? '<p>' + escapeHTML(findingComparison(finding)) + '</p><small>' +
      escapeHTML(finding.by || "unverified") + '</small>' : '') +
    (assessedSource ? '<p>This finding comes from a study assessed at ' + escapeHTML(assessedSource.risk) +
      ' risk of bias' + (limitation ? ' (' + escapeHTML(limitation.domain) + ')' : '') + '.</p>' : '') +
    comparisonScope + receipts +
    evidenceAppraisal(summary.appraisal) + evidenceMeasurements(summary.measurement_review) +
    '<dl class="lc-review-counts lc-technical">' + counts + '</dl>' +
    (cautions.length ? '<details class="lc-review-cautions"><summary>Review limitations (' + cautions.length + ')</summary>' +
      listed(cautions, finding => '<span class="lc-tag">' + escapeHTML(label(finding.severity)) + '</span> ' + escapeHTML(finding.message)) +
      '</details>' : '') + '</section>';
}

function evidenceAppraisal(appraisal) {
  if (!appraisal?.attempted && !appraisal?.assessed) return "";
  const studies = appraisal.studies.map(paper => '<li>' + paperReference(paper) + ' · ' +
    escapeHTML(paper.framework) + ' · ' + escapeHTML(paper.risk) + ' risk<ul>' +
    paper.judgements.map(j => '<li>' + escapeHTML(j.domain) + ' · ' + escapeHTML(j.risk) + '. ' +
      escapeHTML(j.reason) + '<blockquote>' + escapeHTML(j.quote) + '</blockquote><small>' +
      escapeHTML(j.location) + '</small></li>').join('') + '</ul></li>').join('');
  const coverage = appraisal.assessed ? appraisal.high + ' of ' + appraisal.assessed + ' assessed studies have high risk of bias. ' +
    (appraisal.included - appraisal.assessed) + ' included studies await assessment.' :
    'None of the included studies has a source-linked appraisal yet.';
  return '<section><h3>Risk of bias</h3><p>AI agent · check before relying</p><p>' + coverage + '</p>' +
    (studies ? '<details><summary>Read domain judgements and quotes</summary><ul>' + studies + '</ul></details>' : '') + '</section>';
}

function evidenceMeasurements(review) {
  const cards = review?.cards || [], verified = review?.verified || [];
  if (!cards.length && !verified.length) return "";
  const reading = (name, item) => item && '<p><strong>' + escapeHTML(name) + '</strong> · ' +
    escapeHTML(item.value || "Unreported") + '</p><blockquote>' + escapeHTML(item.quote || "") +
    '</blockquote><small>' + escapeHTML(item.label || item.location || "") + '</small>';
  return '<section><h3>Source measurements</h3><p>AI agent · check before relying</p>' +
    verified.map(item => '<details><summary>' + escapeHTML(item.outcome) + ' · Independently verified</summary>' +
      paperReference(item) + Object.entries(item.citations).map(([field, citation]) =>
        reading(field.replaceAll("_", " "), citation)).join('') + '</details>').join('') +
    cards.map(card => '<details><summary>' + escapeHTML([card.outcome, card.field, card.status].filter(Boolean).join(" · ")) +
      '</summary>' + (card.pmid ? paperReference(card) : '') + '<p>' + escapeHTML(card.reason || "") + '</p>' +
      (reading("Extractor", card.extractor) || '') + (reading("Verifier", card.verifier) || '') + '</details>').join('') + '</section>';
}

function fullTextSources(project, matrix) {
  const entries = [];
  for (const row of matrix?.rows || []) {
    row.cells.forEach((cell, i) => {
      if (cell.full_text?.length && cell.review?.plan_id) {
        entries.push({title:matrix.columns[i], row, planId:cell.review.plan_id});
      }
    });
  }
  return entries.length ? '<details class="lc-source-group"><summary>Recorded full-text evidence (' + entries.length +
    ')</summary><div class="lc-source-body">' + listed(entries, ({title, row, planId}) =>
    '<a href="' + lcHref(project.id, "know/" + encodeURIComponent(planId)) + '">' + escapeHTML(title) + '</a><p>' +
    escapeHTML([row.species, contextLine(row)].filter(Boolean).join(" · ")) + '</p>', '') + '</div></details>' : '';
}

function reviewSources(p, map, rows, resources) {
  const provenance = [...new Set((rows || []).map(r => r.by).filter(by => by && by !== "unverified"))];
  const extractions = rows ? rows.map(evidenceRow).join("") || '<p>No included papers have extraction records yet.</p>' :
    '<p>Paper extractions could not load.</p>';
  return '<section aria-labelledby="lc-sources-heading" class="lc-review-sources"><h2 id="lc-sources-heading" tabindex="-1">Sources</h2>' +
    fullTextSources(p, map.matrix) +
    '<details class="lc-source-group"><summary>Paper extractions' + (rows ? ' (' + rows.length + ')' : '') + '</summary><div class="lc-source-body">' +
    (p.review_id || knowJob?.review_id ? '<a href="' + lcHref(p.id, "screening") + '">Screening decisions and citations</a>' : '') +
    (provenance.length ? '<p>Extracted by ' + provenance.map(escapeHTML).join(" · ") + '.</p>' : '') +
    extractions + '</div></details>' +
    '<details class="lc-source-group"><summary>Human evidence</summary><div class="lc-source-body">' +
    humanSection(map.human, resources) + '</div></details>' +
    '<details class="lc-source-group"><summary>Open datasets</summary><div class="lc-source-body"><h3>GEO expression datasets</h3>' +
    listed(resources?.geo, item => sourceCard(item, "GEO"), sourceEmpty(resources,"geo")) +
      discoveryDetails(resources,"geo") + '<h3>OpenML catalog matches</h3>' + listed(resources?.openml, item => sourceCard(item, "OpenML"), sourceEmpty(resources,"openml")) +
    discoveryDetails(resources,"openml") + '</div></details></section>';
}

async function loadMap(p, live) {
  const readDetails = suffix => api(lcPath(p.id, suffix)).catch(() => null);
  const [map, rows, resources, summary] = await Promise.all([
    api(lcPath(p.id, "/gap")), readDetails("/evidence"), readDetails("/resources"), readDetails("/findings"),
  ]);
  if (!live()) return;
  const host = document.querySelector("#lc-results");
  if (!host) return;
  const headline = document.querySelector("[data-know-headline]");
  const lead = summary ? knowLead(summary, p.question) : {title:escapeHTML(p.question || "Evidence review"), caption:""};
  if (headline) headline.innerHTML = lead.title;
  const caption = headline?.closest?.(".lc-stage-hero")?.querySelector("[data-lc-caption]");
  if (caption) caption.textContent = lead.caption;
  currentMap = map;
  evidenceRows = rows || [];
  if (p.study_type === "clinical_retrospective") mountClinicalKnow(p, live);
  const partial = knowJob?.status !== "done";
  const unavailable = [!rows && "paper extractions", !resources && "source search details", !summary && "the findings summary"].filter(Boolean);
  const notice = unavailable.length ? '<div class="split-line"><p role="status">Could not load ' +
    escapeHTML(new Intl.ListFormat("en").format(unavailable)) + '. You can still use the evidence map.</p>' +
    '<button class="secondary" type="button" data-lc="reload-map">Retry loading details</button></div>' : '';
  host.innerHTML = '<div class="lc-report' + (knowNerdMode ? ' lc-nerd-mode' : '') + '"><div class="lc-report-nav" role="group" aria-label="Jump to a review section">' +
    '<span>On this page</span><button type="button" data-review-jump="lc-findings-heading">Findings</button>' +
    '<button type="button" data-review-jump="lc-opportunities-heading">Opportunities</button>' +
    '<button type="button" data-review-jump="lc-sources-heading">Sources</button><label class="lc-nerd-control">' +
    '<input type="checkbox" data-know-nerd' + (knowNerdMode ? ' checked' : '') + '> Nerd mode</label></div>' +
    notice + reviewFindings(map, rows, partial, summary || {}, knowJob?.coverage) +
    '<section aria-labelledby="lc-opportunities-heading" class="panel lc-panel lc-opportunities">' +
    '<div class="panel-head"><div><h2 id="lc-opportunities-heading" tabindex="-1">Research opportunities</h2>' +
    '<p>Start with untested comparisons that have related papers worth reading.</p></div></div>' +
    '<div class="panel-body">' + matrixView(map.matrix, partial, p, knowJob?.coverage) + '</div></section>' +
    reviewSources(p, map, rows, resources) + '</div>';
}

document.addEventListener("click", event => {
  const jump = event.target.closest("[data-review-jump]");
  if (jump) {
    const heading = document.getElementById(jump.dataset.reviewJump);
    heading.focus({preventScroll:true});
    heading.scrollIntoView({block:"start"});
  }
});

function fullTextReceipt(records) {
  if (!records?.length) return "";
  return '<h4>Full-text evidence</h4>' + listed(records, record =>
    '<p>' + citationChips([record.pmid]) + ' · <strong>' + escapeHTML(record.locator) + '</strong></p>' +
    '<p>' + (record.timing === "unclear" ? 'Timing unclear' : 'Time point · ' + escapeHTML(record.time_point)) + '</p>' +
    (record.note ? '<p>' + escapeHTML(record.note) + '</p>' : '') +
    '<small>' + escapeHTML(record.by || "Recorded by researcher") + ' · Unverified by hippo</small>', '');
}

function fullTextEditor(index, planId, ids, selectedTime) {
  const papers = ids.map(id => '<option value="' + escapeHTML(id) + '">PMID ' + escapeHTML(id) + '</option>').join("");
  return '<button type="button" class="primary" aria-expanded="false" aria-controls="lc-full-text" data-record-full-text>' +
    'Record what you found</button>' +
    '<form id="lc-full-text" class="lc-full-text" data-gap-index="' + index + '" data-plan-id="' + escapeHTML(planId) + '" hidden>' +
    '<h4>Record full-text evidence</h4><p>Use a figure, table or section that reports this outcome for the comparison above.</p>' +
    '<div class="lc-fields"><label>Paper<select name="pmid" required>' +
    (ids.length > 1 ? '<option value="">Choose a paper</option>' : '') + papers + '</select></label>' +
    '<label>Figure, table or section<input name="locator" required minlength="2" maxlength="120" placeholder="e.g. Figure 3F"></label>' +
    '<label>Measurement timing<select name="timing" required><option value="">Choose timing</option>' +
    '<option value="unclear">Timing unclear</option><option value="confirmed">Timing confirmed</option></select></label>' +
    '<label hidden>Time point<input name="time_point" maxlength="200" value="' + escapeHTML(selectedTime) + '" disabled></label></div>' +
    '<label>Notes (optional)<textarea name="note" rows="3" maxlength="1000"></textarea></label>' +
    '<p class="form-error" role="alert"></p><button type="submit" class="primary">Save full-text evidence</button></form>';
}

function cellDetail(map, rows, i, j, partial = false) {
  const row = map.matrix.rows[i], cell = row.cells[j], endpoint = map.matrix.columns[j];
  const review = cell.review || {}, tier = reviewPriority(review);
  const ranked = !cell.count && !cell.gap_resolved && Object.hasOwn(reviewTiers, tier);
  const ids = cell.count ? cell.pmids : (review.related_pmids || []);
  const citations = ids.length ? '<h4>' + (cell.count ? 'Papers reporting this comparison' : 'Related papers to read') + '</h4>' +
    listed(ids, id => paperReference({pmid:id,title:rows.find(r => r.pmid === id)?.title}), '') : '';
  let plan = "";
  if (ranked && review.steps?.length) {
    const recordable = !partial && Boolean(review.plan_id);
    const completed = new Set(review.completed || []);
    const steps = review.steps.map((step, n) => '<li>' + (recordable ? '<label><input type="checkbox" data-plan-step="' +
      n + '" data-plan-id="' + escapeHTML(review.plan_id) + '"' + (completed.has(n) ? ' checked' : '') +
      '><span>' + escapeHTML(step) + '</span></label>' : escapeHTML(step)) + '</li>').join("");
    plan = '<div class="lc-plan" data-review-plan data-plan-total="' + review.steps.length + '"><h4>' +
      (review.visit_alias ? 'Verify the reported visit' : 'Starting plan') + '</h4>' +
      '<ol>' + steps + '</ol>' + (recordable ? '<p data-plan-progress role="status">' + completed.size + ' of ' +
        review.steps.length + ' steps checked</p>' : '') + '</div>' +
      '<details class="lc-disclosure lc-plan-search"><summary>Follow up on PubMed</summary>' +
      '<form action="https://pubmed.ncbi.nlm.nih.gov/" method="get" target="_blank" rel="noopener noreferrer">' +
      '<label>Search terms<input name="term" required value="' +
      escapeHTML([row.intervention, endpoint].filter(Boolean).join(" AND ")) +
      '"></label><button class="secondary" type="submit">Search PubMed' + uiIcon("arrow-up-right") + '</button></form></details>';
  }
  const index = ranked && !review.visit_alias ? (map.untested || []).findIndex(gap => gap.endpoint === endpoint &&
    Boolean(gap.derived) === Boolean(row.derived) &&
    ["intervention","comparator","time_point","species","cell_system"].every(key => gap[key] === row[key])) : -1;
  const evidence = cell.count ? cell.count + (cell.count === 1 ? ' paper reports' : ' papers report') +
    ' this comparison in this review.' : cell.gap_resolved ? 'Reported in full text.' :
    cell.full_text?.length ? 'Full-text evidence saved. The exact visit still needs verification.' :
    review.visit_alias ? 'This may be an already reported visit.' : 'No direct evidence in this review.';
  const frame = ranked && (!partial || knowJob?.coverage) && review.plan_id && ids.length && !review.visit_alias && !cell.gap_resolved && lifecycleProject?.journey ?
    '<p><a class="primary" href="' + lcJourneyHref(lifecycleProject, "frame/shortlist/" + review.plan_id) +
    '">Review this comparison in Frame</a></p>' : '';
  const design = !lifecycleProject?.journey && ranked && !partial && review.plan_id && ids.length &&
    lifecycleProject?.study_type !== "clinical_retrospective" && lifecycleProject?.study_flow?.design_available ?
    '<p><a class="primary" href="' + lcHref(lifecycleProject.id, "design/" + encodeURIComponent(review.plan_id)) + '">' +
    (review.visit_alias ? 'Review this comparison in Design' : 'Design a study for this comparison') + '</a></p>' : '';
  return (ranked ? '<span class="lc-tier' + (review.visit_alias ? '' : ' lc-technical') + ' tier-' + tier + '">' +
    (review.visit_alias ? 'Check visit labels' : reviewTiers[tier]) +
    '</span>' : '') + '<h3>' + escapeHTML(endpoint) + '</h3><p>' +
    escapeHTML([row.species, contextLine(row)].filter(Boolean).join(' · ')) + '</p><p><strong>' + evidence + '</strong></p>' +
    (review.plan_id ? '<p class="lc-technical">Comparison ID <code>' + escapeHTML(review.plan_id) + '</code></p>' : '') +
    (!cell.gap_resolved && review.reason ? '<p>' + escapeHTML(review.reason) + '</p>' : '') +
    fullTextReceipt(cell.full_text) + (cell.gap_resolved && !cell.count ? '' : citations) + plan +
    frame + design +
    (index >= 0 ? '<button type="button" class="secondary" data-gap-phrase="' + index +
      '">Describe this evidence gap with AI</button><p role="status"></p>' : '') +
    (index >= 0 && review.plan_id && ids.length ? fullTextEditor(index, review.plan_id, ids, row.time_point) : '') +
    '<button type="button" class="quiet lc-return" data-map-back>Back to comparisons</button>';
}

function openComparisonById(planId) {
  const matrix = currentMap?.matrix;
  if (!matrix) return;
  for (const [i,row] of matrix.rows.entries()) {
    const j = row.cells.findIndex(c => c.review?.plan_id === planId);
    if (j >= 0) {
      const detail = document.getElementById("lc-cell-result");
      detail.innerHTML = cellDetail(currentMap, evidenceRows, i, j, knowJob?.status !== "done");
      detail.hidden = false;
      detail.focus();
      return;
    }
  }
}

document.addEventListener("click", event => {
  const control = event.target.closest("[data-map-view],[data-map-page],[data-map-cell],[data-map-back]");
  if (!control || !currentMap) return;
  const explorer = control.closest("#lc-map-explorer");
  const body = explorer.querySelector("#lc-map-body"), detail = explorer.querySelector("#lc-cell-result");
  if (control.hasAttribute("data-map-back")) {
    const selected = body.querySelector('[data-map-cell][aria-pressed="true"]');
    detail.hidden = true;
    selected?.setAttribute("aria-pressed", "false");
    (selected || body.querySelector("select") || explorer.querySelector("[data-map-view]"))?.focus();
    return;
  }
  if (control.hasAttribute("data-map-cell")) {
    body.querySelector('[data-map-cell][aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
    control.setAttribute("aria-pressed", "true");
    detail.innerHTML = cellDetail(currentMap, evidenceRows, Number(control.dataset.row), Number(control.dataset.col), knowJob?.status !== "done");
    detail.hidden = false;
    detail.focus();
    return;
  }
  if (control.hasAttribute("data-map-page")) {
    detail.hidden = true;
    body.innerHTML = opportunityList(currentMap.matrix, body.querySelector("#lc-priority-filter").value, Number(control.dataset.mapPage));
    body.querySelector("[data-map-cell]")?.focus();
    return;
  }
  const alreadyOpen = control.getAttribute("aria-pressed") === "true";
  detail.hidden = true;
  for (const toggle of explorer.querySelectorAll("[data-map-view]")) {
    const selected = !alreadyOpen && toggle === control;
    toggle.setAttribute("aria-pressed", String(selected));
    toggle.textContent = selected ? "Back to recommended comparisons" :
      toggle.dataset.mapView === "matrix" ? "See all combinations" : "All reading plans";
  }
  body.innerHTML = alreadyOpen ? opportunityShortlist(currentMap.matrix, knowJob?.status === "done" ? lifecycleProject : null) :
    control.dataset.mapView === "matrix" ? matrixTable(currentMap.matrix) : opportunityList(currentMap.matrix);
});

document.addEventListener("change", event => {
  const timing = event.target.closest('#lc-full-text select[name="timing"]');
  if (timing) {
    const field = timing.form.elements.time_point;
    const confirmed = timing.value === "confirmed";
    field.closest("label").hidden = field.disabled = !confirmed;
    field.required = confirmed;
    return;
  }
  const nerd = event.target.closest("[data-know-nerd]");
  if (nerd) {
    knowNerdMode = nerd.checked;
    const report = nerd.closest(".lc-report");
    report.classList.toggle("lc-nerd-mode", knowNerdMode);
    if (!knowNerdMode) report.querySelector('[data-map-view="plans"][aria-pressed="true"]')?.click();
    return;
  }
  const filter = event.target.closest("#lc-priority-filter,#lc-outcome-filter");
  if (!filter || !currentMap) return;
  const explorer = filter.closest("#lc-map-explorer"), body = explorer.querySelector("#lc-map-body");
  body.innerHTML = filter.id === "lc-priority-filter" ? opportunityList(currentMap.matrix, filter.value) : matrixTable(currentMap.matrix, filter.value);
  explorer.querySelector("#lc-cell-result").hidden = true;
  body.querySelector("select").focus();
});

document.addEventListener("click", async event => {
  const record = event.target.closest("[data-record-full-text]");
  if (record) {
    const form = document.getElementById("lc-full-text");
    form.hidden = !form.hidden;
    record.setAttribute("aria-expanded", String(!form.hidden));
    if (!form.hidden) form.elements.locator.focus();
    return;
  }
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
    '<button class="close" data-close="detail-dialog" aria-label="Close">' + uiIcon("x") + '</button></div>' +
    '<h3>' + escapeHTML(row.title) + '</h3><p class="lc-by">' + escapeHTML(row.by || "unverified") + '</p>' +
    '<details class="lc-disclosure" open><summary>Title and abstract · PMID ' + escapeHTML(row.pmid) + '</summary><p>' +
    escapeHTML(row.abstract || "No abstract supplied.") + '</p></details><form id="lc-correction" data-digest="' + escapeHTML(row.digest) +
    '" data-pmid="' + escapeHTML(row.pmid) +
    '"><div class="lc-fields">' + selectField("species","Species",row.species,speciesOptions) +
    ["strain","sex","age","model"].map(key => textField(key, label(key), row[key])).join("") +
    '<label>Sample size, if stated<input name="n" type="number" min="1" step="1" data-unverified="' +
    (row.n === "not verified") + '" value="' + (Number.isInteger(row.n) ? row.n : "") + '"></label>' +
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
  data.n = data.n ? Number(data.n) : form.elements.n.dataset.unverified === "true" ? "not verified" : null;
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
  let original = button.textContent;
  button.disabled = true;
  try {
    if (action === "draft") {
      button.textContent = "Drafting fields…";
      const form = document.querySelector("#lc-ask");
      const before = askFormState(form);
      const previous = p.question_draft;
      const result = await api(path + "/ask/draft", previous?.by && !previous.reason ? {refresh:true} : {});
      if (!ownsView() || form !== document.querySelector("#lc-ask")) return;
      if (result.reason) {
        lcNotice(result.reason, button);
        return;
      }
      lifecycleProject = {...p, question_draft:result};
      original = "Suggest fields again with AI";
      if (before !== askFormState(form)) {
        lcNotice("Your edits were kept. Ask for suggestions again when you finish editing.", button);
        return;
      }
      for (const [key, value] of Object.entries(result.fields)) {
        const field = form.elements[key];
        if (field && !askEdited.has(field) && (!field.value || field.value === previous?.fields?.[key])) {
          field.value = value;
        }
      }
      const query = form.elements.query;
      const manualQuery = askEdited.has(query) || (query.value && query.value !== previous?.query);
      const fields = askData(form);
      const matchesDraft = askFieldKeys.every(key => fields[key] === (result.fields[key] || ""));
      if (!manualQuery) query.value = matchesDraft ? result.query : "";
      form.dataset.needsQuery = String(!manualQuery && !matchesDraft);
      form.querySelector("#lc-query-help").textContent = manualQuery ?
        "Your search terms were kept. Review them alongside the suggested fields." :
        matchesDraft ? "" : "Build a query from the suggested fields and your edits.";
      let source = button.closest(".panel-body").querySelector(".lc-by");
      if (!source) {
        source = document.createElement("p");
        source.className = "lc-by";
        source.setAttribute("role", "status");
        button.parentNode.before(source);
      }
      source.textContent = [result.by || "unverified", result.notice].filter(Boolean).join(" · ");
      lcNotice("", button);
    } else if (action === "query") {
      const form = button.form, fields = askData(form);
      const before = askFormState(form);
      const result = await api(path + "/ask/query", {fields});
      if (ownsView() && form === document.querySelector("#lc-ask")) {
        if (before !== askFormState(form)) {
          lcNotice("Your edits were kept. Build the query again to use the latest fields.", button);
          return;
        }
        form.elements.query.value = result.query;
        askEdited.delete(form.elements.query);
        form.dataset.needsQuery = "false";
        showAskQuery(form, "Review the exact terms. You can edit them here.");
        lcNotice("", button);
      }
    } else if (action === "use-outcome") {
      const form = button.form;
      form.elements.outcomes.value = button.value;
      form.elements.outcomes.dispatchEvent(new Event("input", {bubbles:true}));
      form.elements.outcomes.focus();
    } else if (action === "edit-question") {
      const form = content.querySelector("#lc-ask");
      form.hidden = false;
      button.hidden = true;
      form.querySelector("input")?.focus();
    } else if (action === "paper-preview") {
      await lcOpenPaperPreview(p, button);
    } else if (action === "show-exports") {
      lcShowExports();
    } else if (action === "start" || action === "stop") {
      button.textContent = action === "start" ? "Starting…" : "Stopping…";
      await api(path + "/know/" + action, {});
      if (ownsView()) {
        if (p.review_id) reviewCache.delete(p.review_id);
        await openLifecycle(p.id, "know");
      }
    } else if (action === "extract-full-text") {
      button.textContent = "Reading full text…";
      const {pmid, digest} = button.dataset;
      const result = await api(path + "/evidence/full-text", {pmid, digest, review_id:p.review_id});
      if (ownsView()) {
        const row = evidenceRows.find(r => r.pmid === pmid && r.digest === digest);
        if (row) {
          row.full_text_sample = result;
          button.closest(".lc-sample-size").outerHTML = sampleSizePanel(row);
        }
      }
    } else if (action === "manual-extract") {
      const current = await api(path + "/evidence");
      const source = current.find(row => row.pmid === button.dataset.pmid);
      if (!source) throw new Error("This paper changed. Reload the screening decisions.");
      if (ownsView()) openCorrection(source);
    } else if (action === "include-paper" || action === "undo-inclusion" || action === "manual-screen") {
      await changeInclusion(button, p);
    } else if (action === "start-extraction") {
      button.textContent = "Starting extraction…";
      await api(path + "/know/start", {});
      if (ownsView()) location.hash = lcHref(p.id, "know");
    } else if (action === "reload-screening") {
      await openLifecycle(p.id, "screening");
    } else if (action === "reload-map") await openLifecycle(p.id, "know");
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
  if (!form) return;
  askEdited.add(event.target);
  form.dataset.editVersion = String(Number(form.dataset.editVersion || 0) + 1);
  if (askFieldKeys.includes(event.target.name)) {
    const manualQuery = askEdited.has(form.elements.query);
    form.dataset.needsQuery = String(!manualQuery);
    form.querySelector("#lc-query-help").textContent = manualQuery ?
      "Your search terms are unchanged. Review them alongside the edited fields." :
      "Build a query from the edited fields or enter your own search terms.";
  } else if (event.target.name === "query") {
    form.dataset.needsQuery = "false";
  }
});

document.addEventListener("submit", async event => {
  const form = event.target;
  if (form.dataset.journeyAction) {
    event.preventDefault();
    const p = selectedLifecycle();
    if (p) await lcSubmitJourneyAction(form, p);
    return;
  }
  if (!["lc-ask","lc-correction","lc-full-text","lc-piece"].includes(form.id)) return;
  event.preventDefault();
  const p = selectedLifecycle();
  if (!p) return;
  const button = form.querySelector('[type="submit"]'), hash = location.hash;
  button.disabled = true;
  try {
    if (form.id === "lc-ask") {
      const fields = askData(form);
      const rerun = form.dataset.rerun === "true";
      if (!form.elements.query.value.trim() || form.dataset.needsQuery === "true") {
        const before = askFormState(form);
        const generated = await api(lcPath(p.id, "/ask/query"), {fields});
        if (location.hash !== hash || form !== document.querySelector("#lc-ask")) return;
        if (before !== askFormState(form)) {
          lcNotice("Your edits were kept. Build the query again to use the latest fields.", button);
          return;
        }
        form.elements.query.value = generated.query;
        askEdited.delete(form.elements.query);
        form.dataset.needsQuery = "false";
        lcNotice("", button);
        showAskQuery(form, "Review the generated terms, then confirm when you are ready.");
        return;
      }
      if (!form.querySelector("[data-ask-query]").open) {
        showAskQuery(form, rerun ? "Review the exact terms before starting the next search version." :
          "Review the exact terms before continuing.");
        return;
      }
      form.dataset.editVersion = String(Number(form.dataset.editVersion || 0) + 1);
      const controls = [...form.elements].filter(el => !el.disabled);
      controls.forEach(el => { el.disabled = true; });
      try {
        await api(lcPath(p.id, rerun ? "/ask/rerun" : "/ask/confirm"),
          {fields, query:form.elements.query.value.trim(), review_id:p.review_id});
      } finally {
        controls.forEach(el => { el.disabled = false; });
      }
      if (location.hash === hash) location.hash = lcHref(p.id, "know");
    } else if (form.id === "lc-correction") {
      await api(lcPath(p.id, "/evidence/" + encodeURIComponent(form.dataset.pmid)),
        {fields:correctionData(form), digest:form.dataset.digest, review_id:p.review_id});
      detailDialog.close();
      if (location.hash === hash) {
        if (document.querySelector("#lc-screening")) {
          await openLifecycle(p.id, "screening");
          return;
        }
        const job = await api(lcPath(p.id, "/know"));
        if (location.hash !== hash) return;
        if (job.status === "done" && knowJob?.status !== "done") stampStageDone("know");
        knowJob = job;
        updateJobPanel(p, job);
        await loadMap(p, () => location.hash === hash);
        if (location.hash !== hash) return;
        void refreshLifecycleJourney(p, "know", () => location.hash === hash);
        const edit = [...document.querySelectorAll('#lc-results [data-lc="edit"]')].find(el => el.dataset.pmid === form.dataset.pmid);
        if (edit) {
          edit.closest(".lc-source-group").open = true;
          edit.closest(".lc-record").open = true;
          edit.focus();
        }
      }
    } else if (form.id === "lc-full-text") {
      const gap = currentMap?.untested[Number(form.dataset.gapIndex)];
      if (!gap) throw new Error("Reopen the comparison before saving evidence.");
      const {pmid, locator, timing, time_point, note} = form.elements;
      await api(lcPath(p.id, "/gap/full-text"), {gap, pmid:pmid.value, locator:locator.value.trim(),
        timing:timing.value, time_point:time_point.disabled ? "" : time_point.value.trim(), note:note.value.trim(), review_id:p.review_id});
      if (location.hash === hash) {
        const href = lcHref(p.id, "know/" + encodeURIComponent(form.dataset.planId));
        if (hash === href) {
          await loadMap(p, () => location.hash === hash);
          if (location.hash === hash) {
            openComparisonById(form.dataset.planId);
            void refreshLifecycleJourney(p, "know", () => location.hash === hash);
          }
        } else location.hash = href;
      }
    } else {
      const [kind,id] = form.elements.piece.value.split("/");
      await api(lcPath(p.id, "/pieces"), {kind,id});
      detailDialog.close();
      if (location.hash === hash) await openLifecycle(p.id);
    }
  } catch (error) { lcNotice(error.message, button); }
  finally { button.disabled = false; }
});

// Save researcher actions separately from the findings that generated the plan.
const savingReviewPlans = new Set();
document.addEventListener("change", async event => {
  const input = event.target.closest("input[data-plan-step]");
  if (!input) return;
  const project = selectedLifecycle();
  const planId = input.dataset.planId;
  const key = project?.id + "/" + planId;
  if (!project || savingReviewPlans.has(key)) {
    input.checked = !input.checked;
    return;
  }
  const plan = input.closest("[data-review-plan]");
  const inputs = plan.querySelectorAll("input[data-plan-step]");
  inputs.forEach(box => { box.disabled = true; });
  savingReviewPlans.add(key);
  const step = Number(input.dataset.planStep);
  let errorMessage = "";
  try {
    const saved = await api(lcPath(project.id, "/gap/plan"), {plan_id:planId, step, checked:input.checked, review_id:project.review_id});
    if (selectedLifecycle()?.id !== project.id) return;
    for (const row of currentMap?.matrix.rows || []) {
      const review = row.cells.find(cell => cell.review?.plan_id === planId)?.review;
      if (review) {
        review.completed = saved.completed;
        break;
      }
    }
    for (const box of document.querySelectorAll("input[data-plan-step]")) {
      if (box.dataset.planId === planId) box.checked = saved.completed.includes(Number(box.dataset.planStep));
    }
    const filter = document.querySelector("#lc-priority-filter");
    if (!saved.completed.length && filter?.value === "started") {
      const body = filter.closest("#lc-map-body");
      body.innerHTML = opportunityList(currentMap.matrix, "started", Number(filter.dataset.page));
    }
  } catch (error) {
    input.checked = !input.checked;
    errorMessage = "Couldn’t confirm the save. " + error.message;
  } finally {
    savingReviewPlans.delete(key);
    inputs.forEach(box => { box.disabled = false; });
    const visible = document.querySelector("[data-review-plan]");
    if (selectedLifecycle()?.id === project.id && visible?.querySelector("input")?.dataset.planId === planId) {
      const boxes = [...visible.querySelectorAll("input[data-plan-step]")];
      visible.querySelector("[data-plan-progress]").textContent = [errorMessage,
        boxes.filter(box => box.checked).length + " of " + boxes.length + " steps checked"].filter(Boolean).join(" ");
    }
  }
});
