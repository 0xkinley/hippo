const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const document = { addEventListener() {}, querySelector() { return document; } };
const ui = vm.createContext({
  document,
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;"),
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8"), ui);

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
  const html = ui.askView({id:"test", question:"Clinical question", study_flow:{question_fields:{
    population:"Patients or population", exposure:"Exposure in the records", outcomes:"Outcomes to measure",
  }}}, false);
  assert.match(html, /Patients or population/);
  assert.match(html, /Exposure in the records/);
  assert.doesNotMatch(html, /name="(?:species|strain|sex)"/);
  const fields = ui.askData({elements:{population:{value:" adults "}, exposure:{value:"exercise"}}});
  assert.equal(fields.population, "adults");
  assert.equal(fields.exposure, "exercise");
  for (const key of ["species", "strain", "sex"]) assert.equal(fields[key], "");
});
