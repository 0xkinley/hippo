const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const context = createUiContext({
  escapeHTML: value => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[ch]),
  lcPanel: (title, body, sub = "") => '<section><h2>' + title + '</h2><p>' + sub + '</p>' + body + '</section>',
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/run-kit.js"), "utf8"), context);

const base = "/api/research-projects/example/run-kit";
const file = {filename:"Kit notes #1.pdf",label:"Protocol PDF"};
function step(id, title, status, extras = {}) {
  return {id, title, status, ...extras};
}

test("the lab and clinical preparation actions request the locked ethics review without sending form fields", async () => {
  const calls = [];
  let click, next = {id:"run", status:"running"};
  const ui = createUiContext({escapeHTML:String, lcPanel:(_title, body) => body, lcHref:() => "#",
    lcPath:() => "/protocol", document:{addEventListener:(_event, fn) => {click = fn;}},
    evoStageTrigger:async (...args) => {calls.push(args); return next;}});
  for (const file of ["run-kit.js", "clinical.js"]) {
    vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui", file), "utf8"), ui);
  }
  assert.match(ui.runKitView({available:true},base,{projectId:"study"}), /data-ethics-review="study"/);
  assert.match(ui.clinicalPreparation({id:"study"},{version:1}), /data-ethics-review="study"/);
  const steps = [step("ethics-check", "Review ethics", "done")];
  assert.match(ui.runKitView({available:true,run:{id:"kit",status:"done",steps}},base,{projectId:"study"}), /Ask the Ethics officer/);
  assert.doesNotMatch(ui.runKitView({available:true,run:{id:"kit",status:"done",current:false,steps}},base,{projectId:"study"}), /data-ethics-review/);
  const button = {disabled:false, dataset:{ethicsReview:"study"}, nextElementSibling:{textContent:""}};
  const event = {target:{closest:() => button}};
  await click(event);
  assert.deepEqual(calls, [["study","run-kit","ethics_review"]]);
  assert.match(button.nextElementSibling.textContent, /Open Ask Hippo/);
  next = {status:"unavailable"};
  await click(event);
  assert.match(button.nextElementSibling.textContent, /AI review is unavailable/);
  assert.equal(button.disabled, false);
});

test("a locked animal design offers a single start action and keeps the user's chosen date and seed", () => {
  assert.equal(context.runKitView({available:false}, base), "");
  const html = context.runKitView({available:true}, base);
  assert.match(html, /Get my experiment ready/);
  assert.match(html, /name="start_date" type="date"/);
  assert.match(html, /name="seed" type="number"/);
  const form = {elements:{start_date:{value:"2026-12-14"},seed:{value:"0"}}};
  const json = JSON.stringify(context.runKitStartPayload(form));
  assert.deepEqual(JSON.parse(json), {start_date:"2026-12-14",seed:0});
});

test("a running feed groups the helpers and exposes Stop without a final kit card", () => {
  const steps = [step("lock","Read locked design","done"), step("stats","Re-check power","running", {group:"helpers"}),
    step("ethics-check","Check ARRIVE","running", {group:"helpers"}), step("virtual-mouse","Estimate a range","queued", {group:"helpers"})];
  const html = context.runKitView({available:true,run:{id:"run",status:"running",seed:0,steps}},base,{open:true});
  assert.match(html, /data-kit-action="stop"[^>]*>Stop/);
  assert.match(html, /kit-progress-spinner/);
  assert.match(html, /kit-activity" open/);
  assert.match(html, /Parallel checks/);
  assert.match(html, /data-helper="stats"[^>]*><svg[^>]*><use href="[^"]*#chart-column"/);
  assert.match(html, /Stats checker/);
  assert.match(html, /Ethics checker/);
  assert.match(html, /Virtual mouse/);
  assert.match(html, /data-status="running">Running/);
  assert.doesNotMatch(html, /Seed 0/);
  assert.doesNotMatch(html, /Run kit<\/h2>/);
});

test("finished outputs open securely and ethics approval releases only the draft's own downloads", () => {
  const steps = [step("protocol","Write protocol","done", {outputs:{files:[file]}}),
    step("templates","Make data-entry templates","done", {
      outputs:{files:[{filename:"kit-data.csv",label:"Continuous measurements CSV"}],notes:["Template notes about the plan."]},
    }),
    step("ethics","Review ethics draft","needs approval", {outputs:{
      preview:"<A draft>", files:[{filename:"ethics-draft.pdf"}],
    }}),
    step("virtual-mouse","Check expected ranges","done", {outputs:{
      data_kind:"SIMULATED – virtual mouse", findings:["Insufficient evidence <for group>."],
    }})];
  const html = context.runKitView({available:true,run:{id:"run",status:"needs approval",steps}}, base, {
    open:true, stepOpen:new Set(["protocol","ethics"]),
  });
  assert.match(html, /data-kit-step="protocol" open/);
  assert.match(html, /data-kit-step="ethics" open/);
  assert.match(html, /#package"><\/use><\/svg>Run kit<\/h2>/);
  assert.match(html, /\/download\/run\/Kit%20notes%20%231\.pdf/);
  assert.match(html, /Keep the downloaded filename and group codes/);
  assert.match(html, /Template notes about the plan/);
  assert.match(html, /Approve draft for download/);
  assert.match(html, /Ethics approval comes from your institution/);
  assert.match(html, /&lt;A draft&gt;/);
  assert.doesNotMatch(html, /ethics-draft\.pdf/);
  assert.match(html, /SIMULATED – virtual mouse/);
  assert.match(html, /&lt;for group&gt;/);
  const approved = steps.map(item => item.id === "ethics" ? {...item,status:"done"} : item);
  assert.match(context.runKitView({available:true,run:{id:"run",status:"done",steps:approved}}, base), /ethics-draft\.pdf/);
});

test("the completed kit separates blinded bench files, investigator files and the gated ethics draft", () => {
  const steps = [
    step("randomise","Randomise animals","done", {outputs:{files:[
      {filename:"blinded-allocation.csv"}, {filename:"restricted-allocation-key.csv", label:"Investigator only · Allocation key"},
    ]}}),
    step("dose","Prepare dose sheet","done", {outputs:{files:[{filename:"restricted-dose-worksheet.xlsx"}]}}),
    step("schedule","Make the schedule","done", {outputs:{files:[
      {filename:"assessment-calendar.ics"}, {filename:"restricted-procedure-calendar.ics"},
    ]}}),
    step("templates","Make the templates","done", {outputs:{files:[{filename:"run-kit-id-continuous.csv"}]}}),
    step("virtual-mouse","Check expected ranges","done", {outputs:{files:[{filename:"SIMULATED-virtual-mouse-dry-run.json"}]}}),
    step("ethics","Draft ethics application","needs approval", {outputs:{files:[{filename:"restricted-ethics-draft.docx"}]}}),
  ];
  const html = context.runKitView({available:true,run:{id:"run",status:"needs approval",steps}}, base, {analyseHref:"/#analyse"});
  const card = (markup, key) => markup.match(new RegExp('data-kit-download-group="' + key + '">([\\s\\S]*?)</section>'))[1];
  const investigator = card(html, "investigator"), bench = card(html, "bench");
  assert.match(investigator, /<h3>Investigator only<\/h3>/);
  assert.match(investigator, /data-kit-key="[^"]*restricted-allocation-key\.csv"/);
  assert.match(investigator, /data-kit-key="[^"]*restricted-dose-worksheet\.xlsx"/);
  assert.doesNotMatch(html, /href="[^"]*restricted-(allocation-key\.csv|dose-worksheet\.xlsx)"/);
  assert.match(investigator, /restricted-procedure-calendar\.ics/);
  assert.match(investigator, /SIMULATED-virtual-mouse-dry-run\.json/);
  assert.match(bench, /<h3>For the bench<\/h3>/);
  assert.match(bench, /blinded-allocation\.csv/);
  assert.match(bench, /assessment-calendar\.ics/);
  assert.match(bench, /run-kit-id-continuous\.csv/);
  assert.match(bench, /Open Analyse/);
  assert.doesNotMatch(bench, /restricted-|SIMULATED/);
  assert.match(card(html, "ethics"), /<h3>For ethics<\/h3>.*Open the ethics step/);
  assert.doesNotMatch(html, /restricted-ethics-draft\.docx/);
  steps.at(-1).status = "done";
  const complete = context.runKitView({available:true,run:{id:"run",status:"done",steps}}, base);
  assert.match(card(complete, "ethics"), /restricted-ethics-draft\.docx/);
  assert.doesNotMatch(card(complete, "investigator") + card(complete, "bench"), /restricted-ethics-draft\.docx/);
});

test("staggered rows retain their actual receipts while unreached rows stay hidden", () => {
  const started = "2026-12-14T10:22:09+00:00", finished = "2026-12-14T10:22:10+00:00";
  const steps = [
    step("stats","Check stats","queued", {group:"helpers"}),
    step("schedule","Build the schedule","done", {started:finished,finished}),
    step("lock","Read locked design","done", {started,finished}),
  ];
  assert.deepEqual(Array.from(context.runKitStartedSteps(steps), item => item.id), ["lock","schedule"]);
  const state = {available:true,run:{id:"run",status:"running",steps}};
  const html = context.runKitView(state, base, {revealed:new Set(["lock"])});
  assert.match(html, /data-kit-activity-step="schedule" hidden/);
  assert.match(html, /data-kit-activity-step="stats" hidden/);
  assert.match(html, /data-kit-activity-step="lock"><details/);
  assert.match(html, /Started <time datetime="2026-12-14T10:22:09\+00:00"/);
  assert.match(html, /Finished <time datetime="2026-12-14T10:22:10\+00:00"/);
  assert.doesNotMatch(context.runKitView(state, base), /data-kit-activity-step="[^"]+" hidden/);
});

test("polling reveals newly reported steps one at a time without replaying earlier rows", async () => {
  const timers = new Map();
  let timerId = 0, connected = true, rows = [];
  const steps = [
    step("lock","Read locked design","done"),
    step("schedule","Build the schedule","queued"),
    step("stats","Check stats","queued"),
  ];
  let response = {available:true,run:{id:"run",status:"running",steps}};
  const group = {hidden:true};
  const view = {
    contains:() => false,
    querySelector: () => null,
    querySelectorAll: selector => selector === "[data-kit-activity-step][hidden]" ? rows.filter(row => row.hidden) : [],
    set innerHTML(value) {
      rows = Array.from(value.matchAll(/data-kit-activity-step="([^"]+)"( hidden)?/g), ([, id, hidden]) => ({
        dataset:{kitActivityStep:id}, hidden:Boolean(hidden), closest:() => group,
      }));
    },
  };
  const host = {
    isConnected:true, addEventListener:() => {},
    querySelector:selector => selector === "[data-kit-view]" ? view : {},
  };
  const mounted = createUiContext({
    escapeHTML:context.escapeHTML, lcPanel:context.lcPanel,
    content:{querySelector:() => host}, document:{activeElement:null}, window:{matchMedia:() => ({matches:false})},
    lcPath:() => base, lcHref:() => "/#analyse", api:async () => response, refreshEvoNotebook:() => {},
    setTimeout:(callback, delay) => { timers.set(++timerId, {callback,delay}); return timerId; },
    clearTimeout:id => timers.delete(id),
  });
  vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/run-kit.js"), "utf8"), mounted);
  mounted.mountRunKit({id:"project"}, () => connected);
  await new Promise(setImmediate);
  const visible = () => rows.filter(row => !row.hidden).map(row => row.dataset.kitActivityStep);
  assert.deepEqual(visible(), ["lock"]);
  response = {available:true,run:{id:"run",status:"done",steps:steps.map(item => ({...item,status:"done"}))}};
  function tick(delay) {
    const [id, timer] = timers.entries().next().value;
    assert.equal(timer.delay, delay);
    timers.delete(id);
    return timer.callback();
  }
  await tick(650);
  assert.deepEqual(visible(), ["lock"]);
  tick(300);
  assert.deepEqual(visible(), ["lock","schedule"]);
  connected = false;
  tick(300);
  assert.deepEqual(visible(), ["lock","schedule"]);
  assert.equal(timers.size, 0);
});

test("stopped and failed runs offer explicit resume and retry actions", () => {
  const steps = [step("schedule","Make the calendar","failed", {error:"Missing a start date."}),
    step("stats","Re-check power","failed", {error:"Power assumptions changed."})];
  const html = context.runKitView({available:true,run:{id:"run",status:"stopped",steps}}, base);
  assert.match(html, /Run stopped/);
  assert.match(html, /data-kit-action="retry" value="">Resume run/);
  assert.match(html, /data-kit-action="retry" value="stats">Retry step/);
  assert.match(html, /Calendar start date.*name="start_date" type="date" required.*value="schedule">Retry schedule/);
  assert.match(html, /Missing a start date/);
});

test("an earlier design stays readable but can only start a new kit for the current design", () => {
  const steps = [step("protocol","Write protocol","done", {outputs:{files:[file]}}),
    step("ethics","Review ethics draft","needs approval")];
  const html = context.runKitView({available:true,run:{id:"run",status:"needs approval",current:false,steps}}, base);
  assert.match(html, /belongs to an earlier design/);
  assert.match(html, /Protocol PDF/);
  assert.match(html, /Prepare your current design.*Get my experiment ready/);
  assert.doesNotMatch(html, /data-kit-action="(?:stop|retry|approve)"/);
});

test("clinical features are placeholders without lab actions or downloads", () => {
  const steps = [step("protocol","Chart-review protocol","queued",{placeholder:true}),
    step("form","Case report form","queued",{placeholder:true})];
  const html = context.runKitView({available:false,study_type:"clinical_retrospective",steps},base);
  assert.match(html, /Coming soon/);
  assert.doesNotMatch(html, /Milestone/i);
  assert.match(html, /Chart-review protocol/);
  assert.match(html, /Case report form/);
  assert.doesNotMatch(html, /data-kit-action|\bdownload\b/);
});
