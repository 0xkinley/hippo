"use strict";

const runKitGroups = {prepare:"Prepare the study", documents:"Build the kit", helpers:"Parallel checks", clinical:"Chart-review preparation"};
const runKitHelpers = {
  stats:{name:"Stats checker", icon:uiIcon("chart-column", 20)},
  "ethics-check":{name:"Ethics checker", icon:uiIcon("shield-check", 20)},
  "virtual-mouse":{name:"Virtual mouse", icon:uiIcon("rat", 20)},
};
const runKitStatuses = {
  queued:"Queued", running:"Running", stopping:"Stopping", done:"Done",
  "needs approval":"Needs approval", failed:"Failed", stopped:"Stopped", planned:"Coming soon",
};
const runKitTemplateNote = '<p>Keep the downloaded filename and group codes so Analyse can match the template to this run kit.</p>';
const runKitRevealDelay = 300;

function runKitActive(run) {
  return ["queued", "running", "stopping"].includes(run?.status);
}

function runKitEthicsReviewButton(projectId) {
  if (!projectId) return "";
  return '<div><button type="button" class="secondary" data-ethics-review="' + escapeHTML(projectId) +
    '">' + uiIcon("shield-check") + 'Ask the Ethics officer</button> <small role="status"></small></div>';
}

globalThis.document?.addEventListener?.("click", async event => {
  const button = event.target.closest?.("button[data-ethics-review]");
  if (!button || button.disabled) return;
  const status = button.nextElementSibling;
  button.disabled = true;
  try {
    const started = await evoStageTrigger(button.dataset.ethicsReview, "run-kit", "ethics_review");
    status.textContent = started?.id ? "Open Ask Hippo to see the ethics review and its status." :
      "The AI review is unavailable. The planning checklist is available.";
  } finally {
    button.disabled = false;
  }
});

function runKitButton(action, label, step = "", primary = false) {
  return '<button type="button" class="' + (primary ? 'primary' : 'secondary') +
    '" data-kit-action="' + action + '" value="' + escapeHTML(step) + '">' + label + '</button>';
}

function runKitDownloads(files, base) {
  if (!files.length) return "";
  return '<ul class="kit-downloads">' + files.map(file => {
    const url = escapeHTML(base + "/" + encodeURIComponent(file.filename));
    if (["restricted-allocation-key.csv", "restricted-dose-worksheet.xlsx"].includes(file.filename)) {
      const label = file.filename.endsWith(".csv") ? "allocation key" : "dose worksheet with allocation key";
      return '<li><button type="button" class="secondary" data-kit-key="' + url + '" value="' + escapeHTML(file.filename) +
        '">Download investigator-only ' + label + '</button></li>';
    }
    return '<li><a href="' + url + '" download>' + escapeHTML(file.label || file.filename) + '</a></li>';
  }).join("") + '</ul>';
}

function runKitDownloadCards(steps, base, analyseHref) {
  const buckets = {investigator:[], bench:[], ethics:[]};
  const seen = new Set();
  for (const step of steps) {
    if (step.status !== "done") continue;
    for (const file of step.outputs?.files || []) {
      if (seen.has(file.filename)) continue;
      seen.add(file.filename);
      const forBench = !file.filename.startsWith("restricted-") &&
        (step.id === "templates" || /^(?:assessment-|blinded-allocation\.csv$)/.test(file.filename));
      const bucket = step.id === "ethics" ? "ethics" : forBench ? "bench" : "investigator";
      buckets[bucket].push({...file, label:(file.label || file.filename).replace(/^Investigator only · /, "")});
    }
  }
  if (!seen.size) return "";
  const ethics = steps.find(step => step.id === "ethics");
  const forBench = steps.some(step => step.id === "templates" && step.status === "done" && step.outputs?.files?.length);
  const analyse = forBench && analyseHref ?
    '<p><a href="' + escapeHTML(analyseHref) + '">Open Analyse</a> when your measurements are ready.</p>' : "";
  const groups = [
    ["investigator", "Investigator only", "", "No investigator files are ready."],
    ["bench", "For the bench", (forBench ? runKitTemplateNote : "") + analyse, "No bench files are ready."],
    ["ethics", "For ethics", "", ethics?.status === "needs approval" ?
      "Open the ethics step to review the draft." : "The ethics draft is unavailable."],
  ];
  return lcPanel(uiIcon("package", 20) + 'Run kit', '<div class="kit-download-grid">' + groups.map(([key, title, notes, empty]) =>
    '<section class="kit-download-card" data-kit-download-group="' + key + '"><h3>' + title + '</h3>' +
    (buckets[key].length ? runKitDownloads(buckets[key], base) + notes : '<p>' + empty + '</p>') +
    '</section>').join("") + '</div>');
}

function runKitStep(step, base, {stepOpen, mutable, startDate, projectId}) {
  const helper = runKitHelpers[step.id], output = step.outputs || {};
  const status = step.placeholder ? "Coming soon" : runKitStatuses[step.status] || step.status;
  const stamp = output.data_kind === "SIMULATED – virtual mouse" ?
    '<span class="lab-stamp" data-source="simulated">' + escapeHTML(output.data_kind) + '</span>' : "";
  const summary = output.summary ? '<p>' + escapeHTML(output.summary) + '</p>' : "";
  const verdict = output.verdict ? '<p><strong>' + escapeHTML(output.verdict) + '</strong></p>' : "";
  const notes = [...(output.findings || []), ...(output.notes || [])];
  const findings = notes.length ? '<ul class="kit-findings">' +
    notes.map(finding => '<li>' + escapeHTML(finding) + '</li>').join("") + '</ul>' : "";
  const preview = output.preview ? '<pre class="kit-preview">' + escapeHTML(output.preview) + '</pre>' : "";
  const error = step.error ? '<p class="kit-failure">' + escapeHTML(step.error) + '</p>' : "";
  const approval = step.status === "needs approval" && mutable ? '<div class="kit-approval">' +
    '<p>Review the draft before releasing it for download. Ethics approval comes from your institution.</p>' +
    runKitButton("approve", "Approve draft for download", step.id, true) + '</div>' : "";
  let retry = "";
  if (step.status === "failed" && mutable) {
    retry = step.id === "schedule" ? '<form class="kit-start" data-kit-retry>' +
      '<label>Calendar start date<input name="start_date" type="date" required value="' +
      escapeHTML(startDate || "") + '"></label><button type="submit" class="secondary" ' +
      'data-kit-action="retry" value="schedule">Retry schedule</button></form>' :
      runKitButton("retry", "Retry step", step.id);
  }
  const files = step.status === "done" ? runKitDownloads(output.files || [], base) : "";
  const tool = !helper && step.tool ? '<span>' + escapeHTML(step.tool) + '</span>' : "";
  const time = (label, value) => value && !Number.isNaN(Date.parse(value)) ?
    '<span>' + label + ' <time datetime="' + escapeHTML(value) + '">' +
      escapeHTML(new Date(value).toLocaleTimeString([], {hour:"numeric", minute:"2-digit", second:"2-digit"})) +
      '</time></span>' : "";
  const receipts = tool + time("Started", step.started) + time("Finished", step.finished);
  const avatar = helper ? '<span class="kit-helper" data-helper="' + step.id + '" aria-hidden="true">' +
    helper.icon + '</span>' : "";
  const row = avatar + '<span class="kit-step-title">' + (helper && helper.name !== step.title ? '<small>' + helper.name + '</small>' : "") +
    '<strong>' + escapeHTML(step.title) + '</strong></span><span class="kit-status" data-status="' +
    escapeHTML(step.status) + '">' + escapeHTML(status) + '</span>';
  if (["queued", "running", "planned"].includes(step.status)) return '<div class="kit-row">' + row + '</div>';
  return '<details data-kit-step="' + escapeHTML(step.id) + '"' + (stepOpen.has(step.id) ? " open" : "") +
    '><summary class="kit-row">' + uiIcon("chevron-right") + row + '</summary><div class="kit-step-output">' +
    stamp + verdict + summary + findings + error + (step.id === "ethics-check" ? runKitEthicsReviewButton(projectId) : "") +
    (receipts ? '<div class="kit-receipts">' + receipts + '</div>' : "") +
    preview + (step.id === "templates" && files ? runKitTemplateNote : "") + files + retry + approval + '</div></details>';
}

function runKitActivity(steps, base, options) {
  const groups = new Map();
  for (const step of steps) {
    const group = step.placeholder ? "clinical" : step.group || (runKitHelpers[step.id] ? "helpers" : "prepare");
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(step);
  }
  const visible = step => !options.revealed || options.revealed.has(step.id);
  return [...groups].map(([group, items]) => '<section class="kit-group"' + (items.some(visible) ? "" : " hidden") + '><h3>' +
    escapeHTML(runKitGroups[group] || group) + '</h3><ol>' + items.map(step =>
      '<li data-kit-activity-step="' + escapeHTML(step.id) + '"' + (visible(step) ? "" : " hidden") + '>' +
      runKitStep(step, base, options) + '</li>').join("") + '</ol></section>').join("");
}

function runKitStartedSteps(steps) {
  return steps.filter(step => step.started || step.attempt > 0 || step.status !== "queued")
    .sort((a, b) => (a.started || "").localeCompare(b.started || ""));
}

function runKitStartForm() {
  return '<form class="kit-start" data-kit-start><label>Start date <small>Required for the calendar</small>' +
    '<input name="start_date" type="date"></label><details class="lc-disclosure"><summary>Randomisation seed</summary>' +
    '<label>Seed <small>Leave blank for Hippo to choose and save one.</small>' +
    '<input name="seed" type="number" min="0" max="4294967295" step="1" inputmode="numeric"></label></details>' +
    '<button type="submit" class="secondary" data-kit-action="start">Get my experiment ready</button></form>';
}

function runKitStartPayload(form) {
  const startDate = form.elements.start_date.value, seed = form.elements.seed.value;
  return {...(startDate ? {start_date:startDate} : {}), ...(seed !== "" ? {seed:Number(seed)} : {})};
}

function runKitView(state, base, {open = false, stepOpen = new Set(), analyseHref = "", revealed = null, projectId = ""} = {}) {
  const run = state.run;
  if (state.study_type === "clinical_retrospective") {
    return lcPanel(uiIcon("package", 20) + "Prepare your chart review",
      '<p>Chart-review preparation is coming soon.</p><details class="kit-activity"' +
      (open ? ' open' : '') + '><summary>See the planned steps</summary>' +
      runKitActivity(state.steps || [], base, {stepOpen, mutable:false}) + '</details>');
  }
  if (!state.available) return "";
  if (!run) return lcPanel(uiIcon("package", 20) + "Prepare your experiment", runKitStartForm() + runKitEthicsReviewButton(projectId),
    "The rule-based run kit turns your locked design into a calendar, data sheets and a protocol draft.");
  const active = runKitActive(run), stale = run.current === false;
  const steps = run.steps || [];
  const downloads = base + "/download/" + encodeURIComponent(run.id);
  const done = steps.filter(step => step.status === "done").length;
  const failed = steps.filter(step => step.status === "failed").length;
  const pending = steps.filter(step => step.status === "needs approval").length;
  const current = steps.filter(step => step.status === "running");
  const summary = stale ? "This kit belongs to an earlier design version." :
    run.status === "stopping" ? "Stopping the run…" :
    current.length ? current.map(step => step.title).join(" · ") :
    active ? "Preparing the locked design…" :
    run.status === "stopped" ? "Run stopped" :
    failed ? failed + (failed === 1 ? " step needs" : " steps need") + " another attempt" :
    pending ? "Ethics draft is ready for review" :
    done + " of " + steps.length + " steps done";
  const controls = run.status === "running" || run.status === "queued" ? runKitButton("stop", "Stop") :
    !stale && run.status === "stopped" ? runKitButton("retry", "Resume run", "", true) : "";
  const metadata = [
    ...(run.design_version != null ? ["Design version " + run.design_version] : []),
    ...(run.start_date ? ["Start date " + run.start_date] : []),
  ];
  const details = '<details class="kit-activity"' + (open ? ' open' : '') +
    '><summary>Activity feed <span>' + done + ' of ' + steps.length + ' done</span></summary>' +
    runKitActivity(steps, downloads, {stepOpen, mutable:!active && !stale, startDate:run.start_date, revealed,
      projectId:stale ? "" : projectId}) + '</details>';
  const header = '<div class="kit-controls"><p data-kit-progress>' +
    (active ? '<span class="kit-progress-spinner" aria-hidden="true"></span>' : "") +
    escapeHTML(summary) + '</p>' + controls + '</div>' +
    (run.status === "stopped" && run.message ? '<p>' + escapeHTML(run.message) + '</p>' : "") +
    (metadata.length ? '<p class="kit-metadata">' + escapeHTML(metadata.join(" · ")) + '</p>' : "");
  const card = active ? "" : runKitDownloadCards(steps, downloads, stale ? "" : analyseHref);
  const rerun = stale && !active ? lcPanel(uiIcon("package", 20) + "Prepare your current design", runKitStartForm()) :
    run.status === "done" ? '<details class="lc-disclosure" data-kit-rerun><summary>Prepare another kit</summary>' +
      '<p>Starting again makes a separate kit. The allocation holder can reuse the seed from the unblinding key.</p>' +
      runKitStartForm() + '</details>' : "";
  return lcPanel(uiIcon("package", 20) + "Hippo’s experiment run", header + details, "Rule-based run kit") + (stale ? rerun + card : card + rerun);
}

function mountRunKit(project, live) {
  const host = content.querySelector("[data-run-kit]");
  if (!host) return;
  const base = lcPath(project.id, "/run-kit");
  const analyseHref = lcHref(project.id, "analyse");
  const viewing = () => live() && host.isConnected;
  host.innerHTML = '<p class="kit-announcement sr-only" role="status"></p><p class="form-error" role="alert"></p>' +
    '<div data-kit-view><p class="loading">Checking the run kit…</p></div>';
  const view = host.querySelector("[data-kit-view]");
  const error = host.querySelector('[role="alert"]');
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let state, snapshot, timer, revision = 0, busy = false;
  let revealed = null, revealTimer;

  function scheduleReveal() {
    if (revealTimer !== undefined || !revealed || !viewing()) return;
    if (!runKitStartedSteps(state.run.steps).some(step => !revealed.has(step.id))) return;
    revealTimer = setTimeout(() => {
      revealTimer = undefined;
      if (!viewing()) return;
      const rows = [...view.querySelectorAll("[data-kit-activity-step][hidden]")];
      if (reducedMotion.matches) {
        for (const row of rows) {
          row.hidden = false;
          row.closest(".kit-group").hidden = false;
        }
        revealed = null;
        return;
      }
      const next = runKitStartedSteps(state.run.steps).find(step => !revealed.has(step.id));
      if (!next) return;
      const row = rows.find(item => item.dataset.kitActivityStep === next.id);
      if (row) {
        row.hidden = false;
        row.closest(".kit-group").hidden = false;
      }
      revealed.add(next.id);
      scheduleReveal();
    }, runKitRevealDelay);
  }

  function paint(next, starting = false, focusAction = null) {
    const sameRun = state?.run?.id === next.run?.id;
    state = next;
    const key = JSON.stringify(next);
    if (key === snapshot && !starting) return;
    if (!sameRun) {
      clearTimeout(revealTimer);
      revealTimer = undefined;
      revealed = next.run && (starting || runKitActive(next.run)) && !reducedMotion.matches ?
        new Set(starting ? [] : runKitStartedSteps(next.run.steps).map(step => step.id)) : null;
    }
    const feed = view.querySelector(".kit-activity");
    const stepOpen = new Set(sameRun ? [...view.querySelectorAll("[data-kit-step][open]")].map(el => el.dataset.kitStep) : []);
    const active = document.activeElement;
    const focusedStep = active?.closest("[data-kit-step]")?.dataset.kitStep;
    const focusedSummary = active?.matches("summary") && view.contains(active);
    const focusedAction = focusAction || (view.contains(active) && active?.matches("button[data-kit-action]") ? active : null);
    const focusedHref = view.contains(active) && active?.matches("a") ? active.getAttribute("href") : null;
    const open = starting || (feed ? feed.open : next.run && next.run.status !== "done");
    view.innerHTML = runKitView(next, base, {open, stepOpen, analyseHref, revealed, projectId:project.id});
    snapshot = key;
    scheduleReveal();

    if (starting) view.querySelector(".kit-activity > summary")?.focus({preventScroll:true});
    else if (focusedAction || focusedSummary || focusedHref) {
      const row = [...view.querySelectorAll("[data-kit-step]")].find(el => el.dataset.kitStep === focusedStep);
      const target = focusedAction ? [...view.querySelectorAll("button[data-kit-action]")].find(button =>
        button.dataset.kitAction === focusedAction.dataset.kitAction && button.value === focusedAction.value) :
        focusedHref ? [...(row || view).querySelectorAll("a")].find(link => link.getAttribute("href") === focusedHref) : null;
      (target || row?.querySelector("summary") || view.querySelector(".kit-activity > summary"))?.focus({preventScroll:true});
    }
    const activity = view.querySelector("[data-kit-progress]")?.textContent || "";
    const announcement = host.querySelector('[role="status"]');
    if (announcement.textContent !== activity) announcement.textContent = activity;
  }

  async function refresh() {
    if (!viewing() || busy) return;
    const reading = revision;
    try {
      const next = await api(base);
      if (!viewing() || busy || reading !== revision) return;
      error.textContent = "";
      const changed = JSON.stringify(next) !== snapshot;
      paint(next);
      if (changed && next.run) void refreshEvoNotebook(project, viewing);
    } catch (problem) {
      if (!viewing() || busy || reading !== revision) return;
      error.textContent = problem.message;
      if (!state) view.innerHTML = runKitButton("refresh", "Reload run kit");
    } finally {
      if (viewing() && !busy && reading === revision && runKitActive(state?.run)) schedule();
    }
  }

  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(refresh, 650);
  }

  async function action(control, payload) {
    if (busy || !viewing()) return;
    const kind = control.dataset.kitAction;
    if (kind === "refresh") { await refresh(); return; }
    clearTimeout(timer);
    revision++;
    busy = true;
    error.textContent = "";
    const buttons = [...view.querySelectorAll("button:not(:disabled)")];
    for (const button of buttons) button.disabled = true;
    try {
      const next = await api(base + "/" + kind, payload);
      if (!viewing()) return;
      paint(next, kind === "start", control);
      void refreshEvoNotebook(project, viewing);
    } catch (problem) {
      if (viewing()) error.textContent = problem.message;
    } finally {
      busy = false;
      for (const button of buttons) button.disabled = false;
      if (viewing() && runKitActive(state?.run)) schedule();
    }
  }

  host.addEventListener("submit", event => {
    const form = event.target.closest("[data-kit-start], [data-kit-retry]");
    if (!form) return;
    event.preventDefault();
    const control = form.querySelector("button[data-kit-action]");
    const payload = form.matches("[data-kit-start]") ? runKitStartPayload(form) :
      {run_id:state.run.id, step_id:control.value, start_date:form.elements.start_date.value};
    void action(control, payload);
  });
  host.addEventListener("click", async event => {
    const key = event.target.closest("button[data-kit-key]");
    if (key) {
      if (key.disabled || !window.confirm("Download the investigator-only allocation key? It reveals blinded group assignments. This download will be recorded in the project notebook.")) return;
      key.disabled = true;
      try {
        await downloadConfirmedFile(key.dataset.kitKey, key.value);
        if (viewing()) void refreshEvoNotebook(project, viewing);
      } catch (problem) { if (viewing()) error.textContent = problem.message; }
      finally { key.disabled = false; }
      return;
    }
    const control = event.target.closest('button[data-kit-action]:not([type="submit"])');
    if (!control) return;
    const run = state?.run;
    void action(control, {...(run ? {run_id:run.id} : {}), ...(control.value ? {step_id:control.value} : {})});
  });
  void refresh();
}
