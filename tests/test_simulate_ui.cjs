const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const ctx = createUiContext({
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;"),
  lcPanel: (title, body) => "<section><h2>" + title + "</h2>" + body + "</section>",
  lcHref: (id, route) => "#research/" + id + "/" + route,
  lcPath: (id, route) => "/api/research/" + id + route,
  citationChips: ids => ids.map(id => "PMID " + id).join(" "),
  label: value => value,
  efSource: source => source.title,
  measurementScales: {percentage_points:"Percentage points"},
});
for (const script of ["simulate.js", "playback.js"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui", script), "utf8"), ctx);
}

const design = {
  title:"Cardiac function <pilot>", primary_outcome:"Ejection fraction", secondary_outcomes:["Heart rate"],
  time_points:["Baseline", "before follow-up", "Week 4"], n_per_group:46,
  arms:[
    {name:"Control", coexposure:"", cumulative_dose_mg_kg:0},
    {name:"Treatment", intervention:"Drug", coexposure:"", cumulative_dose_mg_kg:24},
    {name:"Combined <treatment>", intervention:"Drug", coexposure:"Stress", cumulative_dose_mg_kg:24},
  ],
};
const version = {version:1, fingerprint:"locked", design};

function field(html, name) {
  const tag = html.match(new RegExp('<(?:input|select)\\b[^>]*\\bname="' + name + '"[^>]*>'));
  assert.ok(tag, "Expected field " + name);
  return tag[0];
}

test("one simulator form opens at the locked settings for the combined group", () => {
  const html = ctx.mouseControls(version);
  assert.equal(html.match(/<form\b/g)?.length, 1);
  assert.match(html, /<form\b[^>]*id="m2-run"/);
  assert.doesNotMatch(html, /data-sim-page|sim-step|Design power/);
  assert.equal(html.match(/<button\b[^>]*\btype="submit"/g)?.length, 1);
  for (const name of ["endpoint", "arm", "day", "dose", "n", "seed", "coexposure"]) field(html,name);
  assert.match(html, /<option value="2" selected>Combined &lt;treatment/);
  assert.doesNotMatch(html, /<treatment>/);
  assert.match(field(html,"day"), /value="28"/);
  assert.match(field(html,"dose"), /value="24"/);
  assert.match(field(html,"coexposure"), /\schecked\b/);
  assert.match(html, /class="sim-cohort" hidden/);
  assert.equal(ctx.simDefaultSettings({...version, design:{...design,time_points:["Baseline"]}}).day,0);
});

function previewFixture() {
  const combined = {pmid:"123", cohort_id:"one cohort", comparator:"Saline", exposure:"Drug", coexposure:"Stress",
    record_type:"arms", endpoint:"Ejection fraction", control_mean:45, control_n:7, control_sd:6,
    treated_mean:32.1, treated_n:6, day:27, dose_mg_kg:24, dose_status:"reported", effect:-12.9,
    species:"mouse", strain:"C57BL/6N", sex:"female", scale:"percentage_points", unit:"%"};
  const drugOnly = {...combined, coexposure:"", effect:-5.6, treated_mean:39.4};
  const preview = {endpoint:"Ejection fraction", day:28, arm_name:"Combined <treatment>", data_kind:"SIMULATED – virtual mouse",
    prediction:{status:"outside the evidence", reason:"Outside bounds.", scale:"percentage_points",
      query:{day:28,dose_mg_kg:24}},
    observations:[], options:[{day:27,dose:24,kind:"measured",studies:1,observations:[combined]}]};
  return {preview, combined, drugOnly, state:{id:"demo", records:{eligible_pmids:["123"], quantitative:[combined,drugOnly]}}};
}

test("nearby measured settings lead with the setting and retain the same-control comparison", () => {
  const {preview,state} = previewFixture();
  const view = ctx.simPreviewView(preview,state,[]);
  assert.match(view.title,/Nearest measured setting is day 27 at 24 mg\/kg/);
  assert.match(view.caption,/One published study · day 27 · Drug \+ Stress/);
  assert.match(view.html,/can’t forecast day 28 at 24 mg\/kg\. The nearest measured setting is day 27/);
  assert.match(view.html,/Try day 27 \(1 study\)/);
  assert.match(view.html,/−12.9/);
  assert.match(view.html,/−5.6/);
  assert.match(view.html,/Each group compared with Saline/);
  assert.match(view.html,/Combined &lt;treatment/);
  assert.doesNotMatch(view.html,/95% prediction interval|SIMULATED|No forecast available/);
  assert.match(view.receipts,/45%/);
  assert.match(view.receipts,/PMID 123/);
});

test("same comparator labels do not join contrasts from different animals, sources or visits", () => {
  const {combined,drugOnly} = previewFixture();
  for (const different of [
    {cohort_id:"another cohort"}, {pmid:"another study"}, {control_mean:49}, {control_n:5}, {day:28}, {dose_mg_kg:16},
    {control_sd:7}, {species:"rat"}, {strain:"BALB/c"}, {sex:"male"}, {unit:"fraction"}, {dose_status:"unreported"},
    {record_type:"effect"},
  ]) {
    assert.equal(ctx.simObservationPair(combined,[{...drugOnly,...different}]), null);
  }
  assert.equal(ctx.simObservationPair(combined,[drugOnly]), drugOnly);
  assert.equal(ctx.simObservationPair({...combined, control_sd:undefined},[{...drugOnly, control_sd:undefined}]), null);
  assert.equal(ctx.simObservationPair(combined,[drugOnly,{...drugOnly,effect:0}]), null);
});

test("forecasts, observed alternatives, and missing sources each offer a relevant next action", () => {
  const {preview,state,combined} = previewFixture();
  const forecast = ctx.simPreviewView({...preview,prediction:{...preview.prediction,status:"predicted",
    effect:-3,prediction_interval:[-7,1]}},state,[]);
  assert.equal(forecast.forecast,true);
  assert.match(forecast.title,/Forecast of −3 percentage points on day 28/);
  assert.match(forecast.html,/SIMULATED – virtual mouse/);
  assert.match(forecast.html,/95% prediction interval −7 to \+1/);
  assert.doesNotMatch(forecast.html,/−12.9/);
  const measured = ctx.simPreviewView({...preview,day:27,observations:[combined],options:[]},
    {...state,records:{...state.records,quantitative:[combined]}},[]);
  assert.match(measured.html,/Observed/);
  assert.match(measured.html,/Drug \+ Stress vs Saline/);
  assert.match(measured.html,/Add a publication measurement/);
  const absent = ctx.simPreviewView({...preview,options:[]},{id:"demo",records:{quantitative:[],eligible_pmids:[]}},[]);
  assert.match(absent.html,/Review the papers in Know/);
});

test("the preview distinguishes conditional ranges and keeps limitations with the receipts", () => {
  const {preview,state} = previewFixture();
  const forecast = ctx.simPreviewView({...preview,prediction:{...preview.prediction,status:"predicted",
    effect:-3,prediction_interval:[-7,1],case:"additive",assumption:"No interaction assumed.",
    warnings:["Few independent studies.", "The unmeasured interaction could move the effect outside this range."]}},state,[]);
  assert.match(forecast.html, /Conditional 95% prediction interval −7 to \+1/);
  assert.match(forecast.html, /No interaction assumed/);
  assert.doesNotMatch(forecast.html, /Few independent studies/);
  assert.match(forecast.receipts, /Forecast limits[\s\S]*Few independent studies[\s\S]*unmeasured interaction/);
});

test("editing pending settings and a failed preview clear the previous result and offer a retry", async () => {
  const {preview,state} = previewFixture();
  const element = () => ({
    innerHTML:"", textContent:"", listeners:{},
    addEventListener(type, fn) { this.listeners[type] = fn; },
    setAttribute() {}, removeAttribute() {},
    replaceChildren() { this.innerHTML = ""; },
    focus() {},
  });
  const heading = element(), result = element(), visual = element(), source = element(), cohort = element();
  const form = element(), host = element(), error = element();
  const day = {value:"28", valueAsNumber:28, validity:{valid:true}};
  form.elements = {day, dose:{value:"24", valueAsNumber:24, validity:{valid:true}},
    arm:{value:"2", focus() {}}, endpoint:{value:"Ejection fraction"}, coexposure:{checked:true}};
  form.querySelector = selector => ({".form-error":error}[selector]);
  result.querySelector = () => null;
  host.querySelector = selector => ({
    "#m2-run":form, "[data-sim-preview]":result, "[data-sim-visual]":visual, "[data-sim-sources]":source, ".sim-cohort":cohort,
  }[selector]);
  const content = element();
  content.querySelector = selector => ({"#m2-sim-stage":host, ".lc-header h1":heading}[selector]);
  let previewCount = 0;
  const integration = createUiContext({...ctx, content, lcHeader:() => "", renderMeasurementPanel:() => "",
    simBenchmarkCard:() => "", mountVirtualMouse: slot => { slot.innerHTML = "Replay illustration"; },
    api: async route => {
      if (route.endsWith("/what-if")) {
        if (++previewCount === 2) throw Error("Evidence check interrupted.");
        return preview;
      }
      if (route.endsWith("/simulate")) return {...state, version, calibration:{}};
      return [];
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/simulate.js"), "utf8"), integration);
  await integration.openSimulationStage({id:"demo"}, () => true);
  assert.match(result.innerHTML, /Try day 27/);
  assert.match(heading.textContent, /Nearest measured setting is day 27/);
  assert.match(visual.innerHTML, /Replay illustration/);
  assert.match(source.innerHTML, /PMID 123/);
  form.listeners.input({target:day});
  assert.match(heading.textContent, /Check what your design might show/);
  assert.match(result.innerHTML, /data-sim-retry/);
  assert.doesNotMatch(result.innerHTML, /Try day 27|−12.9/);
  assert.equal(visual.innerHTML, "");
  assert.equal(source.innerHTML, "");
  await host.listeners.click({target:{closest:() => ({
    hasAttribute: name => name === "data-sim-retry",
  })}});
  assert.match(result.innerHTML, /Evidence check interrupted/);
  assert.match(result.innerHTML, /data-sim-retry/);
  assert.equal(visual.innerHTML, "");
  assert.equal(cohort.hidden, true);
});

test("the fitted estimate leads Simulate and keeps validation separate from observations", () => {
  const {preview,state} = previewFixture();
  const model = {effect:-4.5, day:35, training_studies:3, administration_days:[0, 7, 14, 21, 28],
    sources:[{title:"Training publication"}], validation:{mae:12.9, null_mae:16.5, visits:2, studies:1,
      source:{title:"Held-out paper"}}};
  const prediction = {...preview.prediction, query:{day:35,dose_mg_kg:20,comparator:"Saline"}, model_forecast:model};
  const result = ctx.simPreviewView({...preview, day:35, arm_name:"Doxorubicin alone", prediction}, state, []);
  assert.match(result.title, /Fitted forecast of −4\.5 EF points on day 35/);
  assert.match(result.caption, /Doxorubicin alone versus Saline/);
  assert.match(result.html, /SIMULATED – virtual mouse/);
  assert.match(result.html, /3 training studies/);
  assert.match(result.html, /12\.9 EF points[\s\S]*16\.5[\s\S]*2 visits in 1 external study/);
  assert.doesNotMatch(result.html, /95% prediction interval|Observed|Generate simulated/);
  assert.match(result.receipts, /Training publication[\s\S]*Held-out paper/);
  assert.equal(result.forecast, false);
  assert.equal(result.fitted, true);
});

test("forecast coverage and virtual cohort availability report independent outcomes", () => {
  const available = {
    status:"predicted", query:{}, scale:"percentage_points", effect:-3, prediction_interval:[-7, 1],
    reason:"Matched summaries.", studies:["123"], records:[], warnings:[],
  };
  const limited = {...available, status:"too little evidence", effect:null, prediction_interval:null,
    reason:"No comparable source measurements.", studies:[]};
  const run = {
    id:"example", version:1, arm:1, day:28, endpoint:design.primary_outcome, control:"Control", n:46,
    time_course:[], data_kind:"SIMULATED", predictions:{Treatment:available, "Combined <treatment>":limited},
    cohort_count:0, cohort_message:"Every intervention needs compatible source measurements.",
  };
  const show = overrides => ctx.mouseRunView({id:"demo"}, {...run, ...overrides}, version);
  const partial = show({});
  assert.match(partial, /1 of 2 comparisons/);
  assert.match(partial, /Virtual cohort unavailable/i);
  assert.match(partial, /Every intervention needs compatible source measurements/);
  assert.match(partial, /95% prediction interval/i);
  assert.match(partial, /PMID 123/);
  assert.doesNotMatch(partial, /<a[^>]*\bdownload\b/);
  const predictions = {Treatment:available, "Combined <treatment>":available};
  const fullWithoutCohort = show({predictions});
  assert.match(fullWithoutCohort, /2 of 2 comparisons/);
  assert.match(fullWithoutCohort, /Virtual cohort unavailable/i);
  const fullWithCohort = show({predictions, cohort_count:138, cohort_message:""});
  assert.match(fullWithCohort, /Virtual cohort ready/i);
  assert.match(fullWithCohort, /<a[^>]*\bdownload\b[^>]*>/);
  assert.match(fullWithCohort, /138/);
});

test("the saved forecast uses its actual exposure when the design group’s co-exposure was removed", () => {
  const name = "Drug with stress";
  const query = {exposure:"Drug",coexposure:"",dose_mg_kg:12};
  const unavailable = {status:"outside the evidence", query, scale:"percentage_points", effect:null,
    records:[{day:27,dose_mg_kg:24,effect:-5.601,pmid:"123"}], studies:["123"], reason:"Observed day 27."};
  const run = {version:1,day:45,endpoint:"EF",control:"Control",predictions:{[name]:unavailable},arm:1,
    n:46,seed:7,cohort_count:0,time_course:[]};
  const html = ctx.mouseRunView({id:"demo"},run);
  assert.match(html, /Forecast requested for day 45/);
  assert.match(html, /0 of 1 comparison/);
  assert.match(html, /<h4>Drug<\/h4>/);
  assert.match(html, /Design group · Drug with stress · 12 mg\/kg cumulative/);
  assert.match(html, /Observed day 27 · 24 mg\/kg cumulative · Observed effect -5.601/);
  assert.match(html, /Seed 7.*No animals were drawn/);
  assert.doesNotMatch(html, /Forecast calculation/);
});

test("supported direct and additive estimates disclose the calculation used for that forecast", () => {
  const prediction = {status:"predicted",query:{},effect:-3,scale:"percentage_points",prediction_interval:[-8,2],
    case:"direct",method:"Saved random-effects method",studies:["42","6"],records:[{pmid:"42",variance:4}]};
  const run = {version:1,day:24,endpoint:"EF",control:"Control",predictions:{Drug:prediction}};
  const direct = ctx.forecastRows(run);
  assert.match(direct, /weighted mean/);
  assert.match(direct, /Saved random-effects method/);
  assert.match(direct, /Sampling SE 2/);
  const additive = ctx.forecastRows({...run,predictions:{Mixed:{...prediction,case:"additive",components:[
    {query:{exposure:"Drug <A>"},effect:-4}, {query:{exposure:"Stress"},effect:1},
  ]}}});
  assert.match(additive, /Drug &lt;A(?:>|&gt;) \(-4\) \+ Stress \(1\) ≈ -3 Percentage points/);
  assert.match(additive, /no-interaction assumption/);
  assert.match(additive, /Conditional 95% prediction interval/);
  assert.doesNotMatch(additive, /Saved random-effects method|Drug <A>/);
});
