const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;",
})[character]);
const ctx = createUiContext({escapeHTML, citationChips: ids => ids.map(id => `PMID ${id}`).join(", "),
  lcPanel:(title, body) => '<section><h2>' + title + '</h2>' + body + '</section>',
  lcHref:(id, stage) => '#' + id + '/' + stage, lcPath:(id, part) => '/project/' + id + part});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/clinical-design.js"), "utf8"), ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/clinical.js"), "utf8"), ctx);

function readInputs(values, sources = []) {
  const fields = Object.fromEntries(Object.entries(values).map(([name, value]) => [name, {value}]));
  return JSON.parse(JSON.stringify(ctx.clinicalPowerInputs(fields, sources)));
}

test("one-proportion planning sends fractions and labels manual assumptions", () => {
  assert.deepEqual(readInputs({sample_method:"one_proportion", source_a:"assumption", pmid_a:"", rate_a:"25",
    reason_a:" Proposed planning rate ", confidence:"95", margin:"4"}), {method:"one_proportion", rate_a:.25,
    source_a:{kind:"assumption",reason:"Proposed planning rate"}, alpha:.05, margin:.04});
});

test("two-proportion planning sends the cited passage, counts and applicability for each Know rate", () => {
  const passage = "24 of 80 patients had the outcome.";
  const inputs = readInputs({sample_method:"two_proportions", source_a:"know", pmid_a:"1001", passage_a:passage,
    events_a:"24", total_a:"80", applicability_a:" Same patient group and outcome window. ", source_b:"assumption",
    pmid_b:"", rate_b:"18", reason_b:"Comparator planning assumption", alpha:"5", power:"80"},
  [{pmid:"1001", digest:"example"}]);
  assert.deepEqual(inputs, {method:"two_proportions", source_a:{kind:"know", pmid:"1001", passage, digest:"example",
    events:24, total:80, applicability:"Same patient group and outcome window."}, rate_b:.18,
    source_b:{kind:"assumption", reason:"Comparator planning assumption"}, alpha:.05, power:.8});
});

test("planning receipts keep citation details and show when normal approximation counts are small", () => {
  const html = ctx.clinicalPowerReceipt({method:"one_proportion", n_total:20, rates:{a:.01}, confidence_level:.95,
    inputs:{margin:.05}, refs:{a:{pmid:"1001", events:1, total:100, passage:"1 of 100 <patients>",
      applicability:"Similar records."}}, reliable_normal_approximation:false});
  assert.match(html, /20 patients total/);
  assert.match(html, /95% confidence · 5 percentage-point margin/);
  assert.match(html, /Check this estimate/);
  assert.match(html, /PMID 1001 · 1% · 1 of 100/);
  assert.match(html, /1 of 100 &lt;patients&gt;/);
  assert.match(html, /Similar records/);
  assert.equal(ctx.clinicalPercent(0.0000001), "<0.0001%");
  assert.equal(ctx.clinicalPercent(0.9999999), ">99.9999%");
});

test("protocol editor offers draft and explicit lock confirmation with revision rationale", () => {
  const editor = ctx.clinicalProtocolEditor({draft:{reason:"Update the review dates"}, can_lock:true, checklist:[],
    versions:[{protocol:{}}], power_sources:[]}, {inclusion:"Adults in <named unit>", exposed_label:"High marker",
      comparison_label:"Normal marker"}, true);
  assert.match(editor, /Adults in &lt;named unit&gt;/);
  assert.match(editor, /name="exposed_label" maxlength="40" value="High marker"/);
  assert.match(editor, /name="comparison_label" maxlength="40" value="Normal marker"/);
  assert.match(editor, /name="amendment_reason" required[^>]*>Update the review dates/);
  assert.match(editor, /Save draft/);
  assert.match(editor, /data-cd-lock>Lock protocol/);
  assert.match(editor, /read-only planning record with the ethics and consent status you entered/);
  assert.match(editor, /data-cd-confirm-lock>Confirm protocol lock/);
});

test("Expected results uses short matching labels and keeps the group definitions visible", () => {
  const protocol = {exposure:"Admission marker above the recorded reference range.",
    comparison:"Admission marker within the recorded reference range.", outcome:"Transfer", outcome_window:"Seven days",
    group_labels:{exposed:"High marker", comparison:"Normal marker"}};
  const rate = {id:"rate", events:3, total:10, rate:0.3, pmid:"1001", title:"Related publication"};
  const match = {id:"rate", group:"exposed", verified_match:true};
  const options = ctx.chartMatchForm(rate, match, protocol);
  assert.match(options, /<option value="exposed" selected>High marker<\/option>/);
  assert.match(options, /<option value="comparison">Normal marker<\/option>/);
  assert.match(options, /<strong>High marker<\/strong> · Admission marker above the recorded reference range\./);
  assert.match(ctx.chartRatesView({rates:[rate], matches:[match], protocol}), /Checked for High marker/);
});

test("an earlier result opens read-only and leaves the current collection worker stopped", async () => {
  const requests = [];
  const original = ctx.chartResults;
  ctx.closeChartSession = null;
  ctx.content = {innerHTML:""};
  ctx.lcHeader = (_, title) => '<h1>' + title + '</h1>';
  ctx.api = async path => {
    requests.push(path);
    return path.endsWith("/clinical") ? {fingerprint:"current", available:true, runs:[]} : {id:"earlier"};
  };
  ctx.chartResults = (_, result, saved, canWrite) => {
    assert.equal(result.id, "earlier");
    assert.equal(saved, true);
    assert.equal(canWrite, false);
    return '<section>Saved aggregate</section>';
  };
  try {
    const project = {id:"test", clinical_runs:[{id:"earlier", fingerprint:"older"}],
      clinical_design:{versions:[{fingerprint:"current"}]}};
    await ctx.openClinicalAnalyse(project, () => true, "earlier");
    assert.deepEqual(requests, ["/project/test/clinical/result/earlier"]);
    assert.match(ctx.content.innerHTML, /Earlier chart-review analysis/);
    assert.match(ctx.content.innerHTML, /Open the current analysis/);
    assert.match(ctx.content.innerHTML, /Saved aggregate/);
    assert.doesNotMatch(ctx.content.innerHTML, /chart-engine|chart-controls|data-chart-demo/);
  } finally {
    ctx.chartResults = original;
  }
});

test("observed collection requires a locked decision and tab attestation, and synthetic practice stays available", () => {
  const project = {id:"test"};
  const state = {locked:{protocol:{ethics_committee:"Board <B>", ethics_approval:"IRB-1", ethics_date:"2025-01-01"}},
    schema:{fields:[], outcome:"Outcome", outcome_window:"Seven days"}, protocol_version:1,
    observed_allowed:false, attestation_text:"I confirm this study has the approval stated above and I am authorised to access these records."};
  const pending = ctx.chartCollection(project, state);
  assert.match(pending, /value="synthetic">Synthetic practice records/);
  assert.match(pending, /value="real" disabled>Observed chart records/);
  assert.match(pending, /data-chart-demo>Practise with 200 synthetic records/);
  assert.match(pending, /fieldset data-chart-entry disabled/);
  assert.match(pending, /lock an approval or waiver/i);
  const approved = ctx.chartCollection(project, {...state, observed_allowed:true});
  assert.match(approved, /value="real">Observed chart records/);
  assert.match(approved, /Board &lt;B&gt; · IRB-1 · 2025-01-01/);
  assert.match(approved, /type="checkbox" data-chart-attest> I confirm this study/);
  assert.doesNotMatch(approved, /type="checkbox"[^>]*checked/);
  for (const form of approved.matchAll(/<form[^>]*>/g)) assert.match(form[0], /method="dialog"/);
});

test("the fix list provides row and field only and gates analysis on validation", () => {
  const review = {row_count:1, issues:[{row:2, field:"age", severity:"error", message:"Enter a valid age.", value:"secret"}],
    error_count:1, warning_count:0, issue_count:1, can_save:false};
  const invalid = ctx.chartPreview(review);
  assert.match(invalid, /data-chart-fix data-row="2" data-field="age"/);
  assert.doesNotMatch(invalid, /secret|data-chart-run/);
  const valid = ctx.chartPreview({...review, issues:[], error_count:0, can_save:true, warnings_require_ack:true});
  assert.match(valid, /name="acknowledge" type="checkbox" required/);
  assert.match(valid, /Download my de-identified records \(CSV\)/);
});

test("the HMAC match uses all saved analyses and reports only the latest date on mismatch", () => {
  const runs = [{dataset_fingerprint:"new", created:"2025-11-24T16:00:00Z"}, {dataset_fingerprint:"older"}];
  assert.equal(ctx.chartDatasetMatch("older", runs), "Same dataset as your saved analysis.");
  assert.match(ctx.chartDatasetMatch("different", runs), /This file differs from the one you analysed on .*2025\./);
  assert.equal(ctx.chartDatasetMatch("first", []), "");
});

test("the clinical worker transfers file bytes and rejects pending operations on forget", async () => {
  let worker;
  ctx.Worker = class {
    constructor(url) { assert.equal(url, "/clinical-worker.js"); worker = this; }
    postMessage(message, transfer) { this.message = message; this.transfer = transfer; }
    terminate() { this.terminated = true; }
  };
  const engine = ctx.chartWorker(() => assert.fail("The test worker should remain available."));
  const buffer = new ArrayBuffer(7);
  const checked = engine.call("file", {format:"csv", buffer}, [buffer]);
  assert.equal(worker.message.action, "file");
  assert.equal(worker.transfer[0], buffer);
  worker.onmessage({data:{id:worker.message.id, result:"checked"}});
  assert.equal(await checked, "checked");
  const running = engine.call("run");
  engine.terminate();
  assert.equal(worker.terminated, true);
  await assert.rejects(running, /records in this tab were cleared/);
});
