const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const context = vm.createContext({
  escapeHTML: value => String(value ?? "").replace(/[&<>"']/g, ch => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[ch]),
  lcPanel: (title, body, sub = "") => '<section><h2>' + title + '</h2><p>' + sub + '</p>' + body + '</section>',
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/run-kit.js"), "utf8"), context);

const base = "/api/research-projects/example/run-kit";
const file = {filename:"Kit notes #1.pdf",label:"Protocol PDF"};
function step(id, title, status, extras = {}) {
  return {id, title, status, ...extras};
}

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
  assert.match(html, /data-helper="stats"[^>]*>▥/);
  assert.match(html, /Stats checker/);
  assert.match(html, /Ethics checker/);
  assert.match(html, /Virtual mouse/);
  assert.match(html, /data-status="running">Running/);
  assert.doesNotMatch(html, /Seed 0/);
  assert.doesNotMatch(html, /<h2>Run kit/);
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
  assert.match(html, /<h2>Run kit/);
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
  assert.match(html, /Milestone 5/);
  assert.match(html, /Chart-review protocol/);
  assert.match(html, /Case report form/);
  assert.doesNotMatch(html, /data-kit-action|\bdownload\b/);
});
