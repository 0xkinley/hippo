const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const ctx = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname,"../evolab/ui/design.js"),"utf8"),ctx);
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
