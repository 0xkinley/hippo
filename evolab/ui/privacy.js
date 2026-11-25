"use strict";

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
      "Projects, drafts, and feedback are stored in the EvoLab workspace on this computer.") + '</p>' +
    '<p>Clinical records and exact results stay in the open browser tab. Saving sends only a disclosure-controlled result package. Keep your own file to re-run the analysis.</p>' +
    '<p>When you request AI help, Evo can share relevant research text, public sources and eligible summary results. ' +
    'Lab and patient rows are excluded. Open “What Evo shared with AI” in a project to review its requests.</p>' +
    usage);
  const controls = [];
  if (project) {
    controls.push('<form data-privacy-delete="project"><h3>Delete this project</h3><p>' + escapeHTML(project.question) +
      '</p><p>This deletes the project, its measurements, and drafts. Linked standalone studies and datasets have their own records.</p>' +
      '<label>Type DELETE to confirm<input name="confirm" autocomplete="off" required pattern="DELETE"></label>' +
      '<button class="secondary" type="submit">Delete project</button></form>');
  }
  if (state.deletion_available) {
    controls.push('<form data-privacy-delete="all"><h3>Delete all my data</h3><p>This clears your workspace, including projects and feedback.</p>' +
      '<label>Type DELETE ALL to confirm<input name="confirm" autocomplete="off" required pattern="DELETE ALL"></label>' +
      '<button class="secondary" type="submit">Delete all my data</button></form>');
  }
  const deletion = controls.length ? lcPanel("Data controls", '<div class="privacy-controls">' + controls.join("") + '</div>') : "";
  const owner = state.ai_usage_available ? '<details class="lc-disclosure" data-owner-usage><summary>AI usage by day and account</summary>' +
    '<div aria-live="polite"></div></details>' : '';
  return information + owner + deletion;
}

function ownerUsageView(rows) {
  if (!rows.length) return '<p>No AI usage has been recorded.</p>';
  return '<ul class="lc-list">' + rows.map(row => '<li><strong>' + escapeHTML(row.day) + ' UTC</strong><p>Account hash ' +
    '<code class="privacy-hash">' + escapeHTML(row.user_hash) + '</code></p><p>' + escapeHTML(row.calls) +
    ' calls · estimated $' + escapeHTML(Number(row.estimated_cost_usd).toFixed(6)) + '</p></li>').join('') + '</ul>';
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
        const rows = await api("/api/owner/ai-usage");
        if (host.isConnected) details.innerHTML = ownerUsageView(rows);
      } catch (problem) { if (host.isConnected) details.textContent = problem.message; }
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
      try {
        await api("/api/privacy/delete-" + mode, {confirm, ...(mode === "project" ? {id: project.id} : {})});
        if (!host.isConnected) return;
        if (mode === "all") sessionStorage.removeItem("evolab-tour-step");
        void refresh();
        location.hash = "home";
        noticeText(mode === "all" ? "Your workspace was cleared." : "The project was deleted.");
      } catch (problem) {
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
