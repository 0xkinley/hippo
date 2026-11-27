const {readFileSync} = require("node:fs");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");
const path = require("node:path");
const assert = require("node:assert/strict");
const test = require("node:test");
const escapeHTML = v => String(v).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");
const ui = createUiContext({escapeHTML});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/feasibility.js"), "utf8"), ui);
const [cardiac, , hospital] = JSON.parse(readFileSync(path.join(__dirname, "../evals/agents/feasibility.json")));
test("cost breakdown, scanner days and clinical reachability are visible", () => {
  const html = ui.feasibilityResult({...cardiac.expected, questions:[], changes:[]});
  assert.match(html, /4,340\.00 US dollars/);
  assert.match(html, /2 scanner days per assessment date/);
  assert.match(html, /Week 5<\/dt><dd>11/);
  const clinical = ui.feasibilityResult({...hospital.expected, questions:[], changes:[]});
  assert.match(clinical, /Years to target<\/dt><dd>5/);
  assert.match(clinical, /Sample size exceeds available allocation/);
});
test("planning form retains blanks and explicit zero, preserves revision, and confirms values", () => {
  const values = {budget:"0", echo_available:"", units_echo:"2", days_echo:"3, 7"};
  const fields = {elements:{namedItem:key => key === "confirmed" ? {checked:true} : {value:values[key]}}};
  const sheet = {revision:7, design_revision:2, values:{}, phases:{echo:"Echo"}, labels:{budget:"Budget",echo_available:"Echo available"}};
  const data = JSON.parse(JSON.stringify(ui.feasibilityPayload(fields, sheet)));
  assert.deepEqual(data, {revision:7, design_revision:2, confirmed:true, values:{budget:0,echo_available:null,schedule:{echo:{units:2,days:[3,7]}}}});
  values.days_echo = 'bad, 7';
  assert.throws(() => ui.feasibilityPayload(fields, sheet));
});
