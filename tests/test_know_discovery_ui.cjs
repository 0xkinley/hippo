const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const project = {id: "project", confirmed_at: "today", journey: {}, review_id: "review"};
const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[character]);
const source = name => readFileSync(path.join(__dirname, "../evolab/ui", name), "utf8");
const nextTurn = () => new Promise(resolve => setImmediate(resolve));

function harness(respond) {
  const actions = {}, reads = [], posts = [], alarm = {textContent: "", hidden: true};
  const areas = Object.fromEntries(["discovery-status", "papers", "screening", "extraction"].map(name =>
    [name, {innerHTML: "", dataset: {knowArea: name}, querySelectorAll: () => [], contains: () => false}]));
  const host = {
    isConnected: true,
    querySelectorAll: () => Object.values(areas),
    querySelector: () => alarm,
    addEventListener: (name, listener) => { actions[name] = listener; },
  };
  let poll;
  const context = vm.createContext({
    escapeHTML, URLSearchParams, document: {activeElement: null},
    lcPanel: (title, body) => `<section><h2>${title}</h2>${body}</section>`,
    lcPath: (id, suffix) => `/api/research-projects/${id}${suffix}`,
    lcHref: (id, suffix) => `#research/${id}/${suffix}`,
    setTimeout: callback => { poll = callback; return 1; },
    clearTimeout: () => { poll = undefined; },
    api: async (request, payload) => {
      const route = request.replace("/api/research-projects/project/know", "");
      if (payload === undefined) reads.push(route);
      else posts.push([route, JSON.parse(JSON.stringify(payload))]);
      return respond(route, payload);
    },
  });
  vm.runInContext(source("know_discovery.js"), context);
  return {
    context, reads, posts, alarm,
    mount: () => context.mountKnowDiscovery(project, host, () => true),
    click: (name, value = "") => actions.click({target: {closest: () => ({
      dataset: {knowCommand: name, knowValue: value},
    })}}),
    change: target => actions.change({target}),
    refresh: () => poll?.(),
    html: area => areas[area].innerHTML,
  };
}

function paper(id, title) {
  return {id, pmid: id, title, abstract_snippet: "Matched abstract.", record_available: true,
    discoveries: [{provider: "pubmed", rank: 1, query: "test AND trial", stage: "initial"}]};
}

test("a privacy hold links to that paper's local decision and version links preserve both citations", async () => {
  const ui = harness(route => {
    if (route.startsWith("/discovery?")) return {
      status: "done", ranked_ready: true, view: "ranked", total: 2, search_id: "v1",
      papers: [
        {...paper("1", "Study"), version_links: [{pmid: "2", label: "Published version"}]},
        {...paper("2", "Study"), version_links: [{pmid: "1", label: "Preprint version"}]},
      ],
    };
    if (route === "/screening") return {
      status: "needs attention", can_resume: false, scope: "selected", mode: "exploratory", done: 0, total: 1,
      issues: [{pmid: "1", manual_review: true, reason: "Hippo's privacy check blocked AI screening."}],
    };
    return {status: "idle"};
  });
  ui.mount();
  await nextTurn();
  assert.match(ui.html("screening"), /privacy check blocked AI screening/);
  assert.match(ui.html("screening"), /href="#research\/project\/screening\/paper\/1">Screen this paper manually/);
  assert.doesNotMatch(ui.html("screening"), /Resume screening/);
  assert.match(ui.html("papers"), /pubmed\.ncbi\.nlm\.nih\.gov\/2\/[^>]*>Published version · PMID 2/);
  assert.match(ui.html("papers"), /pubmed\.ncbi\.nlm\.nih\.gov\/1\/[^>]*>Preprint version · PMID 1/);
  assert.match(ui.html("papers"), /data-know-paper="1"[\s\S]*data-know-paper="2"/);
});

test("discovery publishes the first page without review writes and holds it until ranked results are requested", async () => {
  let status = "idle";
  const ui = harness((route, payload) => {
    if (route === "/discovery/start") {
      status = "running";
      return {};
    }
    if (!route.startsWith("/discovery?")) return {status: "idle"};
    const query = new URLSearchParams(route.split("?")[1]);
    const view = query.get("view") || (status === "done" ? "ranked" : "initial");
    const page = Number(query.get("page"));
    const page_size = Number(query.get("page_size"));
    const papers = status === "idle" ? [] : [paper(String(page), view + " result " + page)];
    const total = view === "initial" ? 1 : 30;
    return {status, search_id: "search-a", page, page_size, total, title_only: true, view, papers,
      total_pages: Math.ceil(total / page_size), ranked_ready: status === "done",
      queries: [{query: "test AND trial", status: "ready", reported_count: 30}],
      limitations: [{source: "PubMed metadata", status: "partial", missing_records: 1}]};
  });
  ui.mount();
  await nextTurn();
  assert.deepEqual(ui.posts, []);
  assert.match(ui.html("discovery-status"), /Search paper titles only/);
  ui.change({dataset: {knowTitleOnly: ""}, checked: true});
  await ui.click("start");
  assert.deepEqual(ui.posts, [["/discovery/start", {title_only: true, search_id: "search-a"}]]);
  assert.match(ui.html("papers"), /initial result 1/);
  assert.match(ui.html("papers"), /Discovery source[\s\S]*test AND trial[\s\S]*Search provenance/);
  assert.match(ui.html("papers"), /PubMed metadata · partial · 1 unavailable record/);
  assert.match(ui.html("screening"), /data-know-command="screen-all"[^>]* disabled/);
  status = "done";
  await ui.refresh();
  assert.match(ui.html("papers"), /Show ranked results[\s\S]*initial result 1/);
  assert.doesNotMatch(ui.html("papers"), /ranked result 1/);
  await ui.click("view", "ranked");
  assert.match(ui.html("papers"), /ranked result 1/);
  await ui.click("page", "2");
  assert.match(ui.html("papers"), /ranked result 2[\s\S]*Page 2 of 3/);
  ui.change({dataset: {knowPageSize: ""}, value: "20"});
  await nextTurn();
  assert.match(ui.reads.at(-3), /page=1&page_size=20&view=ranked/);
  assert.equal(ui.posts.length, 1);
});

test("paused discovery and a paused review resume their own checkpoints", async () => {
  let discovery = {status: "stopped", search_id: "v1", can_resume: true};
  const ui = harness(route => {
    if (route.startsWith("/discovery?")) return discovery;
    if (route === "/discovery/resume") {
      discovery = {...discovery, status: "done", ranked_ready: true, view: "ranked", total: 1,
        papers: [paper("10", "A relevant result")]};
      return {};
    }
    if (route === "/screening") return {status: "stopped", scope: "ranked", mode: "exploratory",
      can_resume: true, done: 1, total: 2};
    return {status: "idle"};
  });
  ui.mount();
  await nextTurn();
  await ui.click("resume-discovery");
  assert.match(ui.html("screening"), /1 of 2 papers checked/);
  await ui.click("resume-screening");
  assert.deepEqual(ui.posts, [["/discovery/resume", {search_id: "v1"}], ["/screening", {resume: true, search_id: "v1"}]]);
});

test("selected screening and verification require separate actions with the current discovery ID", async () => {
  const status = {screening: {status: "idle"}, extraction: {status: "idle"}};
  const ui = harness((route, payload) => {
    if (route.startsWith("/discovery?")) return {
      status: "done", ranked_ready: true, view: "ranked", search_id: "v1",
      papers: [paper("10", "A relevant result")], total: 1, total_pages: 1,
    };
    const operation = route.slice(1);
    if (payload !== undefined) {
      status[operation] = operation === "extraction" ?
        {status: "done", scope: payload.scope, counts: {verified: 1}, frame_ready: true} :
        {status: "done", scope: payload.scope, mode: payload.mode, counts: {included: 1}, total: 1, done: 1};
    }
    return status[operation];
  });
  ui.mount();
  await nextTurn();
  assert.deepEqual(ui.posts, []);
  assert.doesNotMatch(ui.html("extraction"), /Open Frame/);
  ui.change({dataset: {knowPaper: "10"}, checked: true});
  await ui.click("screen-selected");
  assert.deepEqual(ui.posts, [["/screening", {
    scope: "selected", paper_ids: ["10"], limit: 20, search_id: "v1", mode: "exploratory",
  }]]);
  assert.match(ui.html("screening"), /Exploratory review · Selected papers/);
  assert.doesNotMatch(ui.html("extraction"), /Open Frame/);
  await ui.click("extract-selected");
  assert.deepEqual(ui.posts[1], ["/extraction", {scope: "selected", paper_ids: ["10"], search_id: "v1"}]);
  assert.match(ui.html("extraction"), /Open Frame/);
  await ui.click("screen-all");
  assert.deepEqual(ui.posts[2], ["/screening", {
    scope: "all", paper_ids: [], limit: 20, search_id: "v1", mode: "comprehensive",
  }]);
});

test("review scope and provider limits are visible in Frame", () => {
  const ui = harness(() => ({}));
  vm.runInContext(source("frame.js"), ui.context);
  const counts = {screened: 20, discovered: 120, verified: 4, included: 5, provider_capped: true};
  const narrow = ui.context.frameCoverageView({...counts, review_scope: "exploratory"});
  assert.match(narrow, /Exploratory review/);
  assert.match(narrow, /20 of 120 discovered papers/);
  assert.match(narrow, /additional matches beyond the retrieved pool/);
  assert.match(narrow, /4 verified extractions from 5 included papers/);
  assert.match(ui.context.frameCoverageView({...counts, review_scope: "comprehensive"}),
    /Comprehensive screening of the retrieved pool/);
});
