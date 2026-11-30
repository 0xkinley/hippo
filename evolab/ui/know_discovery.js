"use strict";

const knowDiscoveryActive = status => status === "running" || status === "stopping";
const knowDiscoveryButton = (action, label, {disabled = false, primary = false, value = ""} = {}) =>
  '<button type="button" class="' + (primary ? "primary" : "secondary") +
  '" data-know-command="' + action + '" data-know-value="' + escapeHTML(value) + '"' +
  (disabled ? " disabled" : "") + '>' + escapeHTML(label) + '</button>';

function knowDiscoveryDescription(discovery) {
  if (discovery.status === "idle") return "Search PubMed for papers related to your question.";
  if (discovery.view === "initial" && discovery.ranked_ready && discovery.status === "done") return "Ranked results are ready.";
  if (discovery.status === "done" && !discovery.total) return "No papers matched this search.";
  if (discovery.status === "done") return "Discovery complete. The paper list is ready to browse.";
  if (discovery.status === "running" && discovery.view === "initial" && discovery.papers?.length) {
    return "First results are available. Hippo is ranking more papers.";
  }
  return discovery.message || "Searching PubMed…";
}

function knowDiscoveryPaper(paper, selected, selectable) {
  const id = escapeHTML(paper.id);
  const title = escapeHTML(paper.title || "Title unavailable");
  const link = /^\d+$/.test(String(paper.pmid || "")) ?
    '<a href="https://pubmed.ncbi.nlm.nih.gov/' + paper.pmid + '/" target="_blank" rel="noopener noreferrer">' + title + '</a>' : title;
  const info = [paper.journal, paper.date, paper.pmid && "PMID " + paper.pmid].filter(Boolean).join(" · ");
  const versions = (paper.version_links || []).filter(item => /^\d+$/.test(String(item.pmid))).map(item =>
    '<a href="https://pubmed.ncbi.nlm.nih.gov/' + item.pmid + '/" target="_blank" rel="noopener noreferrer">' +
    escapeHTML(item.label + " · PMID " + item.pmid) + '</a>').join(" · ");
  const trails = (paper.discoveries || []).map(hit => {
    const provider = hit.provider === "pubmed" ? "PubMed" : hit.provider;
    const source = [provider, hit.rank && "rank " + hit.rank, hit.stage].filter(Boolean).join(" · ");
    return '<li>' + escapeHTML(source) + (hit.query ? ' <code>' + escapeHTML(hit.query) + '</code>' : '') + '</li>';
  }).join("");
  return '<li><article><h3>' + link + '</h3>' + (info ? '<p>' + escapeHTML(info) + '</p>' : '') +
    (versions ? '<p>' + versions + '</p>' : '') +
    (paper.abstract_snippet ? '<p>' + escapeHTML(paper.abstract_snippet) + '</p>' : '') +
    (paper.record_available === false ? '<p>Citation details are temporarily unavailable.</p>' : '') +
    (trails ? '<details class="lc-disclosure" data-know-detail="paper-' + id +
      '"><summary>Discovery source</summary><ul>' + trails + '</ul></details>' : '') +
    '<label class="checkbox"><input type="checkbox" data-know-paper="' + id + '"' +
    ' aria-label="Select ' + title + '"' + (selected ? " checked" : "") + (selectable ? "" : " disabled") +
    '> Select paper</label></article></li>';
}

function knowDiscoveryProvenance(discovery) {
  const queries = (discovery.queries || []).map(query =>
    '<li><code>' + escapeHTML(query.query) + '</code>' +
    '<p>' + escapeHTML([query.status, query.reported_count != null && query.reported_count + " reported matches",
      query.capped && "retrieval capped"]
      .filter(Boolean).join(" · ")) + '</p></li>').join("");
  const limitations = (discovery.limitations || []).map(item => {
    const detail = typeof item === "string" ? item : [item.source, item.status,
      item.missing_records && item.missing_records + (item.missing_records === 1 ? " unavailable record" : " unavailable records")]
      .filter(Boolean).join(" · ");
    return '<li>' + escapeHTML(detail) + '</li>';
  }).join("");
  if (!queries && !limitations && !discovery.used_lexical_fallback) return "";
  return '<details class="lc-disclosure" data-know-detail="search"><summary>Search provenance</summary>' +
    (discovery.used_lexical_fallback ? '<p>Hippo used keyword planning for this search.</p>' : '') +
    (queries ? '<ul>' + queries + '</ul>' : '') + (limitations ? '<ul>' + limitations + '</ul>' : '') + '</details>';
}

function knowDiscoveryResults(discovery, selected, submitting) {
  if (!discovery.papers?.length) return knowDiscoveryProvenance(discovery);
  const page = discovery.page || 1;
  const results = discovery.papers.map(paper => knowDiscoveryPaper(
    paper, selected.has(paper.id), paper.record_available !== false
  )).join("");
  const order = discovery.ranked_ready ? '<div class="split-line">' +
    (discovery.view === "initial" ?
      knowDiscoveryButton("view", "Show ranked results", {value: "ranked", disabled: submitting}) :
      '<strong>Ranked results</strong>') + '</div>' : '';
  const pagination = '<nav class="split-line" aria-label="Literature results pages">' +
    knowDiscoveryButton("page", "Previous page", {value: page - 1, disabled: submitting || page <= 1}) +
    '<span>Page ' + escapeHTML(page) + ' of ' + escapeHTML(discovery.total_pages || 1) + '</span>' +
    knowDiscoveryButton("page", "Next page", {value: page + 1, disabled: submitting || page >= discovery.total_pages}) +
    '<select aria-label="Papers per page" data-know-page-size' + (submitting ? ' disabled' : '') + '>' +
    [10, 20].map(size => '<option value="' + size + '"' + (size === discovery.page_size ? ' selected' : '') +
      '>' + size + ' papers per page</option>').join("") + '</select></nav>';
  return order + '<p>' + escapeHTML(discovery.total) + (discovery.total === 1 ? " paper" : " papers") +
    ' in ' + (discovery.view === "initial" ? "the initial results" : "the discovery pool") + '.</p>' +
    '<ol class="lc-discovery-papers" start="' + escapeHTML((page - 1) * (discovery.page_size || 10) + 1) + '">' +
    results + '</ol>' + (discovery.total > 10 ? pagination : '') + knowDiscoveryProvenance(discovery);
}

function knowReviewProgress(project, operation, job, disabled) {
  if (!job || job.status === "idle") return "";
  const label = operation === "screening" ? "Screening" : "Extraction";
  const countLabels = {
    included: "included", excluded: "excluded", uncertain: "uncertain",
    verified: "verified", pending: "pending", researcher_selected: "researcher decisions",
  };
  const counts = Object.entries(countLabels).filter(([key]) => typeof job.counts?.[key] === "number")
    .map(([key, name]) => job.counts[key] + " " + name).join(" · ");
  const issues = (job.issues || []).map(item => {
    const pmid = item.pmid ? "PMID " + item.pmid + " · " : "";
    const manual = item.manual_review && /^\d+$/.test(String(item.pmid)) ?
      ' <a href="' + lcHref(project.id, "screening/paper/" + encodeURIComponent(item.pmid)) +
      '">Screen this paper manually</a>' : "";
    return '<li>' + escapeHTML(pmid + (item.reason || item.message || String(item))) + manual + '</li>';
  }).join("");
  const modes = {exploratory: "Exploratory review", comprehensive: "Comprehensive review"};
  const mode = modes[job.mode] ? modes[job.mode] + " · " : "";
  const scope = {selected: "Selected papers", ranked: "Top-ranked papers", all: "All discovered papers", included: "Included papers"}[job.scope];
  const info = mode + (scope ? scope + " · " : "") + label + " " + job.status;
  const controls = knowDiscoveryActive(job.status) ?
    knowDiscoveryButton("pause-" + operation, "Pause " + operation, {disabled: disabled || job.status === "stopping"}) :
    job.can_resume ? knowDiscoveryButton("resume-" + operation, "Resume " + operation, {disabled}) : "";
  return '<div role="status"><p><strong>' + escapeHTML(info) + '</strong></p>' +
    (job.total ? '<p>' + escapeHTML(job.done) + ' of ' + escapeHTML(job.total) + ' papers checked</p>' : '') +
    (counts ? '<p>Across this search · ' + escapeHTML(counts) + '</p>' : '') +
    (job.current_paper?.title ? '<p>Current paper · ' + escapeHTML(job.current_paper.title) + '</p>' : '') +
    (job.message ? '<p>' + escapeHTML(job.message) + '</p>' : '') + '</div>' +
    (issues ? '<details class="lc-disclosure" data-know-detail="' + operation +
      '"><summary>Papers needing attention</summary><ul>' + issues + '</ul></details>' : '') + controls;
}

function knowDiscoveryShell(project) {
  if (!project.confirmed_at) {
    return lcPanel("Literature discovery", '<p>Confirm the research question and fields to start searching.</p>' +
      '<a class="primary" href="' + lcHref(project.id, "ask") + '">Open Ask</a>');
  }
  return '<div data-know-discovery><p class="form-error" role="alert" data-know-error hidden></p>' +
    lcPanel("Literature discovery", '<div data-know-area="discovery-status"></div><div data-know-area="papers"></div>') +
    lcPanel("Eligibility screening", '<div data-know-area="screening"></div>') +
    lcPanel("Evidence extraction and verification", '<div data-know-area="extraction"></div>') + '</div>';
}

function mountKnowDiscovery(project, host, ownsView) {
  const base = lcPath(project.id, "/know");
  const state = {discovery: null, screening: null, extraction: null};
  const selected = new Set();
  const areas = Object.fromEntries([...host.querySelectorAll("[data-know-area]")].map(area => [area.dataset.knowArea, area]));
  const lastMarkup = new Map();
  const active = () => ownsView() && host.isConnected;
  let page = 1, pageSize = 10, view = "", titleOnly = false, timer, working = false, request = 0;

  function write(name, html) {
    if (lastMarkup.get(name) === html) return;
    const area = areas[name];
    const open = new Set([...area.querySelectorAll("details[open]")].map(el => el.dataset.knowDetail));
    const focused = area.contains(document.activeElement) ? document.activeElement : null;
    const selector = "[data-know-command], [data-know-paper], [data-know-title-only], [data-know-page-size]";
    const key = element => JSON.stringify(element.dataset);
    area.innerHTML = html;
    lastMarkup.set(name, html);
    for (const detail of area.querySelectorAll("details")) detail.open = open.has(detail.dataset.knowDetail);
    if (focused?.matches(selector)) {
      [...area.querySelectorAll(selector)].find(element => key(element) === key(focused))?.focus({preventScroll: true});
    }
  }

  function showError(text) {
    const alert = host.querySelector("[data-know-error]");
    alert.textContent = text;
    alert.hidden = !text;
  }

  function render() {
    if (!active()) return;
    const {discovery, screening, extraction} = state;
    if (!discovery) {
      write("discovery-status", '<p role="status">Loading discovery…</p>');
      return;
    }
    const canReview = discovery.ranked_ready && discovery.total > 0;
    const canSelect = canReview && selected.size > 0;
    const screeningActive = knowDiscoveryActive(screening?.status);
    const extractionActive = knowDiscoveryActive(extraction?.status);
    const discoveryActive = knowDiscoveryActive(discovery.status);
    const searchControls = discovery.status === "idle" ?
      '<label class="checkbox"><input type="checkbox" data-know-title-only' + (titleOnly ? " checked" : "") +
      '> Search paper titles only</label>' + knowDiscoveryButton("start", "Find papers", {disabled: working, primary: true}) :
      discoveryActive ?
        knowDiscoveryButton("pause-discovery", "Pause discovery", {disabled: working || discovery.status === "stopping"}) :
        discovery.can_resume ? knowDiscoveryButton("resume-discovery", "Resume discovery", {disabled: working}) : "";
    write("discovery-status", '<p role="status">' + escapeHTML(knowDiscoveryDescription(discovery)) + '</p>' +
      (discovery.status !== "idle" ? '<p>Search scope · ' +
        (discovery.title_only ? "Title only" : "PubMed term mapping and title/abstract phrases") + '</p>' : '') + searchControls +
      (discovery.status === "idle" ? '<p>Search terms go to PubMed. Query planning and ranking may use the configured AI provider.</p>' :
        !discoveryActive ? '<p><a href="' + lcHref(project.id, "ask") + '">Edit search in Ask</a></p>' : ''));
    write("papers", knowDiscoveryResults(discovery, selected, working));

    const selection = selected.size ? selected.size + (selected.size === 1 ? " paper selected." : " papers selected.") :
      "Select papers in the discovery list for a targeted review.";
    const screenDisabled = working || !canReview || discoveryActive || screeningActive || extractionActive;
    const selectionCount = '<p>' + escapeHTML(selection) + '</p>';
    const decisionLink = canReview ? '<a class="secondary" href="' + lcHref(project.id, "screening") +
      '">Screening decisions and citations</a>' : '';
    write("screening", '<p>Selected and top-ranked papers are exploratory. Choose all discovered papers for a comprehensive review.</p>' +
      (discovery.provider_capped ? '<p>PubMed reported additional matches beyond the retrieved pool.</p>' : '') +
      selectionCount + '<div class="split-line">' +
      knowDiscoveryButton("screen-selected", "Screen selected papers", {disabled: screenDisabled || !canSelect}) +
      knowDiscoveryButton("screen-ranked", "Screen up to 20 top-ranked papers", {disabled: screenDisabled}) +
      knowDiscoveryButton("screen-all", "Screen all discovered papers", {disabled: screenDisabled || discovery.status !== "done"}) +
      (selected.size ? knowDiscoveryButton("clear", "Clear selection", {disabled: working}) : "") + decisionLink +
      '</div>' + knowReviewProgress(project, "screening", screening, working || extractionActive || discoveryActive));
    const extractDisabled = screenDisabled;
    const evidenceLink = extraction?.frame_ready === true || (extraction?.counts?.verified || 0) > 0 ?
      '<div class="split-line"><a class="secondary" href="' + lcHref(project.id, "know/matrix") +
      '">Open evidence map</a>' + (project.journey && extraction.frame_ready !== false ?
        '<a class="primary" href="' + lcHref(project.id, "frame") +
        '">Open Frame</a>' : '') + '</div>' : '';
    write("extraction", '<p>Verify findings in selected or included papers. For selected papers lacking an included decision, Hippo records that you included them. Hippo can check public full text when the abstract is insufficient.</p>' + selectionCount +
      '<div class="split-line">' +
      knowDiscoveryButton("extract-selected", "Verify selected papers", {disabled: extractDisabled || !canSelect}) +
      knowDiscoveryButton("extract-included", "Verify included papers", {
        disabled: extractDisabled || !(screening?.counts?.included > 0),
      }) + '</div>' + knowReviewProgress(project, "extraction", extraction, working || screeningActive || discoveryActive) + evidenceLink);
  }

  async function refresh() {
    clearTimeout(timer);
    if (!active()) return;
    const generation = ++request;
    let failed = false, retryable = false;
    await Promise.allSettled(Object.keys(state).map(async name => {
      const query = new URLSearchParams({page: String(page), page_size: String(pageSize)});
      if (view) query.set("view", view);
      try {
        const data = await api(base + "/" + name + (name === "discovery" ? "?" + query : ""));
        if (!active() || generation !== request) return;
        if (name === "discovery") {
          if (state.discovery?.search_id && data.search_id !== state.discovery.search_id) selected.clear();
          if (!view && data.papers?.length) view = data.view;
          page = data.page || page;
        }
        state[name] = data;
        render();
      } catch (error) {
        if (!active() || generation !== request) return;
        failed = true;
        retryable ||= Boolean(error.retryable);
        showError(error.message || "Hippo could not refresh " + name + ".");
      }
    }));
    if (!active() || generation !== request) return;
    if (!failed) showError("");
    if (failed && !state.discovery) write("discovery-status", knowDiscoveryButton("refresh", "Refresh discovery"));
    if (retryable || Object.values(state).some(job => knowDiscoveryActive(job?.status))) timer = setTimeout(refresh, 1500);
  }

  function command(action) {
    const search_id = state.discovery?.search_id;
    if (action === "start") return ["/discovery/start", {title_only: titleOnly, search_id}];
    if (action === "resume-discovery") return ["/discovery/resume", {search_id}];
    if (action.startsWith("pause-")) return ["/" + action.slice(6) + "/stop", {search_id}];
    if (action.startsWith("resume-")) return ["/" + action.slice(7), {resume: true, search_id}];
    const [kind, scope] = action.split("-");
    if (kind === "screen") return ["/screening", {
      scope, paper_ids: scope === "selected" ? [...selected] : [], limit: 20, search_id,
      mode: scope === "all" ? "comprehensive" : "exploratory",
    }];
    if (kind === "extract") return ["/extraction", {
      scope, paper_ids: scope === "selected" ? [...selected] : [], search_id,
    }];
    return null;
  }

  host.addEventListener("change", event => {
    const {knowPaper, knowTitleOnly, knowPageSize} = event.target.dataset;
    if (knowTitleOnly !== undefined) titleOnly = event.target.checked;
    if (knowPageSize !== undefined) {
      pageSize = Number(event.target.value);
      page = 1;
      void refresh();
    }
    if (knowPaper !== undefined) {
      if (event.target.checked) selected.add(knowPaper);
      else selected.delete(knowPaper);
      render();
    }
  });
  host.addEventListener("click", async event => {
    const button = event.target.closest("[data-know-command]");
    if (!button || button.disabled || working) return;
    const action = button.dataset.knowCommand;
    if (action === "refresh") {
      await refresh();
      return;
    }
    if (action === "clear") {
      selected.clear();
      render();
      return;
    }
    if (action === "page" || action === "view") {
      if (action === "view") view = button.dataset.knowValue;
      page = action === "page" ? Number(button.dataset.knowValue) : 1;
      await refresh();
      return;
    }
    const requestBody = command(action);
    if (!requestBody) return;
    working = true;
    clearTimeout(timer);
    ++request;
    showError("");
    render();
    try {
      await api(base + requestBody[0], requestBody[1]);
      if (action === "start") {
        view = "";
        page = 1;
        selected.clear();
      }
      await refresh();
    } catch (error) {
      if (active()) showError(error.message);
      if (active() && Object.values(state).some(job => knowDiscoveryActive(job?.status))) timer = setTimeout(refresh, 1500);
    } finally {
      working = false;
      render();
    }
  });
  render();
  void refresh();
}
