const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

async function setup(initial) {
  const calls = [], events = {};
  const button = {disabled:false, dataset:{}, hasAttribute:() => true};
  const sheet = {}, panel = {nextElementSibling:sheet, isConnected:true, scrollIntoView(){},
    addEventListener:(type, handler) => { events[type] = handler; }, querySelector:() => ({})};
  const host = {nextElementSibling:panel, querySelector:() => button, insertAdjacentHTML(){}, addEventListener(){}};
  const server = {state:initial, issues:[]};
  const ui = vm.createContext({setTimeout:() => {}, clearTimeout:() => {}, escapeHTML:value => String(value).replaceAll("<", "&lt;"),
    lcPath:(id, suffix) => "/project/" + id + suffix, mountFeasibility(){}, FormData:class {constructor(form) { return form; }},
    api:async (route, payload) => {
      if (payload) calls.push([route, payload]);
      if (route.endsWith("lock-review")) {
        if (payload) server.state = "ready";
        return {...server};
      }
      return {revision:2};
    }, evoStageTrigger:async (...args) => { calls.push(args); server.state = "reviewing"; return {status:"running"}; }});
  vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/design-review.js"), "utf8"), ui);
  const control = ui.mountDesignSupport({id:"p"}, host, () => true);
  await new Promise(resolve => setImmediate(resolve));
  return {button, calls, events, server, control, panel};
}

test("a lock attempt saves the draft, starts review, and never locks while a high severity issue is open", async () => {
  const {control, server, panel, events, button, calls} = await setup("unreviewed");
  assert.equal(button.dataset.reviewMode, "review");
  const data = {revision:1, protocol:{exposure:"Draft exposure"}};
  assert.equal((await control.lock(data)).locked, false);
  assert.deepEqual(calls, [["/project/p/design/save", data], ["p", "design", "before_lock"]]);
  assert.equal(button.disabled, true);
  server.state = "needs_decision";
  server.issues = [{run_id:"a", code:"blinding", field:"blinding", quote:"<raw>", observation:"Allocation visible.",
    fix:"Mask the readings."}];
  await assert.rejects(control.lock(data), /decision and reason/);
  assert.match(panel.innerHTML, /&lt;raw>/);
  const form = {querySelector:() => ({}), dataset:{run:"a", issue:"blinding"}, get:key => key === "decision" ? "fixed" : "Coded traces."};
  await events.submit({target:form, preventDefault(){}});
  assert.equal(button.disabled, false);
  assert.equal((await control.lock(data)).locked, true);
  assert.equal(calls.at(-1)[0], "/project/p/design/lock");
});

test("editing a reviewed draft requests another review and offline designs retain ordinary locking", async () => {
  const reviewed = await setup("ready");
  reviewed.control.edited();
  assert.equal(reviewed.button.textContent, "Review before lock");
  reviewed.server.state = "unreviewed";
  assert.equal((await reviewed.control.lock({revision:2})).locked, false);
  const offline = await setup("unavailable");
  offline.control.edited();
  assert.equal((await offline.control.lock({revision:3})).locked, true);
  assert.deepEqual(offline.calls, [["/project/p/design/lock", {revision:3}]]);
});
