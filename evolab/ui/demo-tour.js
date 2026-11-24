"use strict";

const demoTourSteps = [
  {stage:"ask", title:"Start with a question.",
    description:"Ask records the comparison and outcome. This project starts from a fictional question, with generated practice measurements.",
    link:"Open the project"},
  {stage:"know", title:"Check what is already known.",
    description:"Know keeps the evidence and gaps together. Use saved publications to justify a real study. This practice project skips the literature search.",
    link:"See the project stages"},
  {stage:"design", title:"Lock the comparison you want to test.",
    description:"Design records the groups, measurement, and analysis before data arrive. The practice design is already locked.",
    link:"Open the practice design"},
  {stage:"analyse", title:"Read the results and check the figures.",
    description:"Analyse uses the plan locked in Design. Open the saved practice results to see the group comparison and figure options.",
    link:"Open Analyse"},
  {stage:"write", title:"Build the manuscript from the results outward.",
    description:"Write starts with figures and results. You can review, edit, and accept each section. The practice draft leaves measured findings blank.",
    link:"Open Write"},
];

function demoTourView(projectId, current) {
  const page = demoTourSteps[current], final = current === demoTourSteps.length - 1;
  const path = ["ask","know"].includes(page.stage) ? lcHref(projectId) : lcHref(projectId, page.stage);
  const trail = demoTourSteps.map((step, index) => '<li' +
    (index === current ? ' aria-current="step"' : "") + ' title="' + escapeHTML(step.stage) + '">' +
    stageSticker(step.stage) + '<span>' + escapeHTML(step.stage[0].toUpperCase() + step.stage.slice(1)) + '</span></li>').join("");
  return '<ol class="tour-trail" aria-label="Tour steps">' + trail + '</ol>' +
    '<section class="panel lc-panel tour-page"><div class="panel-head"><div><h2 id="tour-step" tabindex="-1">' +
    escapeHTML(page.title) + '</h2></div></div><div class="panel-body"><p>' + escapeHTML(page.description) + '</p>' +
    '<div class="write-actions"><a class="secondary" href="' + path + '">' + page.link + '</a></div>' +
    '<div class="write-actions">' +
    (current ? '<button type="button" class="quiet" data-tour-step="' + (current - 1) + '">Previous step</button>' : '') +
    (final ? '<a class="primary" href="' + lcHref(projectId) + '">Finish at the practice project</a>' :
      '<button type="button" class="primary" data-tour-step="' + (current + 1) + '">Next step</button>') +
    '<a class="quiet" href="#home">Back to my projects</a></div></div></section>';
}

function openDemoTour() {
  const saved = lifecycleProjects.find(project => project.demo);
  let projectId = saved?.id;
  let step = Number(sessionStorage.getItem("evolab-tour-step"));
  if (!Number.isInteger(step) || step < 0 || step >= demoTourSteps.length) step = 0;
  content.innerHTML = '<header class="home-head"><h1 class="section-title">Try EvoLab in a minute.</h1>' +
    '<p class="lab-stamp" data-source="synthetic">SYNTHETIC · practice project</p></header>' +
    '<div data-tour><p role="status" data-tour-status></p><p role="alert" class="form-error"></p><div data-tour-view></div></div>';
  const host = content.querySelector("[data-tour]");
  const view = host.querySelector("[data-tour-view]");
  const status = host.querySelector("[data-tour-status]");
  const error = host.querySelector("[role=alert]");
  function paint(focus = false) {
    view.innerHTML = projectId ? demoTourView(projectId, step) : lcPanel("Open a practice project",
      '<p>Try the workflow with generated measurements. The project stays in your workspace.</p>' +
      '<div class="write-actions"><button class="primary" type="button" data-tour-start>Start the tour</button>' +
      '<a class="quiet" href="#home">Back to my projects</a></div>');
    if (focus) view.querySelector("#tour-step")?.focus();
  }
  host.addEventListener("click", async event => {
    const button = event.target.closest("button");
    if (!button) return;
    if (button.hasAttribute("data-tour-step")) {
      step = Number(button.dataset.tourStep);
      sessionStorage.setItem("evolab-tour-step", step);
      paint(true);
    } else if (button.hasAttribute("data-tour-start")) {
      button.disabled = true;
      status.textContent = "Generating a practice experiment…";
      error.textContent = "";
      try {
        const project = await api("/api/research-projects/demo", {});
        if (!host.isConnected) return;
        projectId = project.id;
        paint(true);
        void refresh();
      } catch (problem) {
        if (host.isConnected) error.textContent = problem.message;
      } finally {
        button.disabled = false;
        status.textContent = "";
      }
    }
  });
  paint();
}
