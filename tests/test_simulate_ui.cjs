const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const ctx = vm.createContext({
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;"),
  lcPanel: (title, body) => "<section><h2>" + title + "</h2>" + body + "</section>",
  lcHref: (id, route) => "#research/" + id + "/" + route,
  lcPath: (id, route) => "/api/research/" + id + route,
  citationChips: ids => ids.map(id => "PMID " + id).join(" "),
  label: value => value,
  measurementScales: {percentage_points:"Percentage points"},
});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/simulate.js"), "utf8"), ctx);

const design = {
  title:"Cardiac function <pilot>", primary_outcome:"Ejection fraction", secondary_outcomes:["Heart rate"],
  time_points:["Baseline", "before follow-up", "Week 4"], n_per_group:46,
  arms:[
    {name:"Control", coexposure:"", cumulative_dose_mg_kg:0},
    {name:"Treatment", coexposure:"", cumulative_dose_mg_kg:24},
    {name:"Combined <treatment>", coexposure:"Stress", cumulative_dose_mg_kg:24},
  ],
};
const version = {version:1, fingerprint:"locked", design};
const pages = ["compare", "settings", "run"];

function field(html, name) {
  const tag = html.match(new RegExp('<(?:input|select)\\b[^>]*\\bname="' + name + '"[^>]*>'));
  assert.ok(tag, "Expected field " + name);
  return tag[0];
}

test("a scenario has three freely accessible steps and one run submission", () => {
  const html = ctx.mouseControls(version, null, "#research/demo/design");
  assert.equal(html.match(/<form\b/g)?.length, 1);
  assert.match(html, /<form\b[^>]*id="m2-run"/);
  const panels = [...html.matchAll(/<section\b[^>]*\bdata-sim-page="([^"]+)"[^>]*>/g)];
  assert.deepEqual(panels.map(([,key]) => key), pages);
  for (const [tag, key] of panels) assert.equal(/\shidden\b/.test(tag), key !== "compare");
  const nav = [...html.matchAll(/<button\b[^>]*\bdata-sim-go="([^"]+)"[^>]*>/g)];
  for (const key of pages) assert.ok(nav.some(([,target]) => target === key), key);
  for (const [tag] of nav) assert.match(tag, /\btype="button"/);
  assert.ok(nav.some(([tag,key]) => key === "compare" && tag.includes('aria-current="step"')));
  assert.equal(html.match(/<button\b[^>]*\btype="submit"/g)?.length, 1);
  for (const name of ["endpoint", "arm", "day", "dose", "n", "seed", "coexposure"]) field(html,name);
  assert.doesNotMatch(html, /<pilot>|<treatment>/);
  assert.match(html, /Cardiac function &lt;pilot/);
});

test("locked defaults and saved overrides preserve blank doses, baseline visits and a zero seed", () => {
  const fresh = ctx.mouseControls(version, null);
  assert.match(field(fresh,"day"), /value="28"/);
  assert.match(field(fresh,"n"), /value="46"/);
  assert.match(field(fresh,"dose"), /value="24"/);
  assert.match(field(fresh,"coexposure"), /\sdisabled\b/);
  assert.doesNotMatch(field(fresh,"coexposure"), /\schecked\b/);
  const visits = [...fresh.matchAll(/<button\b[^>]*\bdata-sim-visit="([^"]+)"[^>]*>/g)];
  assert.deepEqual(visits.map(([,day]) => day), ["0", "28"]);
  assert.match(visits[1][0], /aria-pressed="true"/);

  const saved = {arm:2, day:0, n:20, seed:0, endpoint:"Heart rate", scenario:{dose:null, include_coexposure:false}};
  const restored = ctx.mouseControls(version, saved);
  assert.match(field(restored,"day"), /value="0"/);
  assert.match(field(restored,"dose"), /value=""/);
  assert.match(field(restored,"n"), /value="20"/);
  assert.match(field(restored,"seed"), /value="0"/);
  assert.doesNotMatch(field(restored,"coexposure"), /\s(checked|disabled)\b/);
  assert.match(restored, /<option\b(?=[^>]*\bvalue="2")(?=[^>]*\bselected)[^>]*>Combined &lt;treatment/);
  assert.match(restored, /<option\b[^>]*\bselected[^>]*>Heart rate<\/option>/);

  const zeroDose = ctx.mouseControls(version, {...saved, scenario:{dose:0, include_coexposure:true}});
  assert.match(field(zeroDose,"dose"), /value="0"/);
  assert.match(field(zeroDose,"coexposure"), /\schecked\b/);
});

test("switching steps keeps one panel active and exposes the run button only on the final step", () => {
  let focus;
  const panels = pages.map(key => ({dataset:{simPage:key}}));
  const buttons = pages.map(key => ({
    dataset:{simGo:key},
    setAttribute(name, value) { this[name] = value; },
    removeAttribute(name) { delete this[name]; },
  }));
  const next = {dataset:{}}, back = {dataset:{}}, submit = {};
  const controls = {
    "[data-sim-back]":back, "[data-sim-next]":next, '[type="submit"]':submit,
    ...Object.fromEntries(pages.map(key => ["#sim-title-" + key, {focus() { focus = key; }}])),
  };
  const form = {dataset:{}, querySelector: selector => controls[selector],
    querySelectorAll: selector => ({"[data-sim-page]":panels, ".sim-step":buttons})[selector]};
  ctx.simShowPage(form, "run", true);
  assert.deepEqual(panels.filter(panel => !panel.hidden).map(panel => panel.dataset.simPage), ["run"]);
  assert.deepEqual(buttons.filter(button => button["aria-current"] === "step").map(button => button.dataset.simGo), ["run"]);
  assert.equal(focus, "run");
  assert.equal(next.hidden, true);
  assert.equal(submit.hidden, false);
  assert.equal(back.dataset.simGo, "settings");
  ctx.simShowPage(form, "settings");
  assert.equal(focus, "run");
  assert.equal(back.dataset.simGo, "compare");
  assert.equal(next.dataset.simGo, "run");
  assert.equal(submit.hidden, true);
  ctx.simShowPage(form, "compare");
  assert.equal(back.hidden, true);
  assert.equal(next.dataset.simGo, "settings");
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
  const arm = {name,intervention:"Drug",coexposure:"Stress",cumulative_dose_mg_kg:24};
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
  assert.match(ctx.simScenarioSheet(design,arm,"EF",45,12,false), /Drug vs Control/);
  assert.match(ctx.simScenarioSheet(design,arm,"EF",27,24,true), /Drug \+ Stress vs Control/);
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
  assert.doesNotMatch(additive, /Saved random-effects method|Drug <A>/);
});
