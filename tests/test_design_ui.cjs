const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const ctx = vm.createContext({
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;"),
  lcHref: (id, route) => "#research/" + id + "/" + route,
  lcPanel: (title, body) => '<section><h2>' + title + '</h2>' + body + '</section>',
  citationChips: ids => ids.map(id => "PMID " + id).join(" "),
});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../evolab/ui/design.js"),"utf8"),ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,"../evolab/ui/power.js"),"utf8"),ctx);
const gaps = [{id:"a"},{id:"b"}];
const a = {plan_id:"a",candidate_id:"abc"}, b = {plan_id:"b",candidate_id:"xyz"};
const draft = {...a,title:"Researcher edits"};
const state = {versions:[],draft,candidates:[a,b]};

test("a Know link opens the candidate for that gap and preserves a saved draft from a different gap", () => {
  assert.equal(ctx.initialDesignChoice(gaps,state,{},"b").editing,b);
  assert.equal(ctx.initialDesignChoice(gaps,state,{},"a").editing,draft);
  assert.equal(ctx.initialDesignChoice(gaps,state,{}).editing,draft);
  assert.equal(ctx.initialDesignChoice(gaps,{...state,candidates:[a]},{},"b").editing,null);
});

test("reloading an active proposal follows its comparison and a stale link selects a valid current gap", () => {
  const running = ctx.initialDesignChoice(gaps,state,{status:"running",plan_id:"b"});
  assert.equal(running.selected,"b");
  assert.equal(running.editing,null);
  const changed = ctx.initialDesignChoice(gaps,state,{},"gone");
  assert.equal(changed.selected,"a");
  assert.match(changed.feedback,/comparison has changed/);
  const locked = ctx.initialDesignChoice(gaps,{...state,draft:null,versions:[{design:b}]},{});
  assert.equal(locked.selected,"b");
  assert.equal(locked.editing,null);
});

test("reopening a gap uses its latest locked revision before its original proposal", () => {
  const revision = {...b, title:"Edited study title"};
  const saved = {...state,draft:null,versions:[{version:1,design:revision}]};
  assert.equal(ctx.initialDesignChoice(gaps,saved,{},"b").editing,revision);
  assert.equal(ctx.initialDesignChoice(gaps,saved,{},"a").editing,a);
  assert.equal(ctx.initialDesignChoice(gaps,{...saved,draft:b},{},"b").editing,b);
});

const checkpointNames = ["question", "groups", "outcomes", "review"];

test("all four checkpoints share one editable draft and preserve its evidence and review controls", () => {
  const design = {
    ...a, title: "Study & design", question: "Does the score change?", layout: "two_group",
    primary_outcome: "Recall score", secondary_outcomes: [], time_points: ["Day 7"], alpha: .05,
    arms: [{name:"Control"}, {name:"Intervention"}], pmids: ["123"],
    gap: {endpoint:"Recall score"}, choice_sources: [],
    source_records: [{title:"Reference paper", pmid:"123"}], original_by:"Proposal author", by:"Researcher",
    analysis_plan: [], arrive: [{item:"Results", status:"pending", detail:"After collection"}],
  };
  const html = ctx.designEditor({id:"project"}, design, {versions:[],draft:design}, design.pmids);
  const forms = [...html.matchAll(/<form\b[^>]*>([\s\S]*?)<\/form>/g)];
  assert.equal(forms.length, 1);
  const form = forms[0][1];
  const panels = [...form.matchAll(/<[a-z][^>]*\bdata-design-page="([^"]+)"[^>]*>/g)];
  assert.deepEqual(panels.map(match => match[1]), checkpointNames);
  panels.forEach(([tag, key]) => {
    assert.ok(tag.includes('id="m2-page-' + key + '"'));
    assert.equal(/\shidden(?:\s|=|>)/.test(tag), key !== "question");
  });
  const nav = [...form.matchAll(/<button\b[^>]*\bdata-design-go="([^"]*)"[^>]*>/g)];
  for (const key of checkpointNames) assert.ok(nav.some(match => match[1] === key), key);
  for (const [tag] of nav) assert.match(tag, /\btype="button"/);
  for (const field of ["title","name","primary_outcome","design_pmid","power_mode"]) {
    assert.ok(form.includes('name="' + field + '"'), field);
  }
  assert.match(html, /#research\/project\/know\/a/);
  assert.match(html, /Proposal author/);
  assert.match(html, /Researcher/);
  assert.match(form, /ARRIVE Essential 10/);
  assert.match(form, /Results/);
  assert.match(form, /value="save"/);
  assert.match(form, /value="lock"/);
});

test("jumping between checkpoints updates focus, next step and lock availability", () => {
  let focused;
  const panels = checkpointNames.map(key => ({dataset:{designPage:key}}));
  const buttons = checkpointNames.map(key => ({
    dataset:{designGo:key},
    setAttribute(name, value) { this[name] = value; },
    removeAttribute(name) { delete this[name]; },
  }));
  const next = {dataset:{}}, lock = {};
  const controls = {
    "[data-design-next]": next,
    '[value="lock"]': lock,
    ...Object.fromEntries(checkpointNames.map(key => [
      "#m2-heading-" + key, {focus() { focused = key; }},
    ])),
  };
  const form = {
    dataset:{},
    querySelectorAll: selector => ({"[data-design-page]":panels, ".m2-checkpoint":buttons})[selector],
    querySelector: selector => controls[selector],
  };
  function checkPage(key) {
    assert.equal(form.dataset.activePage, key);
    assert.deepEqual(panels.filter(p => !p.hidden).map(p => p.dataset.designPage), [key]);
    assert.deepEqual(buttons.filter(b => b["aria-current"] === "step").map(b => b.dataset.designGo), [key]);
  }
  ctx.showDesignPage(form, "review", true);
  checkPage("review");
  assert.equal(focused, "review");
  assert.equal(next.hidden, true);
  assert.equal(lock.hidden, false);

  ctx.showDesignPage(form, "groups");
  checkPage("groups");
  assert.equal(focused, "review");
  assert.equal(next.hidden, false);
  assert.equal(next.dataset.designGo, "outcomes");
  assert.equal(lock.hidden, true);
});
