const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

function renderer(extra = {}) {
  const ui = createUiContext({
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
  assert.match(html,/Hippo<\/strong>/);
  assert.match(html,/data-agent-disclosure="child"/);
  assert.match(html,/Project summariser/);
  assert.doesNotMatch(html,/1m 6s/);
  assert.match(html,/Read the saved question/);
  assert.match(html,/data-agent-receipt="r1" data-agent-run="child"/);
  assert.match(html,/&lt;script&gt;untrusted/);
  assert.doesNotMatch(html,/<script>/);
  assert.equal(html.match(/AI agent · check before relying/g).length, 3);
  assert.doesNotMatch(html,/budget|tokens|cost|run limit/i);
  assert.doesNotMatch(html,/\$/);
  assert.doesNotMatch(ui.agentRunCard({...parent,cost_usd:.0123}),/\$/);
  assert.equal(ui.agentReceiptButtons(parent, ["r1"]), "");
});

test("pending decisions require an explicit click, conflicts stay visible and partial runs offer retry", () => {
  const ui = renderer();
  const conflict = {text:"The study plan needs a researcher decision.",agents:["evo","project_summariser"],receipts:["r1"]};
  const html = ui.agentFeed({runs:[{...parent,status:"incomplete",reason:"Tool limit reached.",
    output:{...child.output,conflicts:[conflict]}}],proposals:[proposal]});
  assert.match(html,/Needs your input/);
  assert.doesNotMatch(html,/Tool limit reached/);
  assert.match(html,/data-agent-action="retry"/);
  assert.match(html,/Researcher decision/);
  assert.match(html,/data-agent-action="apply" data-agent-proposal="note"/);
  assert.match(html,/data-agent-action="dismiss" data-agent-proposal="note"/);
  assert.doesNotMatch(ui.agentProposal({...proposal,status:"applied"},[parent]),/data-agent-action/);
  assert.match(ui.agentRunCard({...parent,status:"running"}),/data-agent-action="stop"/);
  assert.match(ui.agentRunCard({...parent,status:"interrupted"}),/data-agent-action="retry"/);
});

test("a rate-limited specialist and its parent show work in progress and keep the active run controls", () => {
  const ui = renderer();
  const waiting = "Waiting for AI rate limit, continuing in 16 s";
  const specialist = {...child, status:"running", rate_limit_message:waiting};
  const run = {...parent, status:"running", rate_limit_message:waiting, children:[specialist]};
  const html = ui.agentRunCard(run);
  assert.equal(html.split("Working…").length - 1, 2);
  assert.ok(!html.includes(waiting));
  assert.match(html, /<summary class="kit-row">[^]*Working…[^]*?<\/summary>/);
  assert.match(html, /data-agent-action="stop"/);
  assert.doesNotMatch(html, /data-agent-action="retry"/);
  assert.doesNotMatch(ui.agentRunCard({...parent, status:"done", rate_limit_message:waiting}), /Waiting for AI rate limit/);
  const tomorrow = "Hippo has done a lot of AI work today. The rest of hippo still works. AI features return tomorrow. This task will continue automatically.";
  const paused = {...run, rate_limit_message:tomorrow, children:[{...specialist, rate_limit_message:tomorrow}]};
  assert.equal(ui.agentRunCard(paused).split(tomorrow).length - 1, 1);
  assert.ok(!ui.agentRunCard({...paused, stop_requested:true}).includes(tomorrow));
  assert.ok(!ui.agentRunCard({...paused, status:"stopped"}).includes(tomorrow));
});

test("manual guidance and all run states use researcher-facing labels", () => {
  const ui = renderer();
  assert.match(ui.evoView({reason:"Confirm the research question."}, [], "ask"), /Next step · rules/);
  for (const state of ["running","queued","stopping"]) assert.equal(ui.agentStatus(state), "Working…");
  for (const state of ["stopped","interrupted","incomplete","failed"]) assert.equal(ui.agentStatus(state), "Needs your input");
  assert.equal(ui.agentStatus("done"), "Done");
});

test("receipts use text nodes for source quotes and tool output", () => {
  const ui = renderer(), elements = {};
  const excerpt = {replaceChildren(...children) { this.children = children; }};
  const raw = {}, nerd = {open:true, querySelector:() => raw};
  const dialog = {ownerDocument:{createElement:() => ({})}, querySelector:key =>
    key === "[data-agent-nerd]" ? nerd : key === "[data-agent-excerpts]" ? excerpt : elements[key] ||= {},
    showModal() { this.open = true; }};
  ui.agentReceiptDialog(dialog, child.receipts[0], "Project summariser");
  assert.equal(dialog.open, true);
  assert.equal(elements.h3.textContent, "Project record");
  assert.equal(elements.p.textContent, "Read the saved research question.");
  assert.equal(excerpt.children[0].textContent, "<Cardio question>");
  assert.equal(nerd.open, false);
  assert.equal(raw.textContent, "");
  nerd.open = true;
  nerd.ontoggle();
  assert.deepEqual(JSON.parse(raw.textContent), {question:"<Cardio question>"});
  assert.equal(raw.innerHTML, undefined);
  ui.agentReceiptDialog(dialog, {tool:"novelty_design", value:{status:"draft"}}, "Novelty checker");
  assert.equal(nerd.open, false);
  assert.equal(raw.textContent, "");
  const decisions = [{reason:"The study did not assess recovery.", evidence:[]},
    {reason:"The abstract supports the claim.", evidence:[{quote:"<The endpoint was prespecified.>"}]}];
  ui.agentReceiptDialog(dialog, {tool:"assess_manuscript_claims", value:{decisions}}, "Claim checker");
  assert.deepEqual(excerpt.children.map(p => p.textContent), [
    decisions[0].reason, decisions[1].reason, decisions[1].evidence[0].quote,
  ]);
  assert.equal(raw.textContent, "");
});

test("steps use outcomes and receipt labels even for older runs with truncated JSON previews", () => {
  const ui = renderer();
  const preview = '{"name":"feasibility_planner","output":{"verdict":"needs_inputs"…';
  const value = {name:"feasibility_planner", status:"done", output:{headline:"The plan needs local information."}};
  const receipts = [{id:"r1", tool:"call_subagent", value, summary:preview},
    {id:"r2", tool:"novelty_design", value:{fields:{strain:"mouse"}}},
    {id:"r3", tool:"pubmed_search", value:{papers:[{title:"First"}, {title:"Second"}]}}];
  const run = {id:"parent", receipts, steps:receipts.map(r =>
    ({tool:r.tool, receipt_id:r.id, result_summary:preview, step_note:preview, status:"done"}))};
  const html = ui.agentSteps(run);
  for (const expected of ["Feasibility planner finished. The plan needs local information.", "Feasibility report",
    "Study design", "PubMed search returned 2 papers.", "Reviewed 1 study detail."]) assert.ok(html.includes(expected));
  assert.doesNotMatch(html,/call[_ ]subagent|novelty[_ ]design|needs_inputs|\{|&quot;/);
  const orphan = ui.agentSteps({steps:[{tool:"unrecognised_tool", status:"interrupted", result_summary:preview}]});
  assert.match(orphan, /Needs your input/);
  assert.doesNotMatch(orphan, /unrecognised|\{|&quot;/);
  assert.equal(ui.findAgentRun([{id:"a",children:[{id:"b",children:[child]}]}], "child"), child);
});

test("an automatic post-save trigger references only the saved analysis ID", async () => {
  const calls = [], ui = renderer({lcPath:(id, suffix) => "/api/" + id + suffix, api:async (...args) => calls.push(args)});
  await ui.evoStageTrigger("test", "analyse", "analysis_saved", "abc");
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [["/api/test/agents/start",
    {page:"analyse",trigger:"analysis_saved",analysis_id:"abc"}]]);
});

test("evidence results offer human screening and distinguish paired source readings", () => {
  const ui = renderer({document:{addEventListener() {}, querySelector:() => ({addEventListener() {}})}});
  for (const file of ["review.js", "lifecycle.js"]) {
    vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui", file), "utf8"), ui);
  }
  const evidence = ui.agentFindings({id:"search",name:"search_strategist",status:"done",receipts:[],
    output:{headline:"Search complete", adequacy:"limited", reason:"<scope>", receipts:[]}});
  assert.match(evidence, /Send records to Know screening/);
  assert.match(evidence, /limited/);
  assert.match(evidence, /&lt;scope&gt;/);
  assert.match(ui.screeningAgreement({agreed:2,paired:3,kappa:0.5}), /2 of 3.*0.50/);
  assert.match(ui.screeningAgreement({agreed:3,paired:3,kappa:null}), /undefined/);
  assert.match(ui.paperReference({pmid:"PPR:PPR42",title:"A preprint"}), /europepmc.org\/article\/PPR\/PPR42/);
  assert.match(ui.citationChips(["PPR:PPR42"]), /europepmc.org\/article\/PPR\/PPR42/);
  const judgements = ui.evidenceAppraisal({assessed:1,high:1,included:3,studies:[
    {pmid:"4321",framework:"SYRCLE",risk:"high",judgements:[{domain:"Allocation concealment",risk:"high",
      reason:"The allocation sequence was visible.",quote:"<visible>",location:"Methods"}]}]});
  assert.match(judgements, /1 of 1 assessed/);
  assert.match(judgements, /2 included studies await/);
  assert.match(judgements, /&lt;visible&gt;/);
  const measurements = ui.evidenceMeasurements({cards:[{outcome:"Fraction",field:"spread",status:"disputed",
    reason:"Labels disagree",pmid:"4321",extractor:{value:"SD",quote:"<SD>"},verifier:{value:"SE",quote:"SE"}}]});
  assert.match(measurements, /disputed/);
  assert.match(measurements, /Extractor.*&lt;SD&gt;.*Verifier/);
});

test("analysis feed identifies practice results, audit verdicts and the selected saved result", () => {
  const identifier = "01234abcde56789f";
  const ui = renderer({document:{querySelector:() => ({dataset:{agentAnalysis:identifier}})}});
  assert.deepEqual({...ui.agentDesignSelection("analyse")}, {analysis_id:identifier});
  assert.deepEqual({...ui.agentDesignSelection("project")}, {});
  const markup = ui.agentRunCard({id:"run", name:"evo", status:"done", analysis_kind:"synthetic", analysis_id:identifier,
    children:[{id:"child", name:"analysis_auditor", status:"done", output:{verdict:"insufficient"}}]});
  assert.match(markup,/Synthetic practice · Saved analysis 01234abcde56789f/);
  assert.match(markup,/Audit verdict/);
  assert.doesNotMatch(markup,/Novelty verdict/);
});

test("Journal recommendations link the comparable paper, publisher guidance and search receipt", () => {
  const ui = renderer();
  const run = {id:"run", name:"journal_matcher", status:"done", receipts:[{id:"r2", tool:"search_journal_studies"}],
    output:{status:"matched",headline:"Journals publishing related studies",receipts:["r2"],journals:[{
      journal:"A <journal>", title:"Related cohort study", pmid:"32921104", reason:"Shared study design",
      article_type:"Original research", guideline:"STROBE", word_limit:"Check the publisher guidance.",
      policy_url:"https://example.test/authors", receipts:["r2"]}]}};
  const html = ui.agentFindings(run);
  assert.match(html, /A &lt;journal&gt;/);
  assert.match(html, /https:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/32921104\//);
  assert.match(html, /https:\/\/example\.test\/authors/);
  assert.match(html, /data-agent-receipt="r2"/);
  assert.match(html, /STROBE/);
  assert.doesNotMatch(html, /impact factor/i);
});
