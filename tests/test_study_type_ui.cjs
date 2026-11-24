const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const document = { addEventListener() {}, querySelector() { return document; } };
const ui = vm.createContext({
  document,
  location: {hash:"#research/test/ask"},
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;"),
});
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8"), ui);
vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/clinical.js"), "utf8"), ui);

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
