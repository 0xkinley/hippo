const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const {createUiContext} = require("./ui-context.cjs");

const app = fs.readFileSync(path.join(__dirname, "../evolab/ui/app.js"), "utf8");
const index = fs.readFileSync(path.join(__dirname, "../evolab/ui/index.html"), "utf8");
const apiCode = app.slice(app.indexOf("class ApiRequestError"), app.indexOf("function artifact("));
const ctx = createUiContext({
  URL,
  escapeHTML: value => String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;"),
  lcHref: (id, stage = "") => "#research/" + id + (stage ? "/" + stage : ""),
  lifecycleFolder: item => '<li data-research-folder="' + item.id + '"></li>',
  folderCard: item => '<li data-archive-folder="' + item.id + '"></li>',
  archiveOpen: false,
  archiveNerdOpen: false,
  projects: [{id:"old-study"}],
  savedReviews: [],
  lifecycleProjects: [],
});
vm.runInContext(app.slice(app.indexOf("function shelfProjects("), app.indexOf("function openFolder(")), ctx);
vm.runInContext(app.slice(app.indexOf("function projectURL("), app.indexOf("function syncStudyURL(")), ctx);

function researchProject(id, question, stages, extras = {}) {
  return {
    id, question,
    created:"2026-11-23T09:00:00Z",
    study_type:"lab_animal",
    confirmed_at:"2026-11-23T12:00:00Z",
    stages:Object.fromEntries(stages.map(stage => [stage,{status:"done"}])),
    ...extras,
  };
}

test("the product name is hippo on the home and policy pages", () => {
  assert.match(index, /<title>hippo<\/title>/);
  assert.match(index, /class="brand"[^>]*>.*?>hippo<\/a>/);
  assert.match(index, /<footer class="site-footer">\s*<p>hippo\b/);
  for (const [page, title] of [["privacy", "Privacy notice"], ["terms", "Pilot terms"]]) {
    const html = fs.readFileSync(path.join(__dirname, "../evolab/ui", page + ".html"), "utf8");
    assert.ok(html.includes("<title>" + title + " · hippo</title>"));
    assert.doesNotMatch(html, /EvoLab/i);
  }
});

test("the active shelf keeps the most advanced copy of a question within its study type", () => {
  const draft = researchProject("draft","  What Ｃhanges?  ",["ask"],{created:"2026-11-23T13:00:00Z"});
  const active = researchProject("active","what changes",["ask","know","design"]);
  const otherTrack = researchProject("clinical","What changes?",["ask"],{study_type:"clinical_retrospective"});
  const result = ctx.shelfProjects([draft, otherTrack, active]);
  assert.deepEqual(Array.from(result.active, project => project.id), ["active","clinical"]);
  assert.deepEqual(Array.from(result.older, project => project.id), ["draft"]);
});

test("Home shows research folders before the collapsed archive and only one example control", () => {
  ctx.lifecycleProjects = [
    researchProject("duplicate","Same question?",["ask"]), researchProject("chosen","Same question",["ask","know"]),
  ];
  const html = ctx.homeView();
  const [shelf, archive] = html.split('id="home-archive"');
  assert.match(shelf, /data-research-folder="chosen"/);
  assert.doesNotMatch(shelf, /data-archive-folder|duplicate/);
  assert.doesNotMatch(archive.split(">")[0], /\bopen\b/);
  assert.match(archive, /#research\/duplicate/);
  assert.match(archive, /data-archive-folder="old-study"/);
  assert.match(archive, /Nerd mode.*#scientist.*#memory/s);
  assert.equal(html.match(/data-action="study-example"/g).length, 1);
  assert.equal(index.match(/id="new-research"/g).length, 1);
  assert.doesNotMatch(index, /ticker-track|data-page="scientist"|data-page="memory"/);
});

test("the Library links project evidence and standalone reviews without duplicating attached reviews", () => {
  ctx.lifecycleProjects = [
    researchProject("active","Evidence <question>",["ask"],{review_id:"attached"}),
    researchProject("new","A new question",[],{confirmed_at:null}),
  ];
  ctx.savedReviews = [{id:"attached", question:"Attached review"}, {id:"standalone",question:"Standalone review"}];
  const html = ctx.libraryView();
  assert.match(html, /#research\/active\/know/);
  assert.match(html, /Evidence &lt;question&gt;/);
  assert.match(html, /#review\/standalone/);
  assert.match(html, /Workspace datasets/);
  assert.doesNotMatch(html, /#review\/attached|#research\/new\/know|\bdownload\b/);
});

test("modern links remove the unrelated legacy project parameter and archived routes preserve theirs", () => {
  const current = "http://127.0.0.1:8798/?project=other&review=valid#research/cardio/know";
  for (const page of ["home","research","library","methods","review"]) {
    const url = ctx.projectURL(current,page,"archived");
    assert.equal(url.searchParams.has("project"),false,page);
    assert.equal(url.searchParams.get("review"),"valid",page);
    assert.equal(url.hash,"#research/cardio/know",page);
  }
  for (const page of ["overview","memory","scientist"]) {
    assert.equal(ctx.projectURL(current,page,"archived").searchParams.get("project"),"archived",page);
  }
});

test("the project AI drawer shows request metadata and omits raw provenance and previews", () => {
  const source = fs.readFileSync(path.join(__dirname, "../evolab/ui/lifecycle.js"), "utf8");
  vm.runInContext(source.slice(source.indexOf("function aiLogView("), source.indexOf("function askView(")), ctx);
  assert.match(ctx.aiLogView([]), /no recorded AI requests/);
  const html = ctx.aiLogView([{rule:"email", classes:["user_text"]},
    {purpose:"Review <paper>", provider:"openai", model:"gpt-4.1-mini", classes:["public"], time:"2026-11-25T00:00:00Z",
      preview:"<script>unsafe</script>", sha256:"1234", bytes:211, input_tokens:18, output_tokens:6,
      estimated_cost_usd:0.0001, status:"sent"}]);
  assert.ok(html.indexOf("Request blocked") < html.indexOf("Review"));
  assert.match(html, /user_text/);
  assert.match(html, /Review &lt;paper&gt;/);
  assert.match(html, /public · 211 bytes/);
  assert.doesNotMatch(html, /script|unsafe|fingerprint|tokens|openai|gpt-|estimated cost|reserved maximum|\$/i);
  const pending = ctx.aiLogView([{purpose:"Screen paper", status:"dispatch_unconfirmed", usage_source:"reserved_maximum",
    input_tokens:400, output_tokens:200, bytes:150, estimated_cost_usd:0.01}]);
  assert.match(pending, /Screen paper.*150 bytes/);
  assert.doesNotMatch(pending, /Delivery is unconfirmed|reserved|\$/i);
});

test("background polling keeps the job label and clears the status on completion", async () => {
  const status = {textContent:""};
  const displayed = [];
  const pause = "Hippo has done a lot of AI work today. The rest of hippo still works. AI features return tomorrow.";
  const responses = [
    {status:"running", rate_limit_message:"Waiting for AI rate limit, continuing in 2 s"},
    {status:"running", rate_limit_message:"Waiting for AI rate limit, continuing in 1 s"},
    {status:"running", rate_limit_message:pause},
    {status:"running"}, {status:"done", result:"Saved"},
  ];
  const ui = createUiContext({
    document:{querySelector:() => status},
    setTimeout:resolve => resolve(),
    fetch:async () => {
      displayed.push(status.textContent);
      return Response.json(responses.shift());
    },
  });
  vm.runInContext(apiCode, ui);
  assert.equal(await ui.pollBackgroundJob({id:"a", label:"Screening", status:"running"}), "Saved");
  assert.deepEqual(displayed, ["Screening", "Screening", "Screening", "Screening · " + pause, "Screening"]);
  assert.equal(status.textContent, "");

  const jobs = vm.runInContext("backgroundJobs", ui);
  jobs.set("a", {label:"Screening"});
  jobs.set("b", {label:"Extraction"});
  ui.backgroundStatus();
  assert.equal(status.textContent, "2 tasks running…");
  jobs.set("b", {label:"Extraction", notice:pause});
  ui.backgroundStatus();
  assert.equal(status.textContent, "2 tasks running… · Extraction · " + pause);
});

test("dashboard refresh clears its polling error after recovery and preserves action errors", async () => {
  const notice = {hidden:true, textContent:""};
  const projectsSelect = {dataset:{}};
  const pollError = "Hippo’s server is temporarily unavailable. Try again in a moment.";
  const actionError = "The change could not be saved.";
  let available = false;
  const ui = createUiContext({
    URLSearchParams,
    document:{querySelector:selector => selector === "#notice" ? notice : projectsSelect},
    location:{search:""},
    localStorage:{getItem:() => null},
    deletingAccount:false,
    lifecycleProjects:[],
    select:() => {},
    render:() => {},
    researchDialog:{open:false},
    fetch:async path => {
      if (!available && path === "/api/research-projects") {
        return new Response("<!DOCTYPE html><p>Bad Gateway</p>", {status:502, headers:{"Content-Type":"text/html"}});
      }
      return Response.json([]);
    },
  });
  vm.runInContext(app.slice(0, app.indexOf("function artifact(")), ui);
  vm.runInContext(app.slice(app.indexOf("async function refresh("), app.indexOf("function openNew(")), ui);

  await ui.refresh();
  assert.deepEqual(notice, {hidden:false, textContent:pollError});
  available = true;
  await ui.refresh();
  assert.deepEqual(notice, {hidden:true, textContent:""});

  available = false;
  await ui.refresh();
  ui.noticeText(actionError);
  await ui.refresh();
  assert.deepEqual(notice, {hidden:false, textContent:actionError});
  available = true;
  await ui.refresh();
  assert.deepEqual(notice, {hidden:false, textContent:actionError});
});

test("API requests explain HTML and redirects without replaying a submitted action", async () => {
  const requests = [];
  const responses = [
    {type:"opaqueredirect", status:0},
    new Response("<!DOCTYPE html><p>Sign in</p>", {status:403, headers:{"Content-Type":"text/html"}}),
    new Response("<!DOCTYPE html><p>Timed out</p>", {status:524, headers:{"Content-Type":"text/html"}}),
    new Response("<!DOCTYPE html><p>Wrong page</p>", {headers:{"Content-Type":"text/html"}}),
    new Response("<!DOCTYPE html><p>Wrong body</p>", {headers:{"Content-Type":"application/json"}}),
    Response.json({error:"Confirm your question first."}, {status:400}),
  ];
  const ui = createUiContext({researchDialog:{open:false}, fetch:async (path, options) => {
    requests.push([path, options.method, options.redirect]);
    return responses.shift();
  }});
  vm.runInContext(apiCode, ui);
  const endpoint = "/api/research-projects/project/know/start";
  for (const message of [/sign in again/, /verify your access/, /took too long/, /unexpected response/,
    /unexpected response/, /Confirm your question first/]) {
    await assert.rejects(ui.api(endpoint, {}), message);
  }
  assert.deepEqual(requests, Array.from({length:6}, () => [endpoint, "POST", "manual"]));
});

test("background jobs recover from a network failure and an HTML error using status reads only", async () => {
  const status = {textContent:""};
  const requests = [], delays = [];
  const responses = [
    Response.json({background_job:{id:"abc", label:"Screening", status:"running"}}),
    null,
    new Response("<!DOCTYPE html><p>Bad Gateway</p>", {status:502, headers:{"Content-Type":"text/html"}}),
    Response.json({status:"done", result:"Saved"}),
  ];
  const ui = createUiContext({
    researchDialog:{open:false},
    document:{querySelector:() => status},
    setTimeout:(resolve, delay) => { delays.push(delay); resolve(); },
    fetch:async (path, options) => {
      requests.push([path, options.method || "GET", status.textContent]);
      const response = responses.shift();
      if (!response) throw new TypeError("Failed to fetch");
      return response;
    },
  });
  vm.runInContext(apiCode, ui);
  assert.equal(await ui.api("/api/start", {}), "Saved");
  assert.deepEqual(requests, [
    ["/api/start", "POST", ""],
    ["/api/jobs/abc", "GET", "Screening"],
    ["/api/jobs/abc", "GET", "Screening · Reconnecting…"],
    ["/api/jobs/abc", "GET", "Screening · Reconnecting…"],
  ]);
  assert.deepEqual(delays, [450, 900, 1800]);
  assert.equal(status.textContent, "");
});
