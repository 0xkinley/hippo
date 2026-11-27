const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

function dashboard() {
  const clicks = [];
  const document = {
    addEventListener(type, fn) { if (type === "click") clicks.push(fn); },
    querySelector() { return {addEventListener() {}}; },
  };
  const ui = createUiContext({
    document, URL, location: {hash: "#research/local/screening"},
    noticeText(message) { throw new Error(message); },
    label: value => value.charAt(0).toUpperCase() + value.slice(1),
    escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;").replaceAll('"', "&quot;"),
  });
  for (const name of ["review", "lifecycle"]) {
    vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui", name + ".js"), "utf8"), ui);
  }
  return {ui, click: async button => {
    for (const listener of clicks) await listener({target: button});
  }};
}

const automatic = {status: "excluded", by: "Drafted by AI · check before relying", producer: "hippo screening",
  reason: "The study reports observations in rats.", design: "animal study", population: "animal", digest: "paper-version"};
const paper = {...automatic, pmid: "123", title: "New observations", author: "Research group"};
const included = {...paper, status: "included", producer: "hippo researcher inclusion",
  by: "Included by researcher", reason: "Keep for comparison.", original_decision: automatic};
const done = {status: "done", phases: [{name: "Extraction", done: 0, total: 0}]};
const pending = {status: "needs attention", phases: [{name: "Extraction", done: 0, total: 1}]};

function review(rows) {
  const counts = {included: 0, excluded: 0, uncertain: 0, pending: 0};
  for (const row of rows) counts[row.status]++;
  return {rows, counts, total: rows.length, searched_at: "today", query: "recall", criteria: "Mouse studies"};
}

test("the project shows why a paper was excluded and offers inclusion only for eligible decisions", () => {
  const {ui} = dashboard();
  const result = review([paper]);
  const project = ui.screeningView(result, done);
  assert.ok(project.includes(automatic.reason));
  assert.ok(project.includes(automatic.by));
  assert.match(project, /data-lc="include-paper"[^>]*data-pmid="123"[^>]*data-digest="paper-version"/);
  assert.match(project, /Include in this review/);
  assert.match(ui.screeningControls({...paper, status: "uncertain"}, false), /include-paper/);
  assert.equal(ui.screeningControls({...paper, status: "included"}, false), "");
  assert.equal(ui.screeningControls({...paper, status: "pending"}, false), "");
  assert.equal(ui.screeningControls({...paper, digest: undefined}, false), "");
  assert.match(ui.screeningView(result, {status: "running"}), /data-lc="include-paper"[^>]*disabled/);
  const standalone = ui.screenGroup(result, "excluded", "Excluded");
  assert.ok(standalone.includes(automatic.reason));
  assert.doesNotMatch(standalone, /include-paper|undo-inclusion|start-extraction/);
});

test("researcher inclusion retains the original reason and author and offers an undo", () => {
  const {ui} = dashboard();
  const html = ui.screeningView(review([included]), pending);
  for (const text of [included.by, included.reason, automatic.by, automatic.reason]) assert.ok(html.includes(text));
  assert.match(html, /Original screening decision[^<]*excluded/i);
  assert.match(html, /data-lc="undo-inclusion"/);
  assert.doesNotMatch(html, /data-lc="include-paper"/);
  assert.match(html, /data-lc="start-extraction"[^>]*>[^<]*with AI/);
  assert.doesNotMatch(ui.screeningView(review([included]), done), /start-extraction/);
  const speciesRule = {...automatic, by: "hippo species eligibility check", ai_by: automatic.by,
    ai_status: "included", ai_reason: "The paper reported an outcome of interest."};
  const nested = ui.screeningView(review([{...included, original_decision: speciesRule}]), pending);
  for (const text of [speciesRule.by, speciesRule.ai_by, speciesRule.ai_reason]) assert.ok(nested.includes(text));
});

test("saving an inclusion and explicitly starting extraction send separate requests", async () => {
  const {ui, click} = dashboard();
  vm.runInContext('lifecycleProject = {id: "local", review_id: "review"}', ui);
  const paths = [];
  ui.api = async (url, data) => {
    paths.push([url, data]);
    return url.endsWith("/pubmed") ? review([included]) : pending;
  };
  const feedback = {focus() {}};
  const panel = {isConnected: true, querySelectorAll: () => [], querySelector: () => feedback};
  function button(action) {
    return {
      dataset: {lc: action, pmid: paper.pmid, digest: paper.digest}, textContent: "",
      closest(selector) {
        if (selector === "[data-lc]") return this;
        return selector === "#lc-screening" ? panel : null;
      },
    };
  }
  await click(button("include-paper"));
  assert.deepEqual(paths.map(([url]) => url), ["/api/research-projects/local/screening/123",
    "/api/research/review-plans/review/pubmed"]);
  assert.equal(paths[0][1].include, true);
  assert.equal(paths[0][1].digest, paper.digest);
  assert.match(panel.innerHTML, /data-lc="start-extraction"/);
  assert.match(feedback.textContent, /123/);
  await click(button("start-extraction"));
  assert.equal(paths.length, 3);
  assert.equal(paths[2][0], "/api/research-projects/local/know/start");
  assert.equal(ui.location.hash, "#research/local/know");
});

test("pending abstracts can be screened manually when AI is unavailable, then edited using the source", () => {
  const {ui} = dashboard();
  const row = {...paper, status: "pending", manual_screening: true, abstract: "A public abstract", reason: "Awaiting screening."};
  const result = {...review([row]), id: "review", screening_notice: "AI is turned off for this workspace."};
  const html = ui.screeningView(result, {status: "needs attention", phases: []});
  assert.match(html, /AI is turned off/);
  assert.match(html, /Read the abstract/);
  for (const status of ["included", "excluded", "uncertain"]) assert.match(html, new RegExp('data-status="' + status + '"'));
  assert.match(html, /Retry AI screening/);
  assert.match(ui.screenGroup(result, "pending", "Awaiting screening"), /data-standalone-screen="review"/);
  const manual = {...row, status: "included", producer: "hippo researcher screening"};
  assert.match(ui.screeningControls(manual, false), /Enter or review evidence/);
  assert.match(ui.screeningControls(manual, true), /data-lc="manual-extract"[^>]* disabled/);
});
