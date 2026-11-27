"use strict";

let deletingAccount = false;

function formatStorageSize(bytes) {
  if (!Number.isFinite(bytes)) return "";
  return new Intl.NumberFormat(undefined, {maximumFractionDigits: 1}).format(bytes / (1024 * 1024)) + " MiB";
}

function privacyView(state, project) {
  const usage = state.hosted ? '<p>Workspace storage used ' + escapeHTML(formatStorageSize(state.storage_used)) +
    (Number.isFinite(state.storage_limit) ? " of " + escapeHTML(formatStorageSize(state.storage_limit)) : "") + '.</p>' : "";
  const information = lcPanel("Where your research is stored",
    '<p>' + (state.hosted ?
      "Projects, drafts, and feedback are stored on the server in your own workspace." :
      "Projects, drafts, and feedback are stored in the hippo workspace on this computer.") + '</p>' +
    '<p>Clinical records and the exact estimates for protected counts stay in the open browser tab. Saving sends only a disclosure-controlled result package. Keep your own file to re-run the analysis.</p>' +
    '<p>Literature reviews send search terms to PubMed, Europe PMC and ClinicalTrials.gov. ' +
    'When you request AI help, Hippo can share relevant research text, public sources and eligible summary results. ' +
    'Lab and patient rows are excluded. Open “What Hippo shared with AI” in a project to review its requests.</p>' +
    usage + '<p><a href="/privacy">Privacy notice</a> · <a href="/terms">Pilot terms</a> · <a href="#data-flow' +
    (project ? "/" + encodeURIComponent(project.id) : "") + '">Where your data goes</a></p>');
  const controls = [];
  if (project) {
    controls.push('<form data-privacy-delete="project"><h3>Delete this project</h3><p>' + escapeHTML(project.question) +
      '</p><p>This deletes the project, its measurements, and drafts. Linked standalone studies and datasets have their own records.</p>' +
      '<label>Type DELETE to confirm<input name="confirm" autocomplete="off" required pattern="DELETE"></label>' +
      '<button class="secondary" type="submit">Delete project</button></form>');
  }
  if (state.export_available) {
    controls.push('<section><h3>Export your workspace</h3><p>The ZIP contains your projects, saved lab measurements and file metadata, results, drafts, AI activity and account information. Keep it in a private location.</p>' +
      '<button class="secondary" type="button" data-account-export>Download all my data</button></section>');
  }
  if (state.deletion_available) {
    controls.push('<form data-privacy-delete="all"><h3>Delete my account</h3><p>This immediately removes your live workspace, feedback and AI ledger entries. Your next sign-in starts empty. Encrypted backups expire within 14 days.</p>' +
      '<label>Type DELETE ALL to confirm<input name="confirm" autocomplete="off" required pattern="DELETE ALL"></label>' +
      '<button class="secondary" type="submit">Delete my account</button></form>');
  }
  const deletion = controls.length ? lcPanel("Data controls", '<div class="privacy-controls">' + controls.join("") + '</div>') : "";
  const owner = state.ai_usage_available ? '<details class="lc-disclosure" data-owner-usage><summary>Owner AI usage</summary>' +
    '<div aria-live="polite"></div></details>' : '';
  return information + owner + deletion;
}

function ownerUsageView({days, daily_totals, months, runs, caps}) {
  const money = value => Number.isFinite(value) ? "$" + value.toFixed(6) : "Unavailable";
  const count = value => Number.isSafeInteger(value) ? value.toLocaleString() : "Unavailable";
  const tokens = item => count(item.input_tokens) + " input tokens · " + count(item.output_tokens) + " output tokens";
  const totals = item => count(item.calls) + " calls · estimated " + money(item.estimated_cost_usd) + " · " + tokens(item);
  const group = (title, rows, render, empty) => '<section><h3>' + title + '</h3>' +
    (rows.length ? '<ul class="lc-list">' + rows.map(row => '<li>' + render(row) + '</li>').join("") + '</ul>' : '<p>' + empty + '</p>') + '</section>';
  const tools = row => (row.tools || []).map(tool => {
    const parts = [tool.provider, tool.model];
    if (tool.model_version) parts.push("version " + tool.model_version);
    if (tool.requested_model && tool.requested_model !== tool.model) parts.push("requested " + tool.requested_model);
    return '<li>' + escapeHTML(parts.join(" · ")) + '</li>';
  }).join("");
  const capSummary = '<section><h3>Current spending caps</h3><p>' + escapeHTML(caps.month) + ' UTC · Monthly cap ' +
    money(caps.monthly_cap_usd) + ' · Remaining ' + money(caps.monthly_remaining_usd) + '</p><p>' +
    escapeHTML(caps.day) + ' UTC · Daily cap per account ' + money(caps.daily_cap_usd) + '</p></section>';
  return '<div data-owner-ai-usage>' + capSummary +
    group("Monthly totals", months, row => '<strong>' + escapeHTML(row.month) + ' UTC</strong><p>' + totals(row) + '</p>', "No monthly usage recorded.") +
    group("Daily totals", daily_totals, row => '<strong>' + escapeHTML(row.day) + ' UTC</strong><p>' + totals(row) + '</p>', "No daily usage recorded.") +
    group("Daily account totals", days, row => {
      const recorded = tools(row);
      return '<strong>' + escapeHTML(row.day) + ' UTC</strong><p>Account hash <code class="privacy-hash">' +
        escapeHTML(row.user_hash) + '</code></p><p>' + totals(row) + ' · Daily cap remaining ' + money(row.daily_remaining_usd) + '</p>' +
        (recorded ? '<ul aria-label="Recorded AI tools">' + recorded + '</ul>' : '');
    }, "No daily usage recorded.") +
    group("Agent runs", runs, row => '<strong>' + escapeHTML(agentName(row.agent)) + '</strong><p>' + escapeHTML(row.started) +
      ' · ' + escapeHTML(row.status) + '</p><p>Project ' + escapeHTML(row.project_id) + ' · Run ' + escapeHTML(row.run_id) +
      '</p><p>Account hash <code class="privacy-hash">' + escapeHTML(row.user_hash) + '</code></p><p>' +
      tokens(row) + ' · Estimated run cost ' + money(row.cost_usd) + '</p>', "No agent runs recorded.") + '</div>';
}

async function openPrivacy(id) {
  content.innerHTML = '<header class="home-head"><h1 class="section-title">Your data and privacy.</h1>' +
    '<a class="quiet" href="#home">Back to my projects</a></header>' +
    '<div data-privacy><p role="status">Loading your workspace details…</p><p role="alert" class="form-error"></p>' +
    '<div data-privacy-view></div></div>';
  const host = content.querySelector("[data-privacy]");
  const status = host.querySelector("[role=status]"), error = host.querySelector("[role=alert]");
  try {
    const [state, project] = await Promise.all([api("/api/privacy"),
      /^[a-f0-9]{12}$/.test(id || "") ? api(lcPath(id)).catch(() => null) : null]);
    if (!host.isConnected) return;
    status.textContent = "";
    host.querySelector("[data-privacy-view]").innerHTML = privacyView(state, project);
    const usage = host.querySelector("[data-owner-usage]");
    usage?.addEventListener("toggle", async () => {
      if (!usage.open) return;
      const details = usage.querySelector("div");
      details.textContent = "Loading usage…";
      try {
        const report = await api("/api/owner/ai-usage");
        if (host.isConnected) details.innerHTML = ownerUsageView(report);
      } catch (problem) { if (host.isConnected) details.textContent = problem.message; }
    });
    host.querySelector("[data-account-export]")?.addEventListener("click", async event => {
      if (!window.confirm("Download your complete private workspace, including any investigator-only allocation keys? Each included key download is recorded in its project notebook.")) return;
      const button = event.currentTarget;
      button.disabled = true;
      error.textContent = "";
      status.textContent = "Preparing your account download…";
      try {
        await downloadConfirmedFile("/api/privacy/export", "hippo-account.zip");
      } catch (problem) { if (host.isConnected) error.textContent = problem.message; }
      finally {
        if (host.isConnected) { status.textContent = ""; button.disabled = false; }
      }
    });
    host.addEventListener("submit", async event => {
      const form = event.target.closest("[data-privacy-delete]");
      if (!form) return;
      event.preventDefault();
      const button = event.submitter || form.querySelector("button");
      const mode = form.dataset.privacyDelete;
      const confirm = form.elements.confirm.value;
      error.textContent = "";
      button.disabled = true;
      status.textContent = "Deleting the selected data…";
      if (mode === "all") deletingAccount = true;
      try {
        await api("/api/privacy/delete-" + mode, {confirm, ...(mode === "project" ? {id: project.id} : {})});
        if (mode === "all") {
          sessionStorage.removeItem("evolab-tour-step");
          localStorage.removeItem("evolab-project");
          location.replace("/cdn-cgi/access/logout");
        } else if (host.isConnected) {
          void refresh();
          location.hash = "home";
          noticeText("The project was deleted.");
        }
      } catch (problem) {
        if (mode === "all") deletingAccount = false;
        if (host.isConnected) error.textContent = problem.message;
      } finally {
        if (host.isConnected) {
          button.disabled = false;
          status.textContent = "";
        }
      }
    });
  } catch (problem) {
    if (host.isConnected) {
      status.textContent = "";
      error.textContent = problem.message;
    }
  }
}

async function downloadConfirmedFile(url, filename) {
  const response = await fetch(url, {method:"POST", headers:{"Content-Type":"application/json"},
    body:JSON.stringify({confirm:true})});
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}));
    throw new Error(detail.error || "The download could not be prepared.");
  }
  writeDownloadBlob(await response.blob(), filename);
}

function dataFlowView(policy) {
  const classes = policy.classes.map(row => {
    const steps = [
      ["Browser", row.browser, row.server_origin ? "x" : ""],
      [row.server_origin ? "hippo server (origin)" : "hippo server", row.server,
        row.server_origin ? "" : (row.to_server ? "arrow-right" : "x")],
      ["AI provider", row.ai, row.to_ai ? "arrow-right" : "x"],
    ];
    return '<li><h3>' + escapeHTML(row.name) + '</h3><p>' + escapeHTML(row.description) + '</p>' +
      '<ol class="data-steps" aria-label="Data flow">' + steps.map(([place, rule, symbol]) => '<li>' +
        (symbol ? '<span aria-hidden="true">' + uiIcon(symbol) + '</span> ' : '') +
        '<strong>' + place + '</strong>' + escapeHTML(rule) + '</li>').join("") + '</ol></li>';
  });
  return '<p>' + escapeHTML(policy.installation) + '</p><ol class="data-flows">' + classes.join("") + '</ol>';
}

async function openDataFlow(id) {
  content.innerHTML = '<header class="home-head"><h1 class="section-title">Where your data goes</h1>' +
    '<a class="quiet" href="/privacy">Privacy notice</a></header><div data-flow-view><p role="status">Loading data policy…</p></div>';
  const host = content.querySelector("[data-flow-view]");
  try {
    const [policy, projects] = await Promise.all([api("/api/data-policy"), api("/api/research-projects")]);
    if (!host.isConnected) return;
    const project = projects.find(p => p.id === id);
    const choose = projects.length ? '<details class="lc-disclosure data-flow-project"><summary>' +
      (project ? 'Project · ' + escapeHTML(project.question) : 'Choose a project') + '</summary><ul class="lc-list">' +
      projects.map(p => '<li><a href="#data-flow/' + encodeURIComponent(p.id) + '"' +
        (p.id === project?.id ? ' aria-current="page"' : '') + '>' + escapeHTML(p.question) + '</a></li>').join("") +
      '</ul></details>' : '<p>Create a project to see its AI activity here.</p>';
    host.innerHTML = lcPanel("Data policy", dataFlowView(policy)) + lcPanel("Project AI activity", choose + (project ? aiLogDrawer() : ""));
    if (project) mountAiLog(host.querySelector("[data-ai-log]"), lcPath(project.id));
  } catch (error) { if (host.isConnected) host.textContent = error.message; }
}

function feedbackLocation(hash) {
  const [page, , stage] = hash.replace(/^#/, "").split("/");
  return {page: page || "home", stage: page === "research" ? stage || "project" : ""};
}

function mountSiteFeedback() {
  const dialog = document.querySelector("#feedback-dialog");
  const trigger = document.querySelector("[data-site-feedback]");
  if (!dialog || !trigger) return;
  const form = dialog.querySelector("form");
  const error = dialog.querySelector("[role=alert]");
  trigger.addEventListener("click", () => {
    error.textContent = "";
    dialog.showModal();
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const button = event.submitter || form.querySelector("[type=submit]");
    if (button.disabled) return;
    button.disabled = true;
    error.textContent = "";
    try {
      await api("/api/feedback", {comment: form.elements.comment.value.trim(), ...feedbackLocation(location.hash)});
      form.reset();
      dialog.close();
      noticeText("Feedback saved. Thank you.");
    } catch (problem) {
      error.textContent = problem.message;
    } finally {
      button.disabled = false;
    }
  });
}
