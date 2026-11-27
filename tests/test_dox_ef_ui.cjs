const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const ctx = createUiContext({escapeHTML:s=>String(s).replaceAll("<","&lt;").replaceAll(">","&gt;")});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../evolab/ui/dox-ef.js"),"utf8"),ctx);

test("the independent check tells the user when no effect beats the model",()=>{
  const v = {day:14,dose:8,study:"unseen",title:"Reserved experiment",url:"https://example.org/study",
    locator:"Figure 1",treated:54,control:55,predicted_ef:51,predicted_contrast:-4,observed_contrast:-1,error:-3};
  const html = ctx.efValidation({mae:3,null_mae:1,absolute_ef_mae:3,visits:[v]});
  assert.match(html,/Predicting no drug effect had the smaller error/);
  assert.match(html,/51%/);
  assert.match(html,/Reserved experiment/);
});

test("dose changes keep the same EF axis and the chart marks only matching training visits",()=>{
  const model={reference:60,slope:.6,onset:7};
  const data={model,training:[{treated:47}],sensitivity:[],max_dose:30};
  const result={points:[{day:0,ef:60},{day:28,ef:50}],doses:[[0,10]],observations:[{day:28,ef:47,study:"Paper"}]};
  const axes=ctx.efAxes(data,result.points);
  const zero=ctx.efAxes(data,result.points.map(p=>({...p,ef:60})));
  assert.deepEqual([axes.lo,axes.hi],[zero.lo,zero.hi]);
  assert.match(ctx.efChart(data,result),/Training mean · 47%/);
  assert.doesNotMatch(ctx.efChart(data,{...result,observations:[]}),/Training mean/);
});

test("the benchmark card derives its scores and single-study limitation from the validation report", () => {
  const check = {mae:12.8769,null_mae:16.5,studies:1,visits:2,label:"Dose-response benchmark",
    source:{title:"Held-out study",url:"https://example.org/study"}};
  const html = ctx.simBenchmarkCard(check, "#research/id/simulate/dose-response");
  assert.match(html, /12.9/);
  assert.match(html, /16.5/);
  assert.match(html, /One external study only/);
  assert.match(html, /2 visits/);
  assert.match(html, /Held-out study/);
  assert.match(html, /covers the drug alone/);
  assert.doesNotMatch(html, /12.8769/);
  assert.match(ctx.simBenchmarkCard({...check,mae:7.8}, "#link"), /7.8/);
});
