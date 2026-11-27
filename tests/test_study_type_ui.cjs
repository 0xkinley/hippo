const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const document = { addEventListener() {}, querySelector() { return document; } };
const ui = createUiContext({
  document,
  location: {hash:"#research/test/ask"},
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;"),
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8"), ui);
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/clinical.js"), "utf8"), ui);

test("clinical saved-item labels identify the aggregate analysis and its local time", () => {
  const created = "2026-11-24T10:25:00+00:00";
  const clock = new Date(created).toLocaleString(undefined, {dateStyle:"medium", timeStyle:"short"});
  assert.equal(ui.chartRunLabel({filename:"unused.csv", row_count:9, created, data_kind:"real"}), `Observed chart review · ${clock}`);
  assert.equal(ui.chartRunLabel({created, data_kind:"synthetic"}), `Synthetic practice · ${clock}`);
});

test("clinical results format ratios, Table 1 and complete missingness without rounding saved statistics", () => {
  const ratio = {estimate:1.58333333, interval:[1.029, 2.43421]};
  const group = {events:38, total:100, rate:.38, interval:[.29, .48]};
  const byGroup = value => ({exposed:value, comparison:value});
  const item = {n:100, median:52.5, q1:40.25, q3:71.25};
  const result = {id:"analysis", data_kind:"real", data_label:"Observed data", outcome:"Transfer", outcome_window:"Day 7",
    group_labels:byGroup("Study group"), incidence:byGroup(group),
    comparison:{test:{p:.032, method:"Pearson chi-square"}, risk_ratio:ratio,
      odds_ratio:{estimate:1.9, interval:[.99, null], unbounded:{upper:true}},
      adjusted:{estimate:1.8, interval:[1, 3.5], n:100, confounders:[{label:"Age"}]}},
    table1:[{key:"age", label:"Age at index", type:"integer", unit:"years", groups:byGroup(item)},
      {key:"measure", label:"Measure", type:"number", groups:byGroup({n:100, median:2, q1:1.23, q3:4.56})},
      {key:"binary", label:"Other condition", type:"binary", groups:byGroup({n:100, positive:50, proportion:.5})}],
    missingness:[{key:"age", label:"Age at index", groups:byGroup({missing:0,total:100})}],
    missing_data_plan:"Report by group", flow:{reason:"Flow from import"}, paired:[], figures:[],
    literature:{records:[], caveats:[], sentence:"No related rates"}, caveats:[]};
  const render = () => ui.chartResults({id:"test"}, result);
  const html = render();
  assert.match(html, /Risk ratio<\/strong> 1\.58 \(95% CI 1\.03 to 2\.43\)/);
  assert.match(html, /Odds ratio<\/strong> 1\.90 \(95% CI 0\.99 to ∞\)/);
  assert.match(html, /Adjusted odds ratio<\/strong> 1\.80 \(95% CI 1\.00 to 3\.50\)/);
  assert.match(html, /38\.0%/);
  assert.match(html, /Age at index \(years\)<small>median \(IQR\)<\/small>/);
  assert.match(html, /53 \(40 to 71\) · n=100/);
  assert.match(html, /2\.0 \(1\.2 to 4\.6\) · n=100/);
  assert.doesNotMatch(html, /Other condition<small>median/);
  assert.match(html, /<p>No missing values in any field<\/p>/);
  assert.doesNotMatch(html, /<table[^>]*>[\s\S]*?<th role="columnheader" scope="col">Field<\/th>/);
  assert.match(html, /&quot;estimate&quot;: 1\.58333333/);
  result.missingness[0].groups.comparison = {missing:1,total:100};
  assert.match(render(), /<span>1 of 100<\/span>/);
  assert.doesNotMatch(render(), /No missing values in any field/);
  result.missingness[0].groups.comparison = {missing:"<5", total:"suppressed"};
  result.incidence.exposed = {events:"<5", total:"suppressed", rate:null, interval:null};
  result.table1[0].groups.exposed = {n:"<5", median:null, q1:null, q3:null};
  result.table1[2].groups.exposed = {n:20, positive:"suppressed", proportion:null};
  result.suppression_notice = "Counts below 5 and related totals are protected.";
  result.comparison = {test:{protected:true, direction:"lower", p_band:"p<0.05"}, risk_ratio:null, odds_ratio:null,
    adjusted:{protected:true, direction:"higher", p_band:"p≥0.05"}};
  result.paired = [{group:"comparison", followup_label:"Day seven", baseline_label:"Day one", n:"suppressed",
    protected:true, direction:"unchanged", p_band:"p≥0.05"}];
  result.survival = {groups:{exposed:{protected:true}, comparison:{}}};
  const protectedView = render();
  assert.match(protectedView, /Counts below 5 and related totals are protected/);
  assert.match(protectedView, /&lt;5 of suppressed/);
  assert.match(protectedView, /Not shown \(small numbers\) · n=&lt;5/);
  assert.match(protectedView, /suppressed of 20 · Not shown \(small numbers\)/);
  assert.doesNotMatch(protectedView, /null%|No missing values in any field/);
  assert.match(protectedView, /Outcome in Study group relative to Study group<\/strong> · lower · p&lt;0.05/);
  assert.match(protectedView, /Adjusted odds<\/strong> · higher · p≥0.05/);
  assert.match(protectedView, /<span>unchanged<\/span>/);
  assert.match(protectedView, /Event-free probability is withheld for Study group/);
  assert.match(protectedView, /target="_blank" rel="noopener noreferrer">Open Write in a new tab/);
  assert.doesNotMatch(protectedView, /Risk ratio<\/strong>|Odds ratio<\/strong>/);
});

test("only available study type cards can start a question", () => {
  const html = ui.studyTypeCards([
    {id:"lab_animal", name:"Lab experiment", description:"Explore a lab question", available:true},
    {id:"clinical_retrospective", name:"Study from patient records", description:"Plan a review", available:true},
    {id:"survey_population", name:"Survey / population study", description:"Future work", available:false},
    {id:"prospective_clinical", name:"Prospective clinical study", description:"<Future>", available:false},
  ]);
  assert.equal([...html.matchAll(/<button[^>]*data-study-type/g)].length, 2);
  assert.equal([...html.matchAll(/data-study-preview/g)].length, 2);
  assert.equal([...html.matchAll(/Coming soon/g)].length, 2);
  assert.match(html, /&lt;Future>/);
});

test("clinical Ask uses its configured vocabulary and submits blank animal details", () => {
  const html = ui.askView({id:"test", question:"Clinical question", stages:{ask:{status:"in progress"}}, study_flow:{name:"Study from patient records", stages:{ask:{name:"Ask"}}, question_fields:{
    population:"Patients or population", exposure:"Exposure in the records", outcomes:"Outcomes to measure",
  }}}, {status:"idle"});
  assert.match(html, /Patients or population/);
  assert.match(html, /Exposure in the records/);
  assert.doesNotMatch(html, /name="(?:species|strain|sex)"/);
  const fields = ui.askData({elements:{population:{value:" adults "}, exposure:{value:"exercise"}}});
  assert.equal(fields.population, "adults");
  assert.equal(fields.exposure, "exercise");
  for (const key of ["species", "strain", "sex"]) assert.equal(fields[key], "");
});

test("clinical Design is reachable from the project during evidence review", () => {
  const stages = {ask:{name:"Ask"}, know:{name:"Know"}, design:{name:"Design"},
    simulate:{name:"Expected results"}, analyse:{name:"Analyse"}, write:{name:"Write"}};
  const p = {id:"test", question:"Clinical question", study_type:"clinical_retrospective", confirmed_at:"today", pieces:[],
    stages:{ask:{status:"done"}, know:{status:"needs attention"}, design:{status:"not started"},
      simulate:{status:"not started"}, analyse:{status:"not started"}, write:{status:"not started"}},
    study_flow:{name:"Study from patient records", stages, design_available:true, simulate:false, analyse_available:true}};
  const opened = ui.journeyView(p);
  assert.match(opened, /data-stage="design"><a href="#research\/test\/design"[\s\S]*?<small>Ready<\/small>/);
  assert.match(opened, /data-stage="simulate"><a href="#research\/test\/simulate"/);
  const saved = ui.journeyView({...p, stages:{...p.stages, design:{status:"in progress"}}});
  assert.match(saved, /Current stage · Design/);
  const locked = ui.journeyView({...p, clinical_design:{versions:[{protocol:{outcome:"Primary outcome", outcome_window:"Visit window"}}]}});
  assert.match(locked, /Locked chart-review protocol[\s\S]*Primary outcome · Visit window[\s\S]*Review the protocol/);
  assert.match(locked, /data-stage="analyse"[^>]*><a href="#research\/test\/analyse"/);
});

test("Ask previews a correction and offers a versioned rerun without changing the active search", () => {
  const project = {id:"test", question:"Study question", confirmed_at:"yesterday", search_version:2,
    review_id:"current", question_structured:{exposure:"Stress", outcomes:"Treatment-induced change"},
    ask_correction:{fields:{exposure:"Stress, Treatment", outcomes:"Change"}, query:"(Stress) AND (Treatment) AND (Change)"},
    search_history:[{version:1, review_id:"prior", query:"old terms"}],
    stages:{ask:{status:"done"}}, study_flow:{name:"Lab experiment", stages:{ask:{name:"Ask"}},
      question_fields:{exposure:"Exposure", outcomes:"Outcomes", comparison:"Comparison"}}};
  const html = ui.askView(project, {status:"done"});
  assert.match(html, /value="Stress, Treatment"/);
  assert.match(html, /value="Change"/);
  assert.match(html, /Re-run search with these terms/);
  assert.match(html, /<details class="lc-query lc-disclosure" data-ask-query><summary>Show search query/);
  assert.match(html, /Previous searches[\s\S]*\/screening\/prior[\s\S]*old terms/);
  const running = ui.askView(project, {status:"running"});
  assert.match(running, /value="Treatment-induced change" readonly/);
  assert.match(running, /Pause the active search/);
  assert.doesNotMatch(running, /Re-run search with these terms/);
});
