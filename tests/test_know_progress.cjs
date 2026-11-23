const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

// The dashboard loads its scripts directly in a browser. Render the real panel without
// running the dashboard, starting a worker, or contacting an evidence source.
const document = { addEventListener() {}, querySelector() { return document; } };
const context = vm.createContext({
  document,
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;"),
  label: value => value ? value.replace(/^\w/, first => first.toUpperCase()) : "Pending",
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8"), context);

function phase(name, state, detail, done = 0, total = 0, failed = 0) {
  return { name, state, detail, done, total, failed };
}

function panel(status, step, phases, other = {}) {
  const project = {id: "project", confirmed_at: "yesterday", query: "test query", review_id: "review"};
  return context.jobPanel(project, {status, step, phases, message: "", errors: {}, ...other});
}

test("an active extraction names the public paper and shows saved work", () => {
  const html = panel("running", "Extraction", [
    phase("PubMed", "done", "4 abstracts retrieved.", 4, 4),
    phase("Extraction", "running", "1 of 3 included papers has saved evidence.", 1, 3),
  ], { current_paper: {pmid: "123456", title: "Sleep <duration> and memory"} });
  assert.match(html, /4 abstracts retrieved/);
  assert.match(html, /1 of 3 included papers/);
  assert.match(html, /123456/);
  assert.match(html, /Sleep &lt;duration&gt; and memory/);
  assert.match(html, /<progress[^>]*aria-label="[^"]*1 of 3[^"]*"/);
  assert.match(html, /data-lc="stop"[^>]*>[^<]*paper/i);
});

test("attempting every extraction can still require a retry", () => {
  const issues = [
    {pmid: "101", title: "Learning over time", reason: "The reported age is missing from the source."},
    {pmid: "102", title: "Sleep duration", reason: "The cited passage could not be validated."},
    {pmid: "103", title: "Delayed recall", reason: "The sample size is missing from the source."},
  ];
  const html = panel("needs attention", "Extraction", [
    phase("Screening", "done", "4 screening decisions saved.", 4, 4),
    {...phase("Extraction", "needs attention", "1 extraction saved. 3 papers need another attempt.", 1, 4, 3), issues},
  ], {percent: 99, done: 4, total: 4, errors: {Extraction: "Some papers could not be validated."}});
  assert.match(html, /1 extraction saved/);
  assert.match(html, /3 papers need another attempt/);
  for (const paper of issues) {
    assert.ok(html.includes(`https://pubmed.ncbi.nlm.nih.gov/${paper.pmid}/`));
    assert.ok(html.includes(paper.reason));
  }
  assert.match(html, /data-lc="start"/);
  assert.doesNotMatch(html, /99% complete|4 of 4 in this step/i);
});

test("saving the finished job is a separate final activity", () => {
  const html = panel("running", "Finishing", [
    phase("Extraction", "done", "4 validated extractions saved.", 4, 4),
  ], {message: "Saving the search summary.", percent: 99, done: 4, total: 4});
  assert.match(html, /<h3>[^<]*(?:finish|saving|final|updating)/i);
  assert.doesNotMatch(html, /opening the saved search|99% complete|4 of 4 in this step/i);
});

test("a completed search reports a successful source lookup with zero matches", () => {
  const html = panel("done", "Complete", [
    phase("ClinicalTrials.gov", "done", "0 trials with posted results found."),
    phase("GEO", "done", "2 dataset records retrieved.", 2, 2),
  ]);
  assert.match(html, /0 trials with posted results/);
  assert.match(html, /2 dataset records/);
  assert.doesNotMatch(html, /data-lc="(?:start|stop)"/);
});

test("interrupted work retains saved steps and identifies what is pending", () => {
  const html = panel("stopped", "Screening", [
    phase("PubMed", "done", "5 abstracts retrieved.", 5, 5),
    phase("Screening", "stopped", "2 decisions saved before stopping.", 2, 5),
    phase("Extraction", "pending", "Waiting for screening."),
  ]);
  assert.match(html, /2 decisions saved before stopping/);
  assert.match(html, /Waiting for screening/);
  assert.match(html, /resume/i);
});
