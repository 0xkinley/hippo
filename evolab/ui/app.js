"use strict";

const views = {home: "My projects", library: "Library", research: "Research project", tour: "hippo tour",
  privacy: "Account and data controls", "data-flow": "Where your data goes", review: "Research results", scientist: "The scientist", memory: "Memory", methods: "Methods guide",
  overview: "Overview", timeline: "Run timeline", experiments: "Experiments", workflow: "Workflow", evidence: "Evidence", publish: "Publish"};
const content = document.querySelector("#content");
const projectsSelect = document.querySelector("#project-select");
const form = document.querySelector("#project-form");
const projectDialog = document.querySelector("#project-dialog");
const detailDialog = document.querySelector("#detail-dialog");
const notice = document.querySelector("#notice");
const studyDialog = document.querySelector("#study-dialog");
const studyForm = document.querySelector("#study-form");
const datasetPicker = document.querySelector("#dataset-files");
const studySubmit = document.querySelector("#start-study");
const studyError = document.querySelector("#study-error");

let projects = [];
let savedReviews = [];
let project = null;
let registry = null;
let currentPage = "overview";
let selected = new URLSearchParams(location.search).get("project") || localStorage.getItem("evolab-project");
let sortOrder = "sequence";
let polling = false;
let lastView = "";
let icuStep = null;
let datasets = {};
let attaching = false;
let scientistData = null;
let memoryData = null;
let labSignature = "";
let recall = {};
let publications = {};
let memoryFilter = "all";
let authorsDraft = [{name: "", affiliation: "", orcid: ""}];
let licenseDraft = "cc-by-4.0";
let publishBusy = false;
let noticeFromRefresh = false;

function escapeHTML(value) {
  return String(value ?? "").replace(/[&<>"']/g, match => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[match]);
}

function formatPercent(value) {
  return value == null ? "—" : (value * 100).toFixed(2) + "%";
}

function formatPoints(value) {
  return value == null ? "—" : (value >= 0 ? "+" : "−") + Math.abs(value * 100).toFixed(2) + " pp";
}

function formatTime(value) {
  return new Intl.DateTimeFormat(undefined, {hour: "numeric", minute: "2-digit", second: "2-digit"}).format(new Date(value));
}

function label(value) {
  return value ? value.replaceAll("-", " ").replace(/^\w/, char => char.toUpperCase()) : "Pending";
}

function badge(value) {
  const good = ["completed", "verified", "promoted"].includes(value);
  const bad = ["failed", "rejected", "replay-failed", "incomplete"].includes(value);
  return '<span class="badge ' + (good ? "good" : bad ? "bad" : "") + '">' + escapeHTML(label(value)) + "</span>";
}

function noticeText(message, {background = false} = {}) {
  if (background && !notice.hidden && !noticeFromRefresh) return;
  notice.hidden = !message;
  notice.textContent = message;
  noticeFromRefresh = background && Boolean(message);
}

class ApiRequestError extends Error {
  constructor(message, retryable = false) {
    super(message);
    this.retryable = retryable;
  }
}

async function fetchApi(path, options) {
  try {
    // Leave Access redirects to a page navigation so fetch never follows a sign-in page.
    return await fetch(path, {...options, redirect:"manual"});
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new ApiRequestError("Hippo couldn’t reach the server. Check your connection and try again.", true);
  }
}

function responseType(response) {
  return response.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase() || "";
}

async function readApiResponse(response, fallback = "The request failed.") {
  if (response.type === "opaqueredirect" || (response.status >= 300 && response.status < 400)) {
    throw new ApiRequestError("Hippo redirected the request. Reload the page to reconnect or sign in again.");
  }
  const type = responseType(response);
  let data;
  if (type === "application/json" || type.endsWith("+json")) {
    try {
      data = await response.json();
    } catch (error) {
      if (error.name === "AbortError") throw error;
    }
  }
  if (response.ok && data !== undefined) return data;
  const {status} = response;
  const retryable = status === 408 || status >= 500;
  if (!response.ok && typeof data?.error === "string" && data.error) {
    throw new ApiRequestError(data.error, retryable);
  }
  if (status === 401 || status === 403) {
    throw new ApiRequestError("Hippo couldn’t verify your access. Reload the page to sign in again.");
  }
  if (status === 408 || status === 504 || status === 524) {
    throw new ApiRequestError("Hippo’s server took too long to respond. Try again in a moment.", true);
  }
  if (retryable) throw new ApiRequestError("Hippo’s server is temporarily unavailable. Try again in a moment.", true);
  if (response.ok) throw new ApiRequestError("Hippo received an unexpected response. Reload the page and try again.");
  throw new ApiRequestError(fallback);
}

async function checkApiDownload(response, type, fallback) {
  if (response.ok && responseType(response) === type) return;
  await readApiResponse(response, fallback);
  throw new ApiRequestError(fallback);
}

async function api(path, payload) {
  const owner = payload?.research_project || (researchDialog.open ? datasetProjectId : null);
  const response = await fetchApi(path, payload === undefined ? {} : {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-EvoLab-Async": "1", ...(owner ? {"X-EvoLab-Project": owner} : {})},
    body: JSON.stringify(payload),
  });
  const data = await readApiResponse(response);
  return data?.background_job ? pollBackgroundJob(data.background_job) : data;
}

const backgroundJobs = new Map();

function backgroundStatus() {
  const status = document.querySelector("#background-status");
  if (!status) return;
  const jobs = [...backgroundJobs.values()];
  const paused = jobs.find(job => job.notice);
  const label = jobs.length > 1 ? jobs.length + " tasks running…" : jobs[0]?.label || "";
  const text = paused ? [label, jobs.length > 1 && paused.label, paused.notice].filter(Boolean).join(" · ") : label;
  if (status.textContent !== text) status.textContent = text;
}

async function pollBackgroundJob(job) {
  const id = job.id;
  const path = "/api/jobs/" + encodeURIComponent(id);
  const label = job.label || "Working…";
  let failures = 0;
  try {
    while (job.status !== "done" && job.status !== "failed") {
      const notice = job.rate_limit_message;
      backgroundJobs.set(id, {label, notice: failures ? "Reconnecting…" :
        notice?.startsWith("Waiting for AI rate limit") ? "" : notice});
      backgroundStatus();
      await new Promise(resolve => setTimeout(resolve, 450 * 2 ** failures));
      try {
        job = await readApiResponse(await fetchApi(path), "The background job could not be opened.");
        failures = 0;
      } catch (error) {
        if (!error.retryable || failures === 2) throw error;
        failures++;
      }
    }
    if (job.status === "failed") throw new Error(job.error || "The background job could not finish.");
    return job.result;
  } finally {
    backgroundJobs.delete(id);
    backgroundStatus();
  }
}

function artifact(path) {
  return "/api/projects/" + project.id + "/artifacts/" + path;
}

function trialEvidenceLink(id) {
  return "#evidence/" + encodeURIComponent(id);
}

function getSummary() {
  const trials = project.trials.filter(row => row.accuracy != null);
  const best = trials.reduce((winner, row) => !winner || row.accuracy > winner.accuracy ? row : winner, null);
  return {baseline: trials.find(row => row.id === "baseline"), best};
}

function heartStudyBrief(original, comparison) {
  const plan = comparison?.plan ?? original?.plan;
  const source = plan?.basket?.sources[0]?.source ?? plan?.source;
  const columns = Array.isArray(plan?.features) ? plan.features : plan?.features?.columns;
  if (source?.provider !== "OpenML" || ![194, 231].includes(source.id) || plan.target !== "num" ||
      plan.positive !== "yes" || plan.metric !== "auroc" || columns?.length !== 3 ||
      !["age", "sex", "cp"].every(name => columns.includes(name))) return "";

  const trials = original?.trials || [];
  const baseline = trials.find(row => row.id === "baseline");
  const winner = trials.find(row => row.id === (comparison?.plan.winner ?? original?.verification?.winner));
  const candidate = plan.configs?.candidate ?? winner?.config;
  if ((plan.configs?.baseline ?? baseline?.config)?.model !== "logistic" || candidate?.model !== "knn") return "";

  const result = comparison?.verification;
  const swissId = plan.basket?.sources.find(s => s.source?.id === 1513)?.dataset;
  const heldOut = result?.sites?.find(site => site.id === swissId);
  let scoreExample = "";
  if (heldOut?.pool) {
    const {candidate: neighbours, baseline: logistic} = heldOut.pool;
    scoreExample = `In the ${result.sites.length}-hospital follow-up, the models trained elsewhere and were tested in Switzerland. kNN scored <b>${neighbours.toFixed(3)}</b> and the baseline scored <b>${logistic.toFixed(3)}</b>.`;
  } else if (Number.isFinite(original?.verification?.candidate)) {
    scoreExample = `On the original hospital’s held-out patients, kNN scored <b>${original.verification.candidate.toFixed(3)}</b> and logistic regression scored <b>${original.verification.baseline.toFixed(3)}</b>.`;
  }
  const i2 = result?.repeat?.i2;
  const variation = Number.isFinite(i2)
    ? `<strong>I² (I-squared)</strong> estimates the share of variation in local gains due to differences between hospitals. ` +
      (i2 === 0 ? `At <b>0%</b>, the variation we saw fits within sampling noise. With only ${result.sites.length} hospitals, real differences can still be missed.` :
        `The estimate here was <b>${i2.toFixed(0)}%</b> across ${result.sites.length} hospitals.`)
    : "A test at another hospital asks whether a model trained elsewhere can rank its patients correctly.";
  const practice = Number.isFinite(winner?.accuracy) && Number.isFinite(baseline?.accuracy)
    ? `On the original practice patients, kNN scored <b>${winner.accuracy.toFixed(3)}</b> and the baseline scored <b>${baseline.accuracy.toFixed(3)}</b>.` : "";
  const logTrial = trials.find(row => row.intervention === "log" && Number.isFinite(row.accuracy));
  const beforeLog = logTrial && trials.find(row => row.id === logTrial.parent);
  const logNote = beforeLog && beforeLog.accuracy === logTrial.accuracy && !candidate.log
    ? " The “+ log” experiment tried a logarithm to compress large values. Its practice score stayed the same. The selected model skipped this step." : "";

  return `<section class="panel heart-brief" aria-labelledby="heart-question">
    <header><h2 id="heart-question">What are we predicting?</h2>
      <p>Both models see a patient’s <strong>age, sex and chest-pain type</strong>. The <strong>outcome</strong> they try to predict is whether an angiogram, an image of the heart’s arteries, showed coronary artery disease.</p></header>
    <div class="heart-brief-grid">
      <section><h3>What is the baseline?</h3><p><strong>Logistic regression</strong> learns a weight for each of the three measurements and combines them into a single score for each patient. This is the starting model that kNN has to beat.</p></section>
      <section><h3>Why try kNN?</h3><p><strong>k-nearest neighbours</strong> tests whether similar patients tend to share a diagnosis. It finds the <strong>${escapeHTML(candidate.k)} most similar training patients</strong>. The more of them who had disease, the higher the new patient’s score.</p><p>${practice}</p></section>
      <section><h3>What does AUROC measure?</h3><p>Take one patient with disease and one without. An <strong>AUROC of 0.80</strong> means the model ranks the patient with disease higher in about 80 of 100 such pairs, counting ties as half. Chance is 0.50 and perfect ranking is 1.00.</p><p>${scoreExample}</p></section>
      <section><h3>How much do hospitals differ?</h3><p>A <strong>gain</strong> is kNN’s AUROC minus the baseline’s. Positive favours kNN. If the 95% uncertainty interval crosses zero, either model could have the advantage.</p><p>${variation}</p></section>
    </div>
    <details><summary>How hippo chose the model and scored it</summary>
      <p>hippo used practice scores to choose the model before opening the test results.${logNote}</p>
      <p><strong>AUROC</strong> stands for <strong>area under the receiver operating characteristic curve</strong>. It measures ranking across possible cutoffs. The percentage of patients correctly diagnosed depends on the cutoff you choose. <a href="#methods/prediction">Explore prediction methods and papers ${uiIcon("arrow-right")}</a></p>
    </details></section>`;
}

function metric(title, value, description, className = "") {
  return '<div class="metric"><span>' + escapeHTML(title) + (TIPS[title] ? " " + tip(TIPS[title]) : "") + '</span><strong class="' + className + '">' +
    escapeHTML(value) + "</strong><small>" + escapeHTML(description) + "</small></div>";
}

function trialTable(rows, controls = false) {
  if (!rows.length) return '<p class="panel-body">Experiment records appear as the project runs.</p>';
  const sorted = sortOrder === "accuracy" && controls
    ? [...rows].sort((a, b) => (b.accuracy ?? -1) - (a.accuracy ?? -1))
    : rows;
  return '<div class="scroll"><table class="ledger"><thead><tr><th scope="col">Experiment</th>' +
    '<th scope="col">Configuration</th><th scope="col">Validation</th><th scope="col">Δ baseline</th>' +
    '<th scope="col">Status</th></tr></thead><tbody>' +
    sorted.map(row => {
      const baseline = getSummary().baseline;
      const delta = row.id === "baseline" || row.accuracy == null || !baseline ? null : row.accuracy - baseline.accuracy;
      const outcome = delta < 0 ? "below baseline" : row.status;
      return '<tr><td><button type="button" class="trial-button" data-trial="' + escapeHTML(row.id) + '">' +
        escapeHTML(row.id.toUpperCase()) + "</button></td><td>" + escapeHTML(row.name) + "</td><td>" +
        fmtScore(row.accuracy) + '</td><td class="' + (delta < 0 ? "negative" : delta > 0 ? "positive" : "") + '">' +
        fmtGain(delta) + "</td><td>" + badge(outcome) + "</td></tr>";
    }).join("") + "</tbody></table></div>";
}

function heroCopy() {
  const verification = project.verification;
  const running = project.job_active && project.status !== "completed";
  const lastError = [...project.events].reverse().find(event => event.level === "error")?.message;
  if (project.status === "failed") return ["this run", "flopped.", lastError || "The worker stopped before verification. Check the timeline for the cause."];
  if (running || project.status === "running") return ["cooking", "rn…", "Experiments are running in isolated workers. Follow along on the timeline."];
  if (project.status === "queued") return ["warming", "up…", "Waiting for a research worker."];
  if (isResearch() && verification?.status === "verified") return ["this idea", "held up.", project.plan.metric_name + " " +
    fmtScore(verification.candidate) + " on " + verification.test_examples + " sealed rows it never saw, vs " + fmtScore(verification.baseline) +
    " for the starting model. " + project.objective];
  if (verification?.status === "inconclusive") return ["result:", "inconclusive.", "The winner looked better in practice, but on the sealed final exam the gain could be chance. hippo says so instead of claiming a win."];
  if (verification?.status === "worse") return ["the winner", "backfired.", "It looked best in practice but did worse on the sealed final exam. That's exactly what the final exam is for."];
  if (verification?.status === "verified") return ["this model", "ate.", fmtScore(verification.candidate) + " on " +
    verification.test_examples + " images it never saw, up from " + fmtScore(verification.baseline) + ". " + project.objective];
  if (verification?.status === "no-improvement") return ["baseline", "still wins.", "No candidate beat the baseline on validation, so the test set stayed sealed. That's a result too."];
  if (verification?.status === "replay-failed") return ["replay", "didn't match.", "The winner's predictions changed on rerun, so hippo refused to call it verified."];
  return ["study", label(project.status).toLowerCase() + ".", project.objective];
}

function stickers() {
  const verification = project.verification;
  if (verification?.status === "verified") {
    return '<div class="stickers" aria-hidden="true"><span class="sticker">' + uiIcon("check") + ' verified' + (project.review ? " · reviewer: " + escapeHTML(project.review.verdict) : ", no cap") + '</span><span class="sticker">' +
      escapeHTML(fmtGain(verification.gain)) + ' glow up</span><span class="sticker">replayed 2/2 · exact match</span></div>';
  }
  if (project.review?.verdict === "reject") return '<div class="stickers" aria-hidden="true"><span class="sticker bad">' + uiIcon("ban") + ' rejected by reviewer 2</span></div>';
  if (project.status === "failed" || verification?.status === "replay-failed") {
    return '<div class="stickers" aria-hidden="true"><span class="sticker bad">' + uiIcon("x") + ' not verified</span></div>';
  }
  return "";
}

function overview(guide) {
  const {best, baseline} = getSummary();
  const verification = project.verification;
  const shipped = project.status === "completed";
  const canResume = !project.job_active && ["queued", "running", "interrupted"].includes(project.status);
  const [lead, highlight, summary] = heroCopy();
  const flops = baseline ? project.trials.filter(row => row.id !== "baseline" && row.accuracy != null && row.accuracy < baseline.accuracy).length : 0;
  const candidates = Math.max(0, project.trials.length - 1);
  const followup = projects.find(s => s.kind === "multisite" && s.plan.parent === project.id && s.status === "completed");
  const brief = isResearch() ? heartStudyBrief(project, followup) : "";
  const actions = '<button class="primary" type="button" data-action="replay-tree"' + (candidates ? "" : " disabled") + '>' + uiIcon("play") + ' replay the evolution</button>' +
    (shipped ? '<a class="secondary" href="' + artifact("report.md") + '" target="_blank" rel="noopener">read the report ' + uiIcon("arrow-up-right") + '</a>' : "") +
    (verification?.status === "verified" ? '<a class="secondary" href="#publish">publish it ' + uiIcon("arrow-right") + '</a>' : "") +
    (followup ? '<a class="secondary" href="/?project=' + escapeHTML(followup.id) + '#overview">Open hospital comparison ' + uiIcon("arrow-right") + '</a>' : '') +
    (isResearch() && verification?.replayed && verification?.winner && project.plan.metric === "auroc" ? '<button class="primary" data-action="replicate">Test across hospitals</button>' : "") +
    (canResume ? '<button class="secondary" type="button" data-action="resume">resume study</button>' : "");
  const header = brief ? '<header class="rep-intro"><h1>The original heart study</h1></header>' :
    '<section class="hero">' + stickers() + '<div class="eyebrow">study ' + escapeHTML(project.id.slice(0, 8)) + " · " +
    (isResearch() ? "your data · " + escapeHTML(project.dataset.filename) + " · predicting " + escapeHTML(project.plan.target) + " · " + candidates + " tries" :
      escapeHTML(project.title.toLowerCase()) + " · " + candidates + " tries · workflow " +
      escapeHTML(project.provenance?.workflow_version || registry?.active || "—")) + "</div>" +
    "<h1>" + escapeHTML(lead) + ' <span class="hl">' + escapeHTML(highlight) + "</span></h1><p>" + escapeHTML(summary) + "</p>" +
    '<div class="hero-actions">' + actions + "</div></section>";
  return (brief ? header + brief + '<div class="hero-actions">' + actions + '</div>' : guide + header) +
    '<section class="metrics" aria-label="Research metrics">' +
    metric(isResearch() ? "final score (sealed rows)" : "final score (unseen images)", fmtScore(verification?.candidate ?? null),
      verification?.baseline != null ? "baseline was " + fmtScore(verification.baseline) : "appears after verification") +
    metric(brief ? "AUROC gain over baseline" : "the glow up", fmtGain(verification?.gain ?? null),
      verification?.interval ? "95% CI " + fmtGain(verification.interval[0]) + " to " + fmtGain(verification.interval[1]) : label(verification?.status)) +
    metric("tries", candidates + " / " + project.budget.candidates,
      baseline ? flops + " flopped below baseline. that's research." : project.budget.seconds + " s time limit") +
    metric("receipts", verification ? ((verification.validation_reproduced ? 1 : 0) + (verification.test_reproduced ? 1 : 0)) + "/2" : "—",
      verification ? "validation + test predictions replayed in a fresh worker" : "replays run after a winner is locked") + "</section>" +
    (brief ? guide : "") + (isResearch() ? externalPanel() : "") +
    '<section class="block"><div class="block-head"><div><h2 class="section-title">the <em>lore</em></h2>' +
    '<p class="section-sub">Every experiment changes one thing about its parent. The pink line is the winner\'s origin story. Click a node for details.</p></div></div>' +
    '<div class="panel tree-box"><svg id="tree" role="img" aria-label="Experiment family tree. The same values are listed in the experiments table."></svg>' +
    '<div class="keys"><span class="key p">path to the winner</span><span class="key m">' + uiIcon("sparkles") + ' the winner</span><span class="key f">flop = below baseline</span></div></div></section>' +
    (isResearch() ? reviewerPanel() + agentNotebook() + researchPlanPanel() : "") + recallPanel() +
    '<div class="grid block"><section class="panel"><div class="panel-head"><h2>recent experiments</h2>' +
    '<a class="secondary" href="#experiments">all of them ' + uiIcon("arrow-right") + '</a></div>' + trialTable(project.trials.slice(-5).reverse()) + "</section>" +
    '<section class="panel"><div class="panel-head"><div><h2>activity</h2><p>' + escapeHTML(label(project.stage)) +
    '</p></div></div><div class="panel-body"><ol class="recent">' +
    project.events.slice(-5).reverse().map(event =>
      '<li><span' + (event.level === "error" ? ' class="negative"' : "") + ">" + escapeHTML(event.message) +
      '</span><time datetime="' + escapeHTML(event.at) + '">' + formatTime(event.at) + "</time></li>").join("") +
    (project.events.length ? "" : "<li>Waiting for the research worker.</li>") + "</ol></div></section></div>";
}

function timeline() {
  const {baseline, best} = getSummary();
  const result = project.verification;
  const workflowResult = project.workflow;
  const candidates = project.trials.slice(1);
  const completed = candidates.filter(row => row.status === "completed").length;
  const policy = project.provenance?.workflow_version || registry?.active;
  const step = {
    planning: 0, "code-generation": 1, verification: 3, workflow: 4, report: 4,
    experiments: candidates.length ? 2 : 1,
  }[project.stage] ?? 0;
  const stages = [
    ["Plan the experiments",
      project.hypothesis_generation ? project.hypothesis_generation.count + " live hypotheses from Hippo." :
        "Prepare the candidate ideas and fix the evaluation rules.",
      project.hypothesis_generation ? '<a href="#evidence">Hypothesis evidence</a>' : ""],
    ["Measure the baseline and prepare code",
      (baseline ? fmtScore(baseline.accuracy) + " baseline validation accuracy. " : "") +
        (project.code_generation ? "Generated Python passed synthetic checks." :
          project.generate_code ? "Check the generated Python before running candidates." : "Use the reference Python worker."),
      project.code_generation ? '<a href="#evidence">Code evidence</a>' : ""],
    ["Run and rank candidates",
      completed + " of " + project.budget.candidates + " candidates scored on validation." +
        (best?.id && best.id !== "baseline" ? " Best so far " + best.name + " at " + fmtScore(best.accuracy) + "." : ""),
      candidates.length ? '<a href="#experiments">Experiment ledger</a>' : ""],
    ["Check the winning result",
      result?.gain != null ? fmtScore(result.candidate) + " held-out accuracy versus " +
        fmtScore(result.baseline) + " for the baseline. " +
        (result.validation_reproduced && result.test_reproduced ? "Both prediction replays matched." : "See replay evidence.") :
        "Lock the validation winner, evaluate it on unseen images, and replay its predictions.",
      result ? '<a href="#evidence">Verification evidence</a>' : ""],
    ["Review the research workflow",
      (policy ? "Workflow " + policy + ". " : "") +
        (workflowResult?.status === "already-assessed" ? "This holdout suite has a saved assessment." :
          project.evolve ? "Workflow changes are judged on a separate task suite." : "Workflow evaluation was skipped."),
      '<a href="#workflow">How self-improvement works</a>'],
  ];
  const stageItems = stages.map(([title, description, link], index) => {
    const status = index === 3 && result ? result.status :
      index === 4 && project.status === "completed" && !project.evolve ? "skipped" :
      index < step || project.status === "completed" ? "completed" :
      index === step && ["queued", "running", "failed", "interrupted"].includes(project.status) ? project.status : "pending";
    return '<li' + (index === step && project.status === "running" ? ' aria-current="step"' : "") +
      '><div class="stage-heading"><h3>' + escapeHTML(title) + "</h3>" + badge(status) +
      "</div><p>" + escapeHTML(description) + "</p>" + link + "</li>";
  }).join("");
  const events = project.events.map(entry =>
    '<li><time datetime="' + escapeHTML(entry.at) + '">' + formatTime(entry.at) +
    '</time><span' + (entry.level === "error" ? ' class="negative"' : "") + ">" + escapeHTML(entry.message) + "</span>" +
    (entry.trial ? '<button type="button" class="trial-button" data-trial="' + escapeHTML(entry.trial) +
      '" aria-label="View ' + escapeHTML(entry.trial.toUpperCase()) + ' details">View trial</button>' : "") + "</li>"
  ).join("");
  return '<header class="intro"><h1>Run timeline</h1><p>' + escapeHTML(project.title) + '</p></header>' +
    '<div class="timeline-grid"><section class="panel"><div class="panel-head"><h2>Research steps</h2></div>' +
    '<ol class="run-stages panel-body">' + stageItems + '</ol></section>' +
    '<section class="panel"><div class="panel-head"><div><h2>Activity log</h2><p>Events in the order they happened</p></div>' +
    badge(project.status) + '</div><div class="timeline-log panel-body" tabindex="0" aria-label="Run activity">' +
    '<ol class="recent">' + (events || "<li>Waiting for the research worker.</li>") + "</ol></div></section></div>";
}

function experiments() {
  return '<header class="intro"><h1>Experiments</h1><p>Every idea the scientist tried, compared with the starting model.</p></header>' +
    '<section class="panel"><div class="panel-head"><h2>Experiment ledger</h2>' +
    '<select id="sort-trials" aria-label="Sort experiments"><option value="sequence">Run order</option>' +
    '<option value="accuracy"' + (sortOrder === "accuracy" ? " selected" : "") + '>Highest accuracy</option></select></div>' +
    trialTable(project.trials, true) + "</section>";
}

function workflow() {
  const result = project.workflow;
  const deltas = result?.deltas || {};
  const active = registry?.active;
  const versions = Object.entries(registry?.versions || {});
  const runPolicy = project.provenance?.workflow_policy;
  return '<header class="intro"><h1>Workflow</h1><p>Compare experiment-planning policies and manage the active version.</p></header>' +
    '<section class="panel"><div class="panel-head"><h2>How hippo improves its workflow</h2></div><div class="panel-body">' +
    (runPolicy ? '<p>This project used <strong>' + escapeHTML(project.provenance.workflow_version) + "</strong>. " +
      escapeHTML(registry?.policies[runPolicy] || "") + "</p>" : "") +
    '<p>Within a project, validation scores guide which experiment to refine next. Between projects, Harness² can propose ' +
    'alternative search rules, test them on development data, and send a challenger to a separate holdout check. ' +
    'A workflow that passes the accuracy and replay gate is saved as a version and can be used by future projects.</p></div></section>' +
    '<div class="grid"><section class="panel"><div class="panel-head"><h2>Held-out evaluation</h2>' +
    badge(result?.status) + '</div><div class="panel-body">' +
    (result?.candidate ? '<p>Candidate policy <strong>' + escapeHTML(label(result.candidate)) +
      '</strong> compared with <strong>' + escapeHTML(result.original) + "</strong>.</p>" : "") +
    (result?.reason ? "<p>" + escapeHTML(result.reason) + "</p>" : "") +
    (result?.status === "already-assessed" ? '<p>This suite was evaluated by <button type="button" class="trial-button" data-project="' +
      escapeHTML(result.project) + '">' + escapeHTML(result.project) + "</button>.</p>" : "") +
    (!result ? "<p>" + (project.evolve ? "Evaluation starts after experiment verification." : "Workflow evaluation was disabled for this project.") + "</p>" : "") +
    (result?.mean_gain != null ? "<p><strong>" + formatPoints(result.mean_gain) +
      "</strong> mean held-out gain. Exact replay " + (result.reproduced ? "passed." : "failed.") + "</p>" : "") +
    (result?.gate ? "<p>Promotion requires at least 1 pp mean gain, at most 1 pp regression per task, and exact prediction replay.</p>" : "") +
    (result ? '<div class="split-line"><a class="secondary" href="' + artifact("workflow.json") + '" target="_blank" rel="noopener">Open evaluation ' + uiIcon("arrow-up-right") + '</a></div>' : "") +
    "</div>" + (Object.keys(deltas).length ? '<div class="scroll"><table class="ledger condensed"><thead><tr><th>Task</th>' +
      "<th>Accuracy difference</th></tr></thead><tbody>" + Object.entries(deltas).map(([task, gain]) =>
        "<tr><td>" + escapeHTML(label(task)) + '</td><td class="' + (gain < 0 ? "negative" : "positive") + '">' +
        formatPoints(gain) + "</td></tr>").join("") + "</tbody></table></div>" : "") +
    '</section><section class="panel"><div class="panel-head"><h2>Workflow registry</h2></div><div class="panel-body"><ul class="evidence-list">' +
    versions.map(([version, data]) => "<li><h3>" + escapeHTML(version) + "</h3><p>" +
      escapeHTML(registry.policies[data.policy]) + '</p><div class="split-line">' +
      (version === active ? badge("active") : '<button class="secondary" type="button" data-activate="' + escapeHTML(version) + '">Activate version</button>') +
      "</div></li>").join("") + "</ul></div></section></div>";
}

function evidence() {
  const result = project.verification;
  const available = project.status === "completed" || project.status === "failed";
  const files = [];
  if (available && project.provenance) {
    files.push(["report.md", "Research report", "Methods, experiment results, failures and limitations."]);
    files.push(["manifest.json", "Reproducibility manifest", "Dataset, environment and artifact hashes."]);
  }
  if (result) files.push(["verification.json", "Raw verification data (JSON)", "Split rows, predictions, and replay outcomes."]);
  if (project.hypothesis_generation) {
    const generation = project.hypothesis_generation;
    files.push([generation.artifact, "Live hypotheses",
      generation.count + " proposals by Hippo, with validated interventions."]);
  }
  if (project.code_generation) {
    const generation = project.code_generation;
    files.push([generation.source_file, "Generated estimator", "Python used by candidate trials and verification replay."]);
    files.push([generation.artifact, "Code generation evidence", "Model choices and synthetic validation results."]);
  }
  if (project.workflow) files.push(["workflow.json", "Workflow evaluation", "Development and held-out comparisons."]);
  return '<header class="intro"><h1>Evidence</h1><p>Inspect the results and download the files needed to reproduce them.</p></header>' +
    '<div class="grid">' + verificationPanel(result, true) +
    '<section class="panel"><div class="panel-head"><h2>Research artifacts</h2>' +
    (available && project.provenance ? '<a class="secondary" href="' + artifact("package.zip") + '">Download ZIP ' + uiIcon("download") + '</a>' : "") +
    '</div><div class="panel-body"><ul class="evidence-list">' +
    files.map(([path, title, description]) =>
      '<li><a href="' + artifact(path) + '" target="_blank" rel="noopener">' + escapeHTML(title) + " " + uiIcon("arrow-up-right") + "</a><p>" +
      escapeHTML(description) + "</p></li>").join("") +
    (files.length ? "" : "<li><p>Artifacts appear as the project advances.</p></li>") +
    '</ul></div></section></div><section class="panel"><div class="panel-head"><h2>Research sources</h2></div>' +
    '<div class="panel-body"><ul class="evidence-list">' +
    Object.values(project.research_protocol?.evidence || {}).map(source =>
      '<li><p>' + escapeHTML(source.note) + '</p><a href="' + escapeHTML(source.url) +
      '" target="_blank" rel="noopener">' + escapeHTML(source.title) + " " + uiIcon("arrow-up-right") + "</a></li>").join("") +
    "</ul></div></section>";
}

function verificationPanel(result, linkToTrial = false) {
  const hasTest = result?.gain != null;
  const winnerLink = linkToTrial && result?.winner ?
    '<div class="split-line"><a class="secondary" href="' + trialEvidenceLink(result.winner) +
    '">Read experiment evidence ' + uiIcon("arrow-right") + '</a></div>' : "";
  const message = result?.reason || ({
    "no-improvement": "The baseline had the highest validation score.",
    "replay-failed": "The validation replay produced different predictions. The test was skipped.",
  })[result?.status] || "Test results appear after hippo selects a validation winner.";
  return '<section class="panel"><div class="panel-head"><h2>Held-out test result</h2>' +
    badge(result?.status) + '</div><div class="panel-body">' +
    (hasTest ?
      '<div class="metrics evidence-metrics">' +
        metric(isResearch() ? "Selected " + project.plan.metric_name : "Candidate accuracy", fmtScore(result.candidate), "On " + result.test_examples + (isResearch() ? " test rows" : " test images")) +
        metric(isResearch() ? "Baseline " + project.plan.metric_name : "Baseline accuracy", fmtScore(result.baseline), isResearch() ? "On the same test rows" : "On the same test images") +
        metric("Difference", fmtGain(result.gain), isResearch() ? project.plan.metric_name + " units" : "Percentage points", result.gain > 0 ? "positive" : "") +
      '</div><p>Estimated difference from ' + fmtGain(result.interval[0]) + " to " +
        fmtGain(result.interval[1]) + " at 95% confidence.</p><p>Validation predictions " +
        (result.validation_reproduced ? "matched" : "changed") + " on replay. Test predictions " +
        (result.test_reproduced ? "matched" : "changed") + " on replay.</p>" :
      "<p>" + escapeHTML(message) + "</p>") +
    winnerLink + "</div></section>";
}

function trialEvidence(id) {
  const trial = project.trials.find(row => row.id === id);
  const back = '<a class="evidence-back" href="#experiments">' + uiIcon("arrow-left") + ' All experiments</a>';
  if (!trial) {
    return '<section class="panel empty"><h1>Experiment unavailable</h1><p>Select a trial from this project’s ledger.</p>' +
      back + "</section>";
  }
  const {baseline} = getSummary();
  const verification = project.verification;
  const isWinner = verification?.winner === id;
  const parent = project.trials.find(row => row.id === trial.parent);
  const source = project.research_protocol?.evidence?.[trial.source];
  const title = id === "baseline" ? "Baseline evidence" : "Experiment " + Number(id.slice(4)) + " evidence";
  const features = {
    pixels: "Used the original pixel intensities.",
    centered: "Shifted each digit toward the center of the image.",
    contrast: "Scaled each image by its average ink intensity.",
    smoothed: "Averaged nearby pixels to smooth the image.",
    edges: "Used changes in pixel intensity to indicate edges.",
    pixel_edges: "Combined the original pixels with edge information.",
  };
  const classifiers = {
    centroid: "Compared each image with the average training image for each digit.",
    knn: trial.config.neighbors === 1 ? "Copied the label of the most similar training image." :
      "Voted among the " + trial.config.neighbors + " most similar training images.",
    ridge: "Fitted a linear classifier with a penalty on large weights.",
  };
  const summary = isResearch() ? trial.name : (features[trial.config.feature] || "") + " " + (classifiers[trial.config.classifier] || "");
  const difference = trial.accuracy != null && baseline?.accuracy != null ? trial.accuracy - baseline.accuracy : null;
  const reason = trial.error?.trim().split("\n").at(-1);
  const scores = trial.seed_scores || [];
  return '<header class="intro">' + back + '<h1>' + escapeHTML(title) +
    "</h1><p>" + escapeHTML(trial.name) + "</p></header>" +
    (isWinner ? verificationPanel(verification) : "") +
    '<div class="grid"><section class="panel"><div class="panel-head"><h2>What hippo tried</h2></div>' +
    '<div class="panel-body"><p>' + escapeHTML(summary.trim()) + "</p>" +
    (trial.hypothesis ? "<p><strong>Why it tried this</strong> " + escapeHTML(trial.hypothesis) + "</p>" : "") +
    (parent ? '<p>Built on <a href="' + trialEvidenceLink(parent.id) + '">' +
      escapeHTML(parent.name) + "</a>.</p>" : "") +
    '</div></section><section class="panel"><div class="panel-head"><h2>Validation result</h2>' +
    badge(trial.status) + '</div><div class="panel-body">' +
    (trial.accuracy != null ?
      "<p><strong>" + fmtScore(trial.accuracy) + "</strong> " + (isResearch() ? project.plan.metric_name + " on practice rows." : "average accuracy across " + trial.seeds.length + " runs.") + (difference != null && id !== "baseline" ? " Difference from baseline " + fmtGain(difference) + "." : "") +
      "</p><p>" + (isWinner ? "hippo chose this configuration for final verification using its validation score." :
        id === "baseline" ? "This classifier sets the reference score for all candidates." :
          verification ? "Final test results are recorded for the selected candidate." :
            "These scores help hippo choose a candidate for final testing.") + "</p>" :
      "<p>" + escapeHTML(reason || "hippo is waiting for a validation score.") + "</p>") +
    '</div></section></div><details class="panel technical-evidence"><summary>Technical evidence</summary><div class="panel-body">' +
    (scores.length ? '<p>Each random seed produced a separate validation run.</p><div class="scroll"><table class="ledger">' +
      '<thead><tr><th scope="col">Random seed</th><th scope="col">Validation accuracy</th></tr></thead><tbody>' +
      scores.map((score, index) => "<tr><td>" + escapeHTML(trial.seeds[index]) + "</td><td>" +
        fmtScore(score) + "</td></tr>").join("") + "</tbody></table></div>" : "") +
    (trial.error && trial.error !== reason ? '<pre class="evidence-error">' + escapeHTML(trial.error) + "</pre>" : "") +
    '<div class="split-line">' +
    (trial.artifact ? '<a class="secondary" href="' + artifact(trial.artifact) +
      '" target="_blank" rel="noopener">Raw trial data (JSON) ' + uiIcon("arrow-up-right") + '</a>' : "") +
    (isWinner ? '<a class="secondary" href="' + artifact("verification.json") +
      '" target="_blank" rel="noopener">Raw verification data (JSON) ' + uiIcon("arrow-up-right") + '</a>' : "") +
    (source ? '<a class="secondary" href="' + escapeHTML(source.url) + '" target="_blank" rel="noopener">Cited source ' + uiIcon("arrow-up-right") + '</a>' : "") +
    "</div></div></details>";
}

function score(value) {
  return value == null ? "—" : value.toFixed(3);
}

function icuSection(title, body, className = "") {
  return '<section class="panel ' + className + '"><div class="panel-head"><h2>' +
    escapeHTML(title) + '</h2></div><div class="panel-body">' + body + "</div></section>";
}

function icuLearning(study) {
  const decision = study.learning;
  if (!decision) return "<p>The validation experiment will determine which feature set runs next.</p>";
  const source = project.trials.find(row => row.id === decision.evidence);
  const next = project.trials.find(row => row.id === decision.next);
  const baseline = project.trials[0];
  const trends = project.trials.find(row => row.columns === "trends" && row.id !== "exp-05");
  const labs = project.trials.find(row => row.columns === "with_labs" && row.id !== "exp-05");
  const tuning = project.trials.find(row => row.id === "exp-05");
  const tuningParent = project.trials.find(row => row.id === tuning?.parent);
  const failedExperiment = trends?.average_precision != null && labs?.average_precision != null &&
    labs.average_precision <= trends.average_precision;
  return '<div class="icu-comparison">' +
    metric("Baseline", score(baseline.average_precision), baseline.name) +
    metric("First candidate", score(source.average_precision), source.name) +
    metric("Next experiment", score(next?.average_precision), next?.name || "Awaiting the worker") +
    '</div><p class="icu-decision">' + escapeHTML(decision.message) +
    '</p><div class="split-line"><a class="secondary" href="' + trialEvidenceLink(source.id) + '">Inspect the result</a>' +
    (next ? '<a class="secondary" href="' + trialEvidenceLink(next.id) + '">Inspect the next experiment</a>' : "") +
    '</div><p>These are validation average precision scores. A preset rule uses the measured comparison to choose the next experiment.</p>' +
    (failedExperiment ? '<div class="icu-learning-note"><h3>Adding lab values failed to improve on vital-sign trends</h3>' +
      "<p>Validation average precision went from <strong>" + score(trends.average_precision) + "</strong> to <strong>" +
      score(labs.average_precision) + "</strong> after adding the lab values. " +
      (tuningParent && tuningParent.id !== labs.id ? "hippo tuned " + escapeHTML(tuningParent.name.toLowerCase()) +
        " next because it had the strongest validation result." : "") + '</p><div class="split-line"><a class="secondary" href="' +
      trialEvidenceLink(labs.id) + '">Inspect the failed experiment</a>' +
      (tuning ? '<a class="secondary" href="' + trialEvidenceLink(tuning.id) + '">Inspect the tuning run</a>' : "") +
      "</div></div>" : "");
}

function icuVerification(result) {
  if (!result) return "<p>hippo will open the test partition after locking its validation winner.</p>";
  return '<div class="icu-comparison">' +
    metric("Baseline", score(result.baseline.average_precision), "Test average precision") +
    metric("Selected model", score(result.candidate.average_precision), "Test average precision") +
    metric("Difference", formatPoints(result.gain), "Average precision points", result.gain < 0 ? "negative" : "positive") +
    "</div><p>" + result.test_examples + " test stays with " + result.test_events + " events. " +
    (result.replayed ? "Every saved test risk score matched on rerun." : "Test risk scores differed on rerun.") + "</p>" +
    (result.interval ? "<p>Paired 95% interval " + formatPoints(result.interval[0]) +
      " to " + formatPoints(result.interval[1]) + ".</p>" : "") +
    '<p><strong>' + (result.status === "improved" ? "Measured improvement in this pilot." :
      result.status === "replay-failed" ? "Replay failed." : "The pilot did not establish an improvement.") + "</strong></p>";
}

function icuWalkthrough(study) {
  const cohort = study.cohort;
  const failure = study.primary_failure;
  const trialCount = project.trials.filter(row => row.id !== "baseline" && row.status === "completed").length;
  const splitRows = Object.entries(study.splits || {});
  const steps = [
    ["Research question", "Define the 12-hour study",
      "<p>At six hours after ICU admission, can measurements available by then help predict invasive ventilation starting in the next 12 hours?</p>" +
      '<p>hippo checked the open eICU demo files against PhysioNet’s checksums and looked for usable invasive-airway start records.</p>' +
      '<div class="split-line"><a class="secondary" href="' + escapeHTML(study.source) + '" target="_blank" rel="noopener">Open data source ' + uiIcon("arrow-up-right") + '</a></div>'],
    ["Failed check", "The original outcome was too sparse",
      failure ? '<div class="icu-comparison">' +
        metric("Usable starts", String(failure.observed), "12-hour onset endpoint", "negative") +
        metric("Required starts", String(failure.minimum), "Pilot feasibility threshold") +
        "</div><p>" + escapeHTML(failure.reason) + "</p>" : "<p>hippo is counting usable start records.</p>"],
    ["Change of plan", "Use an outcome the data can support",
      study.next_decision ? "<p>" + escapeHTML(study.next_decision) + "</p>" +
        "<p>Chart entry time can differ from actual treatment start. Released site codes define the partitions for this pilot.</p>" +
        '<div class="icu-comparison">' + splitRows.map(([name, split]) =>
          metric(label(name), String(split.stays) + " stays", split.events + " events · " + split.site_codes + " site codes")).join("") + "</div>" :
        "<p>hippo will record its decision here after the original data check.</p>"],
    ["Learn from a trial", "Use validation to pick the next experiment", icuLearning(study)],
    ["Verification", "Check the locked result", icuVerification(project.verification)],
  ];
  const latest = project.verification ? 4 : project.trials.length ? 3 : study.next_decision ? 2 : failure ? 1 : 0;
  const active = icuStep ?? (project.status === "completed" ? 0 : latest);
  const [, title, detail] = steps[active];
  return '<section class="icu-hero"><div><span class="icu-kicker">Retrospective research pilot</span>' +
    '<h1>ICU ventilation study</h1><p>Follow an ICU research question from the data check to the independently replayed results.</p></div>' +
    '<div class="icu-hero-stat"><strong>' + (cohort?.source_stays.toLocaleString() || "—") +
    '</strong><span>source ICU stays</span><small>' + trialCount + ' candidate runs completed</small></div></section>' +
    '<div class="icu-walkthrough"><nav class="icu-steps" aria-label="Study steps">' +
    steps.map(([name], index) => '<button type="button" data-icu-step="' + index + '"' +
      (index === active ? ' aria-current="step"' : "") + '><span>' + (index + 1) + '</span>' + name + "</button>").join("") +
    '</nav><section class="panel icu-step-detail"><div class="panel-head"><h2>' + title + "</h2>" +
    (active === 1 && failure ? badge("failed") : "") + '</div><div class="panel-body">' + detail +
    '<div class="icu-step-actions">' + (active > 0 ? '<button type="button" class="secondary" data-icu-step="' + (active - 1) +
      '">' + uiIcon("arrow-left") + ' Previous step</button>' : "") + (active < steps.length - 1 ? '<button type="button" class="primary" data-icu-step="' +
      (active + 1) + '">Next step ' + uiIcon("arrow-right") + '</button>' : '<a class="primary" href="#evidence">Study evidence ' + uiIcon("arrow-right") + '</a>') +
    "</div></div></section></div>" +
    icuSection("Recorded activity", '<ol class="recent">' + project.events.map(entry =>
      '<li><time datetime="' + escapeHTML(entry.at) + '">' + formatTime(entry.at) + '</time><span' +
      (entry.level === "error" ? ' class="negative"' : "") + ">" + escapeHTML(entry.message) + "</span>" +
      (entry.trial && project.trials.some(row => row.id === entry.trial) ?
        '<a href="' + trialEvidenceLink(entry.trial) + '">Experiment evidence</a>' : "") + "</li>").join("") + "</ol>");
}

function icuView(page, trial) {
  const study = project.icu;
  if (page === "overview" || page === "timeline") return icuWalkthrough(study);
  if (page === "workflow") return icuSection("What changed after the first result", icuLearning(study));
  if (page === "experiments") {
    return icuSection("Validation experiments", '<p>Average precision measures how well the model ranks records with the outcome. Higher is better.</p>') +
      '<section class="panel scroll"><table class="ledger"><thead><tr><th scope="col">Experiment</th>' +
      '<th scope="col">Configuration</th><th scope="col">Average precision</th><th scope="col">Brier score</th></tr></thead><tbody>' +
      project.trials.map(row => '<tr><td><a class="trial-button" href="' + trialEvidenceLink(row.id) + '">' +
        escapeHTML(row.id.toUpperCase()) + "</a></td><td>" + escapeHTML(row.name) + "</td><td>" +
        score(row.average_precision) + "</td><td>" + score(row.brier) + "</td></tr>").join("") + "</tbody></table></section>";
  }
  if (trial) {
    const row = project.trials.find(item => item.id === trial);
    if (!row) return icuSection("Experiment unavailable", '<p><a href="#experiments">Open the experiment list</a></p>');
    return '<a class="evidence-back" href="#experiments">' + uiIcon("arrow-left") + ' All experiments</a>' +
      icuSection(row.name, "<p>" + escapeHTML(row.hypothesis) + "</p>" +
        '<div class="icu-comparison">' + metric("Average precision", score(row.average_precision), "Validation · higher is better") +
        metric("Brier score", score(row.brier), "Validation · lower is better") +
        metric("Docker wall time", row.seconds == null ? "—" : row.seconds.toFixed(2) + " s", "Time for this experiment") +
        "</div>" + (row.artifact ? '<a class="secondary" href="' + artifact(row.artifact) + '" target="_blank" rel="noopener">Raw trial record ' + uiIcon("arrow-up-right") + '</a>' : ""));
  }
  return icuSection("Verification evidence", icuVerification(project.verification)) +
    (project.status === "completed" ? icuSection("Study files",
      '<ul class="evidence-list">' + [
        ["report.md", "Research report"], ["package.zip", "Research package with protocol"],
        ["verification.json", "Exact replay record"], ["generated/estimator.py", "Python estimator"],
        ["manifest.json", "Artifact checksums"],
      ].map(([path, name]) => '<li><a href="' + artifact(path) + '" target="_blank" rel="noopener">' + name + " " + uiIcon("arrow-up-right") + "</a></li>").join("") +
      "</ul>") : "");
}

function memoryView(page, id) {
  const study = project.comparison;
  const result = project.verification;
  const armNames = {without: "Without memory", with: "With memory"};
  const first = study.memory.project;
  const sourceLink = '<button type="button" class="trial-button" data-project="' + escapeHTML(first) + '">Open the first ICU study</button>';
  const labTrial = project.trials.find(row => row.columns === "with_labs" && row.ridge === 1);
  const trendTrial = project.trials.find(row => row.columns === "trends" && row.ridge === 1);
  const priorLab = study.memory.evidence.with_labs;
  const learned = labTrial?.average_precision != null && trendTrial?.average_precision != null &&
    Math.sign(labTrial.average_precision - trendTrial.average_precision) !== Math.sign(priorLab.gain) ?
    icuSection("What changed on the new task",
      "<p>Adding measured lab values moved validation AP from " + score(priorLab.reference_score) +
      " to " + score(priorLab.score) + " in the ventilation study. On the sepsis task, it moved from " +
      score(trendTrial.average_precision) + " to " + score(labTrial.average_precision) +
      '. The first study’s result lowered this experiment’s priority in the memory arm.</p><div class="split-line">' +
      '<a class="secondary" href="' + trialEvidenceLink(labTrial.id) + '">See the new lab experiment</a></div>') : "";
  const memory = icuSection("What hippo carried forward",
    "<p>The comparison starts with measured validation results from the ventilation pilot. " + sourceLink + ".</p>" +
    '<div class="icu-comparison">' + Object.values(study.memory.evidence).map(row =>
      metric(row.name, formatPoints(row.gain), score(row.reference_score) + " to " + score(row.score) + " prior validation AP",
        row.gain < 0 ? "negative" : "positive")).join("") +
    "</div><p>These results move feature sets up or down the order for the memory arm. Both arms tune against the new data after the initial trials.</p>");
  const locked = result ? icuSection("Held-out hospital-system B",
    '<div class="icu-comparison">' + Object.entries(armNames).map(([key, name]) =>
      metric(name, result.arms[key].average_precision.toFixed(4), result.arms[key].candidates + " trials · " +
        result.arms[key].wall_seconds.toFixed(2) + " s")).join("") +
    metric("Memory effect", formatPoints(result.gain), "Average precision points", result.gain < 0 ? "negative" : "positive") +
    "</div><p>" + result.test_examples.toLocaleString() + " held-out stays with " + result.test_events +
    " events. " + (result.replayed ? "All test scores reproduced exactly." : "At least one test replay differed.") + "</p>" +
    "<p>Shared baseline " + result.baseline.average_precision.toFixed(4) + " test AP." +
    (Object.values(result.arms).every(arm => arm.average_precision < result.baseline.average_precision) ?
      " Both selected configurations scored below it." : "") + "</p>" +
    (result.interval ? "<p>Paired 95% interval " + formatPoints(result.interval[0]) + " to " + formatPoints(result.interval[1]) + ".</p>" : "") +
    "<p><strong>" + ({improved: "Memory improved results on this cohort.", worse: "Memory led to worse results on this cohort.",
      inconclusive: "The comparison is inconclusive.", "replay-failed": "The verification failed."})[result.status] + "</strong></p>") : "";
  const byArm = Object.fromEntries(Object.keys(armNames).map(arm => [arm, project.trials.filter(row => row.arm === arm)]));
  const trialName = row => row.ridge === 10 ?
    "Tuned " + (project.trials.find(item => item.id === row.parent)?.name.toLowerCase() || row.name.toLowerCase()) : row.name;
  const trialCell = row => row ? '<a class="trial-button" href="' + trialEvidenceLink(row.id) + '">' +
    escapeHTML(trialName(row)) + "</a><small>" + score(row.average_precision) + " validation AP" +
    (study.winners?.[row.arm] === row.id ? " · Selected" : "") + "</small>" : "Awaiting trial";
  const table = '<section class="panel scroll"><div class="panel-head"><h2>What the two runs tried</h2></div>' +
    '<table class="ledger memory-table"><thead><tr><th scope="col">Trial</th><th scope="col">Without memory</th>' +
    '<th scope="col">With memory</th></tr></thead><tbody>' +
    Array.from({length: project.budget.candidates}, (_, i) => '<tr><td>' + (i + 1) +
      "</td><td>" + trialCell(byArm.without[i]) + "</td><td>" + trialCell(byArm.with[i]) + "</td></tr>").join("") +
    "</tbody></table></section>";
  if (page === "workflow") return learned + memory + table;
  if (page === "experiments") return table;
  if (page === "evidence" && id) return icuView(page, id);
  const files = project.status === "completed" ? icuSection("Study evidence",
    '<div class="split-line"><a class="secondary" href="' + artifact("report.md") + '" target="_blank" rel="noopener">Read report ' + uiIcon("arrow-up-right") + '</a>' +
    '<a class="secondary" href="' + artifact("package.zip") + '">Download evidence package</a></div>') : "";
  if (page === "evidence") return locked + files || icuSection("Comparison evidence",
    '<p>No verified comparison is available for this study.</p><a href="#timeline">View the study timeline</a>');
  const timeline = '<ol class="recent">' + project.events.map(entry =>
    '<li><time datetime="' + escapeHTML(entry.at) + '">' + formatTime(entry.at) + '</time><span' +
    (entry.level === "error" ? ' class="negative"' : "") + ">" + escapeHTML(entry.message) + "</span>" +
    (entry.trial ? '<a href="' + trialEvidenceLink(entry.trial) + '">Experiment evidence</a>' : "") + "</li>").join("") + "</ol>";
  return '<section class="icu-hero"><div><span class="icu-kicker">Matched retrospective comparison</span><h1>ICU memory comparison</h1>' +
    '<p>Does experience from the ventilation pilot help hippo choose better experiments for a new ICU research question?</p></div>' +
    '<div class="icu-hero-stat"><strong>' + project.budget.candidates + '</strong><span>trials per arm</span><small>' +
    project.budget.seconds + ' active seconds each</small></div></section>' +
    (project.status === "failed" ? icuSection("Study stopped", "<p>" + escapeHTML(project.events.at(-1)?.message) + "</p>") : "") +
    locked + learned + memory + table +
    icuSection("Study data", '<p>PhysioNet sepsis records. Hospital-system A supplies training and validation patients. ' +
      'Hospital-system B opens after both choices are locked.</p><p>Predict the first released positive label in the 48 hours following the six-hour landmark. ' +
      'The publisher shifts that label six hours before its onset definition.</p><div class="split-line"><a class="secondary" href="' +
      escapeHTML(study.source) + '" target="_blank" rel="noopener">Open data source ' + uiIcon("arrow-up-right") + '</a></div>') +
    icuSection("Recorded activity", timeline) + files;
}

/* ---------- home: a shelf of research folders ---------- */

let archiveOpen = false;
let archiveNerdOpen = false;

function folderFacts(item) {
  const verification = item.verification || {};
  const running = item.job_active || ["running", "queued"].includes(item.status);
  const verdict = item.review?.verdict;
  const stamp = running ? ["in progress", "run"] : item.status === "failed" ? ["stopped", "bad"] :
    verdict === "reject" ? ["rejected", "bad"] : verification.status === "replay-failed" ? ["not verified", "bad"] :
    ["verified", "improved"].includes(verification.status) ? ["verified", "good"] :
    verification.status === "inconclusive" ? ["inconclusive", "warn"] : verification.status === "worse" ? ["backfired", "bad"] :
    verification.status === "no-improvement" ? ["no gain", "warn"] : [label(item.status).toLowerCase(), "warn"];
  const kind = item.kind === "multisite" ? "cross-hospital" : item.kind === "research" ? (item.plan?.source ? "open data" : "your data") :
    item.kind === "icu" ? "ICU pilot" : item.kind === "icu-memory" ? "memory test" : "digits";
  const score = verification.candidate;
  const metricName = item.plan?.metric_name;
  const headline = typeof score === "number" ? (item.kind === "research" ? metricName + " " + score.toFixed(3) :
    item.kind === "digits" || !item.kind ? (score * 100).toFixed(1) + "% on unseen data" : "") : "";
  const tries = Math.max(0, (item.trials || []).length - 1);
  return {stamp, kind, headline, tries, running, data: item.dataset?.filename || item.plan?.filename || ""};
}

function folderCard(item, index) {
  const facts = folderFacts(item);
  const [stampText, tone] = facts.stamp;
  const date = new Date(item.created).toLocaleDateString(undefined, {day: "numeric", month: "short"});
  return '<li class="folder-slot" style="--tilt:' + ((index % 5) - 2) * 0.6 + 'deg">' +
    '<button type="button" class="folder tone-' + tone + '" data-open-folder="' + escapeHTML(item.id) + '" aria-label="Open study: ' + escapeHTML(item.title) + '">' +
    '<span class="folder-back"></span><span class="folder-tab">' + escapeHTML(facts.kind) + "</span>" +
    '<span class="folder-papers" aria-hidden="true"><span></span><span></span></span>' +
    '<span class="folder-front"><span class="folder-label"><b>' + escapeHTML(item.title) + "</b><small>" +
    escapeHTML(date) + " · " + (item.kind === "multisite" ? item.plan.basket.sources.length + " sources" : facts.tries + " experiment" + (facts.tries === 1 ? "" : "s")) + (facts.data ? " · " + escapeHTML(facts.data) : "") +
    "</small>" + (facts.headline ? '<em>' + escapeHTML(facts.headline) + "</em>" : "") + "</span>" +
    '<span class="folder-stamp">' + escapeHTML(stampText) + "</span>" +
    (facts.running ? '<span class="folder-live">' + uiIcon("circle") + ' live</span>' : "") +
    '<span class="folder-pocket" aria-hidden="true"></span></span></button></li>';
}

function shelfProjects(items) {
  const winners = new Map();
  const stageRanks = ["ask", "know", "design", "simulate", "analyse", "write"];
  function progress(project) {
    const completed = (stage) => project.stages?.[stage]?.status === "done";
    return [stageRanks.findLastIndex(completed), stageRanks.filter(completed).length,
      project.experiment_design?.versions?.length || 0,
      Boolean(project.experiment_design?.draft), Boolean(project.confirmed_at)];
  }
  function prefer(candidate, earlier) {
    const left = progress(candidate), right = progress(earlier);
    const different = left.findIndex((value, index) => value !== right[index]);
    return different >= 0 ? left[different] > right[different] : candidate.created > earlier.created;
  }
  for (const item of items) {
    const normalized = item.question.normalize("NFKC").trim().replace(/\s+/g, " ").replace(/[?!.]+$/, "").trim().toLowerCase();
    const key = JSON.stringify([item.study_type || "lab_animal", normalized]);
    if (!winners.has(key) || prefer(item, winners.get(key))) winners.set(key, item);
  }
  const active = [...winners.values()];
  const ids = new Set(active.map(item => item.id));
  return {active, older: items.filter(item => !ids.has(item.id))};
}

function homeView() {
  const {active, older} = shelfProjects(lifecycleProjects);
  const previous = older.length ? '<h3>Other saved projects with the same question</h3><ul class="library-list">' +
    older.map(item => '<li><a href="' + lcHref(item.id) + '">' + escapeHTML(item.question) + '</a> <span>' +
      escapeHTML(new Date(item.created).toLocaleDateString()) + '</span></li>').join("") + '</ul>' : '';
  const shelf = active.length ?
    '<ul class="shelf home-shelf" aria-label="Research projects">' + active.map(lifecycleFolder).join("") + '</ul>' :
    '<div class="panel home-empty"><h2>Start with a question.</h2><p>Use <b>New project</b> to put your first research question on the shelf.</p></div>';
  return '<header class="home-head"><h1 class="section-title">Pick up your <em>research.</em></h1>' +
    '<p class="section-sub">Open a folder to review the evidence and see your next step.</p>' +
    '<a class="quiet tour-shortcut" href="#tour">Take the one-minute tour</a></header>' + shelf +
    '<div class="home-extras"><details class="panel home-archive" id="home-archive"' + (archiveOpen ? ' open' : '') +
    '><summary>Archive and demos</summary>' + previous +
    (projects.length ? '<ul class="shelf archive-shelf" aria-label="Archived studies">' + projects.map(folderCard).join("") + '</ul>' :
      '<p>No archived studies yet.</p>') +
    '<details class="home-nerd" id="home-nerd"' + (archiveNerdOpen ? ' open' : '') + '><summary>Nerd mode</summary>' +
    '<div><a href="#scientist">The scientist</a><a href="#memory">Memory</a>' +
    '<button class="quiet" type="button" data-action="archived-dataset">Analyse a dataset</button></div></details></details>' +
    '<button class="quiet home-example" type="button" data-action="study-example">Try an example</button></div>';
}

function libraryView() {
  const {active} = shelfProjects(lifecycleProjects);
  const attached = new Set(lifecycleProjects.map(p => p.review_id));
  const saved = savedReviews.filter(review => !attached.has(review.id));
  const evidence = active.filter(item => item.confirmed_at).map(item =>
    '<li><a href="' + lcHref(item.id, "know") + '">' + escapeHTML(item.question) + '</a></li>').join("");
  const reviews = saved.map(item => '<li><a href="#review/' + encodeURIComponent(item.id) + '">' +
    escapeHTML(item.question) + '</a></li>').join("");
  return '<header class="home-head"><h1 class="section-title">Find your <em>sources.</em></h1>' +
    '<p class="section-sub">Open evidence from your projects, saved reviews and datasets in your workspace.</p></header>' +
    '<div class="library-grid"><section class="panel library-card"><h2>Project evidence</h2>' +
    (evidence ? '<ul class="library-list">' + evidence + '</ul>' : '<p>Confirm a question in Ask to open its evidence in Know.</p>') +
    '</section><section class="panel library-card"><h2>Saved reviews</h2>' +
    (reviews ? '<ul class="library-list">' + reviews + '</ul>' : '<p>Standalone literature reviews will appear here.</p>') +
    '</section><section class="panel library-card"><h2>Workspace datasets</h2>' +
    '<div id="library-datasets" aria-live="polite"></div></section></div>';
}

async function loadLibraryDatasets() {
  const target = content.querySelector("#library-datasets");
  target.innerHTML = '<p role="status">Looking up saved datasets…</p>';
  try {
    const sources = await api("/api/research/sources");
    if (!target.isConnected) return;
    target.innerHTML = sources.length ? '<ul class="library-list">' + sources.map(source =>
      '<li>' + escapeHTML(source.name) + '</li>').join("") + '</ul>' : '<p>No datasets have been saved in your workspace yet.</p>';
  } catch {
    if (target.isConnected) target.innerHTML = '<p role="alert">Saved datasets could not load.</p>' +
      '<button type="button" class="secondary" data-action="library-retry">Try again</button>';
  }
}

function openFolder(button, id) {
  const go = () => { select(id); location.hash = "overview"; };
  let reduced = false;
  try { reduced = matchMedia("(prefers-reduced-motion: reduce)").matches; } catch (error) { reduced = false; }
  if (reduced) { go(); return; }
  button.classList.add("opening");
  document.body.classList.add("folder-transition");
  setTimeout(() => { document.body.classList.remove("folder-transition"); go(); }, 720);
}

/* ---------- plain-language guide: what is happening, and why ---------- */

const GUIDE_STEPS = [
  ["plan", "Set the rules before seeing any results."],
  ["try ideas", "Score each idea on practice data."],
  ["final exam", "Test the winner once on data it never saw."],
  ["double-check", "Re-run it to make sure the answers are identical."],
  ["learn", "Store what held up and improve the method."],
];

const STAGE_STEP = {queued: 0, planning: 0, cohort: 0, "code-generation": 0, experiments: 1, verification: 2, review: 3, workflow: 4, report: 4};

function guideCopy() {
  const verification = project.verification || {};
  const tried = project.trials.filter(row => row.id !== "baseline" && !String(row.id).endsWith("baseline")).length;
  const lastError = [...project.events].reverse().find(event => event.level === "error")?.message;
  const running = project.status === "running" || project.status === "queued" || project.job_active;
  if (project.status === "failed") {
    return {tone: "bad", now: "This study stopped early. " + (lastError || "See the timeline for the last step it reached."),
      why: "Nothing from a stopped study goes into memory or can be published, so a broken run can't pollute what the scientist knows.",
      next: '<button class="secondary" type="button" data-action="new">start a new study</button>'};
  }
  if (running) {
    return {
      queued: {now: "Waiting for a worker to pick this study up.", why: "Studies run on your own computer, one worker at a time."},
      planning: {now: "Writing the study plan: which ideas to try and how each one will be judged.",
        why: "The rules are fixed before any results exist, so nobody (including the AI) can move the goalposts later."},
      cohort: {now: "Checking whether the data can actually answer the question.",
        why: "If too few patients have the outcome, any result would be noise. hippo changes the question instead of faking an answer."},
      "code-generation": {now: "The AI agent is writing experiment code and testing it on made-up data first.",
        why: "Code is checked before it touches real data, so a bug can't turn into a 'finding'."},
      experiments: {now: (project.agent?.status === "thinking" ? "The AI agent is reading the results and choosing experiment " + (tried + 1) + ". " : "") +
        "Trying ideas: " + tried + " of " + project.budget.candidates + " done. Each idea changes one thing and is scored on practice data.",
        why: "The final-exam data stays sealed during this step. If the scientist could peek, it could pick an idea that only looks good by luck."},
      verification: {now: "The best idea is locked. It now takes the final exam once, then is re-run to check it gives exactly the same answers.",
        why: "One test on unseen data shows whether it really works. The re-run proves the result isn't a fluke."},
      review: {now: "Reviewer 2 is checking the whole study: leakage, sample size, whether the verdict matches the numbers.",
        why: "A second, sceptical check before anything enters memory. If it rejects the study, the results stay out of memory and can't be published."},
      workflow: {now: "Checking whether a different research strategy would have done better, on separate practice tasks.",
        why: "This is how the scientist improves itself. A new strategy is only adopted if it wins on tasks it has never seen."},
      report: {now: "Writing the report and saving fingerprints (hashes) of every file.",
        why: "Anyone can later check that no result was edited after the fact."},
    }[project.stage] || {now: "Working on " + label(project.stage).toLowerCase() + ".", why: ""};
  }
  const status = verification.status;
  if (project.review?.verdict === "reject") {
    return {tone: "bad", now: "Reviewer 2 rejected this study. " + (project.review.rules.find(item => item.severity === "blocker")?.message || ""),
      why: "A rejected study's results stay out of memory and can't be published. Fix the problem and run a new study.",
      next: '<button class="secondary" type="button" data-action="new">start a new study</button>'};
  }
  const publishLink = '<a class="secondary" href="#publish">publish it ' + uiIcon("arrow-right") + '</a>';
  const memoryLink = '<a class="secondary" href="#memory">see memory ' + uiIcon("arrow-right") + '</a>';
  if (status === "verified" || status === "improved") {
    return {tone: "good", now: "Done. The winning idea beat the starting model on data it had never seen, and the re-run matched exactly.",
      why: "Because every check passed, this result was added to memory and can be published with a citation.", next: publishLink + memoryLink};
  }
  if (status === "no-improvement" && project.trials.length === 1) {
    return {tone: "warn", now: "Done. The starting model was already near-perfect on practice data, so there was nothing to improve and the final exam stayed sealed.",
      why: "A near-perfect score usually means the task is easy, or that a column gives the answer away. Check the columns before trusting it.", next: memoryLink};
  }
  if (status === "no-improvement") {
    return {tone: "warn", now: "Done. None of the ideas beat the starting model on practice data, so the final exam was never opened.",
      why: "A clear 'no' is still useful. It's stored so future studies don't waste time on the same ideas.", next: memoryLink};
  }
  if (status === "inconclusive") {
    return {tone: "warn", now: "Done, but inconclusive. The final exam couldn't tell a real improvement from chance: the range of likely effects includes zero.",
      why: "The 95% range for the gain includes zero, so the improvement might be luck. Small or noisy data makes this more likely. " +
        "hippo says so honestly instead of claiming a win, and stores it as an honest null.", next: memoryLink};
  }
  if (status === "worse") {
    return {tone: "warn", now: "Done. The selected approach scored worse on the final exam.", why: "Recorded as a negative result so it isn't repeated.", next: memoryLink};
  }
  if (status === "replay-failed") {
    return {tone: "bad", now: "Not verified. Re-running the winner gave different answers than the first run.",
      why: "A result you can't reproduce can't be trusted, so it's kept out of memory and can't be published."};
  }
  return {now: "This study is " + label(project.status).toLowerCase() + ".", why: ""};
}

function studyGuide() {
  const running = project.status === "running" || project.status === "queued" || project.job_active;
  const done = project.status === "completed";
  const current = done ? 5 : project.status === "failed" ? STAGE_STEP[project.stage] ?? 0 : STAGE_STEP[project.stage] ?? 0;
  const copy = guideCopy();
  const steps = GUIDE_STEPS.map(([name, text], index) => {
    const state = done || index < current ? "done" : index === current ? (project.status === "failed" ? "stopped" : running ? "now" : "next") : "todo";
    return '<li class="g-' + state + '"' + (state === "now" ? ' aria-current="step"' : "") + '><span class="g-dot">' +
      (state === "done" ? uiIcon("check") : state === "stopped" ? uiIcon("x") : index + 1) + "</span><b>" + name + "</b><small>" + text + "</small></li>";
  }).join("");
  return '<section class="guide' + (copy.tone ? " tone-" + copy.tone : "") + '" aria-label="What is happening in this study">' +
    '<ol class="guide-steps">' + steps + '</ol><div class="guide-text"><p><span class="guide-label">' +
    (running ? "happening now" : "where it landed") + "</span>" + escapeHTML(copy.now) + "</p>" +
    (copy.why ? '<p><span class="guide-label">why</span>' + escapeHTML(copy.why) + "</p>" : "") +
    (project.plan?.basket ? '<p><span class="guide-label">outside test</span>' +
      (project.verification?.external ? 'The locked winner took a surprise exam on ' : 'After selection, the winner takes a surprise exam on ') +
      project.plan.basket.sources.slice(1).map(s => escapeHTML(s.name)).join(' and ') +
      '. <a href="#overview/external">Compare the outside results ' + uiIcon("arrow-right") + '</a></p>' : '') +
    (copy.next ? '<div class="split-line">' + copy.next + "</div>" : "") + "</div></section>";
}

const TIPS = {
  "final score (sealed rows)": "Score on the final exam: rows that were sealed away until the winner was chosen.",
  "final score (unseen images)": "Accuracy on the final exam: images that were sealed away until the winner was chosen.",
  "the glow up": "How much better the winner did than the starting model, in percentage points (pp). The CI is the range the true gain most likely falls in. If it doesn't include 0, the gain is unlikely to be luck.",
  "tries": "How many ideas the scientist tested. A flop is an idea that scored below the starting model.",
  "receipts": "The winner was re-run from scratch on practice data and on the final exam. 2/2 means both re-runs gave identical answers.",
  "studies": "Every study started in this workspace, including ones that failed.",
  "memory": "Findings the scientist kept. Only studies whose results re-ran identically can add memories.",
  "Average precision": "How well the model ranks patients who had the outcome above those who didn't. 1 is perfect; a random guess scores about the share of patients with the outcome.",
  "Brier score": "Average squared error of the predicted risk. Lower is better.",
  "Difference": "Selected model minus the starting model on the final exam.",
  "Memory effect": "Result with memory minus result without memory. Near zero means memory didn't change the outcome.",
  "workflow": "The scientist's research strategy. It upgrades only when a new strategy wins on separate tasks it has never seen.",
};

function tip(text) {
  return '<span class="tip" tabindex="0" role="note" aria-label="' + escapeHTML(text) + '">' + uiIcon("info") +
    '<span class="tip-body" aria-hidden="true">' + escapeHTML(text) + "</span></span>";
}

function introCard() {
  let dismissed = false;
  try { dismissed = localStorage.getItem("evolab-intro-dismissed") === "1"; } catch (error) { dismissed = false; }
  if (dismissed) return "";
  return '<section class="intro-card" aria-label="How hippo works"><div class="block-head"><h2>new here? here\'s the whole idea in 30 seconds</h2>' +
    '<button class="secondary" type="button" data-action="dismiss-intro">got it</button></div><ol class="intro-steps">' +
    "<li><b>You pick a question.</b> For example: can we predict which ICU patients will need a ventilator?</li>" +
    "<li><b>An AI scientist tries ideas.</b> Each idea changes one thing and is scored on practice data. Real exam data stays sealed.</li>" +
    "<li><b>The best idea takes a final exam,</b> once, on data it never saw. Then it's re-run to prove the answer is identical.</li>" +
    "<li><b>What holds up is remembered.</b> Failures are remembered too. Over time the scientist also upgrades its own strategy, but only when the upgrade proves itself.</li>" +
    '</ol><p class="section-sub">Every claim links to its evidence. Hover or focus the information icon for an explanation.</p></section>';
}

/* ---------- the scientist, memory and publishing ---------- */

const FINDING_TAGS = {
  result: ["w", "good"], negative: ["flop", "bad"], null: ["honest null", "warn"],
  protocol: ["plan change", "warn"], method: ["signal", ""],
};

function findingCard(entry) {
  const [tag, tone] = FINDING_TAGS[entry.type] || [entry.type, ""];
  const reps = entry.replications.length;
  const proof = entry.evidence;
  return '<article class="finding type-' + escapeHTML(entry.type) + '"><div class="tags"><span class="badge ' + tone + '">' +
    escapeHTML(tag) + '</span><span class="badge">' + escapeHTML(entry.confidence) + '</span><span class="badge">' +
    escapeHTML(entry.domain.toLowerCase()) + "</span></div><h3>" + escapeHTML(entry.claim) + "</h3><p>" + escapeHTML(entry.detail) +
    '</p><footer><span class="rep" title="Seen in ' + reps + ' verified studies">' + "<i></i>".repeat(Math.min(reps, 8)) +
    " " + (reps > 1 ? "replicated in " + reps + " studies" : "1 study") + "</span>" +
    (proof ? '<a href="/api/projects/' + escapeHTML(proof.project) + "/artifacts/" + escapeHTML(proof.artifact) +
      '" target="_blank" rel="noopener">' + (proof.intact ? uiIcon("check") + " hash ok" : uiIcon("triangle-alert") + " hash mismatch") + " · evidence " + uiIcon("arrow-up-right") + "</a>" : "") +
    '<button type="button" class="trial-button" data-project="' + escapeHTML(entry.study) + '">open study</button></footer></article>';
}

function recallPanel() {
  const entries = recall[project.id];
  if (entries === undefined) loadRecall(project.id);
  const body = entries == null ? '<p class="section-sub">Checking memory…</p>' :
    !entries.length ? '<div class="panel panel-body"><p>No earlier verified findings in this domain yet. If this study verifies, it becomes the first memory.</p></div>' :
      '<div class="memory-grid">' + entries.slice(0, 3).map(findingCard).join("") + "</div>";
  return '<section class="block"><div class="block-head"><div><h2 class="section-title">what it <em>already knew</em></h2>' +
    '<p class="section-sub">Verified findings from earlier studies in the same domain. Memory only stores results that replayed exactly.</p></div>' +
    '<a class="secondary" href="#memory">all memory ' + uiIcon("arrow-right") + '</a></div>' + body + "</section>";
}

async function loadRecall(id) {
  recall[id] = null;
  try {
    recall[id] = await api("/api/projects/" + id + "/memory");
    render();
  } catch (error) { recall[id] = []; }
}

function learningCurve(studies) {
  const scored = studies.filter(study => study.kind === "digits");
  if (!scored.length) return "<p class='section-sub'>Run a digits study to start the curve.</p>";
  const W = 760, H = 220, left = 46, right = 14, top = 18, bottom = 40;
  const values = scored.map(study => study.test_accuracy).filter(value => value != null);
  const low = Math.min(0.85, ...values), high = 1;
  const x = index => left + index * (W - left - right) / Math.max(scored.length - 1, 1);
  const y = value => top + (H - top - bottom) * (1 - (value - low) / (high - low));
  let svg = "";
  for (let tick = 0; tick <= 3; tick++) {
    const value = low + (high - low) * tick / 3;
    svg += '<line x1="' + left + '" x2="' + (W - right) + '" y1="' + y(value) + '" y2="' + y(value) +
      '" stroke="currentColor" stroke-opacity=".12"/><text x="4" y="' + (y(value) + 4) + '">' + Math.round(value * 100) + "%</text>";
  }
  let previous = null;
  scored.forEach((study, index) => {
    if (previous && study.workflow && study.workflow !== previous) {
      svg += '<line x1="' + (x(index) - 8) + '" x2="' + (x(index) - 8) + '" y1="' + top + '" y2="' + (H - bottom) +
        '" stroke="var(--pink)" stroke-width="2.5" stroke-dasharray="5 4"/><text x="' + (x(index) - 4) + '" y="' + (top + 10) +
        '" fill="var(--pink)">workflow upgraded to ' + escapeHTML(study.workflow) + "</text>";
    }
    previous = study.workflow || previous;
  });
  const points = scored.map((study, index) => [x(index), study.test_accuracy != null ? y(study.test_accuracy) : null, study]);
  const line = points.filter(point => point[1] != null).map(point => point[0] + "," + point[1]).join(" ");
  svg += '<polyline points="' + line + '" fill="none" stroke="currentColor" stroke-width="2.5"/>';
  points.forEach(([px, py, study]) => {
    const failed = study.status === "failed" || study.result === "replay-failed";
    const cy = py ?? H - bottom - 4;
    svg += '<g><title>' + escapeHTML(study.title + " · " + study.id + " · " + (study.test_accuracy != null ?
      formatPercent(study.test_accuracy) : label(study.result || study.status))) + "</title>" +
      '<circle cx="' + px + '" cy="' + cy + '" r="7" fill="' + (failed ? "var(--flop)" : study.replayed ? "var(--lime)" : "var(--sun)") +
      '" stroke="currentColor" stroke-width="2"/></g>';
  });
  svg += '<text x="' + left + '" y="' + (H - 12) + '">first study</text><text x="' + (W - right) + '" y="' + (H - 12) +
    '" text-anchor="end">latest</text>';
  return '<svg class="curve" viewBox="0 0 ' + W + " " + H + '" role="img" aria-label="Held-out accuracy of each digits study in run order">' + svg + "</svg>" +
    '<div class="keys"><span class="key" style="background:var(--lime);color:#141414;border-color:#141414">verified + replayed</span>' +
    '<span class="key f">failed or replay mismatch</span><span class="key p">workflow upgrade</span></div>';
}

function scientistView() {
  if (!scientistData) return '<p class="loading">Waking up the scientist…</p>';
  const {counts, promotions, versions, active, studies, latest} = scientistData;
  const promoted = promotions.filter(item => item.status === "promoted");
  const loop = [
    ["ask", "You bring a research question and a dataset."],
    ["propose", "The research agent plans single-change experiments, reading memory where the study allows."],
    ["run", "The engine runs each one in an isolated worker. The agent never sees test labels."],
    ["verify", "The winner is locked, tested once on held-out data, and replayed exactly."],
    ["remember", counts.findings + " findings stored. Only replayed results get in."],
    ["evolve", "Workflow upgrades are kept only if they win on unseen tasks. " + promoted.length + " promoted so far."],
  ];
  const versionCards = Object.entries(versions).map(([name, data], index) => {
    const promotion = promotions.find(item => item.candidate === name || (item.project && item.project === data.project && item.status === "promoted"));
    return '<div class="version' + (name === active ? " active" : "") + '"><span class="dot">v' + (index + 1) + "</span><div><h3>" +
      escapeHTML(name) + "</h3><p>" + escapeHTML(registry?.policies?.[data.policy] || data.policy) +
      (promotion ? " Promoted after " + escapeHTML(promotion.original) + " to " + formatPoints(promotion.mean_gain) +
        " mean gain on " + Object.keys(promotion.deltas).length + " unseen tasks, replay " + (promotion.reproduced ? "matched" : "failed") + "." : " The starting workflow.") +
      "</p></div>" + (name === active ? badge("active") : '<button class="secondary" type="button" data-activate="' + escapeHTML(name) + '">use this version</button>') + "</div>";
  }).join("");
  const rejected = promotions.filter(item => item.status && item.status !== "promoted");
  return introCard() + '<section class="hero scientist-hero"><div class="stickers" aria-hidden="true"><span class="sticker">' + counts.verified_findings +
    ' verified findings</span><span class="sticker">' + counts.honest_nulls + ' honest nulls</span><span class="sticker">v' +
    (Object.keys(versions).indexOf(active) + 1) + " · " + escapeHTML(active) + '</span></div><div class="eyebrow">the scientist · verified research</div>' +
    '<h1>a scientist that <span class="hl">levels up.</span></h1><p>' + counts.studies + " studies so far. It remembers what replayed, " +
    "forgets nothing it got wrong, and only upgrades its own workflow when the upgrade wins on tasks it has never seen.</p>" +
    '<div class="hero-actions"><button class="primary" type="button" data-action="new">' + uiIcon("plus") + ' start a study</button>' +
    '<a class="secondary" href="#memory">browse memory ' + uiIcon("arrow-right") + '</a></div></section>' +
    '<section class="metrics" aria-label="Scientist record">' +
    metric("studies", String(counts.studies), counts.completed + " completed · " + counts.failed + " failed") +
    metric("memory", String(counts.findings), counts.verified_findings + " verified on held-out data") +
    metric("workflow", "v" + (Object.keys(versions).indexOf(active) + 1), promoted.length + " upgrade" + (promoted.length === 1 ? "" : "s") + " passed the gate") +
    metric("receipts", counts.completed ? Math.round(counts.replayed / counts.completed * 100) + "%" : "—", "of completed studies replayed exactly") + "</section>" +
    '<section class="block"><div class="block-head"><div><h2 class="section-title">the <em>loop</em></h2><p class="section-sub">Every study goes around once. The scientist that comes out the other side is a little better than the one that went in.</p></div></div>' +
    '<ol class="loop">' + loop.map(([title, text]) => "<li><b>" + title + "</b>" + escapeHTML(text) + "</li>").join("") + "</ol></section>" +
    '<section class="block"><div class="block-head"><div><h2 class="section-title">the <em>glow up</em> so far</h2><p class="section-sub">Held-out accuracy of each digits study in run order. Failed runs sit on the floor.</p></div></div>' +
    '<div class="panel panel-body">' + learningCurve(studies) + "</div></section>" +
    '<section class="block"><div class="block-head"><div><h2 class="section-title">how it <em>evolved</em></h2><p class="section-sub">Workflow versions. A challenger is promoted only with at least 1 pp mean gain, no task worse by more than 1 pp, and exact replay.</p></div></div>' +
    '<div class="versions">' + versionCards + "</div>" + (rejected.length ? '<p class="section-sub">' + rejected.length + " challenger(s) were rejected by the gate.</p>" : "") + "</section>" +
    '<section class="block"><div class="block-head"><div><h2 class="section-title">fresh in <em>memory</em></h2></div><a class="secondary" href="#memory">all memory ' + uiIcon("arrow-right") + '</a></div>' +
    (latest.length ? '<div class="memory-grid">' + latest.slice(0, 6).map(findingCard).join("") + "</div>" :
      '<div class="panel panel-body"><p>Nothing yet. Memory fills up as studies verify.</p></div>') + "</section>";
}

function memoryPage() {
  if (!memoryData) return '<p class="loading">Opening the memory…</p>';
  const types = ["all", "result", "negative", "null", "protocol", "method"];
  const shown = memoryData.filter(entry => memoryFilter === "all" || entry.type === memoryFilter);
  const names = {all: "everything", result: "wins", negative: "flops", null: "honest nulls", protocol: "plan changes", method: "signals"};
  return '<header class="intro"><h1>the <em>memory</em></h1><p>What the scientist has learned, one claim per card. ' +
    "A finding only gets in if its study completed and its predictions replayed exactly. Repeats from later studies count as replications. " +
    "Each card links to the evidence file and checks its hash against the study manifest.</p></header>" +
    '<div class="block-head"><div class="filters-row" role="group" aria-label="Filter memory">' + types.map(type =>
      '<button type="button" data-filter="' + type + '" aria-pressed="' + (memoryFilter === type) + '">' + names[type] + " (" +
      (type === "all" ? memoryData.length : memoryData.filter(entry => entry.type === type).length) + ")</button>").join("") + "</div></div>" +
    (shown.length ? '<div class="memory-grid">' + shown.map(findingCard).join("") + "</div>" :
      '<div class="panel panel-body"><p>No memories of this kind yet.</p></div>');
}

function citationText(record) {
  const names = record.authors.map(author => author.name).join(", ");
  const year = record.prepared.slice(0, 4);
  return names + " (" + year + "). " + project.title + " [Data set]. " +
    (record.zenodo ? "Zenodo. " : "") + (record.doi ? "https://doi.org/" + record.doi : "DOI pending: create a Zenodo deposit and publish it.");
}

function publishView() {
  const info = publications[project.id];
  if (info === undefined) loadPublication(project.id);
  if (!info) return '<p class="loading">Checking whether this study can be published…</p>';
  const intro = '<header class="intro"><h1>publish <em>it</em></h1><p>Turn a verified study into a citable package: a manuscript draft, ' +
    "a CITATION.cff file, and the full evidence bundle. hippo drafts it. Human authors check it and decide to publish.</p></header>";
  if (info.reason) {
    return intro + '<section class="panel"><div class="panel-head"><h2>not ready to publish</h2>' + badge("rejected") +
      '</div><div class="panel-body"><p>' + escapeHTML(info.reason) + "</p><p>Only completed studies whose predictions replayed exactly can be packaged. This keeps unverified claims out of the record.</p></div></section>";
  }
  const record = info.record;
  const zenodo = info.zenodo;
  const authorRows = authorsDraft.map((author, index) => '<div class="author-row">' +
    '<label>name<input data-author="' + index + '" data-field="name" value="' + escapeHTML(author.name) + '" maxlength="120" placeholder="Full name"></label>' +
    '<label>affiliation<input data-author="' + index + '" data-field="affiliation" value="' + escapeHTML(author.affiliation) + '" maxlength="200" placeholder="Optional"></label>' +
    '<label>ORCID<input data-author="' + index + '" data-field="orcid" value="' + escapeHTML(author.orcid) + '" placeholder="0000-0000-0000-0000"></label>' +
    '<button class="secondary" type="button" data-remove-author="' + index + '"' + (authorsDraft.length === 1 ? " disabled" : "") + ' aria-label="Remove author">' + uiIcon("x") + '</button></div>').join("");
  const form = '<section class="panel"><div class="panel-head"><div><h2>1 · who\'s responsible</h2><p>Authors must be people. hippo is credited in the methods, not as an author.</p></div></div>' +
    '<form class="panel-body" id="publish-form">' + authorRows +
    '<button class="secondary" type="button" data-add-author>' + uiIcon("plus") + ' add author</button>' +
    '<label class="field" style="margin-top:14px">license<select id="publish-license">' +
    [["cc-by-4.0", "CC BY 4.0 · reuse with credit"], ["cc0-1.0", "CC0 · public domain"], ["mit", "MIT · for code-heavy packages"]].map(([value, name]) =>
      '<option value="' + value + '"' + (licenseDraft === value ? " selected" : "") + ">" + name + "</option>").join("") + "</select></label>" +
    '<p class="form-error" id="publish-error" role="alert" hidden></p>' +
    '<div class="dialog-actions" style="justify-content:start"><button class="primary" type="button" data-action="prepare-publication"' + (publishBusy ? " disabled" : "") + ">" +
    (record ? "rebuild package" : "prepare citable package") + "</button></div></form></section>";
  const files = record ? '<section class="panel"><div class="panel-head"><div><h2>2 · your package</h2><p>Prepared ' +
    escapeHTML(new Date(record.prepared).toLocaleString()) + " · manifest " + escapeHTML(record.manifest_sha256.slice(0, 12)) + "…</p></div>" +
    (record.doi ? '<span class="doi">' + escapeHTML(record.doi) + "</span>" : "") + '</div><div class="panel-body"><ul class="evidence-list">' +
    [["publication/paper.md", "paper.md", "Manuscript draft with methods, results, negative results and limitations"],
      ["publication/CITATION.cff", "CITATION.cff", "Machine-readable citation (GitHub, Zenodo and Zotero read it)"],
      ["publication/zenodo.json", "zenodo.json", "Deposit metadata"],
      ["publication.zip", "publication.zip", "Everything above plus the full evidence bundle"]].map(([path, name, text]) =>
      '<li><a href="' + artifact(path) + '" target="_blank" rel="noopener">' + name + " " + uiIcon("arrow-up-right") + "</a><p>" + text + "</p></li>").join("") +
    '</ul><p style="margin-top:14px"><strong>cite as</strong></p><div class="cite-box">' + escapeHTML(citationText(record)) + "</div></div></section>" : "";
  const draft = record?.zenodo;
  const zenodoPanel = record ? '<section class="panel"><div class="panel-head"><div><h2>3 · get a DOI</h2><p>Zenodo (run by CERN) gives research a permanent DOI that others can cite.</p></div>' +
    (draft ? badge("draft") : "") + '</div><div class="panel-body">' +
    (draft ? "<p>Draft deposit created on <strong>" + escapeHTML(draft.server.replace("https://", "")) + "</strong> with reserved DOI <span class=\"doi\">" +
      escapeHTML(draft.doi || "pending") + '</span>.</p><p>Nothing is public yet. Open the draft, check the files and metadata, and press <strong>Publish</strong> on Zenodo. That is when the DOI goes live.</p>' +
      '<div class="split-line"><a class="primary" href="' + escapeHTML(draft.draft_url) + '" target="_blank" rel="noopener">review on Zenodo ' + uiIcon("arrow-up-right") + '</a></div>' :
      (info.patient_data || (project.kind || "digits") !== "digits") ? "<p>Download this evidence package for author review. It can contain individual predictions.</p>" :
      zenodo.configured ? "<p>hippo will create an <strong>unpublished draft</strong> on <strong>" + escapeHTML(zenodo.server.replace("https://", "")) +
        "</strong>" + (zenodo.server.includes("sandbox") ? " (the test server; DOIs there are not real)" : "") + ", reserve a DOI, write it into CITATION.cff and upload the package. You publish it yourself on Zenodo.</p>" +
        '<div class="split-line"><button class="primary" type="button" data-action="zenodo"' + (publishBusy ? " disabled" : "") + ">create Zenodo draft</button></div>" :
        "<p>To connect Zenodo, configure a Zenodo credential with the <code>deposit:write</code> scope on the server and restart hippo.</p>" +
        '<p>Drafts go to the Zenodo sandbox by default. Add <code>ZENODO_URL=https://zenodo.org</code> for real DOIs.</p>') +
    "</div></section>" : "";
  const platforms = '<section class="panel"><div class="panel-head"><div><h2>where else it can go</h2><p>The package works on each of these. Uploads there are done by you.</p></div></div><div class="panel-body platforms">' +
    [[uiIcon("bookmark"), "Zenodo", "Permanent DOI, versioning, citation counts. Connected above."],
      [uiIcon("flask-conical"), "OSF", "Upload publication.zip to an OSF project. Good for preregistration and lab-wide sharing."],
      [uiIcon("file-text"), "arXiv", "Turn paper.md into a PDF or LaTeX and submit. First-time authors need an endorsement."],
      [uiIcon("database"), "Hugging Face Hub", "Share the evidence bundle as a dataset with a card, so others can load and rerun it."],
      [uiIcon("hospital"), "PhysioNet", "For derived clinical data. Must follow the original dataset's data use agreement."]].map(([icon, name, text]) =>
      '<div class="platform"><span class="ic" aria-hidden="true">' + icon + "</span><b>" + name + "</b><span>" + text + "</span></div>").join("") + "</div></section>";
  return intro + '<div class="publish-grid"><div>' + form + files + zenodoPanel + "</div><div>" + platforms + "</div></div>";
}

async function loadPublication(id) {
  publications[id] = null;
  try {
    publications[id] = await api("/api/projects/" + id + "/publication");
    const record = publications[id].record;
    if (record && authorsDraft.every(author => !author.name)) {
      authorsDraft = record.authors.map(author => ({name: author.name, affiliation: author.affiliation || "", orcid: author.orcid || ""}));
      licenseDraft = record.license;
    }
  } catch (error) { publications[id] = {reason: error.message}; }
  render(true);
}

function publishError(message) {
  const box = document.querySelector("#publish-error");
  if (box) { box.hidden = !message; box.textContent = message; } else noticeText(message);
}

function setupTree(animate = false) {
  const svg = document.querySelector("#tree");
  if (!svg) return;
  const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const rows = project.trials.filter(row => row.accuracy != null);
  if (!rows.length) {
    svg.setAttribute("viewBox", "0 0 760 80");
    svg.innerHTML = '<text x="380" y="45" text-anchor="middle" class="col">the tree grows as experiments finish</text>';
    return;
  }
  const byId = Object.fromEntries(rows.map(row => [row.id, {...row, kids: []}]));
  const root = byId.baseline || Object.values(byId)[0];
  Object.values(byId).forEach(node => { if (node !== root) (byId[node.parent] || root).kids.push(node); });
  const base = root.accuracy;
  const winnerId = project.verification?.winner || getSummary().best?.id;
  const path = new Set();
  for (let node = byId[winnerId]; node; node = node === root ? null : byId[node.parent] || root) path.add(node.id);
  let leaves = 0, depth = 0;
  (function lay(node, level) {
    node.depth = level; depth = Math.max(depth, level);
    if (!node.kids.length) node.row = leaves++;
    else { node.kids.forEach(kid => lay(kid, level + 1)); node.row = node.kids.reduce((sum, kid) => sum + kid.row, 0) / node.kids.length; }
  })(root, 0);
  const colW = 200, left = 22, top = 34, rowH = 32, W = left + Math.max(depth, 3) * colW + 190, H = top + leaves * rowH;
  const NS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs, parent, text) => { const node = document.createElementNS(NS, tag); for (const key in attrs) node.setAttribute(key, attrs[key]); if (text != null) node.textContent = text; parent.appendChild(node); return node; };
  svg.innerHTML = "";
  svg.setAttribute("viewBox", "0 0 " + W + " " + H);
  for (let level = 0; level <= depth; level++) el("text", {x: left + level * colW - 8, y: 12, class: "col"}, svg, level ? "gen " + level : "og");
  const edges = el("g", {}, svg), nodes = el("g", {}, svg), sequence = [];
  const P = node => [left + node.depth * colW, top + node.row * rowH];
  Object.values(byId).forEach(node => {
    const [x, y] = P(node);
    let edge = null;
    if (node !== root) {
      const [px, py] = P(byId[node.parent] || root), mx = (px + x) / 2;
      edge = el("path", {d: "M" + px + "," + py + " C" + mx + "," + py + " " + mx + "," + y + " " + x + "," + y, class: "edge" + (path.has(node.id) ? " best" : "")}, edges);
    }
    const group = el("g", {class: "node" + (node.accuracy < base ? " flop" : ""), "data-tree-trial": node.id, tabindex: 0, role: "button",
      "aria-label": node.name + " " + fmtScore(node.accuracy)}, nodes);
    const fill = node.id === winnerId ? css("--sun") : path.has(node.id) ? css("--pink") : node.accuracy < base ? css("--flop") :
      node.accuracy > base + 0.05 ? css("--lime") : css("--lilac");
    if (node.id === winnerId) {
      const star = Array.from({length: 16}, (_, i) => { const r = i % 2 ? 7 : 15, a = i * Math.PI / 8 - Math.PI / 2; return (x + r * Math.cos(a)) + "," + (y + r * Math.sin(a)); }).join(" ");
      el("polygon", {points: star, fill, stroke: "#141414", "stroke-width": 2}, group);
    } else el("circle", {cx: x, cy: y, r: 8, fill, stroke: "#141414", "stroke-width": 2}, group);
    const aiName = String(node.intervention || "").startsWith("feature:") ?
      "+ " + ((project.ai_features || []).find(item => "feature:" + item.id === node.intervention)?.name || "AI feature") : null;
    const shortName = aiName || (isResearch() ? ({flags: "+ missing flags", log: "+ log transform", drop_sparse: "− sparse columns", "l2:0.1": "weaker λ 0.1",
      "l2:10": "stronger λ 10", "model:knn15": "kNN k=15", "model:knn5": "kNN k=5", "model:ridge": "ridge", "model:centroid": "centroid"})[node.intervention] : null);
    el("text", {x: x + 18, y: y - 1}, group, (node === root ? "baseline" : shortName || node.name.replace("Nearest centroid", "centroid")) + (node.id === winnerId ? " (winner)" : ""));
    const delta = (node.accuracy - base) * 100;
    el("text", {x: x + 18, y: y + 12, class: "acc"}, group, fmtScore(node.accuracy) + (node === root ? "" : "  " +
      (isResearch() ? fmtGain(node.accuracy - base) : (delta >= 0 ? "+" : "−") + Math.abs(delta).toFixed(1))));
    el("title", {}, group, node.name);
    sequence.push({node, group, edge});
  });
  if (animate) {
    sequence.sort((a, b) => a.node.id.localeCompare(b.node.id, undefined, {numeric: true}));
    sequence.forEach(({group, edge}) => { group.classList.add("hidden"); edge?.classList.add("hidden"); });
    sequence.forEach(({group, edge}, index) => setTimeout(() => { group.classList.remove("hidden"); edge?.classList.remove("hidden"); }, 150 + index * 180));
  }
}

async function loadLab(force = false) {
  const signature = JSON.stringify(projects.map(item => [item.id, item.status, item.verification?.status]));
  if (!force && signature === labSignature) return;
  labSignature = signature;
  try {
    [scientistData, memoryData] = await Promise.all([api("/api/scientist"), api("/api/memory")]);
    recall = {};
    render();
  } catch (error) { noticeText(error.message); }
}

function render(force = false) {
  const [page, trial, availability] = location.hash.slice(1).split("/");
  currentPage = Object.hasOwn(views, page) ? page : page ? "overview" : "home";
  syncStudyURL();
  const shelfState = [currentPage, lifecycleProjects,
    projects.map(item => [item.id, item.status, item.job_active, item.verification?.status, item.review?.verdict, (item.trials || []).length])];
  const signature = ["research", "tour", "privacy", "data-flow"].includes(currentPage) ? location.hash :
    currentPage === "home" ? JSON.stringify(shelfState) :
    currentPage === "library" ? JSON.stringify([currentPage, lifecycleProjects, savedReviews]) :
    JSON.stringify([project, registry?.active, currentPage, trial, availability, sortOrder, icuStep, scientistData, memoryData,
      memoryFilter, project && recall[project.id], project && publications[project.id], publishBusy]);
  if (!force && signature === lastView) return;
  lastView = signature;
  document.querySelectorAll("nav a[data-page]").forEach(anchor => {
    if (anchor.dataset.page === currentPage || (currentPage === "research" && anchor.dataset.page === "home") ||
        (currentPage === "review" && anchor.dataset.page === "library")) anchor.setAttribute("aria-current", "page");
    else anchor.removeAttribute("aria-current");
  });
  document.querySelector(".studybar").hidden = ["home","library","methods","review","research","tour","privacy","data-flow"].includes(currentPage);
  document.querySelector(".studybar").classList.toggle("muted-bar", ["scientist", "memory"].includes(currentPage));
  if (currentPage === "home") { content.innerHTML = homeView(); return; }
  if (currentPage === "library") {
    content.innerHTML = libraryView();
    loadLibraryDatasets();
    return;
  }
  if (currentPage === "research") { openLifecycle(trial, availability); return; }
  if (currentPage === "tour") { openDemoTour(); return; }
  if (currentPage === "data-flow") { openDataFlow(trial); return; }
  if (currentPage === "privacy") { openPrivacy(trial); return; }
  if (currentPage === "review") { openReviewResults(trial); return; }
  if (currentPage === "methods") { renderMethods(trial, availability); return; }
  if (currentPage === "scientist" || currentPage === "memory") {
    content.innerHTML = currentPage === "scientist" ? scientistView() : memoryPage();
    loadLab();
    return;
  }
  if (!project) {
    content.innerHTML = '<section class="panel empty"><h1>Research workspace</h1>' +
      '<p>Start a handwritten-digit experiment to track validation, verify a candidate, and compare research workflows.</p>' +
      '<button type="button" class="primary" data-action="new">Start a project ' + uiIcon("arrow-up-right") + '</button></section>';
    return;
  }
  if (currentPage === "publish") { content.innerHTML = publishView(); return; }
  if (project.kind === "multisite") { content.innerHTML = replicationView(currentPage, trial); return; }
  const guide = studyGuide();
  if (project.kind === "icu") {
    content.innerHTML = guide + icuView(currentPage, trial);
    return;
  }
  if (project.kind === "icu-memory") {
    content.innerHTML = guide + memoryView(currentPage, trial);
    return;
  }
  const oldLog = content.querySelector(".timeline-log");
  const atEnd = oldLog && oldLog.scrollHeight - oldLog.scrollTop - oldLog.clientHeight < 20;
  content.innerHTML = currentPage === "overview" ? overview(guide) :
    guide + (currentPage === "evidence" && trial ? trialEvidence(trial) : {timeline, experiments, workflow, evidence}[currentPage]());
  const log = content.querySelector(".timeline-log");
  if (oldLog && log) log.scrollTop = atEnd ? log.scrollHeight : oldLog.scrollTop;
  if (currentPage === "overview") {
    setupTree();
    if (trial === "external") document.querySelector("#external-validation")?.scrollIntoView({block:"center"});
  }
}

function showTrial(id) {
  const row = project.trials.find(trial => trial.id === id);
  if (!row) return;
  const source = project.research_protocol?.evidence[row.source];
  const facts = {
    "Parent": row.parent || "Baseline",
    "Change": label(row.intervention),
    "Mean accuracy": fmtScore(row.accuracy),
    "Seed scores": row.seed_scores?.map(formatPercent).join(" · ") || "—",
    "Fit CPU seconds": row.fit_cpu_seconds?.toFixed(4) || "—",
    "Worker seconds": row.seconds?.toFixed(3) || "—",
  };
  document.querySelector("#detail-content").innerHTML =
    '<div class="dialog-head"><h2 id="detail-heading">' + escapeHTML(row.name) +
    '</h2><button class="close" type="button" data-close="detail-dialog" aria-label="Close">' + uiIcon("x") + '</button></div>' +
    '<p class="detail-copy">' + escapeHTML(row.hypothesis) + "</p>" +
    (row.rationale && row.rationale !== row.hypothesis ? '<p class="detail-copy">' + escapeHTML(row.rationale) + "</p>" : "") +
    (row.error ? '<p class="detail-copy negative">' + escapeHTML(row.error) + "</p>" : "") +
    '<dl class="detail-data">' + Object.entries(facts).map(([key, value]) =>
      "<dt>" + escapeHTML(key) + "</dt><dd>" + escapeHTML(value) + "</dd>").join("") + "</dl>" +
    '<div class="split-line">' +
    (row.artifact ? '<a class="primary" data-trial-evidence href="' + trialEvidenceLink(row.id) + '">Read evidence ' + uiIcon("arrow-right") + '</a>' : "") +
    (source ? '<a class="secondary" href="' + escapeHTML(source.url) + '" target="_blank" rel="noopener">Open cited source ' + uiIcon("arrow-up-right") + '</a>' : "") +
    "</div>";
  detailDialog.showModal();
}

function select(id) {
  if (id !== selected) icuStep = null;
  selected = id;
  project = projects.find(item => item.id === id) || null;
  if (selected) localStorage.setItem("evolab-project", selected);
  if (projectsSelect.value !== selected) projectsSelect.value = selected || "";
}

function projectURL(url, page, id) {
  const next = new URL(url);
  if (["home", "research", "library", "methods", "review", "tour", "privacy", "data-flow"].includes(page)) next.searchParams.delete("project");
  else if (id) next.searchParams.set("project", id);
  return next;
}

function syncStudyURL() {
  const next = projectURL(location.href, currentPage, selected);
  if (next.href !== location.href) history.replaceState(history.state, "", next);
}

async function refresh() {
  if (polling || deletingAccount) return;
  polling = true;
  try {
    const [updated, workflows, reviews, researchProjects] = await Promise.all([api("/api/projects"), api("/api/workflows"), api("/api/research/review-plans"), api("/api/research-projects")]);
    savedReviews = reviews;
    lifecycleProjects = researchProjects;
    const options = updated.map(item => "<option value=\"" + escapeHTML(item.id) + "\">" +
      escapeHTML(item.title) + " · " + item.id.slice(0, 6) + "</option>").join("");
    if (projectsSelect.dataset.options !== options) {
      projectsSelect.dataset.options = options;
      projectsSelect.innerHTML = options || "<option value=''>No projects yet</option>";
    }
    projects = updated;
    registry = workflows;
    select(updated.some(item => item.id === selected) ? selected : updated[0]?.id);
    render();
    if (["scientist", "memory"].includes(currentPage)) loadLab();
    if (noticeFromRefresh) noticeText("", {background:true});
  } catch (error) {
    noticeText(error.message, {background:true});
  } finally {
    polling = false;
  }
}

function openNew() {
  document.querySelector("#form-error").hidden = true;
  projectDialog.showModal();
}

function studyMessage(message) {
  studyError.hidden = !message;
  studyError.textContent = message;
}

function directUploadsAllowed() {
  return document.documentElement.dataset.directUploads === "allowed";
}

function renderIntake() {
  const kind = studyForm.elements.study.value;
  const isIcu = kind !== "digits";
  const needsMemory = kind === "icu-memory";
  const dataset = datasets[kind];
  const sources = projects.filter(item => item.kind === "icu" && item.status === "completed" && item.verification?.replayed);
  document.querySelector("#dataset-intake").hidden = !isIcu;
  document.querySelector("#memory-source-field").hidden = !needsMemory;
  document.querySelector("#dataset-source").href = dataset?.source || "#";
  document.querySelector("#dataset-source").hidden = !dataset;
  document.querySelector("#study-question").textContent = needsMemory ?
    "Compare two experiment plans on fresh ICU records. Attach the two PhysioNet 2019 patient archives." :
    "Check the ventilation question against the open eICU demo and run an exploratory pilot.";
  document.querySelector("#dataset-status").textContent = attaching ? "Attaching files…" :
    dataset?.ready ? "All required files are attached. hippo checks the inputs when the study starts." :
      !directUploadsAllowed() ? "Personal file uploads are closed in this pilot. Choose the bundled digits study to practise." :
        dataset ? "Choose the missing files shown below." : "Checking this workspace for attachments…";
  document.querySelector("#dataset-checklist").innerHTML = Object.entries(dataset?.files || {}).map(([file, size]) =>
    "<li><span>" + escapeHTML(file) + '</span><strong class="' + (size ? "positive" : "") + '">' +
    (size ? "Attached" : "Needed") + "</strong></li>").join("");
  const memory = studyForm.elements.memory_project;
  const selectedMemory = memory.value;
  memory.innerHTML = sources.map(item => '<option value="' + escapeHTML(item.id) + '">' + escapeHTML(item.title) +
    " · " + item.id.slice(0, 6) + "</option>").join("") || '<option value="">No verified prior ICU study</option>';
  if (sources.some(item => item.id === selectedMemory)) memory.value = selectedMemory;
  document.querySelector("#study-budget").textContent = needsMemory ?
    "Five trials and 120 active seconds per arm. Shared baseline, Docker worker, and exact replay checks." :
    kind === "eicu" ? "Five candidate experiments in Docker, with a fixed holdout and replay." : "";
  studySubmit.textContent = needsMemory ? "Run the comparison" : isIcu ? "Run the ICU pilot" : "Next: set up digits";
  studySubmit.disabled = attaching || (isIcu && (!dataset?.ready || (needsMemory && !sources.length)));
  datasetPicker.disabled = !directUploadsAllowed() || attaching || !dataset;
  studyForm.querySelectorAll('input[name="study"]').forEach(input => { input.disabled = attaching; });
  studyForm.querySelectorAll("[data-last]").forEach(node => {
    const runs = projects.filter(item => (item.kind || "digits") === node.dataset.last);
    const last = runs[0];
    node.textContent = last ? "You've run this " + runs.length + " time" + (runs.length === 1 ? "" : "s") + ". Last: " +
      new Date(last.created).toLocaleDateString() + " · " + label(last.verification?.status || last.status).toLowerCase() : "Not run yet.";
  });
}

async function openStudy() {
  studyMessage("");
  studyDialog.showModal();
  renderIntake();
  try {
    datasets = await api("/api/datasets");
    renderIntake();
  } catch (error) { studyMessage(error.message); }
}

studyForm.addEventListener("change", event => { if (event.target.name === "study") { studyMessage(""); renderIntake(); } });
datasetPicker.addEventListener("change", async () => {
  if (!directUploadsAllowed()) return;
  const kind = studyForm.elements.study.value;
  const files = [...datasetPicker.files];
  datasetPicker.value = "";
  if (!files.length || !datasets[kind]) return;
  studyMessage("");
  attaching = true;
  renderIntake();
  try {
    const unknown = files.filter(file => !Object.hasOwn(datasets[kind].files, file.name));
    for (const file of files.filter(file => Object.hasOwn(datasets[kind].files, file.name))) {
      const response = await fetchApi("/api/datasets/" + kind + "/" + encodeURIComponent(file.name), {
        method: "POST", headers: {"Content-Type": "application/octet-stream"}, body: file,
      });
      datasets[kind] = await readApiResponse(response, "The attachment failed.");
    }
    if (unknown.length) studyMessage("Files outside this study's checklist were skipped.");
  } catch (error) { studyMessage(error.message); }
  finally { attaching = false; renderIntake(); }
});

studyForm.addEventListener("submit", async event => {
  event.preventDefault();
  const kind = studyForm.elements.study.value;
  if (kind === "digits") {
    studyDialog.close();
    openNew();
    return;
  }
  studySubmit.disabled = true;
  studyMessage("");
  try {
    const state = await api("/api/projects", {study: kind, memory_project: studyForm.elements.memory_project.value});
    projects.unshift(state);
    select(state.id);
    studyDialog.close();
    location.hash = "timeline";
    render(true);
    await refresh();
  } catch (error) { studyMessage(error.message); }
  finally { renderIntake(); }
});

form.elements.executor.addEventListener("change", () => {
  const option = form.elements.generate_code;
  option.disabled = form.elements.executor.value !== "docker";
  if (option.disabled) option.checked = false;
});

projectsSelect.addEventListener("change", () => {
  select(projectsSelect.value);
  if (["scientist", "memory"].includes(currentPage)) location.hash = "overview";
  render();
});
document.addEventListener("input", event => {
  const field = event.target.dataset?.field;
  if (field && event.target.dataset.author != null) authorsDraft[Number(event.target.dataset.author)][field] = event.target.value;
});
document.addEventListener("change", event => {
  if (event.target.id === "publish-license") licenseDraft = event.target.value;
});
content.addEventListener("toggle", event => {
  if (event.target.id === "home-archive") archiveOpen = event.target.open;
  if (event.target.id === "home-nerd") archiveNerdOpen = event.target.open;
}, true);
content.addEventListener("click", event => {
  const node = event.target.closest("[data-tree-trial]");
  if (node) showTrial(node.dataset.treeTrial);
});
content.addEventListener("keydown", event => {
  const node = event.target.closest?.("[data-tree-trial]");
  if (node && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); showTrial(node.dataset.treeTrial); }
});
window.addEventListener("hashchange", () => render());
document.addEventListener("change", event => {
  if (event.target.id === "sort-trials") {
    sortOrder = event.target.value;
    render();
    document.querySelector("#sort-trials")?.focus();
  }
});

document.addEventListener("click", async event => {
  if (event.target.closest("[data-trial-evidence]") && detailDialog.open) detailDialog.close();
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.icuStep && project?.kind === "icu") {
    icuStep = Number(button.dataset.icuStep);
    render();
    content.querySelector('.icu-steps [aria-current="step"]')?.focus();
  }
  if (button.dataset.close) document.getElementById(button.dataset.close).close();
  if (button.dataset.action === "new") openLifecycleIntake();
  if (button.dataset.action === "study-example") openStudy();
  if (button.dataset.action === "library-retry") loadLibraryDatasets();
  if (button.dataset.action === "archived-dataset") openResearch();
  if (button.dataset.action === "replicate") await openReplication();
  if (button.dataset.trial) showTrial(button.dataset.trial);
  if (button.dataset.project) {
    select(button.dataset.project);
    if (["home", "scientist", "memory"].includes(currentPage)) location.hash = "overview";
    render();
  }
  if (button.dataset.filter) { memoryFilter = button.dataset.filter; render(); }
  if (button.dataset.openFolder) { openFolder(button, button.dataset.openFolder); return; }
  if (button.dataset.action === "dismiss-intro") {
    try { localStorage.setItem("evolab-intro-dismissed", "1"); } catch (error) { /* keep showing it */ }
    render(true);
  }
  if (button.dataset.action === "replay-tree") {
    document.querySelector("#tree")?.scrollIntoView({behavior: "smooth", block: "center"});
    setTimeout(() => setupTree(true), 300);
  }
  if (button.hasAttribute("data-add-author") && authorsDraft.length < 20) {
    authorsDraft.push({name: "", affiliation: "", orcid: ""});
    render(true);
  }
  if (button.dataset.removeAuthor) { authorsDraft.splice(Number(button.dataset.removeAuthor), 1); render(true); }
  if (button.dataset.action === "prepare-publication" || button.dataset.action === "zenodo") {
    const id = project.id;
    publishBusy = true;
    render(true);
    try {
      if (button.dataset.action === "prepare-publication") {
        await api("/api/projects/" + id + "/publication", {
          authors: authorsDraft.filter(author => author.name.trim()).map(author => ({...author})), license: licenseDraft,
        });
      } else {
        await api("/api/projects/" + id + "/zenodo", {confirm_release: true});
      }
      publications[id] = undefined;
      publishBusy = false;
      await loadPublication(id);
    } catch (error) {
      publishBusy = false;
      render(true);
      publishError(error.message);
    }
    return;
  }
  try {
    if (button.dataset.activate) {
      registry = await api("/api/workflows", {version: button.dataset.activate});
      noticeText("");
      render();
    }
    if (button.dataset.action === "resume") {
      await api("/api/projects/" + project.id + "/resume", {});
      await refresh();
    }
  } catch (error) { noticeText(error.message); }
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  const fields = new FormData(form);
  const submit = form.querySelector("button[type=submit]");
  const errorMessage = document.querySelector("#form-error");
  submit.disabled = true;
  errorMessage.hidden = true;
  try {
    const state = await api("/api/projects", {
      title: fields.get("title"),
      objective: fields.get("objective"),
      candidates: Number(fields.get("candidates")),
      seconds: Number(fields.get("seconds")),
      executor: fields.get("executor"),
      evolve: fields.has("evolve"),
      generate_code: fields.has("generate_code"),
      evoscientist: fields.has("generate_code") ? {} : null,
    });
    projects.unshift(state);
    select(state.id);
    projectDialog.close();
    location.hash = "timeline";
    render(true);
    await refresh();
  } catch (error) {
    errorMessage.textContent = error.message;
    errorMessage.hidden = false;
  } finally { submit.disabled = false; }
});

/* ---------- bring-your-own-data research ---------- */

const researchDialog = document.querySelector("#research-dialog");
const researchForm = document.querySelector("#research-form");
let researchProfile = null;
let researchPlan = null;
let basketSources = [];
let proposedMapping = null;
let mappingConfirmed = false;
let basketVersion = 0;
let planVersion = 0;
let pendingSources = 0;
let draftInFlight = null;

function asksForEvidence(question) {
  return /\bwhat (?:is|does) (?:the )?(?:(?:published|current|clinical|available|scientific) )*evidence\b|\b(?:is there|is there any) (?:clinical |published )?evidence\b|\b(?:systematic|literature|scoping) review\b|\breview (?:the )?(?:published )?(?:evidence|literature)\b|\bwhat (?:do|does) (?:the )?(?:studies|literature|papers|research) (?:say|show|report|suggest)\b/i.test(question.trim());
}

function requestReviewPlan() {
  return api("/api/research/review-plans", {question: researchForm.elements.question.value,
    research_project: datasetProjectId || undefined,
    datasets: basketSources.map(p => p.dataset)});
}

async function openQuestionReview() {
  const plan = await requestReviewPlan();
  researchDialog.close();
  location.hash = "review/" + plan.id;
}

function basketSpec() {
  if (basketSources.length < 2) return {};
  return {basket: {datasets: basketSources.map(p => p.dataset), confirmed: mappingConfirmed,
    mapping: proposedMapping?.mapping.map(({dataset, columns, labels}) => ({dataset, columns, labels: Object.fromEntries(Object.entries(labels).map(([k,v]) => [k, v.trim()]))})) || []}};
}

function resetMapping() {
  basketVersion++;
  proposedMapping = null;
  mappingConfirmed = false;
  invalidatePlan();
  renderMapping();
}

function renderBasket() {
  document.querySelector("#source-cards").innerHTML = basketSources.map((p, i) =>
    '<li class="data-card"><div><b>' +
    escapeHTML(p.source?.name || p.filename) + '</b><small>' + p.rows.toLocaleString() + ' rows · ' +
    (p.source ? 'open data · OpenML #' + p.source.id + ' · ' + escapeHTML(p.source.licence) : 'your data') + '</small></div><div class="data-actions">' +
    (i ? '<button type="button" class="quiet" data-develop="' + i + '">use for development</button>' : '') +
    '<button class="quiet" type="button" data-remove-source="' + i + '" aria-label="Remove ' + escapeHTML(p.filename) + '">remove</button></div></li>').join('');
}

function changeBasket(next) {
  const previous = researchProfile;
  basketSources = next;
  researchProfile = next[0] || null;
  renderBasket();
  if (researchProfile !== previous) {
    researchForm.elements.target.value = '';
    renderColumns();
    const choices = (researchProfile?.columns || []).filter(c => c.outcome_ok);
    const named = choices.filter(c => /^(?:class|label|outcome|target|classification)$/i.test(c.name));
    const target = researchProfile?.source?.default_target || (named.length === 1 ? named[0].name :
      choices.length === 1 ? choices[0].name : null);
    if (target && [...researchForm.elements.target.options].some(o => o.value === target)) {
      researchForm.elements.target.value = target;
      renderColumns();
    }
  }
  resetMapping();
  scheduleFit();
}

function addSource(profile) {
  if (basketSources.some(p => p.dataset === profile.dataset)) return false;
  changeBasket([...basketSources, profile]);
  return true;
}

function renderMapping() {
  const box = document.querySelector('#basket-mapping');
  box.hidden = basketSources.length < 2;
  if (box.hidden) { box.innerHTML = ''; return; }

  const heading = '<h4>match the sources</h4><p class="form-hint">Choose the same outcome in every source. Only shared predictors enter the study.</p>';
  if (!proposedMapping) {
    box.innerHTML = heading + '<button type="button" class="secondary" data-action="match" ' +
      (researchForm.elements.target.value ? '' : 'disabled') + '>review column matches</button>';
    return;
  }
  const spec = proposedMapping;
  const primary = Object.keys(spec.fields[0]);
  const common = primary.filter(k => k !== spec.target && spec.mapping.every(m => m.columns[k]));
  box.innerHTML = heading + '<p><b>Shared predictors</b> · ' + (common.map(escapeHTML).join(', ') || 'none yet') + '</p>' + spec.mapping.map((m, i) => {
    const fields = spec.fields[i], labels = fields[m.columns[spec.target]]?.labels || [];
    const used = new Set([...common, spec.target].map(k => m.columns[k]));
    const unused = Object.keys(fields).filter(k => !used.has(k));
    const warnings = [];
    for (const k of common) {
      const a = spec.fields[0][k], b = fields[m.columns[k]];
      if (a.kind === "numeric" && b.kind === "category") warnings.push(k + " maps to a nonnumeric column. Check the coding or omit it.");
      if (!a.range || !b.range) continue;
      const [lo, hi] = a.range, [low, high] = b.range, small = Math.min(hi-lo, high-low);
      if (high < lo || low > hi || (small > 0 && Math.max(hi-lo, high-low) > 5 * small))
        warnings.push(k + " and " + m.columns[k] + " have different ranges (middle 90%: " + a.range.map(v=>v.toPrecision(3)).join("–") +
          " vs " + b.range.map(v=>v.toPrecision(3)).join("–") + "). Check units. Values stay as supplied.");
    }
    const opts = (key, name) => '<option value="' + escapeHTML(key) + '"' + (m.columns[name] === key ? ' selected' : '') + '>' + escapeHTML(key) + '</option>';
    return '<details><summary>' + escapeHTML(spec.sources[i].name) + ' · ' +
      (labels.length ? escapeHTML(m.columns[spec.target]) + ' to ' + [...new Set(labels.map(v => m.labels[v]))].map(escapeHTML).join(', ') :
        'choose the same outcome or remove this source') + '</summary>' +
      (i ? '<div class="match-grid">' + primary.map(name =>
        '<label>' + escapeHTML(name) + (name === spec.target ? ' (outcome)' : '') +
        '<select data-map-source="' + i + '" data-map-column="' + escapeHTML(name) + '"><option value="">unmapped</option>' +
        Object.keys(fields).map(key => opts(key, name)).join('') + '</select></label>').join('') + '</div>' : '') +
      '<p><b>Outcome labels</b> · enter the shared meaning</p><div class="match-grid">' + labels.map(value =>
        '<label>' + escapeHTML(value) + '<input data-label-source="' + i + '" data-map-label="' + escapeHTML(value) + '" value="' +
        escapeHTML(m.labels[value] || '') + '"></label>').join('') + '</div>' +
      '<p class="form-hint">Unused source columns: ' + (unused.map(escapeHTML).join(', ') || 'none') + '.</p>' +
      (warnings.length ? '<ul>' + warnings.map(w => '<li>' + escapeHTML(w) + '</li>').join('') + '</ul>' : '') + '</details>';
  }).join('') + '<label class="checkbox"><input id="mapping-confirmed" type="checkbox"' + (mappingConfirmed ? ' checked' : '') +
    '> I confirm these column matches and outcome conversions.</label>';
}

async function proposeMapping(button, useAI = researchForm.elements.use_ai.checked) {
  if (!button || button.disabled) return;
  const version = basketVersion;
  button.disabled = true;
  button.textContent = 'matching columns…';
  researchError('');
  try {
    const spec = await api('/api/research/mapping', {datasets: basketSources.map(p => p.dataset),
      target: researchForm.elements.target.value, use_ai: useAI});
    if (version !== basketVersion) return;
    proposedMapping = spec;
    renderMapping();
    updateResearchButton();
  } catch (error) {
    if (version === basketVersion) { researchError(error.message); renderMapping(); }
  }
}

function basketPlanHTML(basket) {
  if (!basket) return '';
  return '<details class="basket-plan"><summary>External validation · confirmed mapping</summary>' +
    '<p>Develop on ' + escapeHTML(basket.sources[0].name) + '. Shared predictors before exclusions: ' +
    basket.common.map(escapeHTML).join(', ') + '.</p>' + basket.mapping.map((m,i) =>
    '<h4>' + escapeHTML(basket.sources[i].name) + '</h4><p>' +
    Object.entries(m.columns).map(([a,b]) => escapeHTML(a) + ' from ' + escapeHTML(b)).join(' · ') +
    '</p><p>Outcome: ' + Object.entries(m.labels).map(([a,b]) => escapeHTML(a) + ' to ' + escapeHTML(b)).join(' · ') +
    '</p><p>Unused source columns: ' + (m.unused.map(escapeHTML).join(', ') || 'none') + '.</p>' +
    m.warnings.map(w => '<p class="form-hint">' + escapeHTML(w) + '</p>').join('')).join('') + '</details>';
}

function externalPanel() {
  const basket = project.plan?.basket;
  if (!basket) return '';
  const results = project.verification?.external || [];
  const rows = basket.sources.slice(1).map(s => {
    const e = results.find(item => item.dataset === s.dataset);
    return '<tr><th scope="row">' + escapeHTML(s.name) + '</th><td data-label="Rows">' + (e?.rows ?? s.rows) + '</td>' +
      (e ? '<td data-label="Winner">' + fmtScore(e.candidate) + '</td><td data-label="Baseline">' + fmtScore(e.baseline) + '</td><td data-label="Gain">' + fmtGain(e.gain) +
        '</td><td data-label="Paired 95% interval">' + (e.interval?.map(fmtGain).join(' to ') || 'unavailable') + '</td><td data-label="Replay">' + (e.replayed ? uiIcon("check") + ' matched' : 'failed') +
        '</td>' : '<td colspan="5">sealed until the winner is locked</td>') + '</tr>';
  }).join('');
  return '<section class="panel block" id="external-validation"><div class="panel-head"><div><h2>external validation</h2><p>' +
    'The winner takes a surprise exam on each outside source. Both models train on ' +
    escapeHTML(basket.sources[0].name) + ' and are scored by ' + escapeHTML(project.plan.metric_name) +
    '.</p></div></div><div class="scroll" tabindex="0" aria-label="External validation results"><table class="ledger"><thead><tr>' +
    ['Source','Rows','Winner','Baseline','Gain','Paired 95% interval','Replay'].map(s => '<th>'+s+'</th>').join('') +
    '</tr></thead><tbody>' + rows + '</tbody></table></div></section>';
}


function isResearch() { return project?.kind === "research"; }
function fmtScore(value) { return isResearch() ? (value == null ? "—" : value.toFixed(3)) : formatPercent(value); }
function fmtGain(value) {
  return isResearch() ? (value == null ? "—" : (value >= 0 ? "+" : "−") + Math.abs(value).toFixed(3)) : formatPoints(value);
}

function researchError(message) {
  const box = document.querySelector("#research-error");
  box.hidden = !message;
  box.textContent = message || "";
}

let datasetProjectId = null;

async function openResearch(owner = null) {
  document.querySelector("#research-file").disabled = !directUploadsAllowed();
  if (owner?.id !== (datasetProjectId || undefined)) {
    researchForm.reset();
    changeBasket([]);
    document.querySelector("#data-suggestions").replaceChildren();
    document.querySelector("#research-file-status").textContent = "";
  }
  datasetProjectId = owner?.id || null;
  if (owner) researchForm.elements.question.value = owner.question;
  researchError("");
  researchDialog.showModal();
  updateResearchButton();
  api("/api/research/sources").then(rows => {
    document.querySelector("#saved-dataset").innerHTML = rows.map(r => '<option value="' + escapeHTML(r.dataset) + '">' +
      escapeHTML(r.name) + '</option>').join('');
  }).catch(error => researchError(error.message));
  const line = document.querySelector("#planner-status");
  const toggle = researchForm.elements.use_ai;
  line.textContent = "Checking AI availability…";
  try {
    const planner = await api("/api/research/planner");
    toggle.disabled = !planner.available;
    if (!planner.available) toggle.checked = false;
    line.textContent = planner.available ? "AI planning is available. Hippo suggests columns to drop, " +
      "orders the ideas, lists caveats, and then acts as the agent that picks each experiment. hippo's rules check everything it does." :
      "hippo will use the rule-based plan. " + planner.reason;
  } catch (error) { line.textContent = error.message; }
}

function invalidatePlan() {
  planVersion++;
  researchPlan = null;
  researchError("");
  document.querySelector("#review-result").replaceChildren();
  document.querySelector("#research-plan").innerHTML = "";
  updateResearchButton();
}

function updateResearchButton() {
  const fields = researchForm.elements;
  const review = asksForEvidence(fields.question.value);
  const drafting = draftInFlight === planVersion;
  const personal = researchForm.querySelector('input[name="personal"]:checked');

  document.querySelector("#basket-mapping").hidden = review || basketSources.length < 2 || Boolean(currentFit?.unusable);
  document.querySelector("#research-columns").hidden = review || !researchProfile || Boolean(currentFit?.unusable);
  document.querySelector("#research-people").hidden = !researchPlan;
  document.querySelector("#research-plan-step").hidden = !researchProfile && !review;
  document.querySelector("#budget-options").hidden = review;
  const start = document.querySelector("#research-start");
  start.hidden = !researchPlan;
  start.disabled = pendingSources > 0 || !researchPlan || researchPlan.feasibility.level === "blocked" || !personal;
  const guidance = draftGuidance();
  const draft = researchForm.querySelector('[data-action="draft-plan"]');
  draft.disabled = Boolean(guidance) || drafting;
  draft.textContent = drafting ? "Drafting your plan…" : researchPlan ? "Redraft the plan" : "Draft the plan";
  document.querySelector("#draft-guidance").textContent = guidance;
}

function draftGuidance() {
  const f = researchForm.elements;
  if (f.question.value.trim().length < 5) return "Write your research question above.";
  if (pendingSources) return "Finishing the data attachment…";
  if (asksForEvidence(f.question.value)) return "";
  if (!researchProfile) return "Attach a dataset to draft a prediction plan.";
  if (!currentFit) return "Checking which measurements the attached sources share.";
  if (currentFit?.unusable) return "The attached sources do not measure what this question needs. See the source check above.";
  if (!researchProfile.columns.some(c => c.outcome_ok)) return "This file needs an outcome column with 2 to 20 categories. Choose a different file.";
  if (!f.target.value) return "Choose the column that contains the outcome you want to predict.";
  if (!f.candidates.value || !f.candidates.validity.valid || !f.seconds.value || !f.seconds.validity.valid)
    return "In experiment settings, choose 1–20 ideas and 20–900 seconds.";
  if (basketSources.length > 1 && !proposedMapping) return "Review the column matches above so each dataset measures the same outcome.";
  if (proposedMapping) {
    const usable = new Set([...researchForm.querySelectorAll("[data-column]:checked:not(:disabled)")].map(c => c.dataset.column));
    const master = [...new Set(Object.values(proposedMapping.mapping[0].labels).map(v => v.trim()))].sort();
    for (const [i, mapping] of proposedMapping.mapping.entries()) {
      const name = proposedMapping.sources[i].name;
      const labels = Object.values(mapping.labels).map(v => v.trim());
      if (!labels.length || !mapping.columns[f.target.value]) return "Open " + name + " above and choose a matching outcome, or remove that source.";
      if (labels.includes("") || master.length < 2 || JSON.stringify([...new Set(labels)].sort()) !== JSON.stringify(master))
        return "Check the outcome meanings in " + name + ". Combine sources only if they measure the same event. You can remove a source above.";
    }
    if (![...usable].some(k => proposedMapping.mapping.every(m => m.columns[k])))
      return "Choose at least one shared measurement in the column matches, or remove the incompatible source.";
    if (!mappingConfirmed) return "Confirm the matches above after reviewing the columns and outcome meanings.";
  } else if (!researchForm.querySelector("[data-column]:checked:not(:disabled)")) {
    return "Select at least one measurement under “Choose which columns to learn from”.";
  }
  return "";
}

function renderColumns() {
  const box = document.querySelector("#research-columns");
  box.hidden = !researchProfile;
  if (!researchProfile) return;
  const target = researchForm.elements.target;
  const previous = target.value;
  const options = researchProfile.columns.filter(column => column.outcome_ok);
  target.innerHTML = '<option value="">choose…</option>' + options.map(column => '<option value="' + escapeHTML(column.name) + '">' +
    escapeHTML(column.name) + " (" + column.unique + " values)</option>").join("");
  if (options.some(column => column.name === previous)) target.value = previous;
  const reasons = {id: "ID, skipped", constant: "never changes, skipped", text: "free text, skipped"};
  document.querySelector("#research-column-list").innerHTML = researchProfile.columns.map(column => {
    const isTarget = column.name === target.value;
    const skipped = reasons[column.kind];
    return '<li><label class="checkbox"><input type="checkbox" data-column="' + escapeHTML(column.name) + '"' +
      (skipped || isTarget ? " disabled" : "") + (skipped || isTarget || column.excluded ? "" : " checked") + "> <b>" +
      escapeHTML(column.name) + '</b></label><span class="badge">' + escapeHTML(isTarget ? "outcome" : skipped || column.kind) +
      "</span><small>" + Math.round(column.missing * 100) + "% missing" + (column.example ? " · e.g. " + escapeHTML(column.example) : "") + "</small></li>";
  }).join("");
}

function excludedColumns() {
  return [...researchForm.querySelectorAll("[data-column]")].filter(box => !box.checked && !box.disabled).map(box => box.dataset.column);
}

function flaggedColumns(plan) {
  const seen = new Set();
  return [...(plan.timing_names || []).map(item => ({...item, source: "name check:"})),
    ...(plan.ai?.timing_risks || []).map(item => ({...item, source: "the AI thinks this may be recorded after the outcome."}))]
    .filter(item => !seen.has(item.column) && seen.add(item.column));
}

function planHTML(plan, compact = false) {
  const tone = {ok: "good", warning: "warn", blocked: "bad"}[plan.feasibility.level];
  const counts = Object.entries(plan.counts).map(([name, count]) => escapeHTML(name) + ": " + count).join(" · ");
  const ai = plan.ai || {};
  const status = column => plan.excluded.includes(column) ? " Excluded. " + uiIcon("check") : " <strong>Still included.</strong>";
  const leaks = plan.leakage.map(item => "<li><b>" + escapeHTML(item.column) + "</b> alone predicts the outcome almost perfectly (AUROC " +
    item.auroc.toFixed(2) + ")." + status(item.column) + "</li>").join("") +
    flaggedColumns(plan).filter(item => !plan.leakage.some(leak => leak.column === item.column)).map(item => "<li><b>" +
      escapeHTML(item.column) + "</b>: " + escapeHTML(item.source) + " " + escapeHTML(item.reason) + status(item.column) + "</li>").join("");
  const memoryNotes = plan.memory?.notes?.length ? '<div class="plan-memory"><h4>' + uiIcon("brain") + ' what earlier studies on this file found</h4><ul>' +
    plan.memory.notes.map(note => "<li>" + escapeHTML(note) + "</li>").join("") + "</ul><p class=\"form-hint\">These set the order of ideas below.</p></div>" : "";
  return '<div class="plan-view">' +
    (ai.used ? '<div class="plan-ai"><span class="badge good">Drafted by AI · check before relying</span><p><span class="guide-label">How Hippo read your question</span>' +
      escapeHTML(ai.summary) + "</p></div>" :
      ai.reason && !ai.reason.includes("turned off") ? '<p class="form-hint">' + escapeHTML(ai.reason) + "</p>" : "") +
    '<p class="plan-feasibility"><span class="badge ' + tone + '">' + {ok: "data can answer this", warning: "risky: small numbers", blocked: "can't answer this"}[plan.feasibility.level] +
    "</span> " + escapeHTML(plan.feasibility.message) + "</p>" +
    (leaks ? '<div class="plan-leak"><h4>' + uiIcon("triangle-alert") + ' possible leakage</h4><ul>' + leaks + "</ul><p class=\"form-hint\">Columns recorded after the outcome make a model look far better than it is.</p></div>" : "") +
    memoryNotes + basketPlanHTML(plan.basket) +
    '<dl class="plan-list">' +
    "<dt>question</dt><dd>" + escapeHTML(plan.question) + "</dd>" +
    "<dt>data</dt><dd>" + (plan.source ? escapeHTML(plan.source.name) + " from " + escapeHTML(plan.source.provider) + ' (<a href="' +
      escapeHTML(plan.source.url) + '" target="_blank" rel="noopener">#' + plan.source.id + " " + uiIcon("arrow-up-right") + "</a>) · licence: " + escapeHTML(plan.source.licence) :
      escapeHTML(plan.filename) + " (your workspace upload)") + " · " + plan.rows.toLocaleString() + " rows</dd>" +
    (plan.label_cleaning?.length ? "<dt>cleaned labels</dt><dd>" + plan.label_cleaning.map(item => "<code>" + escapeHTML(item.raw) + "</code> to <code>" +
      escapeHTML(item.now) + "</code> (" + item.rows + " rows)").join(", ") + "</dd>" : "") +
    "<dt>predicting</dt><dd><b>" + escapeHTML(plan.target) + "</b>" + (plan.positive ? " = " + escapeHTML(plan.positive) : "") + " (" + counts + ")</dd>" +
    "<dt>learning from</dt><dd>" + plan.features.columns.map(escapeHTML).join(", ") + "</dd>" +
    (plan.skipped.length || plan.excluded.length ? "<dt>left out</dt><dd>" + [...plan.excluded.map(name => escapeHTML(name) + " (you)"),
      ...plan.skipped.map(item => escapeHTML(item.column) + " (" + escapeHTML(item.reason) + ")")].join(", ") + "</dd>" : "") +
    "<dt>how it's split</dt><dd>" + plan.splits.train + " rows to learn from · " + plan.splits.validation + " practice rows to score ideas · <b>" +
    plan.splits.test + " sealed final-exam rows</b>, opened once</dd>" +
    "<dt>scored by</dt><dd>" + escapeHTML(plan.metric_name) + " " + tip(plan.metric_help) + "</dd>" +
    "<dt>starting point</dt><dd>" + escapeHTML(plan.baseline) + "</dd>" +
    "<dt>who picks experiments</dt><dd>" + (plan.search === "agent" ? uiIcon("bot") + " The AI agent, one at a time after reading each result. Guardrails check every move; " +
      "it can't open the final exam." + (plan.ai_code ? " It may also invent up to 3 new features by writing code; each one must pass the sandbox checks before it runs." : "") :
      uiIcon("ruler") + " hippo's rules, in the order below.") + "</dd>" +
    (compact ? "" : "<dt>ideas to try</dt><dd><ol class=\"plan-ideas\">" + plan.ideas.slice(0, plan.candidates).map(idea => "<li><b>" + escapeHTML(idea.name) +
      "</b> " + escapeHTML(idea.note || idea.why) + "</li>").join("") + "</ol></dd>") +
    (ai.caveats?.length ? "<dt>caveats</dt><dd><ul class=\"plan-ideas\">" + ai.caveats.map(item => "<li>" + escapeHTML(item) + "</li>").join("") + "</ul></dd>" : "") +
    "<dt>counts as success</dt><dd>" + escapeHTML(plan.success) + "</dd>" +
    "<dt>fingerprint</dt><dd><code>" + escapeHTML(plan.fingerprint.slice(0, 16)) + "…</code> locked when you approve</dd></dl>" +
    (ai.used ? "" : '<p class="form-hint">Planned by ' + escapeHTML(plan.planner) + '.</p>') + "</div>";
}

function agentNotebook() {
  const trace = project.agent;
  if (!trace) return "";
  const running = project.status === "running" || project.job_active;
  const verified = project.verification?.candidate != null;
  const names = {flags: "+ missing flags", log: "+ log transform", drop_sparse: "− sparse columns", "l2:0.1": "weaker λ 0.1",
    "l2:10": "stronger λ 10", "model:knn15": "kNN k=15", "model:knn5": "kNN k=5", "model:ridge": "ridge", "model:centroid": "centroid"};
  const steps = trace.steps.map(step => {
    const by = step.source === "agent" ? '<span class="badge good">' + uiIcon("bot") + ' agent</span>' :
      step.rejected ? '<span class="badge warn">' + uiIcon("shield-check") + ' rule check</span>' : '<span class="badge">' + uiIcon("ruler") + ' rules</span>';
    const thought = step.thought ? '<p class="nb-thought">' + uiIcon("message-square") + ' ' + escapeHTML(step.thought) + "</p>" : "";
    const rejected = step.rejected ? '<p class="nb-reject">' + uiIcon("shield-check") + ' Rejected the agent\'s move: ' + escapeHTML(step.rejected) + "</p>" : "";
    const feature = step.feature ? '<details class="nb-code"' + (step.feature.accepted ? "" : " open") + '><summary>' + uiIcon("pen-line") + ' wrote a feature: <b>' +
      escapeHTML(step.feature.name) + "</b> — " + escapeHTML(step.feature.idea) + "</summary><pre><code>" + escapeHTML(step.feature.code) + "</code></pre>" +
      '<p class="nb-checks">' + (step.feature.checks || []).map(item => uiIcon("check") + " " + escapeHTML(item)).join(" · ") +
      (step.feature.error ? ' · <span class="negative">' + uiIcon("x") + ' ' + escapeHTML(step.feature.error) + "</span>" : "") + "</p></details>" : "";
    if (step.finished) {
      return '<li class="nb-step nb-finish"><div class="nb-head"><b>step ' + step.n + "</b>" + by + "</div>" + thought +
        '<p class="nb-action">' + uiIcon("flag") + ' ' + escapeHTML(step.source === "agent" ? "Stopped searching: " + (step.why || "") : step.why || "Stopped.") + "</p></li>";
    }
    const delta = step.delta == null ? "" : ' <span class="' + (step.delta > 0 ? "positive" : step.delta < 0 ? "negative" : "") + '">(' + fmtGain(step.delta) + ")</span>";
    return '<li class="nb-step"><div class="nb-head"><b>step ' + step.n + "</b>" + by + "</div>" + thought + feature + rejected +
      '<p class="nb-action">' + uiIcon("wrench") + ' run_experiment(<code>' + escapeHTML(step.parent) + "</code>, <code>" + escapeHTML(names[step.change] ||
        (String(step.change).startsWith("feature:") ? "+ AI: " + (step.feature?.name || step.change) : step.change)) + "</code>)" +
      (step.why ? " — " + escapeHTML(step.why) : "") + "</p>" +
      (step.experiment ? '<p class="nb-result">' + uiIcon("arrow-right") + ' <button type="button" class="trial-button" data-trial="' + escapeHTML(step.experiment) + '">' +
        escapeHTML(step.experiment.toUpperCase()) + "</button> · " + escapeHTML(project.plan.metric_name) + " " + fmtScore(step.score) + delta + "</p>" : "") + "</li>";
  }).join("");
  const thinking = running && trace.status === "thinking" ? '<li class="nb-step nb-live"><b>step ' + (trace.steps.length + 1) +
    '</b> ' + uiIcon("message-square") + ' the agent is reading the results and choosing the next experiment<span class="dots">…</span></li>' : "";
  return '<section class="block"><div class="block-head"><div><h2 class="section-title">the agent\'s <em>notebook</em></h2>' +
    '<p class="section-sub">' + (trace.mode === "agent" ?
      "After every result, Hippo decides what to try next. hippo's rules check each move and take over if a move is invalid." :
      "hippo's rules chose each experiment in this study.") + "</p></div>" +
    '<div class="nb-lock"><span>' + (verified ? uiIcon("lock-open") : uiIcon("lock")) + "</span><div><b>final exam: " + (verified ? "opened once, by the verifier" : "sealed") +
    "</b><small>The agent has no tool to open it. It only ever sees practice scores.</small></div></div></div>" +
    '<ol class="nb">' + steps + thinking + "</ol></section>";
}

function reviewerPanel() {
  const review = project.review;
  if (!review) {
    return project.status === "running" || project.job_active ? '<section class="block"><div class="panel panel-body"><p>' + uiIcon("scan-search") + ' Reviewer 2 will check this study once the final exam is done.</p></div></section>' : "";
  }
  const tone = {accept: "good", "accept with caveats": "warn", reject: "bad"}[review.verdict];
  const icons = {blocker: uiIcon("ban"), major: uiIcon("triangle-alert"), minor: uiIcon("info")};
  const rules = review.rules.map(item => '<li class="rv-' + item.severity + '"><span class="badge ' +
    ({blocker: "bad", major: "warn", minor: ""})[item.severity] + '">' + icons[item.severity] + " " + item.severity + "</span> " + escapeHTML(item.message) + "</li>").join("");
  const ai = review.ai || {};
  return '<section class="block"><div class="block-head"><div><h2 class="section-title">reviewer <em>2</em></h2>' +
    '<p class="section-sub">' + (project.plan?.basket ? 'The verifier scored each external source. The AI reviewer can only comment on study design and practice results. ' : '') +
    (ai.used ? "Hippo adds a written critique to the rule checks and can make their verdict stricter." : "This review used the rule checks.") +
    '</p></div><div class="rv-verdict tone-' + tone + '"><small>verdict</small><b>' + escapeHTML(review.verdict) + "</b></div></div>" +
    '<div class="grid"><section class="panel"><div class="panel-head"><h2>what the checks found</h2></div><div class="panel-body">' +
    (rules ? '<ul class="rv-list">' + rules + "</ul>" : "<p>No problems found by the rule checks.</p>") +
    (review.verdict === "reject" ? "<p><strong>Because of this, nothing from this study entered memory as a result, and it can't be published.</strong></p>" :
      review.verdict === "accept with caveats" ? "<p>The results entered memory with these caveats attached.</p>" : "") + "</div></section>" +
    '<section class="panel"><div class="panel-head"><h2>' + uiIcon("scan-search") + ' the critique</h2></div><div class="panel-body">' +
    (ai.used ? "<p>" + escapeHTML(ai.summary) + "</p>" + (ai.concerns.length ? "<ul class=\"rv-concerns\">" + ai.concerns.map(item => "<li>" + escapeHTML(item) + "</li>").join("") + "</ul>" : "") +
      (ai.next_study ? '<p class="rv-next"><b>next study it suggests</b>' + escapeHTML(ai.next_study) + "</p>" : "") :
      "<p>" + escapeHTML(ai.reason || "Rule checks only.") + "</p>") + "</div></section></div></section>";
}

function researchPlanPanel() {
  const plan = project.plan;
  return '<section class="block"><div class="block-head"><div><h2 class="section-title">the <em>plan</em></h2>' +
    '<p class="section-sub">Approved and locked before any result existed. Everything below was decided up front.</p></div></div>' +
    '<div class="panel panel-body">' + planHTML(plan, true) + "</div></section>";
}

function suggestionCards(result) {
  const cards = result.matches.map(match => '<li class="data-card"><div><b>' + escapeHTML(match.name) + "</b> <small>" +
    match.rows.toLocaleString() + " rows · OpenML #" + match.id + " · predicts <code>" + escapeHTML(match.outcome) + "</code></small><p>" +
    escapeHTML(match.about) + "</p>" +
    '</div><div class="data-actions"><a href="https://www.openml.org/d/' + match.id + '" target="_blank" rel="noopener">source ' + uiIcon("arrow-up-right") + '</a>' +
    '<button class="primary" type="button" data-fetch="' + match.id + '" data-outcome="' + escapeHTML(match.outcome) + '">download</button></div></li>').join("");
  const related = (result.related || []).map(s => '<li class="data-card related-source"><div><small>' + escapeHTML(s.type) + '</small><b>' + escapeHTML(s.name) +
    '</b><p>' + escapeHTML(s.about) + '</p></div><div class="data-actions">' +
    (s.trial_id ? '<button type="button" class="primary" data-import-trial="' + escapeHTML(s.trial_id) + '">Use this data</button>' : '') +
    '<a target="_blank" rel="noopener noreferrer" href="' + escapeHTML(s.url) + '">Inspect source ' + uiIcon("arrow-up-right") + '</a></div>' +
    (s.trial_id ? '<div class="trial-result-slot" aria-live="polite"></div>' : '') + '</li>').join('');
  return '<div class="data-results">' +
    (result.note ? '<p class="form-hint">' + escapeHTML(result.note) + "</p>" : "") + (cards ? '<ul class="data-list">' + cards + "</ul>" : "") +
    (related ? '<ul class="data-list">' + related + '</ul>' : '') +
    '<div class="hero-actions"><a href="https://commons.datacite.org/doi.org?resourceType=Dataset" target="_blank" rel="noopener noreferrer">Search DataCite for more datasets ' + uiIcon("arrow-up-right") + '</a>' +
    '<button type="button" class="secondary" data-action="question-review">Find published evidence in hippo</button></div></div>';
}

async function findData() {
  researchError("");
  const box = document.querySelector("#data-suggestions");
  const fields = researchForm.elements;
  const question = fields.question.value;
  if (fields.question.value.trim().length < 5) { researchError("Write your question first, so the scientist knows what data to look for."); return; }
  box.innerHTML = '<p class="form-hint">' + (fields.use_ai.checked ? "The AI planner is matching your question to open datasets…" : "Matching your question to open datasets…") + "</p>";
  try {
    const result = await api("/api/research/suggest", {question, use_ai: fields.use_ai.checked});
    if (question === fields.question.value) box.innerHTML = suggestionCards(result);
  } catch (error) { box.innerHTML = ""; researchError(error.message); }
}

async function fetchDataset(id, outcome) {
  researchError("");
  const status = document.querySelector("#research-file-status");
  pendingSources++;
  invalidatePlan();
  status.textContent = "Downloading OpenML dataset #" + id + " from openml.org…";
  researchForm.querySelectorAll("[data-fetch], [data-fetch-id]").forEach(button => { button.disabled = true; });
  try {
    const profile = await api("/api/research/fetch", {openml_id: id});
    status.textContent = addSource(profile) ? "Added " + profile.source.name + "." : profile.source.name + " is already attached.";
  } catch (error) {
    status.textContent = "";
    researchError(error.message);
  } finally {
    pendingSources--;
    researchForm.querySelectorAll("[data-fetch], [data-fetch-id]").forEach(button => { button.disabled = false; });
  }
  updateResearchButton();
}

async function draftPlan() {
  researchError("");
  const fields = researchForm.elements;
  if (draftGuidance() || draftInFlight === planVersion) { updateResearchButton(); return; }
  invalidatePlan();
  const version = planVersion;
  draftInFlight = version;
  updateResearchButton();
  try {
    if (asksForEvidence(fields.question.value)) {
      const plan = await requestReviewPlan();
      if (version !== planVersion) return;
      document.querySelector("#research-plan").innerHTML = '<section class="plan-view"><h4>Your PubMed review plan</h4><p>' +
        escapeHTML(plan.question) + '</p><ol>' + plan.steps.map(([title, detail]) =>
          '<li><b>' + escapeHTML(title) + '</b> ' + escapeHTML(detail) + '</li>').join('') +
        '</ol><a class="secondary" data-open-review href="#review/' + encodeURIComponent(plan.id) + '">Open review in hippo ' + uiIcon("arrow-right") + '</a></section>';
      return;
    }
    const plan = await api("/api/research/plan", {
      ...basketSpec(),
      question: fields.question.value, dataset: researchProfile.dataset, target: fields.target.value, exclude: excludedColumns(),
      candidates: Number(fields.candidates.value), seconds: Number(fields.seconds.value), use_ai: fields.use_ai.checked,
      ai_code: fields.ai_code.checked,
    });
    if (version !== planVersion) return;
    researchPlan = plan;
    document.querySelector("#research-plan").innerHTML = planHTML(researchPlan) +
      ([...researchPlan.leakage, ...flaggedColumns(researchPlan)].some(item => !researchPlan.excluded.includes(item.column)) ?
        '<button class="secondary" type="button" data-action="exclude-leaks">untick flagged columns &amp; redraft</button>' : "");
  } catch (error) { if (version === planVersion) researchError(error.message); }
  finally { if (draftInFlight === version) draftInFlight = null; updateResearchButton(); }
}

document.querySelector("#research-file").addEventListener("change", async event => {
  if (!directUploadsAllowed()) return;
  const files = [...event.target.files];
  event.target.value = "";
  if (!files.length) return;
  const status = document.querySelector("#research-file-status");
  pendingSources++;
  invalidatePlan();
  researchError("");
  const errors = [];
  try {
    for (const file of files) {
      status.textContent = "Attaching " + file.name + " to your workspace…";
      try {
        const response = await fetchApi("/api/research/upload/" + encodeURIComponent(file.name), {
          method: "POST", headers: {"Content-Type": "application/octet-stream"}, body: file});
        addSource(await readApiResponse(response, "Upload failed."));
      } catch (error) { errors.push(file.name + " · " + error.message); }
    }
    status.textContent = basketSources.length + " sources in your basket.";
    researchError(errors.join(" "));
  } finally { pendingSources--; updateResearchButton(); }
});

researchForm.addEventListener("input", event => {
  const field = event.target;
  if (field.name === "question") { document.querySelector("#data-suggestions").replaceChildren(); scheduleFit(); }
  if (["question", "candidates", "seconds"].includes(field.name)) { invalidatePlan(); return; }
  if (field.dataset.labelSource === undefined) return;
  proposedMapping.mapping[Number(field.dataset.labelSource)].labels[field.dataset.mapLabel] = field.value;
  mappingConfirmed = false;
  document.querySelector("#mapping-confirmed").checked = false;
  invalidatePlan();
});
researchForm.addEventListener("change", event => {
  const field = event.target;
  if (field.id === "mapping-confirmed") { mappingConfirmed = field.checked; invalidatePlan(); return; }
  if (field.dataset.mapSource !== undefined) {
    const i = Number(field.dataset.mapSource), m = proposedMapping.mapping[i], key = field.dataset.mapColumn;
    if (field.value) m.columns[key] = field.value; else delete m.columns[key];
    if (key === proposedMapping.target) {
      m.labels = Object.fromEntries((proposedMapping.fields[i][field.value]?.labels || []).map(v => [v, v]));
    }
    mappingConfirmed = false;
    invalidatePlan();
    renderMapping();
    return;
  }
  if (event.target.name === "target") { renderColumns(); resetMapping(); scheduleFit(); }
  else if (event.target.dataset.column != null || ["use_ai", "ai_code"].includes(event.target.name)) invalidatePlan();
  else updateResearchButton();
});

researchForm.addEventListener("click", async event => {
  if (event.target.closest("[data-open-review]")) { researchDialog.close(); return; }
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.action === "attach-saved") {
    const id = document.querySelector("#saved-dataset").value;
    if (id) { try { addSource(await api("/api/research/sources/" + encodeURIComponent(id))); } catch (e) { researchError(e.message); } }
  }
  if (button.dataset.fitGroup !== undefined && currentFit) {
    const members = currentFit.groups[Number(button.dataset.fitGroup)].ids;
    changeBasket(basketSources.filter(s => members.includes(s.dataset)));
  }
  if (button.dataset.removeSource !== undefined) changeBasket(basketSources.filter((_,i) => i !== Number(button.dataset.removeSource)));
  if (button.dataset.develop !== undefined) {
    const primary = basketSources[Number(button.dataset.develop)];
    changeBasket([primary, ...basketSources.filter(p => p !== primary)]);
  }
  if (button.dataset.action === "match") await proposeMapping(button);
  if (button.dataset.action === "draft-plan") await draftPlan();
  if (button.dataset.action === "question-review") { try { await openQuestionReview(); } catch (error) { researchError(error.message); } }
  if (button.dataset.action === "find-data") await findData();
  if (button.dataset.importTrial) await useTrialResults(button);
  if (button.dataset.fetch) await fetchDataset(Number(button.dataset.fetch), button.dataset.outcome);
  if (button.hasAttribute("data-fetch-id")) {
    const value = Number(document.querySelector("#openml-id").value);
    if (!Number.isInteger(value) || value < 1) researchError("Enter a numeric OpenML dataset ID.");
    else await fetchDataset(value, null);
  }
  if (button.dataset.action === "exclude-leaks" && researchPlan) {
    const flagged = new Set([...researchPlan.leakage, ...flaggedColumns(researchPlan)].map(item => item.column));
    researchForm.querySelectorAll("[data-column]").forEach(box => { if (flagged.has(box.dataset.column)) box.checked = false; });
    await draftPlan();
  }
});

researchForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (!researchPlan || document.querySelector("#research-start").disabled) return;
  const fields = researchForm.elements;
  const startButton = document.querySelector("#research-start");
  startButton.disabled = true;
  try {
    const state = await api("/api/projects", {
      ...basketSpec(), study: "research", question: fields.question.value, dataset: researchProfile.dataset, target: fields.target.value,
      research_project: datasetProjectId || undefined,
      exclude: excludedColumns(), candidates: Number(fields.candidates.value), seconds: Number(fields.seconds.value),
      fingerprint: researchPlan.fingerprint, personal_data: researchForm.querySelector('input[name="personal"]:checked').value === "yes",
    });
    projects.unshift(state);
    select(state.id);
    researchDialog.close();
    researchForm.reset();
    changeBasket([]);
    document.querySelector("#research-file-status").textContent = "";
    document.querySelector("#data-suggestions").innerHTML = "";
    renderColumns();
    invalidatePlan();
    location.hash = "overview";
    render(true);
    await refresh();
  } catch (error) { researchError(error.message); updateResearchButton(); }
});

document.querySelector("#new-research").addEventListener("click", openLifecycleIntake);
mountSiteFeedback();

const themeChoice = document.querySelector("#theme-choice");
function applyTheme(choice) {
  const theme = ["light", "dark"].includes(choice) ? choice : "system";
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  themeChoice.value = theme;
}
applyTheme(localStorage.getItem("evolab-theme"));
themeChoice.addEventListener("change", () => {
  applyTheme(themeChoice.value);
  localStorage.setItem("evolab-theme", themeChoice.value);
});

const savedReview = new URLSearchParams(location.search).get("review");
if (savedReview && !location.hash) location.hash = "review/" + encodeURIComponent(savedReview);
refresh();
setInterval(refresh, 1500);
