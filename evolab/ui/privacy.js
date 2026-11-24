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
      "Projects, drafts, and feedback are stored on the server in your own workspace. The hosted pilot uses demo and public data." :
      "Projects, drafts, and feedback are stored in the EvoLab workspace on this computer.") + '</p>' +
    '<p>EvoLab does not use uploads to train its AI models. When you choose a prediction study, its statistical model is fitted in your workspace. Review the source details before using evidence or AI tools.</p>' +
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
  return information + deletion;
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
