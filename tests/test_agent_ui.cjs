const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function renderer(extra = {}) {
  const ui = vm.createContext({
    escapeHTML:value => String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]),
    ...extra,
  });
  vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/evo.js"), "utf8"), ui);
  return ui;
}

const child = {id:"child", name:"project_summariser", status:"done", duration_s:4,
  steps:[{tool:"get_project", step_note:"Read the saved question.", receipt_id:"r1", result_summary:"Found the design."}],
  receipts:[{id:"r1",tool:"get_project",summary:"Saved question",value:{question:"<Cardio question>"}}],
  output:{headline:"Saved project",findings:[{text:"<script>untrusted</script>",agent:"project_summariser",receipts:["r1"]}],
    conflicts:[],proposals:[],next_action:"Review the question."},children:[]};
const parent = {id:"parent", name:"evo", status:"done", duration_s:66, receipts:[],steps:[],children:[child]};
const proposal = {id:"note",run_id:"child",kind:"review_note",payload:{text:"Check source."},receipts:["r1"],status:"pending"};

test("nested agent activity keeps tool receipts with their originating run and escapes all model text", () => {
  const ui = renderer();
  const html = ui.agentFeed({runs:[parent],proposals:[proposal]});
  assert.match(html,/Evo<\/strong>/);
  assert.match(html,/data-agent-disclosure="child"/);
  assert.match(html,/Project summariser/);
  assert.match(html,/1m 6s/);
  assert.match(html,/Read the saved question/);
  assert.match(html,/data-agent-receipt="r1" data-agent-run="child"/);
  assert.match(html,/&lt;script&gt;untrusted/);
  assert.doesNotMatch(html,/<script>/);
  assert.equal(html.match(/AI agent · check before relying/g).length, 3);
  assert.match(html,/Uses AI budget/);
  assert.doesNotMatch(html,/\$/);
  assert.match(ui.agentRunCard({...parent,cost_usd:.0123}),/\$0\.0123/);
  assert.equal(ui.agentReceiptButtons(parent, ["r1"]), "");
});

test("pending decisions require an explicit click, conflicts stay visible and partial runs offer retry", () => {
  const ui = renderer();
  const conflict = {text:"The study plan needs a researcher decision.",agents:["evo","project_summariser"],receipts:["r1"]};
  const html = ui.agentFeed({runs:[{...parent,status:"incomplete",reason:"Tool limit reached.",
    output:{...child.output,conflicts:[conflict]}}],proposals:[proposal]});
  assert.match(html,/Incomplete/);
  assert.match(html,/Tool limit reached/);
  assert.match(html,/data-agent-action="retry"/);
  assert.match(html,/Researcher decision/);
  assert.match(html,/data-agent-action="apply" data-agent-proposal="note"/);
  assert.match(html,/data-agent-action="dismiss" data-agent-proposal="note"/);
  assert.doesNotMatch(ui.agentProposal({...proposal,status:"applied"},[parent]),/data-agent-action/);
  assert.match(ui.agentRunCard({...parent,status:"running"}),/data-agent-action="stop"/);
  assert.match(ui.agentRunCard({...parent,status:"interrupted"}),/data-agent-action="retry"/);
});

test("AI-off keeps free guidance and manual review discloses the budget before starting", () => {
  const ui = renderer();
  assert.match(ui.agentBudget({available:false}), /rule-based next step/);
  assert.match(ui.evoView({reason:"Confirm the research question."}, [], "ask"), /Next step · rules/);
  assert.match(ui.agentBudget({available:true,budget_limited:true}), /prioritise one check/);
  assert.doesNotMatch(ui.agentBudget({available:true}), /\$/);
  assert.match(ui.agentBudget({available:true,estimate_usd:.05}), /Estimated \$0.05/);
});

test("receipts use text nodes for source quotes and tool output", () => {
  const ui = renderer(), elements = {};
  const dialog = {querySelector:key => elements[key] ||= {}, showModal() { this.open = true; }};
  ui.agentReceiptDialog(dialog, child.receipts[0], "Project summariser");
  assert.equal(dialog.open, true);
  assert.equal(elements.p.textContent, "Saved question");
  assert.match(elements.pre.textContent, /<Cardio question>/);
  assert.equal(elements.pre.innerHTML, undefined);
});

test("an automatic post-save trigger references only the saved analysis ID", async () => {
  const calls = [], ui = renderer({lcPath:(id, suffix) => "/api/" + id + suffix, api:async (...args) => calls.push(args)});
  await ui.evoStageTrigger("test", "analyse", "analysis_saved", "abc");
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [["/api/test/agents/start",
    {page:"analyse",trigger:"analysis_saved",analysis_id:"abc"}]]);
});
