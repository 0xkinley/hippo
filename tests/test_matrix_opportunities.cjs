const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

function escapeHTML(value) {
  const entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
  return String(value ?? "").replace(/[&<>"']/g, character => entities[character]);
}

const caption = {};
const headline = {closest() { return {querySelector() { return caption; }}; }};
const document = {addEventListener() {}, querySelector(selector) {
  return selector === "[data-know-headline]" ? headline : document;
}};
const ui = createUiContext({
  document, URL, escapeHTML,
  tip: escapeHTML,
  label: value => String(value),
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8"), ui);

const comparison = {
  intervention: "Reading", comparator: "Rest", species: "human", cell_system: "", time_point: "1 hour",
};
const steps = [
  "Inspect the source passage for the recall measure.",
  "Search for alternate names for the recall task.",
  "Record which full texts measured delayed recall.",
];
function cell(priority, options = {}) {
  return {
    count: 0, pmids: [], direction: "empty", ...options,
    review: {priority, reason: "A related paper measured the same outcome in another group.",
      related_pmids: ["12345"], steps, ...options.review},
  };
}

test("the shortlist prioritizes actionable gaps and filters out direct and unsupported cells", () => {
  const matrix = {
    columns: ["Processing speed", "Word recall", "Reading span", "Late recall", "Early recall"],
    rows: [{...comparison, cells: [
      cell("defer"), cell("reported", {count: 1, pmids: ["21111"], direction: "increase"}),
      cell("unlinked"), cell("check"), cell("explore"),
    ]}],
  };
  const list = ui.opportunityList(matrix, "all", 0);
  assert.ok(list.indexOf("Early recall") >= 0);
  assert.ok(list.indexOf("Early recall") < list.indexOf("Late recall"));
  assert.ok(list.indexOf("Late recall") < list.indexOf("Processing speed"));
  assert.doesNotMatch(list, /Word recall|Reading span/);
  const deferred = ui.opportunityList(matrix, "defer", 0);
  assert.match(deferred, /Processing speed/);
  assert.doesNotMatch(deferred, /Early recall|Late recall/);
});

test("a large opportunity list remains browsable without rendering every card at once", () => {
  const columns = Array.from({length: 107}, (_, i) => "Measure " + String(i).padStart(3, "0"));
  const matrix = {columns, rows: [{...comparison, cells: columns.map(() => cell("check"))}]};
  const first = ui.opportunityList(matrix, "all", 0);
  const second = ui.opportunityList(matrix, "all", 1);
  const titlesOn = page => columns.filter(title => page.includes(title));
  const a = titlesOn(first), b = titlesOn(second);
  assert.ok(a.length > 0 && a.length <= 10);
  assert.ok(b.length > 0 && b.length <= 10);
  assert.ok(a.every(title => !b.includes(title)));
});

async function renderKnowMap(findings = {}, evidence = [], summary = {}) {
  const matrix = {columns: ["Recall"], rows: [{...comparison, cells: [cell("check")]}]};
  const map = {matrix, established: [], disagree: [], untested: [{...comparison, endpoint: "Recall"}],
    reviewer: [], human: {comparisons: [], pmids: [], trials: [], geo: []}, ...findings};
  const data = {gap: map, evidence, findings: summary, resources: {geo: [], openml: []}};
  ui.api = async url => data[url.split("/").at(-1)];
  await ui.loadMap({id: "local"}, () => true);
  return document.innerHTML;
}

test("the Know page offers one explorer and labels rankings from an unfinished review", async () => {
  const page = await renderKnowMap();
  assert.equal((page.match(/id="lc-map-explorer"/g) || []).length, 1);
  assert.match(page, /data-map-view="matrix"/);
  assert.match(page, /See all combinations/);
  assert.match(page, /data-know-nerd/);
  assert.match(page, /incomplete|partial results/i);
  assert.match(page, /no clear new comparison/i);
  assert.doesNotMatch(page, /What nobody has tested|show \d+ more gaps|0 · gap/i);
});

test("the default shortlist shows at most five supported ideas and leaves visit aliases in the full matrix", () => {
  const columns = ["Visit alias", ...Array.from({length: 6}, (_, i) => "Grounded outcome " + i)];
  const matrix = {columns, rows: [{...comparison, cells: [cell("explore", {review: {visit_alias: true, plan_id:"saved-visit", completed:[0]}}),
    ...columns.slice(1).map(() => cell("explore", {review: {opportunity: "The related paper measured this outcome separately."}}))]}]};
  const page = ui.matrixView(matrix, false, {id: "project"});
  assert.equal((page.match(/data-map-cell/g) || []).length, 5);
  assert.doesNotMatch(page, /Visit alias|Grounded outcome 5|Review priority/);
  const detail = ui.cellDetail({matrix}, [], 0, 0);
  assert.match(detail, /already reported visit/);
  assert.match(detail, /Check visit labels/);
  assert.match(detail, /Verify the reported visit/);
  assert.match(detail, /data-plan-id="saved-visit" checked/);
  assert.doesNotMatch(detail, /Explore first|Describe this evidence gap/);
  const grid = ui.matrixTable(matrix, "0");
  assert.match(grid, /tier-check[\s\S]*Possible match[\s\S]*Check visit labels/);
  assert.doesNotMatch(grid, /tier-explore|No direct evidence/);
  assert.match(ui.opportunityList(matrix, "check"), /Visit alias[\s\S]*Check visit labels/);
  assert.doesNotMatch(ui.opportunityList(matrix, "explore"), /Visit alias/);
  const empty = ui.matrixView({...matrix, columns: [columns[0]], rows: [{...comparison, cells: [matrix.rows[0].cells[0]]}]}, false, {id:"project"});
  assert.match(empty, /Widen the search/);
  assert.match(empty, /another visit label/);
});

test("a partial review can record a paper's figure after the wording control", () => {
  const row = {...comparison, species:"rat", time_point:""};
  const candidate = cell("check", {review:{plan_id:"compare-dbp", related_pmids:["42560969"]}});
  const map = {matrix:{columns:["DBP"], rows:[{...row, cells:[candidate]}]}, untested:[{...row, endpoint:"DBP"}]};
  const detail = ui.cellDetail(map, [], 0, 0, true);
  assert.match(detail, /Describe this evidence gap with AI<\/button><p role="status"><\/p><button[^>]+>Record what you found/);
  assert.match(detail, /<form id="lc-full-text"[^>]+data-gap-index="0" data-plan-id="compare-dbp" hidden>/);
  assert.match(detail, /<option value="42560969">PMID 42560969<\/option>/);
  assert.match(detail, /<option value="unclear">Timing unclear<\/option>/);
  assert.match(detail, /Save full-text evidence/);
});

test("recorded full-text evidence stays in the matrix after a comparison leaves gap lists", () => {
  const target = {...comparison, species:"rat", time_point:""};
  const record = {pmid:"42560969", locator:"Figure 3F", timing:"unclear", note:"Figure and Methods give different times.", by:"Recorded by researcher"};
  const recorded = cell("check", {review:{plan_id:"compare-dbp", opportunity:"Older gap suggestion"}, gap_resolved:true, full_text:[record]});
  const other = cell("explore", {review:{opportunity:"Another comparison to check"}});
  const matrix = {columns:["DBP", "SBP"], rows:[{...target, cells:[recorded, other]}]};
  const map = {matrix, untested:[{...target, endpoint:"SBP"}]};
  const detail = ui.cellDetail(map, [], 0, 0, true);
  assert.match(detail, /Reported in full text[\s\S]*Full-text evidence[\s\S]*PMID 42560969[\s\S]*Figure 3F[\s\S]*Timing unclear/);
  assert.match(detail, /Figure and Methods give different times/);
  assert.doesNotMatch(detail, /Describe this evidence gap|No direct evidence|Older gap suggestion/);
  assert.doesNotMatch(ui.opportunityList(matrix), /DBP|Older gap suggestion/);
  assert.doesNotMatch(ui.opportunityShortlist(matrix), /DBP|Older gap suggestion/);
  assert.match(ui.opportunityShortlist(matrix), /SBP/);
  assert.match(ui.matrixTable(matrix, "0"), /tier-fulltext[\s\S]*DBP[\s\S]*Reported in full text/);
  assert.match(ui.fullTextSources({id:"project"}, matrix), /Recorded full-text evidence \(1\)[\s\S]*#research\/project\/know\/compare-dbp">DBP/);
});

test("the Know headline names and compares both observed groups against the shared control", async () => {
  const finding = {kind: "published_measurement", pmid: "12345", title: "The source paper", endpoint: "Ejection fraction",
    exposure: "Treatment", coexposure: "Stress", comparator: "vehicle", species: "mouse", day: 27, scale: "percentage_points",
    effect: -12.9312, locator: "Figure 4", by: "Researcher transcription", dose_mg_kg: 24};
  const page = await renderKnowMap({}, [], {finding, comparison: {...finding, coexposure: "", effect: -5.6007},
    included_count: 4, publication_count: 3});
  assert.match(headline.innerHTML, /^Ejection fraction /);
  assert.match(headline.innerHTML, /Treatment alone[\s\S]*−5\.6[\s\S]*Treatment \+ Stress[\s\S]*−12\.9/);
  assert.match(caption.textContent, /One mouse study · day 27\. Each difference is versus vehicle in percentage points\./);
  assert.match(page, /Treatment plus Stress versus vehicle/);
  assert.match(page, /Show the receipts[\s\S]*12345[\s\S]*Figure 4[\s\S]*Researcher transcription/);
  assert.match(page, /4 records included so far\. 3 publications supplied usable extractions/);
  assert.doesNotMatch(page, /interaction|prediction|12\.9312|5\.6007/);
});

test("the Know headline supports an unpaired finding and an empty search", () => {
  const observed = {kind:"published_measurement", endpoint:"Recall <score>", exposure:"Reading",
    comparator:"Rest", species:"human", day:0, scale:"percentage_points", effect:0};
  const unpaired = ui.knowLead({finding:observed});
  assert.match(unpaired.title, /One human study reported the same Recall &lt;score&gt; at day 0 with Reading versus Rest\./);
  assert.equal(unpaired.caption, "One human study · day 0");
  assert.doesNotMatch(unpaired.title, /lc-know-contrast/);
  const empty = ui.knowLead({}, "Will recall change?");
  assert.match(empty.title, /reviewed papers have yet to answer/);
  assert.equal(empty.caption, "Will recall change?");
});

test("the Project headline is the question and its caption names the current stage", () => {
  const stages = {ask:{name:"Ask", help:"Shape the question"}, know:{name:"Know", help:"Read the papers"},
    design:{name:"Design", help:"Plan the study"}, simulate:{name:"Simulate", help:"Check the setting"}};
  const project = {id:"local", question:"Will recall <score> change?", confirmed_at:"yesterday", pieces:[],
    study_flow:{name:"Lab experiment", stages, design_available:true, simulate:true},
    stages:{ask:{status:"done"}, know:{status:"done"}, design:{status:"done"}, simulate:{status:"needs attention"}},
    experiment_design:{versions:[{design:{primary_outcome:"Recall", time_points:["day 0"], arms:[{}]}}]}};
  const finding = {kind:"published_measurement", pmid:"12345", endpoint:"Recall", exposure:"Reading",
    comparator:"Rest", species:"human", scale:"percentage_points", effect:12.9};
  const page = ui.journeyView(project, {finding});
  assert.match(page, /<h1>Will recall &lt;score&gt; change\?<\/h1>/);
  assert.match(page, /data-lc-caption>Current stage · Simulate<\/p>/);
  assert.match(page, /href="#research\/local\/simulate" aria-current="step"/);
  assert.match(page, /See the findings in Know/);
  assert.doesNotMatch(page, /12\.9|lc-know-contrast/);
});

test("the Know report links to ordered findings, opportunities and sources with scoped counts", async () => {
  const evidence = [{pmid: "101", title: "First paper", status:"extracted", by:"AI reader"},
    {pmid: "102", title: "Second paper", status:"checked", by:"checked by researcher"},
    {pmid: "103", title: "Awaiting extraction", status:"needs attention", by:"unverified"}];
  const matrix = {columns: ["Recall", "Accuracy", "Time"], rows: [{...comparison, cells: [
    cell("reported", {count: 2, pmids: ["101", "102"], direction: "increase"}), cell("check"), cell("defer"),
  ]}]};
  const page = await renderKnowMap({matrix, reviewer: [{severity: "major", message: "Small evidence base."}]}, evidence);
  const headings = [...page.matchAll(/<h2 id="([^"]+)" tabindex="-1">([^<]+)<\/h2>/g)];
  assert.deepEqual(headings.map(heading => heading[2]), ["Review findings", "Research opportunities", "Sources"]);
  assert.deepEqual([...page.matchAll(/data-review-jump="([^"]+)"/g)].map(jump => jump[1]), headings.map(heading => heading[1]));
  const findings = page.slice(headings[0].index, headings[1].index);
  assert.match(findings, /<dt>Papers with extractions<\/dt><dd>2<\/dd>/);
  assert.match(findings, /<dt>Outcomes mapped<\/dt><dd>3<\/dd>/);
  assert.match(findings, /<dt>Comparison with evidence<\/dt><dd>1<\/dd>/);
  assert.match(findings, /Small evidence base/);
  assert.match(page.slice(headings[1].index, headings[2].index), /id="lc-map-explorer"/);
  const sources = page.slice(headings[2].index);
  for (const title of ["Paper extractions (3)", "Human evidence", "Open datasets"]) {
    assert.ok(sources.includes('<summary>' + title + '</summary>'));
  }
  assert.match(sources, /Second paper/);
});

test("the Know page shows only populated comparison sections or one empty summary", async () => {
  const agreement = {...comparison, endpoint: "Delayed recall", direction: "increase", pmids: ["101", "102"]};
  const disagreement = {...comparison, endpoint: "Working memory", increase: ["201"], decrease: ["202"]};
  const summary = "No matching or opposing findings across comparable papers in this review.";
  for (const established of [[], [agreement]]) {
    for (const disagree of [[], [disagreement]]) {
      const page = await renderKnowMap({established, disagree});
      assert.equal(page.includes("Where papers agree"), established.length > 0);
      assert.equal(page.includes("Where studies disagree"), disagree.length > 0);
      assert.equal(page.split(summary).length - 1, established.length || disagree.length ? 0 : 1);
      for (const finding of [...established, ...disagree]) {
        assert.ok(page.includes(finding.endpoint));
        const pmids = finding.pmids ?? [...finding.increase, ...finding.decrease];
        for (const pmid of pmids) assert.ok(page.includes('href="https://pubmed.ncbi.nlm.nih.gov/' + pmid + '/"'));
      }
      assert.doesNotMatch(page, /What is established|No comparable finding is supported|No comparable studies reported opposing/);
    }
  }
});

test("the selected opportunity shows its evidence, starting plan and saved checks", () => {
  const planId = "00112233445566778899aabbccddeeff";
  const endpoint = "Recall <delayed>";
  const review = {reason: "This outcome was measured with a different comparator.",
    plan_id: planId, completed: [1]};
  const map = {matrix: {columns: [endpoint], rows: [{...comparison, cells: [cell("check", {review})]}]},
    untested: [{...comparison, endpoint}]};
  const rows = [{pmid: "12345", title: "Comparison source"}];
  const detail = ui.cellDetail(map, rows, 0, 0);
  assert.match(detail, /Recall &lt;delayed&gt;/);
  assert.ok(detail.includes(review.reason));
  assert.ok(detail.includes("https://pubmed.ncbi.nlm.nih.gov/12345/"));
  assert.ok(steps.every(step => detail.includes(step)));
  const checkboxes = detail.match(/<input\b[^>]*type="checkbox"[^>]*>/g) || [];
  assert.equal(checkboxes.length, steps.length);
  for (const [i, input] of checkboxes.entries()) {
    assert.ok(input.includes('data-plan-id="' + planId + '"'));
    assert.ok(input.includes('data-plan-step="' + i + '"'));
    assert.equal(/\bchecked\b/.test(input), i === 1);
  }
  assert.match(detail, /1 of 3/);
  assert.match(detail, /data-gap-phrase="0"/);
  const provisional = ui.cellDetail(map, rows, 0, 0, true);
  for (const checkbox of provisional.match(/<input\b[^>]*type="checkbox"[^>]*>/g) || []) {
    assert.match(checkbox, /\bdisabled\b/);
  }
});

test("direct evidence and unsupported synthetic pairings stay distinguishable", () => {
  const reported = cell("reported", {count: 1, pmids: ["21111"], direction: "decrease",
    review: {related_pmids: [], reason: "One publication reports this comparison."}});
  const unsupported = cell("unlinked", {review: {steps: [], related_pmids: [], reason: "No source supports this pairing."}});
  const map = {matrix: {columns: ["Recall"], rows: [
    {...comparison, cells: [reported]},
    {...comparison, intervention: "Reading + walking", derived: true, cells: [unsupported]},
  ]}, untested: []};
  const direct = ui.cellDetail(map, [{pmid: "21111", title: "Direct recall finding"}], 0, 0);
  assert.ok(direct.includes("https://pubmed.ncbi.nlm.nih.gov/21111/"));
  assert.match(direct, /1 paper reports this comparison in this review/i);
  assert.doesNotMatch(direct, /data-gap-phrase/);
  const unsupportedDetail = ui.cellDetail(map, [], 1, 0);
  assert.ok(unsupportedDetail.includes(unsupported.review.reason));
  assert.doesNotMatch(unsupportedDetail, /data-gap-phrase|data-plan-step|pubmed\.ncbi/);
  const grid = ui.matrixTable(map.matrix, "all");
  assert.match(grid, /decrease/i);
  assert.doesNotMatch(grid, /0 · gap|What nobody has tested/i);
});

test("matrix colors distinguish review priorities and paper counts across outcome filters", () => {
  const columns = ["Recall", "Accuracy", "Duration", "Distance", "Strength", "Rate"];
  const cells = [
    cell("explore"), cell("check"), cell("defer"), cell("unlinked"),
    cell("reported", {count: 1, direction: "no clear difference"}),
    cell("reported", {count: 2, direction: "mixed"}),
  ];
  const matrix = {columns, rows: [{...comparison, cells}]};
  const full = ui.matrixTable(matrix);
  for (const color of ["explore", "check", "defer", "unranked", "single", "multiple"]) {
    assert.ok(full.includes('class="lc-cell tier-' + color));
    assert.ok(full.includes('class="lc-key-swatch tier-' + color + '"'));
  }
  const one = ui.matrixTable(matrix, "4");
  assert.match(one, /lc-cell tier-single/);
  assert.match(one, /no clear difference/i);
  assert.doesNotMatch(one, /lc-key-swatch tier-(check|multiple)/);
});

test("human sources lead with human evidence and group unmatched mouse findings separately", () => {
  const paired = {...comparison, species: "mouse", endpoint: "Memory", label: "matches the mouse finding",
    mouse_pmids: ["123"], human_pmids: ["456"]};
  const unmatched = {...paired, endpoint: "Sleep", human_pmids: [], mouse_pmids: ["789"]};
  const human = {comparisons: [unmatched, paired], pmids: ["456"], geo: [],
    trials: [{id: "NCT12345678", title: "Memory outcomes", url: "https://clinicaltrials.gov/study/NCT12345678"}]};
  const html = ui.humanSection(human, {geo: []});
  const group = html.match(/<details[^>]*><summary>Mouse findings without a human comparison \(1\)<\/summary>([\s\S]*?)<\/details>/);
  assert.ok(group);
  assert.doesNotMatch(group[0], /<details[^>]*\bopen\b|PMID 456/);
  assert.match(group[1], /Sleep/);
  assert.match(group[1], /PMID 789/);
  const main = html.slice(0, group.index);
  assert.ok(main.indexOf("Included human studies") < main.indexOf("Paired mouse and human findings"));
  assert.match(main, /matches the mouse finding/);
  assert.match(main, /Mouse <a[^>]+123\//);
  assert.match(main, /Human <a[^>]+456\//);
  assert.match(main, /https:\/\/clinicaltrials.gov\/study\/NCT12345678/);
  assert.doesNotMatch(main, /Sleep|PMID 789/);
  const noMouse = ui.humanSection({...human, comparisons: [paired]}, {geo: []});
  assert.doesNotMatch(noMouse, /Mouse findings without a human comparison/);
});
