const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

// The dashboard loads its scripts directly in a browser. Render the real panel without
// running the dashboard, starting a worker, or contacting an evidence source.
const document = { addEventListener() {}, querySelector() { return document; } };
const context = createUiContext({
  document,
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;"),
  label: value => value ? value.replace(/^\w/, first => first.toUpperCase()) : "Pending",
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8"), context);
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/review.js"), "utf8"), context);
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/evo.js"), "utf8"), context);

function phase(name, state, detail, done = 0, total = 0, failed = 0) {
  return { name, state, detail, done, total, failed };
}

test("saved evidence distinguishes unreported and unverified samples and offers a full-text reading", () => {
  const row = {status:"extracted", pmid:"32694326", title:"Test paper", digest:"pinned", findings:[]};
  for (const [value, message] of [[null, "not reported in the title or abstract"], ["not verified", "not verified"]]) {
    const html = context.evidenceRow({...row, n:value});
    assert.ok(html.includes("Sample size · " + message));
    assert.match(html, /data-lc="extract-full-text" data-pmid="32694326" data-digest="pinned"/);
  }
  const reported = context.evidenceRow({...row, n:218});
  assert.match(reported, /Sample size · n = 218/);
  assert.doesNotMatch(reported, /extract-full-text/);
  const reread = context.evidenceRow({...row, n:null, full_text_sample:{pmcid:"PMC123", passages:[
    {location:"Methods", value:"218", quote:"We included 218 patients."}]}});
  assert.match(reread, /PMC123[\s\S]*Candidate n · 218[\s\S]*Methods[\s\S]*218 patients/);
  assert.doesNotMatch(reread, /extract-full-text/);
});

function panel(status, step, phases, other = {}) {
  const project = {id: "project", confirmed_at: "yesterday", query: "test query", review_id: "review"};
  return context.jobPanel(project, {status, step, phases, message: "", errors: {}, ...other});
}

test("the saved query is visible before the first search action", () => {
  const html = panel("idle", "", []);
  assert.match(html, /Exact PubMed query[\s\S]*test query[\s\S]*#research\/project\/ask[\s\S]*data-lc="start"/);
  assert.doesNotMatch(html, /<details/);
  const review = context.reviewHTML({id: "legacy-review", query: "test <terms>"}, false);
  assert.match(review, /Exact PubMed query[\s\S]*test &lt;terms&gt;[\s\S]*data-pubmed-run=/);
  assert.doesNotMatch(review, /<details/);
});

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

test("Know keeps the saved screening and extraction progress visible while the AI limit clears", () => {
  for (const step of ["Screening", "Extraction"]) {
    const phases = [phase(step, "running", "Processing papers.", 2, 7)];
    for (const seconds of [19, 7]) {
      const message = "Waiting for AI rate limit, continuing in " + seconds + " s";
      const html = panel("running", step, phases, {message});
      assert.ok(!html.includes(message));
      assert.match(html, /Working…/);
      assert.match(html, /value="2" max="7"/);
      assert.match(html, /data-lc="stop"/);
      assert.doesNotMatch(html, /Resume search|needs attention/i);
    }
    const resumed = panel("running", step, phases, {message:"Processing the next paper."});
    assert.match(resumed, /Processing the next paper/);
    assert.doesNotMatch(resumed, /Waiting for AI rate limit/);
  }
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

test("verified papers can go to Frame while unresolved extractions stay visible", () => {
  const project = {id:"project", confirmed_at:"yesterday", review_id:"review", journey:{},
    study_flow:{stages:{know:{}, frame:{}}}};
  const extraction = {...phase("Extraction", "needs attention", "One paper still needs review.", 16, 17, 1),
    issues:[{pmid:"35166127", title:"Pending paper", reason:"A passage needs verification."}]};
  const job = {status:"needs attention", step:"Extraction", phases:[extraction], errors:{},
    coverage:{verified:16, included:17}};
  const html = context.jobPanel(project, job);
  assert.match(html, /16 of 17 included papers have a verified extraction/);
  assert.match(html, /href="#research\/project\/frame">Go ahead: frame with verified papers/);
  assert.match(html, /class="secondary" data-lc="start">Retry papers needing review/);
  assert.match(html, /35166127[\s\S]*A passage needs verification/);
  assert.doesNotMatch(html, /Search complete/);

  const map = {matrix:{columns:["Recall"], rows:[{species:"mouse", cells:[{count:0,
    review:{priority:"check", plan_id:"mapped-comparison", related_pmids:["12345"]}}]}]}};
  context.fixtureProject = project;
  context.fixtureJob = job;
  vm.runInContext("lifecycleProject = fixtureProject; knowJob = fixtureJob", context);
  try {
    assert.match(context.cellDetail(map, [], 0, 0, true), /\/frame\/shortlist\/mapped-comparison/);
    vm.runInContext("knowJob = {status:'running'}", context);
    assert.doesNotMatch(context.cellDetail(map, [], 0, 0, true), /Review this comparison in Frame/);
  } finally {
    vm.runInContext("lifecycleProject = null; knowJob = null", context);
  }
});

test("verified papers can go to Frame while a supplementary source is unavailable", () => {
  const project = {id:"project", confirmed_at:"yesterday", journey:{},
    study_flow:{stages:{know:{}, frame:{}}}};
  const coverage = {verified:4, included:4, unavailable_sources:["GEO"]};
  const job = {status:"needs attention", step:"GEO", phases:[phase("GEO", "needs attention", "Source timed out.")],
    errors:{}, coverage};
  const html = context.jobPanel(project, job);
  assert.match(html, /4 of 4 included papers have a verified extraction/);
  assert.match(html, /following sources are unavailable: GEO/);
  assert.match(html, /href="#research\/project\/frame">Go ahead: frame with verified papers/);
  assert.match(html, /data-lc="start">Retry unavailable sources/);
  assert.doesNotMatch(html, /Retry papers needing review|Search complete/);

  const map = {matrix:{rows:[], columns:[]}};
  const findings = context.reviewFindings(map, [], true, {}, coverage);
  assert.match(findings, /Some supplementary sources still need to be searched/);
  assert.doesNotMatch(findings, /papers still need an extraction review/);
});

test("Hippo's next step labels a partial handoff as verified evidence available", () => {
  const next = {stage:"frame", publication_count:16, reason:"Choose an opportunity to frame."};
  const partial = context.evoView({...next, label:"Go ahead: frame with verified papers",
    coverage:{verified:16, included:17}}, [], "know");
  assert.match(partial, /Verified evidence available/);
  assert.match(partial, /data-evo-approve>Go ahead: frame with verified papers/);
  assert.doesNotMatch(partial, /Evidence review complete/);
  assert.doesNotMatch(context.evoView(next, [], "know"), /Verified evidence available/);
});

test("the evidence map survives unavailable source details, findings and extraction rows", async t => {
  const report = {};
  const headline = {};
  t.mock.method(document, "querySelector", selector => selector === "#lc-results" ? report : headline);
  const data = {
    gap:{human:{}, matrix:{columns:["Recall"], rows:[{species:"mouse", cells:[{count:0,
      review:{priority:"check", opportunity:"Check this comparison.", related_pmids:["12345"]}}]}]}},
    evidence:[{title:"Saved source", status:"extracted", by:"Checked extraction", pmid:"12345"}],
    resources:{openml:[], geo:[]},
    findings:{},
  };
  const rejected = new Set(["resources", "findings"]);
  context.api = async url => {
    const suffix = url.split("/").at(-1);
    if (rejected.has(suffix)) throw new Error(suffix + " unavailable");
    return data[suffix];
  };
  const project = {id:"fixture", question:"Does this affect recall?"};
  await context.loadMap(project, () => true);
  assert.match(report.innerHTML, /source search details and the findings summary/);
  assert.match(report.innerHTML, /data-lc="reload-map">Retry loading details/);
  assert.match(report.innerHTML, /id="lc-map-explorer"[\s\S]*Recall/);
  assert.match(report.innerHTML, /Saved source/);
  assert.equal(headline.innerHTML, project.question);

  rejected.add("evidence");
  await context.loadMap(project, () => true);
  assert.match(report.innerHTML, /Paper extractions could not load/);
  assert.doesNotMatch(report.innerHTML, /data-lc="edit"|Papers? with extractions?|Paper extractions \(0\)/);
  assert.match(report.innerHTML, /id="lc-map-explorer"/);

  rejected.clear();
  await context.loadMap(project, () => true);
  assert.match(report.innerHTML, /Saved source/);
  assert.doesNotMatch(report.innerHTML, /Retry loading details/);
  rejected.add("gap");
  await assert.rejects(context.loadMap(project, () => true), /gap unavailable/);
});

test("saving the finished job is a separate final activity", () => {
  const html = panel("running", "Finishing", [
    phase("Extraction", "done", "4 validated extractions saved.", 4, 4),
  ], {message: "Saving the search summary.", percent: 99, done: 4, total: 4});
  assert.match(html, /<h3>[^<]*(?:finish|saving|final|updating)/i);
  assert.doesNotMatch(html, /opening the saved search|99% complete|4 of 4 in this step/i);
});

test("a failed extraction leaves simultaneous screening problems visible in the headline", () => {
  const html = panel("needs attention", "Extraction", [
    phase("Screening", "needs attention", "A paper needs screening.", 1, 2),
    {...phase("Extraction", "needs attention", "A paper needs review.", 0, 1), issues: [
      {pmid:"123", title:"Trial", reason:"The abstract is unavailable."}]},
  ], {message:"Work saved. Resume to retry Screening, Extraction."});
  assert.match(html, /<h3>[^<]+<\/h3><p>Work saved\. Resume to retry Screening, Extraction\.<\/p>/);
});

test("a completed search folds its screening link, terms and source history under one summary", () => {
  const html = panel("done", "Complete", [
    phase("ClinicalTrials.gov", "done", "0 trials with posted results found."),
    phase("GEO", "done", "2 dataset records retrieved.", 2, 2),
  ]);
  assert.match(html, /0 trials with posted results/);
  assert.match(html, /2 dataset records/);
  assert.match(html, /^<details class="lc-search-history"><summary><strong>Search complete/);
  assert.match(html, /#research\/project\/screening/);
  assert.match(html, /test query/);
  assert.equal(html.split("Search complete").length - 1, 1);
  assert.match(html, /<\/details><span class="sr-only" id="lc-job-announcement"/);
  assert.doesNotMatch(html, /data-lc="(?:start|stop)"/);
});

test("the last polling update folds the activity and keeps keyboard focus on its summary", t => {
  let focused = false;
  const summary = {focus() { focused = true; }};
  const announcement = {};
  const host = {
    innerHTML: panel("running", "Finishing", []),
    contains() { return true; },
    querySelector(selector) {
      if (selector === ".lc-search-history") return null;
      if (selector === "#lc-job-announcement") return announcement;
      return summary;
    },
  };
  t.mock.method(document, "querySelector", () => host);
  context.updateJobPanel({id:"project"}, {status:"done", message:"All extractions saved."});
  assert.match(host.innerHTML, /^<details class="lc-search-history">/);
  assert.ok(focused);
  assert.equal(announcement.textContent, "All extractions saved.");
});

test("searches with work left keep the active panel and controls visible", () => {
  for (const status of ["idle", "running", "stopping", "stopped", "needs attention"]) {
    const html = panel(status, "Screening", []);
    assert.match(html, /^<section class="panel lc-panel">/);
    assert.doesNotMatch(html, /lc-search-history/);
  }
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
