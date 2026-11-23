const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const ctx = vm.createContext({
  document: {addEventListener() {}},
  escapeHTML: value => String(value ?? "").replaceAll("&","&amp;").replaceAll('"',"&quot;").replaceAll("<","&lt;"),
  citationChips: ids => ids.map(id => "PMID " + id).join(", "),
});
vm.runInContext(fs.readFileSync(path.join(__dirname, "../evolab/ui/measurements.js"), "utf8"),ctx);

test("measurement selection uses eligible publications and displays documented arm statistics", () => {
  const known = {pmid:"123", endpoint:"Response", locator:"Table 1", day:7, id:"abc", revision:"v1",
    record_type:"arms", control_mean:11, control_sd:2, control_n:6, treated_mean:13, treated_sd:3, treated_n:7,
    effect:2, variance:1, scale:"percentage_points", unit:"%", by:"Researcher transcription"};
  const html = ctx.renderMeasurementPanel([{pmid:"123",title:"Full mouse report"},{pmid:"125",title:"Superseded report"}],
    {eligible_pmids:["123"],measurement_sources:[known],quantitative:[known],direction_only:[]});
  assert.match(html, /Full mouse report/);
  assert.doesNotMatch(html, /Superseded report/);
  assert.match(html, /Table 1 · Day 7/);
  assert.match(html, /Control · mean 11 % · SD 2 · n = 6/);
  assert.match(html, /Treated · mean 13 % · SD 3 · n = 7/);
  assert.match(html, /Sampling variance 1/);
  assert.doesNotMatch(html, /Other quantitative records/);
});

test("correction serializes the original id and revision and preserves unreported dosage", () => {
  const values = {pmid:"123",record_type:"source_only",day:"12",locator:"Table 1",endpoint:"Response",dose_status:"unreported"};
  const form = {dataset:{measurementId:"abc",revision:"v1"},elements:{namedItem(key) {
    return {value:values[key] || "",valueAsNumber:Number(values[key]),matches:() => false};
  }}};
  const result = ctx.readMeasurement(form);
  assert.equal(result.id, "abc");
  assert.equal(result.revision, "v1");
  assert.equal(result.day, 12);
  assert.equal(result.dose_status, "unreported");
  assert.equal(result.dose_mg_kg, undefined);
});
