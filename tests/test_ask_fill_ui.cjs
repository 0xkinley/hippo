const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const script = readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8");
const names = ["population", "exposure", "comparison", "outcomes", "time_frame", "species", "strain", "sex"];
const suggested = {
  fields:{...Object.fromEntries(names.map(name => [name, ""])),
    exposure:"captopril OR enalapril", outcomes:"memory", species:"mice"},
  query:"(captopril OR enalapril) AND (memory) AND (mice)",
  by:"Fixture model", reason:"",
};

function openAsk({initial = {}, request} = {}) {
  const handlers = {};
  const calls = [];
  const error = {}, credit = {}, help = {}, queryDetails = {open:false};
  const location = {hash:"#research/fixture/ask"};
  const form = {id:"lc-ask", dataset:{rerun:"false"}, elements:[], querySelector(selector) {
    return {"[data-ask-query]":queryDetails, "#lc-query-help":help, '[type="submit"]':submitButton}[selector];
  }};
  const submitButton = {closest:() => ({querySelector:() => error})};
  const fillButton = {dataset:{lc:"draft"}, textContent:"Suggest fields with AI", closest(selector) {
    return {querySelector:() => selector === ".panel-body" ? credit : error};
  }};
  for (const name of [...names, "query"]) {
    const field = {name, value:initial[name] ?? "", focus() {}, closest:() => form};
    form.elements.push(field);
    form.elements[name] = field;
  }
  const ui = createUiContext({
    document:{
      addEventListener(name, handler) { (handlers[name] ||= []).push(handler); },
      querySelector:selector => selector === "#lc-ask" ? form : {addEventListener() {}},
    },
    location, URL, noticeText:message => { error.textContent = message; },
    api:async (route, body) => {
      const action = route.split("/").at(-1);
      calls.push({action, body});
      if (request) return request(action, body);
      return action === "draft" ? suggested : {};
    },
  });
  vm.runInContext(script, ui);
  vm.runInContext('lifecycleProject = {id:"fixture", review_id:"review"};', ui);
  return {form, location, queryDetails, calls, credit, error, fillButton,
    fill:() => handlers.click.at(-1)({target:{closest:() => fillButton}}),
    submit:() => handlers.submit.at(-1)({target:form, preventDefault() {}}),
    edit(name, value) {
      form.elements[name].value = value;
      handlers.input.at(-1)({target:form.elements[name]});
    }};
}

test("AI fallback keeps manually entered fields and exact PubMed terms", async () => {
  const query = '"Sleep Deprivation"[MeSH Terms] AND memory';
  const ask = openAsk({initial:{exposure:"my intervention", comparison:"vehicle", query},
    request:() => ({...suggested, reason:"AI timed out. Try again."})});
  await ask.fill();
  assert.equal(ask.form.elements.exposure.value, "my intervention");
  assert.equal(ask.form.elements.comparison.value, "vehicle");
  assert.equal(ask.form.elements.query.value, query);
  assert.match(ask.error.textContent, /AI timed out/);
});

test("successful AI Fill does not overwrite manual fields or run a stale response", async () => {
  let complete;
  const ask = openAsk({initial:{comparison:"vehicle"},
    request:() => new Promise(resolve => { complete = resolve; })});
  const pending = ask.fill();
  assert.equal(ask.form.elements.comparison.disabled, undefined);
  ask.edit("exposure", "my intervention");
  ask.edit("query", "manual PubMed terms");
  complete(suggested);
  await pending;
  assert.equal(ask.form.elements.exposure.value, "my intervention");
  assert.equal(ask.form.elements.comparison.value, "vehicle");
  assert.equal(ask.form.elements.outcomes.value, "");
  assert.equal(ask.form.elements.query.value, "manual PubMed terms");
  assert.match(ask.error.textContent, /Your edits were kept/);

  const retried = ask.fill();
  assert.equal(ask.calls.at(-1).body.refresh, true);
  complete({...suggested, notice:"Review what stress means here."});
  await retried;
  assert.equal(ask.form.elements.exposure.value, "my intervention");
  assert.equal(ask.form.elements.outcomes.value, "memory");
  assert.equal(ask.form.elements.query.value, "manual PubMed terms");
  assert.match(ask.credit.textContent, /Review what stress means here/);
});

test("first confirmation shows the exact generated query and second saves it unchanged", async () => {
  const ask = openAsk();
  await ask.fill();
  await ask.submit();
  assert.deepEqual(ask.calls.map(call => call.action), ["draft"]);
  assert.equal(ask.queryDetails.open, true);
  assert.equal(ask.form.elements.query.value, suggested.query);
  assert.equal(ask.location.hash, "#research/fixture/ask");
  await ask.submit();
  assert.equal(ask.calls.at(-1).action, "confirm");
  assert.equal(ask.calls.at(-1).body.query, suggested.query);
  assert.equal(ask.location.hash, "#research/fixture/know");
});

test("query building preserves a manual query typed while the request was pending", async () => {
  let complete;
  const ask = openAsk({initial:{exposure:"running"},
    request:() => new Promise(resolve => { complete = resolve; })});
  const pending = ask.submit();
  assert.equal(ask.calls.at(-1).action, "query");
  ask.edit("query", "running[Title] OR exercise[Title]");
  ask.edit("outcomes", "memory");
  complete({query:"(running)"});
  await pending;
  assert.equal(ask.form.elements.query.value, "running[Title] OR exercise[Title]");
  assert.equal(ask.form.dataset.needsQuery, "false");
  assert.match(ask.error.textContent, /Your edits were kept/);
});
