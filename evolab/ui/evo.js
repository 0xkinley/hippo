"use strict";

let evoLoad = 0;

function evoNotebook(entries) {
  if (!entries.length) return '<p>Approved actions and virtual lab checks will appear here.</p>';
  return '<ol class="evo-notebook">' + entries.map(entry =>
    '<li><b>' + escapeHTML(entry.action) + '</b><small>' + escapeHTML(entry.tool) + ' · ' +
    escapeHTML(new Date(entry.at).toLocaleString()) + '</small>' +
    (entry.data_kind ? '<span class="evo-stamp">' + escapeHTML(entry.data_kind) + '</span>' : '') +
    '<p>' + escapeHTML(entry.result) + '</p></li>').join("") + '</ol>';
}

function evoView(next, notes, stage) {
  const alternatives = next.alternatives?.length ? '<ul class="evo-alternatives">' + next.alternatives.map(item =>
    '<li><strong>' + escapeHTML(item.label) + '</strong><p>' + escapeHTML(item.reason) + '</p></li>').join("") + '</ul>' : '';
  const action = next.stage ? '<button class="' + (stage ? 'quiet' : 'primary') +
    '" type="button" data-evo-approve>' + escapeHTML(next.label) + '</button>' : '';
  return '<aside class="evo-card" aria-label="Evo’s next step"><span class="evo-avatar" aria-hidden="true"><i></i></span>' +
    '<div class="evo-bubble"><div class="evo-intro"><b>Evo</b><span>Next step</span></div><p>' + escapeHTML(next.reason) + '</p>' +
    alternatives + '<div class="evo-actions">' + action +
    '<details><summary>Project notebook</summary><div data-evo-notebook>' + evoNotebook(notes) + '</div></details></div>' +
    '<p class="form-error" role="alert"></p><div class="evo-reply" role="status" hidden></div></div></aside>';
}

async function mountEvo(project, stage, live) {
  const header = content.querySelector(".lc-header");
  if (!header || !live()) return;
  const token = ++evoLoad;
  const page = stage || "project";
  let state;
  try {
    state = await api(lcPath(project.id, "/evo/" + encodeURIComponent(page)));
  } catch {
    return;
  }
  if (token !== evoLoad || !live() || !header.isConnected) return;
  const current = content.querySelector(".evo-card");
  const suggestion = JSON.stringify(state.next);
  if (current?.dataset.suggestion === suggestion) return;
  if (current) current.outerHTML = evoView(state.next, state.notebook, stage);
  else {
    const position = content.querySelector("[data-evo-anchor]") || header;
    position.insertAdjacentHTML("afterend", evoView(state.next, state.notebook, stage));
  }
  const card = content.querySelector(".evo-card");
  card.dataset.suggestion = suggestion;
  const button = card.querySelector("[data-evo-approve]");
  button?.addEventListener("click", async () => {
    button.disabled = true;
    const error = card.querySelector(".form-error");
    error.textContent = "";
    try {
      const step = await api(lcPath(project.id, "/evo/approve"), {key: state.next.key, page});
      if (!live()) return;
      if (page === "write" && step.stage === "write") {
        openWriteTarget(step.section);
        await refreshEvoNotebook(project, live);
        return;
      }
      location.hash = lcHref(project.id, step.stage === "project" ? "" :
        step.section ? step.stage + "/" + encodeURIComponent(step.section) : step.stage);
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
