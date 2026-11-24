const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;",
})[character]);
const ctx = vm.createContext({escapeHTML, URLSearchParams, lcPanel:(name, html) => `<h2>${name}</h2>${html}`});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/lab.js"), "utf8"), ctx);

test("mapped uploads keep explicit worksheet, columns, units and distinct raw aliases", () => {
  const mapping = {columns:{animal_id:"Subject ID", group:"Study arm"}, units:{EF:"%"}};
  const labFile = {filename:"observations.xlsx", data:"dGVzdA==", kind:"continuous", sheet:"Echo 1", mapping,
    labels:[{field:"group", source:" Vehicle ", target:"Control"}]};
  const [mapped] = ctx.labUploadFiles([labFile]);
  assert.equal(mapped.sheet, "Echo 1");
  assert.equal(mapped.mapping.columns.animal_id, "Subject ID");
  assert.equal(mapped.mapping.units.EF, "%");
  assert.equal(mapped.mapping.labels.group.Vehicle, "Control");
  assert.throws(() => ctx.labUploadFiles([{...labFile, labels:[...labFile.labels, ...labFile.labels]}]), /only once/);
  assert.throws(() => ctx.labUploadFiles([{...labFile, labels:[{field:"group", source:"A", target:""}]}]), /both sides/);
});

test("upload confirmation needs current mappings, no errors and all warnings acknowledged", () => {
  const warning = {id:"w1", severity:"warning", message:"Check group sizes"};
  const error = {id:"e1", severity:"error", message:"EF outside 0–100", file:"input.csv", sample_rows:[3, 5]};
  const preview = {row_count:193, issues:[warning]};
  const blocked = /data-lab-action="confirm" disabled/;
  assert.match(ctx.labIssues(preview, new Set(), false), blocked);
  assert.match(ctx.labIssues(preview, new Set(["w1"]), true), blocked);
  assert.doesNotMatch(ctx.labIssues(preview, new Set(["w1"]), false), blocked);
  const withError = ctx.labIssues({...preview, issues:[warning, error]}, new Set(["w1", "e1"]), false);
  assert.match(withError, blocked);
  assert.match(withError, /193 measurements read in this preview/);
  assert.match(withError, /input\.csv · Rows 3, 5/);
});

test("the SVG preview is inline and exports preserve ordered panels and annotation", () => {
  const figure = (format, preview) => new URL(ctx.labFigureURL("/analyse", "lab", "a3", format,
    ["EF (%)", "Nppa + Myh7"], true, preview), "https://evolab.test");
  const svg = figure("svg", true);
  assert.equal(svg.pathname, "/analyse/figure/lab/a3/svg");
  assert.deepEqual(svg.searchParams.getAll("outcome"), ["EF (%)", "Nppa + Myh7"]);
  assert.equal(svg.searchParams.get("annotate"), "1");
  assert.equal(svg.searchParams.get("preview"), "1");
  assert.equal(figure("svg", false).searchParams.has("preview"), false);
  assert.equal(figure("pdf", true).searchParams.has("preview"), false);
});

test("results keep the interaction first and retain exact statistics and explicit exclusions", () => {
  const outcome = {outcome:"EF", assay:"continuous", assessment_time:"Day 28", group_summaries:[],
    tests:[{label:"Drug main effect", test:"ANOVA", role:"primary", text:"Result for drug alone.", p:.0123456789},
      {label:"Drug × stress", test:"ANOVA", role:"secondary_outcome", contrast:"interaction",
        text:"The estimated effect was larger with stress.", p:.00087654321, p_adjusted:.00175308642}],
    exclusions:[{animal_id:"M03", time_point:"Day 28", exclude_reason:"Poor echo signal"}],
    assumptions:{normality:{test:"Shapiro–Wilk", p:.3, n:12, note:"Small samples give weak checks."},
      influential_points:[{animal_id:"M02", group:"Control", time_point:"Day 28", value:30, leave_one_out_mean_change:3}]}};
  const html = ctx.labOutcome(outcome);
  assert.ok(html.indexOf(outcome.tests[1].text) < html.indexOf(outcome.tests[0].text));
  assert.match(html, /0\.00175308642/);
  assert.match(html, /M03 · Poor echo signal · Day 28/);
  assert.match(html, /Small samples give weak checks/);
  assert.match(html, /Mean shift if left out 3/);
});

test("synthetic comparison remains labeled and cannot expose calibration controls", () => {
  const html = ctx.labCompare({id:"synthetic", data_kind:"synthetic", comparisons:[{outcome:"EF", visit:"Day 28",
    group:"Treated", control:"Control", effect:-5.1, scale:"percentage_points", predicted:-5, interval:[-9, -1],
    position:"inside", eligible:false}]});
  assert.match(html, /Synthetic effect -5\.1 percentage points/);
  assert.match(html, /Inside the forecast range/);
  assert.doesNotMatch(html, /data-lab-action="calibrate"/);
});

test("recognises saved-kit file names and keeps practice and comparison labels separate", () => {
  const id = "a".repeat(16);
  assert.equal(ctx.labKitKind("run-kit-" + id + "-qpcr (1).xlsx"), "qpcr");
  assert.equal(ctx.labKitKind("evolab-qpcr-template.csv"), "");
  const html = ctx.labRunKitComparison({data_kind:"real", run_kit_comparison:{id,
    timing_note:"Timing is unrecorded. This comparison is descriptive.", entries:[
    {outcome:"Ejection fraction", visit:"Day 28", group:"Treated", comparator:"Vehicle",
      scale:"percentage_points", observed:{effect:-4, group_n:7, control_n:8}, prediction_interval:[-9,-1],
      case:"additive", warnings:["An unmeasured interaction could move the effect outside this range."]},
    {outcome:"Ejection fraction", visit:"Day 7", group:"Treated", comparator:"Vehicle",
      reason:"No support at Day 7.", observed_note:"A recorded sex is required.", prediction_interval:null},
  ]}});
  assert.match(html, /Observed lab data.*?-4 percentage points/);
  assert.match(html, /SIMULATED – virtual mouse.*?-9 to -1 percentage points/);
  assert.match(html, /Conditional 95% prediction interval/);
  assert.match(html, /An unmeasured interaction/);
  assert.match(html, /No support at Day 7/);
  assert.match(html, /This comparison is descriptive/);
  assert.match(html, /A recorded sex is required/);
  assert.doesNotMatch(html, /data-lab-action="calibrate"/);
});
