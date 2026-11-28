const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const escapeHTML = value => String(value ?? "").replace(/[&<>"']/g, character =>
  ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"})[character]);
const ui = createUiContext({
  escapeHTML,
  lcPath: (id, suffix) => "/project/" + id + suffix,
  lcHref: (id, stage = "") => "#research/" + id + (stage ? "/" + stage : ""),
  lcPanel: (heading, html) => "<section><h2>" + heading + "</h2>" + html + "</section>",
  stageSticker: stage => "<i>" + stage + "</i>",
});
for (const file of ["write.js", "evo.js", "demo-tour.js", "privacy.js"]) {
  vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui", file), "utf8"), ui);
}
const app = readFileSync(path.join(__dirname, "../evolab/ui/app.js"), "utf8");
vm.runInContext(app.slice(app.indexOf("class ApiRequestError"), app.indexOf("async function api(")), ui);

const sections = ["figures","results","methods","introduction","discussion","abstract","references"];
const project = {id:"123456789abc", study_type:"lab_animal", question:"A test study"};
const runs = [{id:"measured", data_kind:"real", created:"2026-11-22T00:00:00Z"}];
const draft = {
  id:"signed-manuscript", data_kind:"real", citation_style:"vancouver", revision:4, figures:[{id:"figure-1", title:"Figure 1 <preview>"}],
  sections:sections.map(id => ({id, status:"draft", paragraphs:[{id:"p", by:"hippo template", text:"<source>"}]})),
};

test("Write orders the actual sections, preview, and revision-pinned downloads", () => {
  const rendered = ui.writeView(project, {draft,runs}, "/demo/write", "figures", new Map());
  assert.deepEqual([...rendered.matchAll(/data-write-section="([^"]+)"/g)].map(match => match[1]), sections);
  assert.match(rendered, /aria-current="step">Figures/);
  assert.match(rendered, /\/figures\/figure-1\?revision=4/);
  assert.match(rendered, /Figure 1 &lt;preview&gt;/);
  assert.match(rendered, /&lt;source&gt;/);
  assert.match(rendered, /\/export\/docx\?revision=4/);
  assert.match(rendered, /\/export\/md\?revision=4/);
  assert.match(rendered, /Check the target journal/);
  assert.doesNotMatch(rendered, /Create private Zenodo draft/);
});

test("a practice draft shows the synthetic label and protects generated Results and figures", () => {
  const practice = {...draft, data_kind:"synthetic", sections:draft.sections.map(section =>
    section.id === "results" ? {...section,read_only:true} : section)};
  const view = ui.writeView(project, {draft:practice}, "/demo/write", "results", new Map());
  assert.match(view, /SYNTHETIC · practice manuscript/);
  assert.match(view, /name="text"[^>]+readonly/);
  assert.doesNotMatch(view, /Save draft|Suggest wording|Create private Zenodo draft|<img/);
  assert.doesNotMatch(ui.writeView(project, {draft:practice}, "/demo/write", "figures", new Map()), /<img/);
});

test("Write uses neutral paragraph and outline credits and loads exact disclosure details only on demand", () => {
  const name = "gpt-4.1-mini-2025-04-14 (OpenAI API, check before relying)";
  const section = {...draft.sections[3], mode:"outline", outline:["Review the source."], outline_by:name,
    paragraphs:[{id:"p", text:"Reviewed study.", kind:"ai-edited", by:name}]};
  const marked = {...draft, sections:draft.sections.map(row => row.id === section.id ? section : row),
    ai_disclosure:"AI writing assistance in hippo was used in preparing this manuscript."};
  const html = ui.writeView(project, {draft:marked, runs}, "/demo/write", section.id, new Map());
  assert.match(html, /Drafted by AI · check before relying/);
  assert.match(html, /data-write-show-tools/);
  assert.match(html, /<p data-ai-disclosure-details aria-live="polite"><\/p>/);
  assert.doesNotMatch(html, /gpt-|claude-|gemini|llama|openai|azure|bedrock|ollama/i);
});

test("saved template bylines use hippo while manuscript prose keeps its original wording", () => {
  const html = ui.writeParagraphList([{kind:"template", by:"EvoLab template", text:"EvoLab appeared in the cited study."}]);
  assert.match(html, /<small>hippo template<\/small>/);
  assert.match(html, /<p>EvoLab appeared in the cited study\.<\/p>/);
});

test("outline, reference controls, publication eligibility, and originality receipts stay separate", () => {
  const intro = {id:"introduction", mode:"outline", status:"draft", outline:["Explain the gap"],
    warnings:[{message:"Check reused phrasing."}], paragraphs:[{id:"p", text:"[PMID 1]", by:"Written by you"}],
    sources:[{pmid:"1", title:"Included paper"}]};
  const review = ui.writeSection("/write", draft, intro);
  assert.match(review, /Suggested outline.*Explain the gap/);
  assert.match(review, /pubmed\.ncbi\.nlm\.nih\.gov\/1/);
  assert.match(review, /name="acknowledge_originality"/);
  assert.match(review, /Paragraph authorship and AI editing/);
  assert.match(review, /Written by you/);
  const exportDraft = {...draft, publication_ready:true, sections:[{...intro,status:"accepted"}]};
  assert.match(ui.writeDownloads("/write", exportDraft), /data-write-export-ack/);
  assert.match(ui.writeDownloads("/write", exportDraft), /name="confirm_release"/);
  assert.doesNotMatch(ui.writeDownloads("/write", {...exportDraft, sections:[{
    ...intro, status:"accepted", accepted_warnings:intro.warnings,
  }]}), /data-write-export-ack/);
});

test("a stale manuscript has one route back to the current analysis", () => {
  const view = ui.writeView(project, {draft:{...draft,current:false}}, "/write", "results", new Map());
  assert.match(view, /Draft from an earlier study version/);
  assert.match(view, /href="#research\/123456789abc\/analyse"/);
  assert.doesNotMatch(view, /data-write-export|data-write-form/);
});

test("the chart-review writer leads to Analyse and uses the locked protocol and STROBE", () => {
  const chart = {...project, study_type:"clinical_retrospective"};
  const closed = ui.writeView(chart, {runs:[]}, "/write", "methods", new Map());
  assert.match(closed, /Run a chart-review analysis first/);
  assert.match(closed, /#research\/123456789abc\/analyse/);
  const start = ui.writeView(chart, {runs}, "/write", "methods", new Map());
  assert.match(start, /Observed chart-review data/);
  const chartDraft = {...draft, study_type:chart.study_type, local_ai_available:false, remote_release_available:false,
    publication_ready:true, strobe:[{item:"Participants", status:"planned"}]};
  const methods = ui.writeView(chart, {draft:chartDraft}, "/write", "methods", new Map());
  assert.match(methods, /#research\/123456789abc\/design[^>]*>locked chart-review protocol/);
  assert.match(methods, /STROBE checklist.*Participants/);
  assert.match(methods, /Publication package/);
  assert.doesNotMatch(methods, /name="housing"|Suggest wording|Create private Zenodo draft/);
  const discussion = {id:"discussion", outline:["Discuss confounding"], sections:[]};
  const outline = ui.writeSection("/write", chartDraft, discussion);
  assert.match(outline, /Discuss confounding/);
  assert.doesNotMatch(outline, /Suggest an outline/);
});

test("opening Write from a chart analysis selects that run without replacing a draft", () => {
  const chart = {...project, study_type:"clinical_retrospective"};
  const saved = [...runs, {id:"practice", data_kind:"synthetic"}];
  const start = ui.writeView(chart, {runs:saved}, "/write", "methods", new Map(), "practice");
  assert.match(start, /value="practice" selected>SYNTHETIC/);
  const existing = {...draft, study_type:chart.study_type, run_id:"measured"};
  const replacement = ui.writeView(chart, {runs:saved, draft:existing}, "/write", "methods", new Map(), "practice");
  assert.match(replacement, /Your current draft uses another analysis/);
  assert.match(replacement, /value="practice" selected>SYNTHETIC/);
  assert.match(replacement, /data-write-form/);
});

test("Write waits for the revision-bound review before downloading the acknowledged manuscript", async () => {
  const handlers = {}, downloads = [], triggers = [];
  const ack = {checked:false, focus() {}};
  const view = {querySelector: selector => selector === "[data-write-export-ack]" ? ack : null};
  const elements = {"[data-write-view]":view, "[data-write-status]":{}, "[role=alert]":{}};
  const host = {
    isConnected:true, addEventListener(name, handler) { handlers[name] = handler; },
    querySelector(selector) { return elements[selector]; },
  };
  const control = {
    dataset:{}, matches: selector => selector === "[data-write-export]",
    href:"https://pilot.invalid/export/md?revision=4", download:"draft.md",
  };
  let finishRegistration;
  const registration = new Promise(resolve => { finishRegistration = resolve; });
  const scope = createUiContext({
    URL, clearTimeout, lcPath:ui.lcPath, lcHeader:() => "",
    api:async () => ({draft, runs}),
    content:{querySelector: selector => selector === ".write-page" ? host : {}},
    document:{createElement:() => ({click() { downloads.push([this.href, this.download]); }})},
    agentStatus:ui.agentStatus, agentInProgress:run => run.status === "running",
    evoStageTrigger:(...args) => { triggers.push(args); return triggers.length === 1 ? registration : {status:"done"}; },
  });
  vm.runInContext(readFileSync(path.join(__dirname, "../evolab/ui/write.js"), "utf8"), scope);
  scope.writeView = () => "";
  await scope.openWriteStage(project, () => true);
  let prevented = 0;
  const event = {target:{closest:() => control}, preventDefault() { prevented++; }};
  await handlers.click(event);
  assert.match(elements["[role=alert]"].textContent, /originality/);
  assert.equal(triggers.length, 0);
  ack.checked = true;
  const saving = handlers.click(event);
  assert.equal(prevented, 2);
  assert.deepEqual(triggers[0].slice(0,4), [project.id, "write", "before_export", undefined]);
  assert.deepEqual({...triggers[0][4]}, {draft_id:draft.id,revision:4});
  assert.equal(downloads.length, 0);
  finishRegistration({status:"running"});
  await saving;
  assert.equal(downloads.length, 0);
  await handlers.click(event);
  assert.deepEqual(downloads, [[control.href + "&acknowledge_originality=1", control.download]]);
});

test("private completions go only into the local Markdown download", async t => {
  const slots = [{label:"Primary outcome", marker:"[AUTHOR TO COMPLETE primary]"},
    {label:"Adjusted outcome", marker:"[AUTHOR TO COMPLETE adjusted]"}];
  const clinical = {...draft, study_type:"clinical_retrospective", private_result_placeholders:slots};
  const shared = slots.map(slot => slot.marker).join("\n\n");
  const section = {id:"results", paragraphs:[{text:shared}]};
  const view = ui.writeSection("/write", clinical, section);
  assert.match(view.slice(view.indexOf("</form>")), /<textarea data-private-estimate="0"[^>]+autocomplete="off"/);
  assert.doesNotMatch(view.match(/<form data-write-form>[\s\S]*?<\/form>/)[0], /data-private-estimate/);
  assert.doesNotMatch(view.match(/<textarea data-private-estimate[^>]*>/)[0], / name=/);
  const originalDownload = ui.writeDownloadBlob;
  t.after(() => { delete ui.fetch; delete ui.Blob; ui.writeDownloadBlob = originalDownload; });
  const requests = [], downloads = [];
  ui.Blob = Blob;
  ui.fetch = async (url, options) => {
    requests.push([url, options.redirect]);
    return new Response(shared, {headers:{"Content-Type":"text/markdown; charset=utf-8"}});
  };
  ui.writeDownloadBlob = (blob, name) => downloads.push({blob, name});
  const values = ["private RR 0.25 " + slots[1].marker, "private adjusted OR 0.31"];
  await ui.writePrivateMarkdown("/write", clinical, values.map((value, i) => ({value, dataset:{privateEstimate:String(i)}})), true);
  assert.deepEqual(requests, [["/write/export/md?revision=4&acknowledge_originality=1", "manual"]]);
  assert.equal(downloads.length, 1);
  assert.equal(downloads[0].name, "manuscript-private.md");
  assert.equal(await downloads[0].blob.text(), values.join("\n\n"));
  assert.equal(ui.writeText(section), shared);
});

test("Evo selects a manuscript section or focuses an action within the current editor", () => {
  const calls = [];
  const tabs = sections.map(id => ({dataset:{writeSection:id}, click:() => calls.push(id)}));
  const downloads = {focus:() => calls.push("Manuscript downloads")};
  const host = {
    querySelector: selector => selector === "[data-write-downloads] h2" ? downloads : {focus:() => calls.push(selector)},
    querySelectorAll: () => tabs,
  };
  ui.content = {querySelector: selector => selector === ".write-page" ? host : null};
  ui.openWriteTarget("results");
  ui.openWriteTarget("start");
  ui.openWriteTarget("downloads");
  ui.openWriteTarget("missing");
  assert.deepEqual(calls, ["results", "[data-write-generate] [name=run_id]", "Manuscript downloads"]);
  assert.equal(downloads.tabIndex, -1);
});

test("an older Evo response cannot replace the guidance after a section is accepted", async () => {
  const responses = [];
  ui.api = () => new Promise(resolve => responses.push(resolve));
  const card = {dataset:{}, querySelector:() => null};
  const header = {isConnected:true};
  ui.content = {querySelector: selector => selector === ".lc-header" ? header : card};
  const initial = ui.mountEvo(project, "write", () => true);
  const refreshed = ui.mountEvo(project, "write", () => true);
  const guidance = section => ({next:{stage:"write", key:section, section}, notebook:[]});
  responses[1](guidance("results"));
  await refreshed;
  responses[0](guidance("figures"));
  await initial;
  assert.equal(JSON.parse(card.dataset.suggestion).section, "results");
});

test("the guided tour links the same real demo project without simulating publication", () => {
  const start = ui.demoTourView(project.id, 0), end = ui.demoTourView(project.id, 4);
  assert.match(start, /Start with a question/);
  assert.match(start, /href="#research\/123456789abc"/);
  assert.match(end, /aria-current="step"[^>]*><i>write/);
  assert.match(end, /href="#research\/123456789abc\/write"/);
  assert.match(end, /leaves measured findings blank/);
  assert.doesNotMatch(end, /Next step/);
});

test("feedback records the page and stage and account-wide deletion is a separate explicit confirmation", () => {
  assert.equal(ui.feedbackLocation("#research/aabb/write").stage, "write");
  assert.equal(ui.feedbackLocation("#home").page, "home");
  const local = ui.privacyView({hosted:false, deletion_available:false}, project);
  assert.match(local, /data-privacy-delete="project"/);
  assert.match(local, /pattern="DELETE"/);
  assert.doesNotMatch(local, /data-privacy-delete="all"/);
  const hosted = ui.privacyView({hosted:true, storage_used:512, storage_limit:100000, deletion_available:true, export_available:true}, null);
  assert.match(hosted, /Workspace storage used/);
  assert.match(hosted, /data-account-export>Download all my data/);
  assert.match(hosted, /Delete my account/);
  assert.match(hosted, /data-privacy-delete="all"/);
  assert.match(hosted, /pattern="DELETE ALL"/);
});

test("the credential diagram marks the service environment as origin and excludes browser and AI prompts", () => {
  const html = ui.dataFlowView({classes:[{server_origin:true, to_server:false, to_ai:false,
    browser:"Never sent to the browser", server:"Service environment only", ai:"Never included in AI prompts"}]});
  assert.match(html, /#x"[^<]*><\/use><\/svg><\/span> <strong>Browser<\/strong>Never sent to the browser/);
  assert.match(html, /<li><strong>hippo server \(origin\)<\/strong>Service environment only/);
  assert.match(html, /#x"[^<]*><\/use><\/svg><\/span> <strong>AI provider<\/strong>Never included in AI prompts/);
});

test("AI usage is shown to owners and renders hash and daily cost as text", () => {
  assert.doesNotMatch(ui.privacyView({hosted:true}, null), /data-owner-usage/);
  assert.match(ui.privacyView({hosted:true, ai_usage_available:true}, null), /data-owner-usage/);
  const row = {day:"2026-11-25", user_hash:"<hash>", calls:2, estimated_cost_usd:0.003,
    input_tokens:10, output_tokens:4, daily_remaining_usd:0.997,
    tools:[{provider:"azure_openai", requested_model:"pilot", model:"gpt-4.1-mini-2025-04-14", model_version:"build-42"}]};
  const html = ui.ownerUsageView({days:[row], daily_totals:[row], months:[{...row, month:"2026-11"}],
    runs:[{run_id:"r3", project_id:"p1", agent:"evo", user_hash:"<hash>", started:row.day, status:"done",
      input_tokens:null, output_tokens:null, cost_usd:0.003}], caps:{month:"2026-11", day:row.day,
      monthly_cap_usd:1, monthly_remaining_usd:0.997, daily_cap_usd:1}});
  assert.match(html, /Monthly totals/);
  assert.match(html, /Daily totals/);
  assert.match(html, /Daily account totals/);
  assert.match(html, /Daily cap remaining \$0\.997000/);
  assert.match(html, /10 input tokens · 4 output tokens/);
  assert.match(html, /Project p1 · Run r3/);
  assert.match(html, /Unavailable input tokens · Unavailable output tokens/);
  assert.match(html, /2026-11-25 UTC/);
  assert.match(html, /&lt;hash&gt;/);
  assert.match(html, /2 calls · estimated \$0\.003000/);
  assert.match(html, /azure_openai · gpt-4.1-mini-2025-04-14 · version build-42 · requested pilot/);
});

test("Write anchors claim decisions, quotes each reviewer and labels earlier wording after an edit", () => {
  const claim = {id:"i",label:"unsupported", paragraph_id:"p",anchor:"results.1.1",text:"<claim>",reason:"No evidence.",evidence:[],
    run_id:"claims", receipts:["r1","r3"], receipt_tools:{r1:"inspect_manuscript_claims",r3:"open_claim_paper"}};
  const earlier = {id:"issue",severity:"major",section:"results",anchor:"results-p1",sources:[
    {agent:"domain_reviewer",severity:"major",quote:"<quoted>",comment:"One view",action:"Check the source."},
    {agent:"methods_reviewer",severity:"minor",quote:"<quoted>",comment:"Another view",action:"Check the model."}]};
  const html = ui.writeReviews("/write", draft, "results", {claims:{results:{status:"needs_decision",claims:[claim]}},
    panel:{state:"outdated",issues:[earlier]}});
  assert.match(html, /paragraph-p/);
  assert.match(html, /data-write-receipt="r3" data-run="claims">Cited paper/);
  assert.doesNotMatch(html, /Receipt r1|open.claim.paper/);
  assert.match(html, /&lt;claim&gt;/);
  assert.match(html, /data-write-dismiss="i"/);
  assert.match(html, /Draft changed since this review/);
  assert.match(html, /One view/);
  assert.match(html, /Another view/);
  assert.match(html, /checklist\?revision=4/);
  assert.doesNotMatch(html, /paragraph-undefined|<quoted>/);
});
