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
  const partialEvidence = stage === "know" && Boolean(next.coverage);
  const alternatives = next.alternatives?.length ? '<ul class="evo-alternatives">' + next.alternatives.map(item =>
    '<li><strong>' + escapeHTML(item.label) + '</strong><p>' + escapeHTML(item.reason) + '</p></li>').join("") + '</ul>' : '';
  const action = next.stage ? '<button class="' + (stage && !partialEvidence ? 'quiet' : 'primary') +
    '" type="button" data-evo-approve>' + escapeHTML(next.label) + '</button>' : '';
  return '<aside class="evo-card" aria-label="Hippo’s next step"><span class="evo-avatar" aria-hidden="true"><i></i></span>' +
    '<div class="evo-bubble"><div class="evo-intro"><b>Hippo</b><span>' +
    (partialEvidence ? 'Verified evidence available' : 'Next step · rules') + '</span></div><p>' + escapeHTML(next.reason) + '</p>' +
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
  const next = stage === "analyse" && project.study_type === "clinical_retrospective" && state.next.stage === "write" ?
    {...state.next, stage:null, reason:state.next.reason + " Use Go ahead to keep your records open in this tab."} : state.next;
  const suggestion = JSON.stringify(next);
  if (current?.dataset.suggestion === suggestion) {
    void mountAgentFeed(project, page, live, current);
    return;
  }
  if (current) current.outerHTML = evoView(next, state.notebook, stage);
  else {
    const position = content.querySelector("[data-evo-anchor]") || header;
    position.insertAdjacentHTML("afterend", evoView(next, state.notebook, stage));
  }
  const card = content.querySelector(".evo-card");
  card.dataset.suggestion = suggestion;
  void mountAgentFeed(project, page, live, card);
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

const agentLabel = "AI agent · check before relying";
const agentNames = {evo:"Hippo", project_summariser:"Project summariser", search_strategist:"Search strategist",
  novelty_checker:"Novelty checker", extractor:"Extractor", verifier:"Verifier", quality_appraiser:"Quality appraiser",
  feasibility_planner:"Feasibility planner", statistician:"Statistician", devils_advocate:"Devil’s advocate", ethics_officer:"Ethics officer",
  data_qa:"Data QA", analysis_auditor:"Analysis auditor", interpreter:"Interpreter", claim_checker:"Claim checker", journal_matcher:"Journal matcher",
  methods_reviewer:"Methods and statistics reviewer", domain_reviewer:"Domain expert",
  relevance_reviewer:"Clinical or translational relevance reviewer", frame_shortlist:"Shortlist suggestions",
  frame_gap_checker:"Gap check", frame_devils_advocate:"Devil’s advocate", brief_writer:"Brief writer"};
const agentIcons = {
  evo:uiIcon("sparkles", 20), novelty_checker:uiIcon("scan-search", 20), ethics_officer:uiIcon("shield-check", 20),
  search_strategist:uiIcon("search", 20), interpreter:uiIcon("brain", 20), extractor:uiIcon("ruler", 20),
};
const agentInProgress = run => ["queued","running","stopping"].includes(run.status);

function agentStatus(status) {
  if (status === "done") return "Done";
  return agentInProgress({status}) ? "Working…" : "Needs your input";
}

function agentName(key) {
  return Object.hasOwn(agentNames, key) ? agentNames[key] : String(key || "Agent").replaceAll("_", " ");
}

// Receipts from old runs have the same tool identifiers as current ones. Give
// them a reader-facing name without changing their stored evidence or IDs.
const agentReceiptNames = {
  count_records:"Record count", get_project:"Project record", propose:"Proposed note",
  pubmed_search:"PubMed search", europepmc_search:"Europe PMC search", trials_search:"ClinicalTrials.gov search",
  read_abstract:"Article abstract", read_full_text:"Article full text", extract_fields:"Extracted study details",
  compare_design:"Design comparison", power:"Sample size calculation", verified_design_power:"Power calculation",
  virtual_mouse_forecast:"Simulated outcome", run_locked_analysis:"Prespecified analysis", get_analysis:"Saved analysis",
  appraisal_sources:"Studies for appraisal", assess_bias:"Risk of bias assessment", novelty_design:"Study design",
  compare_novelty_methods:"Published methods comparison", index_novelty_methods:"Published methods",
  select_novelty_fields:"Design differences", search_novelty_variation:"Alternative design search",
  search_variant:"Literature search", search_yield:"Combined search results", extraction_targets:"Papers for extraction",
  read_measurement_source:"Measurement source", feasibility_inputs:"Local planning assumptions", cost_lookup:"Study funding",
  feasibility_calc:"Feasibility estimate", inspect_study_design:"Study design", ethics_checklist:"Ethics checklist",
  assumption_checks:"Analysis assumptions", alternative_analysis:"Sensitivity analysis",
  quality_summaries:"Data quality checks", quality_reference_ranges:"Published reference ranges",
  read_result_context:"Interpretation of results", compare_result_literature:"Comparison with published results",
  inspect_manuscript_claims:"Manuscript claims", open_claim_paper:"Cited paper", assess_manuscript_claims:"Claim assessment",
  panel_read_draft:"Manuscript excerpts", panel_read_section:"Manuscript section",
  journal_search_profile:"Journal search criteria", search_journal_studies:"Comparable publications"
};

function agentReceiptName(receipt) {
  if (receipt.tool === "call_subagent") {
    const name = receipt.value?.name || receipt.arguments?.name;
    if (name === "feasibility_planner") return "Feasibility report";
    return Object.hasOwn(agentNames, name) ? agentNames[name] + " report" : "Specialist report";
  }
  return Object.hasOwn(agentReceiptNames, receipt.tool) ? agentReceiptNames[receipt.tool] : "Evidence";
}

// Stored result_summary is usually a truncated JSON preview. Only prose belongs in a step or source excerpt.
function agentProse(value) {
  return typeof value === "string" && !/^\s*(?:[\[{]|```)|\{\s*"[^"]+"\s*:|\[\s*\{/.test(value) ? value.trim() : "";
}

function agentReceiptSummary(receipt) {
  const value = receipt.value || {};
  if (receipt.tool === "call_subagent") {
    const name = value.name || receipt.arguments?.name;
    const specialist = Object.hasOwn(agentNames, name) ? agentNames[name] : "The specialist";
    const headline = agentProse(value.output?.headline) || agentProse(value.output?.summary);
    if (value.status === "done") return specialist + " finished." + (headline ? " " + headline : "");
    return specialist + " report · " + agentStatus(value.status);
  }
  const provenance = agentReceiptName(receipt);
  const records = value.papers || value.trials || value.candidates;
  if (Array.isArray(records)) {
    const unit = value.trials ? "trial" : "paper";
    return provenance + " returned " + records.length + " " + unit + (records.length === 1 ? "." : "s.");
  }
  if (receipt.tool === "search_yield" && Number.isInteger(value.unique))
    return "After removing duplicates, the search returned " + value.unique + (value.unique === 1 ? " record." : " records.");
  if (receipt.tool === "count_records" && Number.isInteger(value.total) && Number.isInteger(value.matched))
    return value.matched + " of " + value.total + " records matched.";
  if (receipt.tool === "power" && Number.isInteger(value.n_per_group))
    return "The calculation calls for " + value.n_per_group + " per group.";
  if (receipt.tool === "assess_bias" && agentProse(value.risk))
    return "Risk of bias was rated " + value.risk + ".";
  if (receipt.tool === "propose") return "A draft note is ready for a researcher to review.";
  const statement = agentProse(value.headline) || agentProse(value.summary) || agentProse(value.reason) ||
    agentProse(value.sentences?.effect) || agentProse(value.statements?.[0]);
  if (statement) return statement;
  if (typeof value.confirmed === "boolean")
    return value.confirmed ? "The researcher confirmed the local planning assumptions." : "The local planning assumptions still need confirmation.";
  if (Array.isArray(value.pubmed) && Array.isArray(value.europe_pmc))
    return "The search returned " + value.pubmed.length + " PubMed and " + value.europe_pmc.length + " Europe PMC records.";
  if (agentProse(value.title)) return "Read “" + value.title + "”.";
  if (agentProse(value.question)) return "Read the saved research question.";
  const collections = {checks:"check", claims:"claim", decisions:"claim decision", passages:"passage",
    sections:"section", fields:"study detail", items:"checklist item", comparisons:"comparison", matches:"comparison",
    outcomes:"outcome", analyses:"analysis record", options:"method detail", anchors:"source reference"};
  for (const [field, label] of Object.entries(collections)) {
    const entries = value[field];
    if (entries && typeof entries === "object") {
      const count = Object.keys(entries).length;
      return "Reviewed " + count + " " + label + (count === 1 ? "." : "s.");
    }
  }
  return agentProse(receipt.summary) || provenance + " reviewed.";
}

function agentReceiptButtons(run, ids) {
  return (ids || []).map(id => {
    const receipt = (run.receipts || []).find(item => item.id === id);
    if (!receipt) return "";
    return '<button type="button" class="agent-receipt" data-agent-receipt="' + escapeHTML(id) +
      '" data-agent-run="' + escapeHTML(run.id) + '">' + escapeHTML(agentReceiptName(receipt)) + '</button>';
  }).join("");
}

function agentSteps(run) {
  if (!run.steps?.length) return "";
  return '<ol class="agent-steps">' + run.steps.map(step => {
    const receipt = run.receipts?.find(item => item.id === step.receipt_id);
    const status = agentStatus(step.status);
    const result = receipt ? agentReceiptSummary(receipt) : agentProse(step.result_summary) || status;
    return '<li><p>' + escapeHTML(agentProse(step.step_note) || agentReceiptName(receipt || step)) + '</p>' +
      (result ? '<p class="agent-detail">' + escapeHTML(result) + '</p>' : '') +
      (receipt ? agentReceiptButtons(run, [receipt.id]) : '') + '</li>';
  }).join("") + '</ol>';
}

function agentEvidenceValue(value) {
  if (Array.isArray(value)) {
    return value.length ? '<ul>' + value.map(item => '<li>' + agentEvidenceValue(item) + '</li>').join("") + '</ul>' : "None";
  }
  if (value && typeof value === "object") {
    return '<dl>' + Object.entries(value).map(([key, item]) => '<dt>' + escapeHTML(agentName(key)) +
      '</dt><dd>' + agentEvidenceValue(item) + '</dd>').join("") + '</dl>';
  }
  if (typeof value === "string") return escapeHTML(agentProse(value) || "See the source receipt.");
  return escapeHTML(value ?? "Unreported");
}

function agentFindings(run) {
  const output = run.final_output || run.output;
  if (!output) return "";
  const findings = (output.findings || []).map(finding => '<li><p>' + escapeHTML(finding.text) + '</p>' +
    '<small>' + escapeHTML(agentName(finding.agent)) + '</small> ' + agentReceiptButtons(run, finding.receipts) + '</li>').join("");
  const conflicts = (output.conflicts || []).map(conflict => '<section class="agent-conflict"><h5>Researcher decision</h5><small>' +
    escapeHTML((conflict.agents || []).map(agentName).join(" / ")) + '</small><p>' + escapeHTML(conflict.text) +
    '</p>' + agentReceiptButtons(run, conflict.receipts) + '</section>').join("");
  const name = run.spec || run.name;
  const estimate = name === "feasibility_planner" && run.receipts?.findLast(r =>
    r.tool === "feasibility_calc" && output.receipts?.includes(r.id));
  const calculation = estimate ? '<p>Planning sheet revision ' + escapeHTML(estimate.value.sheet_revision) +
    ' · Design revision ' + escapeHTML(estimate.value.design_revision) + '</p>' + feasibilityResult(estimate.value) : "";
  const action = name === "search_strategist" && run.status === "done" ?
    '<button type="button" class="secondary" data-agent-action="screen-search" data-agent-run="' +
    escapeHTML(run.id) + '">Send records to Know screening</button>' : '';
  const evidence = (output.receipts || []).length ? agentReceiptButtons(run, output.receipts) : "";
  const verdictLabel = {analysis_auditor:"Audit verdict", novelty_checker:"Novelty verdict", feasibility_planner:"Feasibility verdict"};
  const verdict = output.verdict ? '<p><strong>' + (verdictLabel[name] || "Verdict") +
    '</strong> · ' + escapeHTML(agentName(output.verdict)) + '</p>' :
    output.adequacy ? '<p><strong>Search adequacy</strong> · ' + escapeHTML(output.adequacy) + '</p>' : "";
  const details = Object.entries(output).filter(([key]) =>
    !["headline","findings","conflicts","proposals","next_action","receipts","adequacy","verdict"].includes(key));
  const journals = name === "journal_matcher" && output.journals?.length ? '<ol class="lc-list">' + output.journals.map(item =>
    '<li><strong>' + escapeHTML(item.journal) + '</strong><p>' + escapeHTML(item.reason) + '</p>' +
    (/^\d+$/.test(item.pmid) ? '<a rel="noopener noreferrer" target="_blank" href="https://pubmed.ncbi.nlm.nih.gov/' +
      item.pmid + '/">' + escapeHTML(item.title) + '</a>' : escapeHTML(item.title)) +
    '<p>' + escapeHTML(item.article_type) + ' · ' + escapeHTML(item.guideline) + '</p><p>' + escapeHTML(item.word_limit) + '</p>' +
    (item.policy_url?.startsWith("https://") ? '<a target="_blank" rel="noopener noreferrer" href="' +
      escapeHTML(item.policy_url) + '">Publisher instructions</a>' : '') + agentReceiptButtons(run,item.receipts) + '</li>').join("") + '</ol>' : "";
  const report = journals || (details.length ? '<details><summary>Evidence report</summary><dl>' + details.map(([key, value]) =>
    '<dt>' + escapeHTML(agentName(key)) + '</dt><dd>' + agentEvidenceValue(value) + '</dd>').join("") + '</dl></details>' : '');
  return (output.headline ? '<p class="agent-headline">' + escapeHTML(output.headline) + '</p>' : '') + calculation + verdict + report + evidence + action +
    (findings ? '<ul class="agent-findings">' + findings + '</ul>' : '') + conflicts +
    (output.next_action ? '<p><strong>Recommended next action</strong> ' + escapeHTML(output.next_action) + '</p>' : '');
}

function agentRunCard(run, nested = false) {
  const role = run.spec || run.name;
  const name = agentName(role);
  const icon = Object.hasOwn(agentIcons, role) ? agentIcons[role] : uiIcon("bot", 20);
  const status = agentStatus(run.status);
  const summary = '<span class="kit-step-title"><strong class="ui-icon-label">' + icon + escapeHTML(name) +
    '</strong><small>' + agentLabel + '</small></span><span class="kit-status" data-status="' +
    escapeHTML(run.status) + '">' + status + '</span>';
  const actions = !nested && !run.frame_trigger && (agentInProgress(run) ? ['stop','Stop'] :
    ["stopped","interrupted","incomplete","failed"].includes(run.status) ? ['retry','Retry'] : null);
  const controls = actions ? '<button type="button" class="secondary" data-agent-action="' + actions[0] +
    '" data-agent-run="' + escapeHTML(run.id) + '">' + actions[1] + '</button>' : '';
  const kinds = {synthetic:"Synthetic practice", simulated:"Simulated data", real:"Observed data"};
  const study = kinds[run.analysis_kind] ? '<p class="chart-stamp" data-kind="' + escapeHTML(run.analysis_kind) + '">' +
    kinds[run.analysis_kind] + (run.analysis_id ? ' · Saved analysis ' + escapeHTML(run.analysis_id) : '') + '</p>' : '';
  const steps = agentSteps(run);
  const details = nested && (run.steps?.length || 0) <= 5 ? steps : steps &&
    ('<details data-agent-disclosure="steps-' + escapeHTML(run.id) + '"><summary>' +
     escapeHTML(name) + '’s steps</summary>' + steps + '</details>');
  const children = run.children?.length ? '<div class="agent-children">' +
    run.children.map(child => agentRunCard(child, true)).join("") + '</div>' : '';
  const waiting = !nested && run.status === "running" && !run.stop_requested && run.rate_limit_message;
  const pause = waiting && (waiting.startsWith("Waiting for AI rate limit") ?
    "Hippo is busy with AI work. This task will continue automatically." : waiting);
  const body = (pause ? '<p class="agent-pause">' + escapeHTML(pause) + '</p>' : '') +
    study + details + children + agentFindings(run) + controls;
  if (nested) return '<details class="agent-child" data-agent-disclosure="' + escapeHTML(run.id) +
    '"><summary class="kit-row">' + uiIcon("chevron-right") + summary + '</summary><div class="agent-body">' + body + '</div></details>';
  return '<article class="agent-run"><div class="kit-row">' + summary +
    '</div><div class="agent-body">' + body + '</div></article>';
}

function findAgentRun(runs, id) {
  for (const run of runs || []) {
    if (run.id === id) return run;
    const child = findAgentRun(run.children, id);
    if (child) return child;
  }
}

function agentProposal(proposal, runs) {
  const run = findAgentRun(runs, proposal.run_id);
  const choices = proposal.status === "pending" ? ["Apply","Dismiss"] : proposal.status === "applying" ? ["Apply"] : [];
  const controls = choices.length ? '<div class="agent-actions">' + choices.map(verb =>
    '<button type="button" class="secondary" data-agent-action="' + verb.toLowerCase() +
    '" data-agent-proposal="' + escapeHTML(proposal.id) + '">' +
    (verb === "Apply" && proposal.kind === "ethics_text" ? "Add draft to notebook" : verb) + '</button>').join("") + '</div>' :
    '<small>' + escapeHTML(proposal.status === "applied" ? "Applied" : "Dismissed") + '</small>';
  const title = proposal.kind === "ethics_text" ? "Proposed ethics wording · " + agentName(proposal.payload.field) : "Proposed review note";
  return '<article class="agent-proposal"><h4>' + escapeHTML(title) + '</h4><small>' + agentLabel + '</small><p>' +
    escapeHTML(proposal.payload?.text) + '</p>' + (run ? agentReceiptButtons(run, proposal.receipts) : '') + controls + '</article>';
}

function agentFeed(state) {
  const runs = state.runs || [], proposals = state.proposals || [];
  const visible = runs.map(run => agentRunCard(run)).join("") + proposals.map(card => agentProposal(card, runs)).join("");
  return visible && '<h3>Agent activity</h3>' + visible;
}

function agentReceiptExcerpts(value = {}) {
  if (!value || typeof value !== "object") return [];
  if (Array.isArray(value.decisions)) {
    return value.decisions.flatMap(decision => {
      const evidence = Array.isArray(decision?.evidence) ? decision.evidence : [];
      return [decision?.reason, ...evidence.map(item => item?.quote)].map(agentProse).filter(Boolean);
    });
  }
  const rows = value.passages || value.sections || value.claims || value.papers || value.trials || [];
  const excerpts = Array.isArray(rows) ? rows.map(item => item?.text || item?.title) : Object.values(rows);
  return [value.question, value.text, ...excerpts].map(agentProse).filter(Boolean);
}

function agentReceiptDialog(dialog, receipt, name) {
  dialog.querySelector("h3").textContent = agentReceiptName(receipt);
  dialog.querySelector("small").textContent = name;
  dialog.querySelector("p").textContent = agentReceiptSummary(receipt);
  const excerpts = dialog.querySelector("[data-agent-excerpts]");
  excerpts.replaceChildren(...agentReceiptExcerpts(receipt.value).map(text => {
    const passage = dialog.ownerDocument.createElement("blockquote");
    passage.textContent = text;
    return passage;
  }));
  const nerd = dialog.querySelector("[data-agent-nerd]");
  nerd.open = false;
  const raw = nerd.querySelector("pre");
  raw.textContent = "";
  nerd.ontoggle = () => {
    const value = receipt.detail_value ?? receipt.value;
    raw.textContent = nerd.open ? (typeof value === "string" ? value : JSON.stringify(value, null, 2)) : "";
  };
  dialog.showModal();
}

let agentPanel = null;

function agentDesignSelection(page) {
  const id = page === "design" && globalThis.document?.querySelector("[data-agent-gap]")?.dataset.agentGap;
  if (id && /^[a-f0-9]{64}$/.test(id)) return {gap_id:id};
  const saved = page === "analyse" && globalThis.document?.querySelector("[data-agent-analysis]")?.dataset.agentAnalysis;
  return saved && /^[a-f0-9]{16}$/.test(saved) ? {analysis_id:saved} : {};
}

async function evoStageTrigger(id, page, trigger, analysisId, writing = {}) {
  // The server derives the project context. Browser form values and clinical records never enter this request.
  const panel = agentPanel?.id === id && agentPanel.host.isConnected ? agentPanel : null;
  if (panel?.available === false && page !== "write" && trigger !== "before_lock") return {status:"unavailable", reason:"AI reviews are unavailable."};
  try {
    const result = await api(lcPath(id, "/agents/start"), {page, trigger, ...writing,
      ...(page === "design" && trigger !== "before_lock" ? agentDesignSelection(page) : {}), ...(analysisId ? {analysis_id:analysisId} : {})});
    if (panel?.host.isConnected) {
      await panel.refresh();
      if (result.id && panel.runStatus?.(result.id)) result.status = panel.runStatus(result.id);
    }
    return result;
  } catch (error) {
    if (panel?.host.isConnected) panel.error.textContent = error.message;
  }
}

async function openAgentReceipt(projectId, runId, receiptId) {
  const panel = agentPanel;
  if (!panel?.host.isConnected || panel.id !== projectId) return false;
  const feed = await api(lcPath(projectId, "/agents"));
  if (!panel.host.isConnected) return false;
  const run = findAgentRun(feed.runs, runId);
  const receipt = run?.receipts.find(r => r.id === receiptId);
  if (!receipt) return false;
  agentReceiptDialog(panel.host.querySelector("dialog"), receipt, agentName(run.spec || run.name));
  return true;
}

async function mountAgentFeed(project, page, live, anchor) {
  if (!anchor.isConnected || !live()) return;
  if (agentPanel?.host.isConnected && agentPanel.id === project.id && agentPanel.page === page) return;
  anchor.insertAdjacentHTML("afterend", '<section class="agent-workspace panel" aria-label="Ask Hippo" data-agent-panel>' +
    '<form class="agent-question"><label><strong class="ui-icon-label">' + agentIcons.evo + 'Ask Hippo</strong><textarea name="request" rows="2" maxlength="500" required ' +
    'placeholder="What should I check next?"></textarea></label><div class="agent-actions"><button type="submit" class="secondary" disabled>' +
    'Ask Hippo</button>' + (page === "analyse" ? '<button type="button" class="quiet" data-agent-qa disabled>Check saved data quality</button>' : '') +
    '<small data-agent-availability>Checking AI availability…</small></div></form><p class="form-error" role="alert"></p>' +
    '<span class="sr-only" role="status"></span><section data-agent-feed></section><dialog aria-label="Receipt" class="agent-receipt-drawer">' +
    '<div class="dialog-head"><h3>Receipt</h3><form method="dialog"><button class="close" aria-label="Close receipt">' + uiIcon("x") + '</button></form></div>' +
    '<small></small><p></p><div data-agent-excerpts></div>' +
    '<details data-agent-nerd><summary>Nerd mode · raw result</summary><pre></pre></details></dialog></section>');
  const host = anchor.nextElementSibling, form = host.querySelector(".agent-question"), feed = host.querySelector("[data-agent-feed]");
  const error = host.querySelector('[role="alert"]'), availability = host.querySelector("[data-agent-availability]");
  const status = host.querySelector('[role="status"]'), button = form.querySelector("button");
  const quality = form.querySelector("[data-agent-qa]");
  let state = {}, previous, timer, refreshId = 0, submitting = false;
  const viewing = () => live() && host.isConnected;
  const panel = {id:project.id, page, host, refresh, error, available:null,
    runStatus:id => state.runs?.find(run => run.id === id)?.status};
  agentPanel = panel;

  function schedule() {
    clearTimeout(timer);
    if (viewing() && state.runs?.some(agentInProgress)) timer = setTimeout(refresh, 1000);
  }

  async function refresh() {
    const token = ++refreshId;
    try {
      const next = await api(lcPath(project.id, "/agents"));
      if (!viewing() || token !== refreshId) return;
      const finished = page === "write" && next.runs?.find(run => run.writing_trigger && !agentInProgress(run) &&
        !(state.runs || []).some(old => old.id === run.id && !agentInProgress(old)));
      const wasActive = finished && state.runs?.some(old => old.id === finished.id && agentInProgress(old));
      state = next;
      if (finished) content.querySelector(".write-page")?.dispatchEvent(
        new CustomEvent("writing-review-finished", {detail:wasActive ? finished.status : null}));
      panel.available = state.available;
      availability.textContent = state.reason || (state.available ? "" : "AI reviews are unavailable. The suggested next step is available above.");
      button.disabled = !state.available || submitting;
      if (quality) quality.disabled = !state.available || submitting;
      const snapshot = JSON.stringify([state.runs, state.proposals]);
      if (snapshot !== previous) {
        const open = new Set([...feed.querySelectorAll("details[open]")].map(el => el.dataset.agentDisclosure));
        const focused = feed.contains(document.activeElement) ? document.activeElement.dataset : null;
        feed.innerHTML = agentFeed(state);
        feed.querySelectorAll("[data-agent-disclosure]").forEach(el => { el.open = open.has(el.dataset.agentDisclosure); });
        if (focused) {
          const key = JSON.stringify(focused);
          [...feed.querySelectorAll("button, summary")].find(el => key !== "{}" && JSON.stringify(el.dataset) === key)?.focus({preventScroll:true});
        }
        const latest = state.runs?.[0];
        if (latest) status.textContent = agentName(latest.spec || latest.name) + " · " + agentStatus(latest.status);
        previous = snapshot;
      }
    } catch (problem) {
      if (viewing() && token === refreshId) {
        error.textContent = problem.message;
        if (!previous) availability.textContent = "Hippo’s activity could not be loaded.";
      }
    } finally {
      if (viewing() && token === refreshId) schedule();
    }
  }

  quality?.addEventListener("click", async () => {
    const {analysis_id} = agentDesignSelection(page);
    if (!analysis_id) { error.textContent = "Save or open an analysis before checking data quality."; return; }
    submitting = quality.disabled = button.disabled = true;
    error.textContent = "";
    try { await evoStageTrigger(project.id, page, "data_qa", analysis_id); }
    finally { submitting = false; quality.disabled = button.disabled = !panel.available; }
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const request = form.elements.request.value.trim();
    if (!panel.available || submitting || !request) return;
    submitting = button.disabled = true;
    error.textContent = "";
    try {
      await api(lcPath(project.id, "/agents/start"), {page, trigger:"manual", request, ...agentDesignSelection(page)});
      if (viewing()) {
        form.reset();
        await refresh();
      }
    } catch (problem) { if (viewing()) error.textContent = problem.message; }
    finally { submitting = false; button.disabled = !panel.available; }
  });

  feed.addEventListener("click", async event => {
    const control = event.target.closest("button");
    if (!control || !viewing()) return;
    const {agentRun, agentReceipt, agentAction, agentProposal} = control.dataset;
    if (agentReceipt) {
      const run = findAgentRun(state.runs, agentRun);
      const receipt = run?.receipts.find(item => item.id === agentReceipt);
      if (receipt) agentReceiptDialog(host.querySelector("dialog"), receipt, agentName(run.spec || run.name));
      return;
    }
    if (!["stop","retry","apply","dismiss","screen-search"].includes(agentAction)) return;
    const target = agentProposal ? "proposals/" + encodeURIComponent(agentProposal) : encodeURIComponent(agentRun);
    control.disabled = true;
    error.textContent = "";
    try {
      await api(lcPath(project.id, "/agents/" + target + "/" + agentAction), {});
      if (viewing()) await refresh();
      if (agentAction === "screen-search" && viewing()) {
        control.textContent = "Records sent to Know screening";
        status.textContent = control.textContent;
      }
    } catch (problem) { if (viewing()) error.textContent = problem.message; }
    finally { control.disabled = false; }
  });
  await refresh();
  if (viewing() && page === "design" && panel.available) await evoStageTrigger(project.id, page, "design");
}
