"use strict";

function evoNotebook(entries) {
  if (!entries.length) return '<p>Approved actions and virtual lab checks will appear here.</p>';
  return '<ol class="evo-notebook">' + entries.map(entry =>
    '<li><b>' + escapeHTML(entry.action) + '</b><small>' + escapeHTML(entry.tool) + ' · ' +
    escapeHTML(new Date(entry.at).toLocaleString()) + '</small>' +
    (entry.data_kind ? '<span class="evo-stamp">' + escapeHTML(entry.data_kind) + '</span>' : '') +
    '<p>' + escapeHTML(entry.result) + '</p></li>').join("") + '</ol>';
}

function evoView(next, notes, stage) {
  return '<aside class="evo-card" aria-label="Evo’s next step"><span class="evo-avatar" aria-hidden="true"><i></i></span>' +
    '<div class="evo-bubble"><div class="evo-intro"><b>Evo</b><span>Next step</span></div><p>' + escapeHTML(next.reason) + '</p>' +
    '<div class="evo-actions"><button class="' + (stage ? 'quiet' : 'primary') +
    '" type="button" data-evo-approve>' + escapeHTML(next.label) + '</button>' +
    '<details><summary>Project notebook</summary><div data-evo-notebook>' + evoNotebook(notes) + '</div></details></div>' +
    '<p class="form-error" role="alert"></p><div class="evo-reply" role="status" hidden></div></div></aside>';
}

async function mountEvo(project, stage, live) {
  const header = content.querySelector(".lc-header");
  if (!header) return;
  let state;
  try {
    state = await api(lcPath(project.id, "/evo"));
  } catch {
    return;
  }
  if (!live() || !header.isConnected) return;
  const current = content.querySelector(".evo-card");
  if (current?.dataset.stepKey === state.next.key) return;
  if (current) current.outerHTML = evoView(state.next, state.notebook, stage);
  else {
    const position = content.querySelector("[data-evo-anchor]") || header;
    position.insertAdjacentHTML("afterend", evoView(state.next, state.notebook, stage));
  }
  const card = content.querySelector(".evo-card");
  card.dataset.stepKey = state.next.key;
  const button = card.querySelector("[data-evo-approve]");
  button.addEventListener("click", async () => {
    button.disabled = true;
    const error = card.querySelector(".form-error");
    error.textContent = "";
    try {
      const step = await api(lcPath(project.id, "/evo/approve"), {key: state.next.key});
      if (!live()) return;
      if (step.stage !== stage) {
        location.hash = lcHref(project.id, step.stage);
      } else {
        await refreshEvoNotebook(project, live);
        const selector = {ask:"#lc-ask", know:"#lc-job", design:"#m2-design-stage", simulate:"#m2-sim-stage"}[stage];
        const target = content.querySelector(selector);
        if (target) {
          target.setAttribute("tabindex", "-1");
          target.focus();
        }
      }
    } catch (problem) {
      if (live()) error.textContent = problem.message;
    } finally {
      button.disabled = false;
    }
  });
}

async function refreshEvoNotebook(project, live) {
  const host = content.querySelector("[data-evo-notebook]");
  if (!host) return;
  try {
    const data = await api(lcPath(project.id, "/evo"));
    if (live() && host.isConnected) host.innerHTML = evoNotebook(data.notebook);
  } catch {
    // A notebook refresh must not hide the simulation response.
  }
}

async function askEvoWhatIf(project, scenario, live) {
  const outcome = await api(lcPath(project.id, "/simulate/what-if"), {...scenario, via: "evo"});
  if (!live()) return;
  const bubble = content.querySelector(".evo-reply");
  if (bubble) {
    bubble.innerHTML = '<span class="evo-stamp">' + escapeHTML(outcome.data_kind) + '</span><p>' +
      escapeHTML(outcome.message) + '</p>';
    bubble.hidden = false;
    bubble.scrollIntoView({block:"nearest"});
  }
  await refreshEvoNotebook(project, live);
  return outcome;
}
