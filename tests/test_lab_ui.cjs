const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;",
})[character]);
const ctx = createUiContext({escapeHTML, URLSearchParams, lcPanel:(name, html) => `<h2>${name}</h2>${html}`});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/lab.js"), "utf8"), ctx);

test("newly saved lab items stay newest-first and reopening an item keeps its metadata", () => {
  const earlier = {id:"one", created:"2026-11-24T07:00:00Z", row_count:12, files:["measurements.csv"]};
  const later = {id:"two", created:"2026-11-24T07:01:00Z", row_count:18, files:["expanded.csv"]};
  const fresh = ctx.labAddSaved([earlier], later);
  assert.equal(Array.from(fresh, item => item.id).join(","), "two,one");
  assert.equal(ctx.labAddSaved(fresh, {id:"one", created:earlier.created})[1], earlier);
});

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
  const outcome = {outcome:"EF", assay:"continuous", effect_unit:"percentage points", assessment_time:"Day 28", group_summaries:[],
    tests:[{label:"Drug main effect", test:"ANOVA", role:"primary", text:"Result for drug alone.", p:.0123456789},
      {label:"Drug × stress", test:"ANOVA", role:"secondary_outcome", contrast:"interaction",
        interaction_context:{factor_a:"Drug",factor_b:"stress",without:-4.512345,with:-9.123456},
        effect:-4.611111, interval:[-7.01234,-2.20987], p:.00087654321, p_adjusted:.00175308642}],
    exclusions:[{animal_id:"M03", time_point:"Day 28", exclude_reason:"Poor echo signal"}],
    assumptions:{normality:{test:"Shapiro–Wilk", p:.3, n:12, note:"Small samples give weak checks."},
      influential_points:[{animal_id:"M02", group:"Control", time_point:"Day 28", value:30, leave_one_out_mean_change:3}]}};
  const html = ctx.labOutcome(outcome);
  assert.ok(html.indexOf("estimated effect of Drug was larger with stress") < html.indexOf(outcome.tests[0].text));
  const [headline, details] = html.split('<summary>Show statistics and checks</summary>');
  assert.match(headline, /-4\.5 percentage points without stress and -9\.1 percentage points with it/);
  assert.match(headline, /Estimated difference -4\.6 percentage points/);
  assert.match(headline, /95% confidence interval -7\.0 to -2\.2/);
  assert.match(headline, /Adjusted p = 0\.002/);
  assert.doesNotMatch(headline, /0\.00175308642|-4\.611111|-4\.512345/);
  assert.match(details, /-4\.611111/);
  assert.match(details, /-4\.512345/);
  assert.match(html, /0\.00175308642/);
  assert.match(html, /M03 · Poor echo signal · Day 28/);
  assert.match(html, /Small samples give weak checks/);
  assert.match(html, /Mean shift if left out 3/);
});

test("effect and p-value headlines stay concise without changing source precision", () => {
  assert.equal(ctx.labEffect(2), "2.0");
  assert.equal(ctx.labEffect(-20.149), "-20.1");
  assert.equal(ctx.labEffect(1234.56), "1230");
  assert.equal(ctx.labEffect(99.95), "100");
  assert.equal(ctx.labPValue(.074), "p = 0.074");
  assert.equal(ctx.labPValue(.04), "p = 0.04");
  assert.equal(ctx.labPValue(.001), "p = 0.001");
  assert.equal(ctx.labPValue(.0009999), "p < 0.001");
  assert.doesNotMatch(ctx.labOutcomeReadout({methods:{alpha:.05}}, {
    label:"Adjusted comparison", p:.21, adjustment:"Holm",
  }), /inconclusive|p = 0\.21/i);
});

test("qPCR leads with fold change and keeps exact ΔCt inference in statistics", () => {
  const outcome = {outcome:"Nppa", assay:"qpcr", effect_unit:"ΔCt", group_summaries:[],
    fold_change_readout:{comparison:"Drug",visit:"Day 28",estimates:[
      {value:1.756,label:"without stress"},{value:.521,label:"with stress"},
    ]},
    tests:[{label:"Drug × stress", test:"ANOVA", role:"secondary_outcome", contrast:"interaction",
      effect:1.7523456, p:.0002013528, p_adjusted:.000554321}]};
  const [headline, details] = ctx.labOutcome(outcome).split('<summary>Show statistics and checks</summary>');
  assert.match(headline, /Estimated fold change for Drug at Day 28 was 1\.8× without stress and 0\.5× with stress/);
  assert.match(headline, /Adjusted p &lt; 0\.001/);
  assert.doesNotMatch(headline, /ΔCt|0\.000554321/);
  assert.match(details, /1\.7523456 ΔCt/);
  assert.match(details, /0\.000554321/);
  assert.doesNotMatch(ctx.labOutcome({...outcome,fold_change_readout:null}).split("<details")[0], /ΔCt/);
});

test("missing assay files show only the upload message, and failed tests give the concrete next check", () => {
  const reference = {reference_gene:{warning:"Reference Ct unavailable"}};
  const outcome = {outcome:"Gene", assay:"qpcr", assay_uploaded:false, tests:[], group_summaries:[], assumptions:reference};
  const absent = ctx.labOutcome(outcome);
  assert.match(absent, /<p>No qPCR file uploaded<\/p>/);
  assert.doesNotMatch(absent, /reference Ct|estimate|checks/i);
  assert.match(ctx.labOutcome({...outcome, assay:"western"}), /<p>No western blot file uploaded<\/p>/);
  const reason = "Only 1 animal per group. At least 2 needed.";
  const unavailable = {...outcome, assay_uploaded:true, unavailable_reason:reason, assumptions:{},
    tests:[{label:"Drug versus Control", test:"Welch t-test", p:null, role:"primary", unavailable_reason:reason}]};
  assert.match(ctx.labOutcome(unavailable), /<p>Only 1 animal per group\. At least 2 needed\.<\/p>/);
  assert.doesNotMatch(ctx.labOutcome(unavailable), /file uploaded|could not estimate/i);
});

test("saved measurements and analyses identify uploaded files, row counts and timestamps", () => {
  const newer = {id:"new", data_kind:"real", files:["<new>.csv", "results.xlsx"], row_count:23, created:"2025-02-02T08:00:00Z"};
  const older = {id:"old", data_kind:"real", files:["old.csv"], row_count:1, created:"2025-02-01T08:00:00Z"};
  const date = ctx.labDate(newer.created).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const html = ctx.labSaved({datasets:[newer, older], runs:[newer, older, {id:"legacy", data_kind:"real", created:older.created}]});
  const [datasets, runs] = html.split("Previous analyses");
  for (const list of [datasets, runs]) {
    assert.match(list, new RegExp("&lt;new&gt;\\.csv, results\\.xlsx</strong><small>23 rows · " + date));
    assert.match(list, /old\.csv<\/strong><small>1 row/);
    assert(list.indexOf("results.xlsx") < list.indexOf("old.csv"));
  }
  assert.match(runs, /File name unavailable<\/strong><small>Row count unavailable/);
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
      scale:"percentage_points", observed:{effect:-4.023, group_n:7, control_n:8}, prediction_interval:[-9.023,-1.012],
      case:"additive", warnings:["An unmeasured interaction could move the effect outside this range."]},
    {outcome:"Ejection fraction", visit:"Day 7", group:"Treated", comparator:"Vehicle",
      reason:"No support at Day 7.", prediction_interval:null},
  ]}});
  assert.match(html, /Observed lab data.*?-4\.0 percentage points/);
  assert.match(html, /SIMULATED – virtual mouse.*?-9\.0 to -1\.0 percentage points/);
  assert.match(html, /Conditional 95% prediction interval/);
  assert.match(html, /An unmeasured interaction/);
  assert.match(html, /No prediction available for 1 comparison \(No support at Day 7\)/);
  assert.doesNotMatch(html, /Ejection fraction · Day 7/);
  assert.match(html, /This comparison is descriptive/);
  assert.match(html, /Show comparison statistics.*?-4\.023 percentage points/);
  assert.doesNotMatch(html, /data-lab-action="calibrate"/);
});

test("kit point forecasts show held-out error without looking like intervals", () => {
  const entry = {outcome:"Ejection fraction",visit:"Day 28",group:"Drug",comparator:"Vehicle",
    scale:"percentage_points", observed_note:"A recorded sex is required.", prediction_interval:null,
    forecast_note:"This forecast was generated later.",
    model_forecast:{effect:-7.58301,training_studies:3,validation:{mae:8.7654321,null_mae:6.321,visits:5,studies:1}}};
  const result = {data_kind:"real",run_kit_comparison:{entries:[entry],unavailable_count:3,
    unavailable_reasons:["Study settings differ.", "Study settings differ."]}};
  const point = ctx.labRunKitComparison(result);
  assert.match(point, /-7\.6 percentage points<\/strong><br>Fitted point forecast/);
  assert.match(point, /Point estimate from 3 training studies/);
  assert.match(point, /Held-out mean absolute error was <strong>8\.8 EF points<\/strong> versus 6\.3 assuming no effect across 5 visits in 1 external study/);
  assert.match(point, /Show comparison statistics.*?8\.7654321 percentage points/);
  assert.match(point, /This forecast was generated later/);
  assert.match(point, /A recorded sex is required/);
  assert.match(point, /No prediction available for 3 comparisons \(Study settings differ\)/);
  assert.match(point, /Prediction interval unavailable for the fitted model/);
  assert.doesNotMatch(point, /95% prediction interval/);
  const both = ctx.labRunKitComparison({...result,run_kit_comparison:{entries:[
    {...entry,prediction_interval:[-12,-3],interval_effect:-6.42},
  ]}});
  assert.match(both, /-7\.6 percentage points<\/strong><br>Fitted point forecast/);
  assert.match(both, /Pooled evidence · 95% prediction interval/);
  assert.match(both, /Estimated effect -6\.4 percentage points/);
});

test("the consent card offers practice before the first file picker", () => {
  const card = ctx.labConsentCard("ae123");
  for (const label of ["encrypted server", "never your rows", "Authorised service operators", "Where your data goes",
                        'data-lab-action="consent"', 'data-lab-action="practice"', "Use practice data"]) assert.ok(card.includes(label));
  assert.doesNotMatch(card, /type="file"/);
});

test("Continue records consent before enabling file selection; practice opens the seeded project without consent", async () => {
  for (const action of ["consent", "practice"]) {
    const calls = [], handlers = {}, workspace = {querySelector:() => null}, location = {};
    const host = {addEventListener:(event, handler) => { handlers[event] = handler; },
      querySelector:key => key === "[data-lab-workspace]" ? workspace : {focus:() => {}},
      setAttribute:() => {}, removeAttribute:() => {}};
    let accepted = false;
    const mounted = createUiContext({escapeHTML, content:{}, document:{querySelector:() => host}, location,
      lcHeader:() => "", lcPanel:ctx.lcPanel, lcPath:id => "/api/" + id, lcHref:(id, stage) => "#research/" + id + "/" + stage,
      api:async (path, payload) => {
        calls.push({path, payload});
        if (path === "/api/privacy/lab-consent") { accepted = true; return {lab_consent_at:"2026-11-25T10:00:00Z"}; }
        if (path === "/api/research-projects/demo") return {id:"demo-id",data_kind:"synthetic"};
        return {can_upload:true, lab_consent_required:!accepted, datasets:[], runs:[],
          version:{version:1, title:"Locked design", fields:{fields:{continuous:{}}}}};
      }});
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/lab.js"), "utf8"), mounted);
    await mounted.openLabStage({id:"study"}, () => true);
    assert.doesNotMatch(workspace.innerHTML, /type="file"/);
    handlers.click({target:{closest:() => ({dataset:{labAction:action}})}});
    await new Promise(setImmediate);
    assert.equal(accepted, action === "consent");
    if (accepted) {
      assert.match(workspace.innerHTML, /type="file"/);
      assert.deepEqual(calls.map(call => call.path), ["/api/study","/api/privacy/lab-consent","/api/study"]);
      assert.equal(calls[1].payload.consent, true);
    } else {
      assert.equal(location.hash, "#research/demo-id/analyse");
      assert.deepEqual(calls.map(call => call.path), ["/api/study","/api/research-projects/demo"]);
      await mounted.openLabStage({id:"demo-id", demo:true}, () => true);
      assert.doesNotMatch(workspace.innerHTML, /type="file"|Before your first lab upload/);
    }
  }
});
