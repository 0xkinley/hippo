const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const ctx = createUiContext({
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;"),
  measurementScales: {absolute:"Absolute difference", percentage_points:"Percentage points"},
});
for (const script of ["simulate.js", "playback-figure.js", "playback.js"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui", script), "utf8"), ctx);
}

const reference = "Control", treatment = "Treatment <arm>";
const version = {version:1, design:{arms:[{name:reference}, {name:treatment}]}};
function savedRun(options = {}) {
  return {
    id:"abc", version:1, arm:1, control:reference, endpoint:"Recall score", day:28, n:4, seed:67,
    predictions:{[treatment]:{status:"outside the evidence", case:"direct", scale:"absolute",
      studies:["12"], records:[], effect:null, prediction_interval:null}},
    time_course:[], cohort_count:0, ...options,
  };
}

test("playback shows only reported observations by the requested day, including baseline and zero effects", () => {
  const run = savedRun();
  run.time_course = [{day:18, effect:2, interval:[0,4], status:"predicted"}];
  run.predictions[treatment].records = [
    {day:27, effect:-1.5, pmid:"11"}, {day:29, effect:4, pmid:"12"},
    {day:null, effect:7, pmid:"13"}, {day:0, effect:0, pmid:"14"},
  ];
  const model = ctx.playbackModel(run, version);
  assert.equal(model.day, 28);
  assert.deepEqual(Array.from(model.groups, g => g.name), [reference, treatment]);
  assert.equal(model.groups[0].reference, true);
  assert.equal(model.groups[1].reference, false);
  const observations = Array.from(model.groups[1].observations, o => [o.day,o.effect]).sort((a,b) => a[0]-b[0]);
  assert.deepEqual(observations, [[0,0],[27,-1.5]]);
  assert.deepEqual(Array.from(model.groups[1].sources, o => o.day), [0,27,29]);
  assert.equal(model.groups[1].forecast, false);
  assert.equal(model.groups.reduce((count, g) => count + g.sample.length, 0), 0);
});

test("a supported zero effect stays a forecast and real simulated zeros stay in their saved groups", () => {
  const run = savedRun({day:0, n:2, cohort_count:4, cohort_preview:[
    {group:reference, value:0}, {group:treatment, value:8},
    {group:reference, value:3}, {group:treatment, value:9},
  ]});
  Object.assign(run.predictions[treatment], {status:"predicted", effect:0, prediction_interval:[-2,2],
    records:[{day:1, effect:5, pmid:"11"}, {day:0, effect:0, pmid:"12"}]});
  const {day,groups} = ctx.playbackModel(run, version);
  assert.equal(day, 0);
  assert.equal(groups[1].forecast, true);
  assert.deepEqual(Array.from(groups[1].observations, o => o.day), [0]);
  assert.deepEqual(Array.from(groups[0].sample), [0,3]);
  assert.deepEqual(Array.from(groups[1].sample), [8,9]);
  assert.equal(groups.reduce((count, g) => count + g.sample.length, 0), run.cohort_count);

  delete run.cohort_preview;
  const savedWithoutPreview = ctx.playbackModel(run, version);
  assert.equal(savedWithoutPreview.groups[1].forecast, true);
  assert.ok(savedWithoutPreview.groups.every(group => group.sample.length === 0));
});

test("the virtual mouse illustration includes its heart only for a cardiac outcome", () => {
  const html = ctx.virtualMouseIllustration(true);
  assert.match(html, /<svg\b[^>]*role="img"/);
  assert.match(html, /sim-mouse-heart/);
  assert.doesNotMatch(html, /\.webp|<input|<button/);
  assert.doesNotMatch(ctx.virtualMouseIllustration(false), /sim-mouse-heart/);
});

test("a measured visit does not produce replay controls", () => {
  const root = {};
  const preview = {endpoint:"Ejection fraction", prediction:{status:"too little evidence"}};
  ctx.mountVirtualMouse(root, preview, {design:{species:"Mouse"}}, null);
  assert.match(root.innerHTML, /Schematic mouse/);
  assert.doesNotMatch(root.innerHTML, /data-sim-replay|<input|0 virtual animals/);
});

function cardiacFixture() {
  const selected = "Combined exposure", comparator = "Vehicle";
  const first = "Drug only", source = "123456";
  const cardiacVersion = {version:2, design:{species:"mouse", arms:[
    {name:comparator}, {name:first,intervention:"Drug"}, {name:selected,intervention:"Drug",coexposure:"Stress"},
  ]}};
  const record = {day:27, effect:-5, pmid:source, revision:"verified-revision", dose_mg_kg:24,
    locator:"Supplementary table 4, row 14", by:"Researcher transcription", cohort_id:"shared-cohort"};
  const prediction = {status:"outside the evidence", scale:"percentage_points", unit:"%",
    effect:null, prediction_interval:null, records:[record], query:{exposure:"Drug",coexposure:"Stress",dose_mg_kg:24}};
  const run = savedRun({version:2, arm:2, control:comparator, endpoint:"Ejection fraction", predictions:{
    [first]:{...prediction, query:{...prediction.query,coexposure:""}, records:[]}, [selected]:prediction,
  }});
  const quantitative = {record_type:"arms", ...record, scale:"percentage_points", unit:"%", exposure:"Drug",
    comparator, coexposure:"Stress", dose_status:"reported", control_mean:45, treated_mean:40,
    control_n:7, treated_n:6};
  return {run,cardiacVersion,record,quantitative};
}

function visibleText(html) {
  return html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
}

test("the unavailable forecast links directly to the selected group's measured day", () => {
  const {run,cardiacVersion,record} = cardiacFixture();
  for (const requested of [28,45]) {
    run.day = requested;
    for (const [arm,day] of [["Drug only",0],["Combined exposure",27]]) {
      const prediction = run.predictions[arm];
      prediction.query.day = requested;
      prediction.records = [{...record,day}];
      prediction.studies = [record.pmid];
      prediction.reason = `Requested observation day ${requested}. The observed range is ${day} across 1 independent study.`;
    }
    const model = ctx.playbackModel(run,cardiacVersion);
    for (const group of model.groups.filter(g => !g.reference)) {
      const measured = group.observations[0].day;
      const html = ctx.playbackReadout(model,group,requested);
      assert.ok(visibleText(html).includes(`This study only measured day ${measured}, so we can’t predict day ${requested}.`));
      assert.match(html,new RegExp(`<button\\b[^>]*type="button"[^>]*>See day ${measured} result</button>`));
      assert.doesNotMatch(html,/observed range/i);
      assert.doesNotMatch(ctx.playbackReadout(model,group,measured),/See day \d+ result/);
    }
  }
});

test("a study measured after the requested day still offers its source result", () => {
  const {run,cardiacVersion,record} = cardiacFixture();
  run.day = 10;
  const prediction = run.predictions["Combined exposure"];
  prediction.query.day = run.day;
  prediction.studies = [record.pmid];
  prediction.reason = "Requested observation day 10. The observed range is 27 across 1 independent study.";
  const model = ctx.playbackModel(run,cardiacVersion);
  const group = model.groups[model.selected];
  assert.equal(group.observations.length,0);
  const html = ctx.playbackReadout(model,group,10);
  assert.ok(visibleText(html).includes("This study only measured day 27, so we can’t predict day 10."));
  assert.match(html,/<button\b[^>]*>See day 27 result<\/button>/);
  assert.doesNotMatch(html,/Observed group difference/);
});

test("an unmatched playback frame explains the requested dose and day and links to the study measurement", () => {
  const {run,cardiacVersion,quantitative} = cardiacFixture();
  run.day = 20;
  const prediction = run.predictions["Combined exposure"];
  Object.assign(prediction.query,{day:20,dose_mg_kg:250});
  const model = ctx.playbackModel(run,cardiacVersion,{quantitative:[quantitative]});
  const group = model.groups[model.selected];
  for (const day of [12.7,20]) {
    const html = ctx.playbackReadout(model,group,day);
    const text = visibleText(html);
    assert.match(text,/day 27 at 24 mg\/kg/i);
    assert.match(text,/day 20 at 250 mg\/kg/i);
    assert.match(html,/<button\b[^>]*data-result-day="27"[^>]*>[^<]*24 mg\/kg[^<]*<\/button>/);
    assert.doesNotMatch(text,/observed group difference|[−-]5 percentage points|95% prediction interval/i);
    assert.equal(ctx.playbackHeart(model,group,day),"");
  }
  prediction.query.dose_mg_kg = 24;
  const sameDose = ctx.playbackModel(run,cardiacVersion);
  assert.match(ctx.playbackReadout(sameDose,sameDose.groups[sameDose.selected],12.7),/See day 27 result/);
});

test("a measured-day shortcut requires one study day, a matching dose and an unavailable forecast", () => {
  const {run,cardiacVersion,record} = cardiacFixture();
  const prediction = run.predictions["Combined exposure"];
  for (const settings of [
    {records:[]}, {records:[{...record,dose_mg_kg:18}]}, {records:[{...record,day:run.day}]},
    {records:[record,{...record,day:18}]}, {records:[record,{...record,pmid:"789"}]},
    {records:[record],status:"predicted",effect:0,prediction_interval:[-2,2]},
  ]) {
    Object.assign(prediction,settings);
    const model = ctx.playbackModel(run,cardiacVersion);
    const html = ctx.playbackReadout(model,model.groups[model.selected],run.day);
    assert.doesNotMatch(html,/See day \d+ result/);
  }
});

test("a saved run opens on its requested day and only an exact observation appears as a measured result", () => {
  const {run,cardiacVersion,quantitative} = cardiacFixture();
  const records = {quantitative:[quantitative]};
  const model = ctx.playbackModel(run,cardiacVersion,records);
  const group = model.groups[model.selected];
  assert.equal(group.name, "Combined exposure");
  assert.equal(group.exposure, "Drug + Stress");
  assert.equal(group.dose, 24);
  for (const day of [26,27.1,28]) {
    const status = ctx.playbackReadout(model,group,day);
    assert.doesNotMatch(visibleText(status), /5(?:\.0)? percentage points|lower than.*Vehicle/i);
    assert.equal(ctx.playbackHeart(model,group,day), "");
  }
  const visit = visibleText(ctx.playbackReadout(model,group,27));
  assert.match(visit, /5(?:\.0)? percentage points/i);
  assert.match(visit, /Day 27/i);
  const end = visibleText(ctx.playbackReadout(model,group,28));
  assert.match(end, /day 28/i);
  assert.match(end, /unavailable|no forecast/i);
  assert.doesNotMatch(ctx.playbackCalculations(model,model.groups[1],28), /123456/);

});

test("a different dose keeps the paper and its arithmetic in source details without presenting its effect at the requested dose", () => {
  const {run,cardiacVersion,quantitative,record} = cardiacFixture();
  record.dose_mg_kg = quantitative.dose_mg_kg = 22;
  const model = ctx.playbackModel(run,cardiacVersion,{quantitative:[quantitative]});
  const group = model.groups[model.selected];
  const forecast = ctx.playbackReadout(model,group,run.day);
  assert.match(forecast,/day 27 at 22 mg\/kg, so we can’t predict day 28 at 24 mg\/kg/);
  assert.match(forecast,/See study result at 22 mg\/kg/);
  const visit = ctx.playbackReadout(model,group,27);
  assert.doesNotMatch(visibleText(visit), /5(?:\.0)? percentage points|lower than.*Vehicle/i);
  assert.equal(ctx.playbackHeart(model,group,27), "");
  const html = ctx.playbackCalculations(model,group,28);
  assert.match(html, /<details\b[^>]*>/);
  assert.doesNotMatch(html, /<details\b[^>]*\bopen\b/);
  const details = visibleText(html);
  assert.match(details, /22\s*mg\/kg/i);
  assert.match(details, /day 27/i);
  assert.match(details, /40(?:\.0+)?\s*%?\s*[−-]\s*45(?:\.0+)?\s*%?\s*[≈=]\s*[−-]5/);
  assert.match(details, /n\s*=\s*6/i);
  assert.match(details, /n\s*=\s*7/i);
  assert.match(details, /Supplementary table 4, row 14/);
  assert.match(html, /https:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/123456\//);
});

test("legacy source arithmetic requires the identical record revision; a missing operand stays unavailable", () => {
  const {run,cardiacVersion,quantitative} = cardiacFixture();
  for (const rows of [[], [{...quantitative,revision:"updated",control_mean:83}], [{...quantitative,treated_mean:null}]]) {
    const model = ctx.playbackModel(run,cardiacVersion,{quantitative:rows});
    const group = model.groups[model.selected];
    const details = visibleText(ctx.playbackCalculations(model,group,27));
    assert.match(details, /[−-]5/);
    assert.match(details, /Supplementary table 4, row 14/);
    assert.doesNotMatch(details, /83%|(?:40|45)\s*%?\s*[−-]|n\s*=\s*[67]/);
    assert.equal(ctx.playbackHeart(model,group,27), "");
  }
});

test("new runs keep the operands from their saved calculation when source records later change", () => {
  const {run,cardiacVersion,record,quantitative} = cardiacFixture();
  Object.assign(record,quantitative);
  const changed = {...quantitative,revision:"later-edition",control_mean:80,treated_mean:50,effect:-30};
  const model = ctx.playbackModel(run,cardiacVersion,{quantitative:[changed]});
  const group = model.groups[model.selected];
  const details = visibleText(ctx.playbackCalculations(model,group,27));
  assert.match(details, /40(?:\.0+)?\s*%?\s*[−-]\s*45(?:\.0+)?/);
  assert.doesNotMatch(details, /\b80(?:\.0+)?%/);
  assert.match(ctx.playbackHeart(model,group,27), /40%/);
  assert.match(ctx.playbackCalculations(model,group,27), /<details\b[^>]*\bopen\b/);
});

test("an unreported dose cannot establish an exact observation when the requested dose is also blank", () => {
  const {run,cardiacVersion,record,quantitative} = cardiacFixture();
  run.predictions["Combined exposure"].query.dose_mg_kg = null;
  Object.assign(record,quantitative,{dose_mg_kg:null,dose_status:"unreported"});
  const model = ctx.playbackModel(run,cardiacVersion);
  const group = model.groups[model.selected];
  assert.equal(group.observations.length, 0);
  assert.equal(group.sources.length, 1);
  assert.equal(ctx.playbackHeart(model,group,27), "");
});

test("the source calculation uses the reported measurement scale and preserves directly supplied contrasts", () => {
  const {run,cardiacVersion,record} = cardiacFixture();
  run.endpoint = "Marker abundance";
  const prediction = run.predictions["Combined exposure"];
  for (const [scale,fields,expected] of [
    ["log2_fold", {record_type:"arms",unit:"a.u.",control_mean:2,treated_mean:4,effect:1}, /log₂\(4\s*\/\s*2\)\s*≈\s*\+1/],
    ["log2_fold", {record_type:"arms",unit:"a.u.",control_mean:0.00002,treated_mean:0.00004,effect:1},
      /log₂\(4(?:\.0+)?e-5\s*\/\s*2(?:\.0+)?e-5\)\s*≈\s*\+1/i],
    ["percent_change", {record_type:"arms",unit:"a.u.",control_mean:20,treated_mean:30,effect:50}, /100\s*×\s*\(30\s*\/\s*20\s*[−-]\s*1\)\s*≈\s*\+50/],
    ["log2_fold", {record_type:"fold_change",value:2,effect:1}, /log₂\(2\)\s*≈\s*\+1/],
    ["percentage_points", {record_type:"effect",value:-3,effect:-3}, /[−-]3 percentage points/],
  ]) {
    prediction.scale = scale;
    prediction.records = [{...record,...fields,scale}];
    const model = ctx.playbackModel(run,cardiacVersion);
    const details = visibleText(ctx.playbackCalculations(model,model.groups[model.selected],27));
    assert.match(details,expected);
    if (fields.record_type === "effect") assert.doesNotMatch(details, /≈|n\s*=/);
  }
});

test("the actual query with co-exposure switched off labels the active comparison", () => {
  const {run,cardiacVersion,record,quantitative} = cardiacFixture();
  const prediction = run.predictions["Combined exposure"];
  prediction.query.coexposure = "";
  record.effect = -3;
  Object.assign(quantitative,{effect:-3,treated_mean:42,coexposure:""});
  const model = ctx.playbackModel(run,cardiacVersion,{quantitative:[quantitative]});
  const group = model.groups[model.selected];
  assert.equal(group.exposure, "Drug");
  assert.notEqual(group.displayName, "Combined exposure");
  const readout = visibleText(ctx.playbackReadout(model,group,27));
  assert.match(readout, /Drug/);
  assert.doesNotMatch(readout, /Drug \+ Stress/);
  const details = visibleText(ctx.playbackCalculations(model,group,27));
  assert.match(details, /42(?:\.0+)?\s*%?\s*[−-]\s*45(?:\.0+)?/);
});

test("the ventricular illustration uses one exact, cited pair of group means at the displayed visit", () => {
  const {run,cardiacVersion,quantitative} = cardiacFixture();
  const getModel = row => ctx.playbackModel(run,cardiacVersion,{quantitative:[row]});
  const model = getModel(quantitative), group = model.groups[model.selected];
  assert.equal(ctx.playbackHeart(model,group,26), "");
  assert.equal(ctx.measuredEF(model,group,27), quantitative);
  const heart = ctx.playbackHeart(model,group,27);
  assert.match(heart, /45%/);
  assert.match(heart, /40%/);
  assert.match(heart, /n = 6/);
  assert.match(heart, /schematic/);
  for (const difference of [{revision:"another"}, {pmid:"other"}, {day:26}, {effect:0},
    {control_mean:null}, {treated_mean:105}, {unit:"mmHg"}, {record_type:"effect"}]) {
    const stale = getModel({...quantitative,...difference});
    assert.equal(ctx.playbackHeart(stale,stale.groups[stale.selected],27), "", JSON.stringify(difference));
  }
  const nonCardiac = {...model,endpoint:"Heart rate"};
  assert.equal(ctx.playbackHeart(nonCardiac,group,27), "");
  const duplicate = {...group, observations:[...group.observations,...group.observations]};
  assert.equal(ctx.playbackHeart(model,duplicate,27), "");
});

test("a forecast and its prediction interval first appear at the target and do not count as observed data", () => {
  const run = savedRun();
  Object.assign(run.predictions[treatment], {status:"predicted",effect:0,prediction_interval:[-2,2],
    records:[{day:10,pmid:"12",effect:1}]});
  const model = ctx.playbackModel(run,version), group = model.groups[model.selected];
  assert.doesNotMatch(ctx.playbackReadout(model,group,27), /95% prediction interval|can’t predict|No forecast available/i);
  const atTarget = ctx.playbackReadout(model,group,28);
  assert.match(atTarget, /Forecast · Day 28/);
  assert.match(atTarget, /95% prediction interval -2 to 2/);
  assert.doesNotMatch(atTarget, /Observed group difference/);
});

test("the time figure separates effect scales, measured dates and forecast intervals", () => {
  const {run,cardiacVersion} = cardiacFixture();
  Object.assign(run.predictions["Drug only"], {
    scale:"absolute", status:"predicted", effect:0, prediction_interval:[-2,2],
  });
  const plot = ctx.playbackFigure(ctx.playbackModel(run,cardiacVersion));
  assert.equal((plot.match(/class="lab-facet"/g) || []).length, 2);
  assert.equal((plot.match(/data-figure-cursor/g) || []).length, 2);
  assert.match(plot, /Percentage points|percentage points/);
  assert.match(plot, /Absolute difference/);
  const marks = [...plot.matchAll(/<g class="lab-mark"[^>]*>/g)].map(m => m[0]);
  assert.equal(marks.length, 2);
  assert.ok(marks.some(m => m.includes('data-reveal-day="27"') && !m.includes("data-forecast")));
  assert.ok(marks.some(m => m.includes('data-reveal-day="28"') && m.includes("data-forecast")));
  assert.match(plot, /95% prediction interval/);
  assert.match(plot, /PMID 123456/);
});

test("component measurements do not become direct observations of a combined arm", () => {
  const run = savedRun();
  Object.assign(run.predictions[treatment], {case:"additive", status:"predicted", effect:3,
    prediction_interval:[-1,5], records:[{day:28, effect:1, pmid:"11"}, {day:28, effect:2, pmid:"12"}]});
  const group = ctx.playbackModel(run, version).groups[1];
  assert.equal(group.forecast, true);
  assert.equal(group.conditional, true);
  assert.equal(group.observations.length, 0);
  assert.equal(group.sample.length, 0);
});

test("Simulate displays workspace coverage, mean absolute error and direction by outcome and model", () => {
  assert.match(ctx.forecastAccuracy({}), /No frozen forecasts/);
  const html = ctx.forecastAccuracy({performance: {key: {outcome:"EF <test>", model_name:"Direct random-effects model",
    scale:"percentage_points", checked:4, covered:3, direction_correct:2, mean_absolute_error:2.5, width_factor:1.5}}});
  assert.match(html, /EF &lt;test&gt; · Direct random-effects model/);
  assert.match(html, /3 of 4 observed effects were within the frozen forecast range/);
  assert.match(html, /Direction matched for 2 of 4/);
  assert.match(html, /Mean absolute error 2.5 Percentage points/);
  assert.match(html, /interval width ×1.5/);
});
