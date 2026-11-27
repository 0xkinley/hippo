// Chrome DevTools pipe, including a paused-on-start network recorder for every dedicated worker.
const assert = require("node:assert/strict");
const {assertNeutral, assertNeutralPage} = require("./ai_identity.cjs");
const {spawn} = require("node:child_process");
const fs = require("node:fs");
const debug = process.env.CLINICAL_CDP_DEBUG === "1";
const path = require("node:path");
const {setTimeout: delay} = require("node:timers/promises");
const [fixtureDir, origin, chrome, evidence] = process.argv.slice(2);
const input = JSON.parse(fs.readFileSync(path.join(fixtureDir, "study.json")));
const browser = spawn(chrome, ["--headless", "--remote-debugging-pipe", "--ignore-certificate-errors",
  "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-background-networking",
  "--disable-component-update", "--disable-sync", "--no-proxy-server",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
  "--user-data-dir=" + path.join(fixtureDir, "profile"), "about:blank"],
  {stdio:["ignore","ignore","ignore","pipe","pipe"]});
const pending = new Map(), network = [], workers = new Set(), errors = [], timings = {};
let serial = 0, buffer = Buffer.alloc(0), page, dialogHandler;
function call(method, params = {}, sessionId) {
  return new Promise((resolve, reject) => {
    const id = ++serial;
    pending.set(id, {resolve, reject});
    browser.stdio[3].write(JSON.stringify({id,method,params,sessionId}) + "\0");
  });
}
browser.on("exit", () => { for (const {reject} of pending.values()) reject(new Error("Chrome closed")); });
browser.stdio[4].on("data", data => {
  buffer = Buffer.concat([buffer, data]);
  let pos;
  while ((pos = buffer.indexOf(0)) !== -1) {
    const msg = JSON.parse(buffer.subarray(0, pos).toString());
    buffer = buffer.subarray(pos + 1);
    if (dialogHandler) dialogHandler(msg);
    if (msg.id) {
      const task = pending.get(msg.id); pending.delete(msg.id);
      if (msg.error) task.reject(new Error(msg.error.message)); else task.resolve(msg.result);
    } else if (msg.method === "Network.requestWillBeSent") {
      const {request, type} = msg.params;
      network.push({session:msg.sessionId, url:request.url, body:request.postData || "", method:request.method,
        hasBody:!!request.hasPostData, type});
    } else if (msg.method === "Target.attachedToTarget" && msg.params.targetInfo.type === "worker") {
      const session = msg.params.sessionId;
      workers.add(session);
      const diagnostics = debug ? call("Debugger.enable",{},session).then(() => call("Debugger.setBreakpointByUrl",{
        urlRegex:"/clinical-worker\\.js$",lineNumber:fs.readFileSync(path.join(__dirname,"../../evolab/ui/clinical-worker.js"),"utf8")
          .split("\n").findIndex(line=>line.includes("const fatal ="))},session)) : Promise.resolve();
      Promise.all([diagnostics,call("Network.enable", {maxPostDataSize:4194304}, session), call("Runtime.enable", {}, session),
        call("Log.enable", {}, session)]).then(() => call("Runtime.runIfWaitingForDebugger", {}, session)).catch(e => errors.push(e.message));
    } else if (debug && msg.method === "Debugger.paused") {
      call("Debugger.evaluateOnCallFrame",{callFrameId:msg.params.callFrames[0].callFrameId,
        expression:"String(error?.message).slice(0,1500)",returnByValue:true},msg.sessionId)
        .then(r=>console.error("Synthetic fixture worker diagnostic:",r.result.value))
        .finally(()=>call("Debugger.resume",{},msg.sessionId));
    } else if (msg.method === "Runtime.exceptionThrown") {
      errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
    } else if (msg.method === "Log.entryAdded" && msg.params.entry.level === "error") {
      if (!msg.params.entry.url?.endsWith("/favicon.ico")) errors.push(msg.params.entry.text);
    }
  }
});
async function evaluate(expression) {
  const result = await call("Runtime.evaluate", {expression, awaitPromise:true, returnByValue:true}, page);
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}
async function wait(expression, ms=30000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const failure=await evaluate("document.querySelector('[data-chart-status]')?.textContent || ''");
    if (/could not start|could not be processed|could not prepare|does not match the locked aggregate schema/.test(failure)) throw Error(failure+" "+errors.slice(-2));
    const found = await evaluate(expression);
    if (found) {
      await assertNeutralPage(evaluate);
      return found;
    }
    await delay(70);
  }
  throw new Error("Timed out waiting for " + expression + " (" +
    await evaluate("document.querySelector('[data-chart-status]')?.textContent || document.title") + "). " + errors.slice(-3));
}
const click = selector => evaluate("document.querySelector(" + JSON.stringify(selector) + ").click()");
async function api(suffix, body) {
  const options = body === undefined ? {} : {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)};
  return evaluate("(async()=>{const r=await fetch(" + JSON.stringify(suffix) + "," + JSON.stringify(options) +
    "); if(!r.ok) throw Error(r.status+' '+await r.text()); return r.json()})()");
}
async function fileReview(filename) {
  const {root} = await call("DOM.getDocument", {}, page);
  const {nodeId} = await call("DOM.querySelector", {nodeId:root.nodeId, selector:"[data-chart-input=file] input[type=file]"}, page);
  await call("DOM.setFileInputFiles", {nodeId, files:[path.join(fixtureDir,filename)]}, page);
  await click("[data-chart-input=file] button");
}
async function runRows() {
  const form = "[data-chart-run]";
  await wait("document.querySelector('[data-chart-run] button[type=submit]')");
  await evaluate("document.querySelector('[data-chart-run] input[name=acknowledge]')?.click()");
  await click(form + " button[type=submit]");
  await wait("!!document.querySelector('[data-chart-save]')",60000);
}
async function ready() { await wait("document.querySelector('[data-chart-status]')?.textContent.includes('ready in this tab')",90000); }
async function forget() {
  const previous = await evaluate("window.workerStops");
  await click("[data-chart-forget]");
  assert.ok(await evaluate("window.workerStops") > previous);
  assert.equal(await evaluate("!!document.querySelector('[data-chart-exact]')"),false);
}
async function savedAnalysisReview(base, saved, scenario) {
  const target = JSON.stringify(saved.id);
  const run = await wait("(async()=>{const s=await (await fetch(" + JSON.stringify(base + "/agents") +
    ")).json();return s.runs.find(r=>r.analysis_id===" + target + " && r.status!=='running')})()", 35000);
  assert.equal(run.status, "done", JSON.stringify([run.reason, run.children.map(c=>[c.name,c.status,c.reason])]));
  const children = Object.fromEntries(run.children.map(c=>[c.name, c]));
  assert.deepEqual(Object.keys(children).sort(), ["analysis_auditor","interpreter"]);
  const category = scenario === "lab" ? "lab_aggregate" : "patient_aggregate";
  for (const child of run.children) {
    assert.equal(child.status, "done", child.reason);
    assert.ok(child.receipts.length && child.receipts.every(r=>r.data_class === category));
    assert.ok(run.output.findings.some(f=>f.agent===child.name));
  }
  assert.deepEqual(children.interpreter.receipts.map(r=>r.tool).sort(), ["compare_result_literature","read_result_context"]);
  const audit = children.analysis_auditor;
  const methods = audit.receipts.filter(r=>r.tool==="alternative_analysis").map(r=>r.value.method);
  if (scenario === "protected" || scenario === "practice") {
    assert.deepEqual(methods, []);
    assert.equal(audit.output.verdict, "insufficient");
    assert.ok(audit.output.findings.some(f=>f.text.includes("insufficient for a compatible sensitivity")));
  } else {
    assert.deepEqual(methods, [scenario === "lab" ? "robust_covariance" : "exact_table"]);
  }
  assert.ok(network.some(r=>r.method==="POST" && r.url.endsWith("/agents/start") &&
    r.body===JSON.stringify({page:"analyse",trigger:"analysis_saved",analysis_id:saved.id})));
  return run;
}
async function protectedOutcome(base, revision) {
  await fileReview("protected-outcome.csv");
  await wait("!!document.querySelector('[data-chart-run]') && !document.querySelector('[data-chart-save]')");
  await runRows();
  const run = await evaluate("workerRuns.at(-1)");
  const {risk_ratio, odds_ratio, test} = run.exact.comparison;
  assert.equal(run.exact.incidence.exposed.events, 3);
  assert.equal(run.exact.incidence.comparison.events, 12);
  assert.equal(risk_ratio.estimate, 0.25);
  assert.ok(Math.abs(risk_ratio.interval[0] - 0.07840836259403101) < 1e-9);
  assert.ok(Math.abs(risk_ratio.interval[1] - 0.7971088533451651) < 1e-9);
  assert.ok(await evaluate("document.querySelector('[data-chart-exact]').textContent.includes('0.25')"));

  const privateTokens = [...risk_ratio.interval, odds_ratio.estimate, ...odds_ratio.interval, test.p]
    .map(value => String(value).slice(0, 11));
  await click("[data-chart-save]");
  await wait("document.querySelector('[data-chart-results] h2')?.textContent==='Saved results'");
  const post = network.filter(r => r.method === "POST" && r.url.endsWith("/clinical/results")).at(-1);
  const {package: sent} = JSON.parse(post.body);
  assert.deepEqual(sent, run.package, "Save must send precisely the reviewed package");
  const agg = sent.aggregates;
  assert.equal(agg.risk_ratio, null);
  assert.equal(agg.odds_ratio, null);
  // The release omits the pooled event total. This band admits ten different tables.
  assert.deepEqual(agg.test, {direction:"lower", p_band:"p<0.05"});
  assert.equal(agg.counts["adjusted/events"], "not reported");
  const coarse = stat => assert.deepEqual(Object.keys(stat).sort(), ["direction", "p_band"]);
  coarse(agg.adjusted);
  for (const groups of Object.values(agg.paired)) Object.values(groups).forEach(coarse);
  assert.ok(!Object.hasOwn(sent.figures, "effects") && !Object.hasOwn(sent.figures, "survival"));

  const saved = (await api(base+"/clinical")).runs.find(item=>item.dataset_fingerprint === sent.dataset_fingerprint);
  assert.ok(saved, "The protected dataset was saved");
  const review = await savedAnalysisReview(base, saved, "protected");
  assert.ok(review.children.find(c=>c.name==="interpreter").output.findings.some(f=>f.text.includes("Exact estimates are protected")));
  const fetched = await api(base+"/clinical/result/"+saved.id);
  assert.equal(fetched.comparison.test.protected, true);
  assert.equal(fetched.comparison.risk_ratio, null);
  for (const curve of Object.values(fetched.survival.groups)) {
    assert.equal(curve.protected, true);
    assert.ok(curve.points.every(point=>point.event_free === null));
  }
  const draft = (await api(base+"/write/generate", {run_id:saved.id, revision, new_draft:true})).draft;
  const results = draft.sections.find(section=>section.id === "results");
  assert.match(JSON.stringify(results), /AUTHOR TO COMPLETE IN LOCAL COPY/);
  const exported = await evaluate("(async()=>{const r=await fetch(" +
    JSON.stringify(base+"/write/export/md?revision="+draft.revision+"&acknowledge_originality=1") +
    ");if(!r.ok)throw Error(r.status);return await r.text()})()");
  assert.match(exported, /AUTHOR TO COMPLETE IN LOCAL COPY/);
  assertNeutral(exported, "Exported clinical manuscript");
  for (const text of [post.body, JSON.stringify(fetched), JSON.stringify(review), JSON.stringify(draft), exported]) {
    assert.ok(privateTokens.every(token=>!text.includes(token)), "Protected numerical effect left the tab");
  }
  return privateTokens;
}

async function labAccountJourney() {
  const lab = JSON.parse(fs.readFileSync(path.join(fixtureDir, "lab.json")));
  await call("Network.setCookie", {name:"ClinicalFixture", value:fs.readFileSync(path.join(fixtureDir, "lab.cookie"), "utf8"),
    url:origin, secure:true, httpOnly:true, sameSite:"Strict"}, page);
  // A new document discards the first researcher's in-memory UI state.
  await call("Page.navigate", {url:origin + "/#research/" + lab.id + "/analyse"}, page);
  await wait("!!document.querySelector('[data-lab-action=consent]')");
  assert.equal(await evaluate("!!document.querySelector('[data-lab-files]')"), false);
  await click("[data-lab-action=consent]");
  await wait("!!document.querySelector('[data-lab-files]')");
  const select = async (selector, value) => {
    await evaluate("((el) => {el.value=" + JSON.stringify(value) + ";el.dispatchEvent(new Event('change',{bubbles:true}));})" +
      "(document.querySelector(" + JSON.stringify(selector) + "))");
  };
  await select("[data-lab-data-kind]", "real");
  const {root} = await call("DOM.getDocument", {}, page);
  const {nodeId} = await call("DOM.querySelector", {nodeId:root.nodeId, selector:"[data-lab-files]"}, page);
  await call("DOM.setFileInputFiles", {nodeId, files:[path.join(fixtureDir, lab.filename)]}, page);
  await wait("!!document.querySelector('[data-lab-kind]')");
  await select("[data-lab-kind]", "continuous");
  await click("[data-lab-action=inspect]");
  await wait("!!document.querySelector('[data-lab-reviewed]')");
  await evaluate("document.querySelectorAll('[data-lab-warning]').forEach(box=>box.click())");
  await click("[data-lab-action=confirm]");
  await wait("!!document.querySelector('[data-lab-action=run]')");
  await click("[data-lab-action=run]");
  await wait("!!document.querySelector('[data-lab-action=result]')");
  const base = "/api/research-projects/" + lab.id;
  const analysis = await api(base + "/analyse");
  assert.equal(analysis.lab_consent_required, false);
  assert.ok(analysis.lab_consent_at);
  await savedAnalysisReview(base, analysis.runs[0], "lab");
  const draft = (await api(base + "/write/generate", {run_id:analysis.runs[0].id})).draft;
  assert.ok(draft.id);
  for (const [stage, selector] of [["simulate", "#m2-sim-stage"], ["write", "[data-write-section]"]]) {
    await evaluate("location.hash=" + JSON.stringify("#research/" + lab.id + "/" + stage));
    await wait("!!document.querySelector(" + JSON.stringify(selector) + ")");
  }
  await evaluate("location.hash=" + JSON.stringify("#data-flow/" + lab.id));
  await wait("document.querySelectorAll('.data-steps').length === 8 && !!document.querySelector('[data-ai-log]')");
  await click("[data-ai-log] summary");
  await wait("!!document.querySelector('[data-ai-log] li')");
  if (evidence) {
    const {cssContentSize} = await call("Page.getLayoutMetrics", {}, page);
    const {data} = await call("Page.captureScreenshot", {format:"png", captureBeyondViewport:true,
      clip:{x:0, y:0, width:cssContentSize.width, height:cssContentSize.height, scale:1}}, page);
    fs.writeFileSync(path.join(evidence, "data-flow.png"), Buffer.from(data,"base64"));
  }
  await evaluate("location.hash='privacy'");
  await wait("!!document.querySelector('[data-account-export]')");
  // Accept the browser confirmation as the investigator in this fixture.
  const acceptDialog = msg => {
    if (msg.method === "Page.javascriptDialogOpening") call("Page.handleJavaScriptDialog", {accept:true}, page);
  };
  dialogHandler = acceptDialog;
  try { await click("[data-account-export]"); } finally { dialogHandler = null; }
  for (let i=0; i<200 && !fs.existsSync(path.join(fixtureDir, "hippo-account.zip")); i++) await delay(50);
  assert.ok(fs.existsSync(path.join(fixtureDir, "hippo-account.zip")), "Account export missing");
  await evaluate("(()=>{const form=document.querySelector('[data-privacy-delete=all]');form.elements.confirm.value='DELETE ALL';form.requestSubmit()})()");
  await wait("location.pathname === '/cdn-cgi/access/logout'");
}

async function snapshot() {
  for (const [width, height] of [[375,812],[1280,900]]) {
    await call("Emulation.setDeviceMetricsOverride", {width,height,deviceScaleFactor:1,mobile:false},page);
    for (const theme of ["light","dark"]) {
      await evaluate("document.querySelector('#theme-choice').value=" + JSON.stringify(theme) +
        ";document.querySelector('#theme-choice').dispatchEvent(new Event('change'));document.querySelector('[data-chart-results]').scrollIntoView()");
      await delay(70);
      assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), "Unexpected page overflow at " + width);
      if (evidence) {
        const {data} = await call("Page.captureScreenshot",{format:"png"},page);
        fs.writeFileSync(path.join(evidence, "clinical-"+width+"-"+theme+".png"),Buffer.from(data,"base64"));
      }
    }
  }
}
async function main() {
  const {targetInfos} = await call("Target.getTargets");
  ({sessionId:page} = await call("Target.attachToTarget", {targetId:targetInfos.find(t => t.type === "page").targetId, flatten:true}));
  await Promise.all([call("Page.enable",{},page),call("Runtime.enable",{},page),call("Log.enable",{},page),
    call("Network.enable",{maxPostDataSize:4194304},page),
    call("Target.setAutoAttach",{autoAttach:true,waitForDebuggerOnStart:true,flatten:true},page)]);
  await call("Page.addScriptToEvaluateOnNewDocument",{source:`
    window.workerStops=0;window.workerRuns=[];window.workMs={};
    window.Worker=class extends Worker {
      constructor(...args){super(...args);const outstanding=new Map();
        const send=this.postMessage.bind(this);
        this.postMessage=(msg,...args)=>{outstanding.set(msg.id,[msg.action,performance.now()]);send(msg,...args)};
        this.addEventListener("message",({data})=>{const [action,start]=outstanding.get(data.id);
          window.workMs[action]=performance.now()-start;if(action==="run" && data.result)window.workerRuns.push(data.result);});}
      terminate(){window.workerStops++;return super.terminate();}
    };`},page);
  await call("Network.setCookie",{name:"ClinicalFixture",value:fs.readFileSync(path.join(fixtureDir,"test.cookie"),"utf8"),
    url:origin,secure:true,httpOnly:true,sameSite:"Strict"},page);
  await call("Browser.setDownloadBehavior",{behavior:"allow",downloadPath:fixtureDir});
  await call("Page.navigate",{url:origin},page);
  await wait("document.readyState==='complete' && typeof lcHref==='function'");
  for (const region of ["header", "footer"]) {
    const selector = region + ' a[href="/cdn-cgi/access/logout"]';
    assert.equal(await evaluate("document.querySelector(" + JSON.stringify(selector) + ")?.textContent"), "Sign out");
    await click(selector);
    await wait("location.pathname === '/cdn-cgi/access/logout' && document.body.textContent.includes('Fixture signed out.')");
    await call("Page.navigate", {url:origin}, page);
    await wait("document.readyState==='complete' && typeof lcHref==='function'");
  }
  assert.equal(workers.size,0);
  const root="/api/research-projects";
  const project=await api(root,{study_type:"clinical_retrospective",question:"Is an admission marker associated with transfer?"});
  const base=root+"/"+project.id;
  const draft = await api(base+"/ask/draft",{});
  if(draft.background_job) await wait("(async()=>{const j=await fetch("+JSON.stringify("/api/jobs/"+draft.background_job.id)+
    ");return (await j.json()).status==='done'})()");
  await api(base+"/ask/confirm",{fields:input.fields,query:"admission marker"});
  await api(base+"/know/start",{});
  await wait("(async()=>{const r=await fetch("+JSON.stringify(base+"/know")+");const s=await r.json();return s.job?.status==='done'||s.status==='done';})()",35000);
  const design=await api(base+"/design");
  const protocol={revision:design.revision,review_id:design.review_id,question_fingerprint:design.question_fingerprint,
    protocol:input.protocol,collection_fields:input.collection_fields,time_to_event:true,analysis_plan:{adjust:true,adjust_age:true}};
  const savedProtocol=await api(base+"/design/save",protocol);
  const run=await api(base+"/agents/start",{page:"design",trigger:"before_lock"});
  await wait("(async()=>{const r=await fetch("+JSON.stringify(base+"/agents")+");const s=await r.json();"+
    "return s.runs.some(run=>run.id==="+JSON.stringify(run.id)+" && run.status!=='running');})()",35000);
  const feed=await api(base+"/agents");
  const completed=feed.runs.find(item=>item.id===run.id);
  assert.equal(completed.status,"done",completed.reason);
  let gate=await api(base+"/design/lock-review");
  for(const issue of gate.issues.filter(i=>!i.decision)){
    gate=await api(base+"/design/lock-review",{run_id:issue.run_id,code:issue.code,decision:"dismissed",
      reason:"The researcher recorded the limitation for this synthetic workflow exercise."});
  }
  assert.equal(gate.state,"ready");
  await api(base+"/design/lock",{...protocol,revision:savedProtocol.revision});
  await api(base+"/clinical/rates");
  assert.ok(await evaluate("(async()=> (await fetch("+JSON.stringify(base+"/clinical/template/chart-pull")+")).ok)()"));
  const state=await api(base+"/clinical");
  await evaluate("location.hash="+JSON.stringify("#research/"+project.id+"/analyse"));
  await ready(); timings.cold = await evaluate("workMs.init/1000");
  await evaluate("const k=document.querySelector('[data-chart-kind]');k.value='real';k.dispatchEvent(new Event('change'))");
  assert.ok(await evaluate("document.querySelector('[data-chart-input=file] input[type=file]').matches(':disabled')"));
  await click("[data-chart-attest]");
  await fileReview("canaries.csv");
  await wait("!!document.querySelector('[data-chart-fix][data-field=age]')");
  await evaluate("const f=document.querySelector('[data-chart-fix][data-field=age]');f.elements.value.value='45';f.requestSubmit()");
  await wait("!document.querySelector('[data-chart-fix][data-field=age]') && !!document.querySelector('[data-chart-run]')");
  await runRows();
  timings.n200=await evaluate("workMs.run/1000");
  const result=await evaluate("workerRuns.at(-1)");
  await click("[data-chart-save]");
  await wait("document.querySelector('[data-chart-results] h2')?.textContent==='Saved results'");
  await snapshot();
  await click("[data-chart-export]");
  const ownFile = path.join(fixtureDir,"de-identified-records.csv");
  for (let i=0;i<100 && !fs.existsSync(ownFile);i++) await delay(50);
  assert.ok(fs.existsSync(ownFile), "Browser did not produce the de-identified CSV");
  assert.ok(!/CANARY-|2022-02-17/.test(fs.readFileSync(ownFile,"utf8")), "Identifier or calendar date in local export");
  await fileReview(path.basename(ownFile));
  await wait("!!document.querySelector('[data-chart-run]') && !document.querySelector('[data-chart-save]')");
  await runRows();
  assert.ok(await evaluate("document.querySelector('[data-chart-results]').textContent.includes('Same dataset as your saved analysis')"));
  const saved=(await api(base+"/clinical")).runs[0];
  await savedAnalysisReview(base, saved, "observed");
  const write=(await api(base+"/write/generate",{run_id:saved.id})).draft;
  assert.ok(await evaluate("(async()=>{const r=await fetch("+JSON.stringify(base+"/write/export/zip?revision="+write.revision+"&acknowledge_originality=1")+
    ");return r.ok && (await r.arrayBuffer()).byteLength>500;})()"));
  const privateEffectTokens = await protectedOutcome(base, write.revision);
  await forget();await click("[data-chart-restart]");await ready();timings.warm=await evaluate("workMs.init/1000");
  await click("[data-chart-demo]");await wait("!!document.querySelector('[data-chart-run]')");await runRows();
  assert.equal(await evaluate("workerRuns.at(-1).package.data_kind"),"synthetic");
  assert.ok(await evaluate("document.querySelector('[data-chart-results]').textContent.includes('This file differs')"));
  await click("[data-chart-save]");await wait("document.querySelector('[data-chart-results] h2')?.textContent==='Saved results'");
  await savedAnalysisReview(base, (await api(base+"/clinical")).runs[0], "practice");
  await fileReview("large.csv");await wait("!!document.querySelector('[data-chart-run]')");
  await runRows();timings.n20000=await evaluate("workMs.run/1000");
  await forget();
  const storage=await evaluate("(async()=>[...Object.entries(localStorage),...Object.entries(sessionStorage),...await indexedDB.databases(),...await caches.keys()])()");
  assert.ok(!/CANARY-|61\.23457/.test(JSON.stringify(storage)));
  assert.equal((await evaluate("indexedDB.databases()")).length,0);
  assert.equal((await evaluate("caches.keys()")).length,0);
  assert.ok(workers.size>=2 && network.some(r=>workers.has(r.session) && r.url.includes(".wasm")), "Worker traffic missing from CDP");
  for (const [stage, selector] of [["ask", "#lc-ask"], ["know", "#lc-sources-heading"], ["design", "#clinical-design-stage"]]) {
    await evaluate("location.hash=" + JSON.stringify("#research/" + project.id + "/" + stage));
    await wait("!!document.querySelector(" + JSON.stringify(selector) + ")");
  }
  for (const path of ["/privacy", "/terms"]) {
    await call("Page.navigate", {url:origin + path}, page);
    await wait("location.pathname === " + JSON.stringify(path) + " && !!document.querySelector('.policy-page h1')");
  }
  await labAccountJourney();
  for (const r of network) {
    if (r.url.startsWith("blob:") || r.url.startsWith("data:")) continue;
    assert.equal(new URL(r.url).origin,origin);
    if (r.method !== "GET") {assert.ok(new URL(r.url).pathname.startsWith("/api/"));assert.ok(r.body);}
    assert.ok(!/CANARY-|61\.23457|2022-02-17|\.\d{3}23457/.test(r.body + r.url), "Private fixture data in browser request");
  }
  assert.ok(network.some(r=>r.url.endsWith("/clinical/results") && r.body.includes('"package"')));
  assert.deepEqual(errors.filter(s=>!s.includes("favicon.ico")),[]);
  fs.writeFileSync(path.join(fixtureDir,"observations.json"),JSON.stringify({state,result,timings,privateEffectTokens,
    requests:network.filter(r=>r.url.startsWith(origin)).map(r=>({method:r.method,path:new URL(r.url).pathname,bytes:Buffer.byteLength(r.body)}))}));
}
main().catch(error=>{console.error(error);process.exitCode=1;}).finally(()=>browser.kill());
