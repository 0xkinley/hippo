const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");
const test = require("node:test");

const ctx = createUiContext({
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;"),
  lcHref: (id, route) => "#research/" + id + "/" + route,
  lcPanel: (title, body) => '<section><h2>' + title + '</h2>' + body + '</section>',
  contextLine: row => row.intervention,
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

test("a new design starts with a comparison selected in Know, without a dropdown", () => {
  const empty = {versions:[], draft:null, candidates:[]};
  assert.equal(ctx.initialDesignChoice(gaps,empty,{}).selected,undefined);
  const project = {id:"project", stages:{know:{status:"done"}}};
  const prompt = ctx.designComparisonCard(project, undefined, false, "");
  assert.match(prompt, /Pick a comparison in Know/);
  assert.match(prompt, /#research\/project\/know/);
  const selected = ctx.designComparisonCard(project, {
    id:"a", endpoint:"Outcome", row:{intervention:"Treatment"}, pmids:["1"], reason:"Related source",
  }, false, "");
  assert.match(selected, /Outcome/);
  assert.match(selected, /Change comparison/);
  assert.match(selected, /#research\/project\/know\/a/);
  assert.doesNotMatch(selected, /<select/);
});

test("a full-text receipt closes a new proposal while a saved design can still open", () => {
  const review = {plan_id:"a", priority:"check", related_pmids:["1"]};
  const matrix = {columns:["Outcome"], rows:[{intervention:"Treatment", cells:[{count:0, gap_resolved:true, review}]}]};
  assert.equal(ctx.designChoices(matrix).check.length, 0);
  const choices = ctx.designChoices(matrix, new Set([draft.plan_id])).check;
  assert.equal(ctx.initialDesignChoice(choices,state,{},"a").editing,draft);
  const locked = {versions:[{design:a}],draft:null,candidates:[]};
  assert.equal(ctx.initialDesignChoice(choices,locked,{},"a").editing,a);

  const card = ctx.designComparisonCard({id:"project", stages:{know:{status:"done"}}}, choices[0], false, "");
  assert.match(card, /Full-text evidence has been recorded/);
  assert.match(card, /#research\/project\/know\/a/);
  assert.doesNotMatch(card, /Propose designs|OpenAI/);
});

test("Design presents the near-replication and planned sample size outside the protocol drawer", () => {
  const design = {
    ...a, title:"Study design", question:"Measure the outcome", layout:"factorial_2x2",
    primary_outcome:"Outcome", species:"mouse", time_points:["Day 8"], n_per_group:46,
    arms:[{name:"Control"},{name:"A"},{name:"B"},{name:"A + B"}], gap:{},
    source_records:[], choice_sources:[], analysis_plan:[], arrive:[],
    power:{n_per_group:46,enrolled_total:184,inputs:{unpowered_n:8}},
  };
  const rendered = ctx.lockedDesignView({id:"project"}, {
    versions:[{version:1, design, fingerprint:"demo-digest",locked_at:"2026-11-23T05:55:00Z"}],
    overlaps:{versions:[{label:"Source author, 2026",pmid:"1",day:7,planned_day:8}]},
  });
  const [summary, protocol] = rendered.split("Show the protocol and earlier versions");
  assert.match(summary, /Near-replication of published comparisons/);
  assert.match(summary, /day 7.+day 8/);
  assert.match(summary, /pubmed.ncbi.nlm.nih.gov\/1\//);
  assert.match(summary, /184 mice in this plan/);
  assert.match(summary, /unpowered comparison uses 8 per group \(32 total\)/);
  assert.doesNotMatch(summary, /demo-digest/);
  assert.match(protocol, /<summary>Nerd mode<\/summary>.*Fingerprint · demo-digest/);
});

test("the reporting checklist displays missing checks and a route to their fields", () => {
  const html = ctx.designLimits({arrive:[
    {item:"Sample size",status:"planned",detail:"Recorded in the design."},
    {item:"Randomisation",status:"missing",detail:"Specify allocation procedure."},
    {item:"Results",status:"pending",detail:"Complete after analysis."},
  ]}, true);
  assert.match(html, /1 missing/);
  assert.match(html, /data-design-fill="randomisation"/);
  assert.match(html, /Results are due after data collection/);
  assert.doesNotMatch(html, /Recorded in the design|Sample size/);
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
  assert.match(form, /Recall score figure summary<select data-summary-statistic="Recall score"/);
  assert.match(form, /Results/);
  assert.match(form, /value="save"/);
  assert.match(form, /value="lock"/);
});

test("figure settings preserve a selected median and show it on the analysis plan", () => {
  const html = ctx.designOutcomeSettings(["RNA <gene>", "Fraction"], {"RNA <gene>":"qpcr"}, {"RNA <gene>":"median_iqr"});
  assert.match(html, /data-summary-statistic="RNA &lt;gene>">.*?value="median_iqr" selected/);
  assert.match(html, /data-summary-statistic="Fraction"><option value="mean_sd">/);
  assert.match(ctx.designAnalysis({analysis_plan:[{outcome:"RNA",summary_statistic:"median_iqr"}]}),
    /Figure summary · Median and interquartile range/);
});

test("jumping between checkpoints updates focus, next step and lock availability", () => {
  let focused;
  const panels = checkpointNames.map(key => ({dataset:{designPage:key}}));
  const buttons = checkpointNames.map(key => ({
    dataset:{designGo:key},
    setAttribute(name, value) { this[name] = value; },
    removeAttribute(name) { delete this[name]; },
  }));
  const nextLabel = {};
  const next = {dataset:{}, querySelector:() => nextLabel}, lock = {};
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
  assert.match(nextLabel.textContent, /Next · Outcomes/i);
  assert.equal(lock.hidden, true);
});
