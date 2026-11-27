// Drive the real feed and receipt drawer over Chrome's DevTools pipe.
const assert = require("node:assert/strict");
const {assertNeutral, assertPublicPage} = require("./ai_identity.cjs");
const {spawn} = require("node:child_process");
const {writeFileSync} = require("node:fs");
const {join} = require("node:path");
const {setTimeout: delay} = require("node:timers/promises");

const [chrome, profile, origin, project, mode, evidence] = process.argv.slice(2);
const design = mode === "cardio" || mode === "clinical";
const analysis = mode.startsWith("analysis-");
const panel = mode.startsWith("panel-");
const claims = mode === "claims";
const browser = spawn(chrome, [
  "--headless", "--remote-debugging-pipe", "--no-first-run", "--disable-extensions",
  "--disable-default-apps", "--disable-background-networking", "--disable-component-update",
  "--no-default-browser-check", "--no-proxy-server",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
  "--user-data-dir=" + profile, "about:blank"
], {stdio: ["ignore", "ignore", "ignore", "pipe", "pipe"]});

let serial = 0;
let pending = Buffer.alloc(0);
let page;
const waiting = new Map();
const pageErrors = [];
const requests = [];

function send(method, params = {}, sessionId = page) {
  return new Promise((resolve, reject) => {
    const id = ++serial;
    waiting.set(id, {resolve, reject});
    browser.stdio[3].write(JSON.stringify({id, method, params, sessionId}) + "\0");
  });
}

browser.stdio[4].on("data", chunk => {
  pending = Buffer.concat([pending, chunk]);
  let end;
  while ((end = pending.indexOf(0)) !== -1) {
    const message = JSON.parse(pending.subarray(0, end));
    pending = pending.subarray(end + 1);
    if (message.id) {
      const task = waiting.get(message.id);
      waiting.delete(message.id);
      if (message.error) task.reject(new Error(message.error.message));
      else task.resolve(message.result);
    } else if (message.method === "Runtime.exceptionThrown") {
      const details = message.params.exceptionDetails;
      pageErrors.push(details.exception?.description || details.text);
    } else if (message.method === "Network.requestWillBeSent") {
      requests.push(message.params.request.url);
    }
  }
});
browser.on("exit", () => {
  for (const task of waiting.values()) task.reject(new Error("Chrome exited."));
});

async function evaluate(expression) {
  const result = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
  return result.result.value;
}

async function waitFor(expression) {
  const deadline = Date.now() + 40000;
  while (Date.now() < deadline) {
    if (await evaluate(expression)) {
      await assertPublicPage(evaluate);
      return;
    }
    await delay(75);
  }
  const panel = await evaluate("document.querySelector('[data-agent-panel]')?.innerText || document.title");
  throw new Error("Timeout waiting for " + expression + "\n" + panel.slice(0, 700));
}

async function checkLayout(theme, width, height) {
  await send("Emulation.setDeviceMetricsOverride", {width, height, deviceScaleFactor: 1, mobile: false});
  await evaluate(`applyTheme(${JSON.stringify(theme)}); document.querySelector('[data-agent-feed]').scrollIntoView({block:'start'})`);
  assert.ok(await evaluate("document.documentElement.scrollWidth <= innerWidth"), "Feed overflows the viewport.");
  await assertPublicPage(evaluate);
  if (evidence) {
    const clip = await evaluate(`(() => {
      const bounds = document.querySelector('[data-agent-panel]').getBoundingClientRect();
      return {x: Math.max(0, Math.floor(bounds.x + scrollX - 4)), y: Math.max(0, Math.floor(bounds.y + scrollY - 4)),
              width: Math.min(innerWidth, Math.ceil(bounds.width + 8)), height: Math.ceil(bounds.height + 8), scale: 1};
    })()`);
    const {data} = await send("Page.captureScreenshot", {format: "png", captureBeyondViewport: true, clip});
    const filename = analysis || panel || claims ? `${mode}-${width}.png` : design ? `design-${mode}-${width}.png` : `agents-${theme}-${width}.png`;
    writeFileSync(join(evidence, filename), Buffer.from(data, "base64"));
  }
}

async function checkReceipt(expectedRaw, expectedExcerpt) {
  const drawer = "document.querySelector('.agent-receipt-drawer[open]')";
  await waitFor(drawer + "?.querySelector('p')?.textContent.length > 0");
  const description = await evaluate(drawer + ".querySelector('p').textContent");
  assert.doesNotMatch(description, /\{\s*"|^\s*\[/);
  assert.equal(await evaluate(drawer + ".querySelector('[data-agent-nerd]').open"), false);
  assert.equal(await evaluate(drawer + ".querySelector('pre').textContent"), "");
  if (expectedExcerpt) assert.ok((await evaluate(drawer + ".innerText")).includes(expectedExcerpt));
  await evaluate(drawer + ".querySelector('[data-agent-nerd] summary').click()");
  await waitFor(drawer + ".querySelector('pre').textContent.includes(" + JSON.stringify(expectedRaw) + ")");
  await evaluate(drawer + ".close()");
}

async function main() {
  const {targetId} = await send("Target.createTarget", {url: "about:blank"});
  ({sessionId: page} = await send("Target.attachToTarget", {targetId, flatten: true}));
  await send("Runtime.enable");
  await send("Network.enable");
  await send("Page.enable");
  await send("Page.navigate", {url: origin + "/#research/" + project + (panel || claims ? "/write" : "/ask")});
  await waitFor("document.querySelector('.agent-question button')?.disabled === false");
  assert.equal(await evaluate("document.querySelectorAll('a[href=\"/cdn-cgi/access/logout\"]').length"), 0);
  const goals = {search: "Search the confirmed question and assess coverage.", cardio: "Review animal numbers and the available power evidence.",
                 clinical: "Conduct a pre-mortem on the chart-review protocol.", summary: "Summarise this project and suggest a next action."};
  const goal = goals[mode];
  if (claims) {
    await waitFor("!!document.querySelector('[data-write-section=discussion]')");
    await evaluate("document.querySelector('[data-write-section=discussion]').click()");
    await evaluate("document.querySelector('[data-write-review=check_claims]').click()");
  } else if (panel) {
    const control = "[data-write-review=review_panel]";
    await waitFor(`document.querySelector('${control}')?.disabled === false`);
    await evaluate(`document.querySelector('${control}').click()`);
  } else if (analysis) {
    const base = "/api/research-projects/" + project;
    const selected = await evaluate(`api(${JSON.stringify(base + (mode === "analysis-clinical" ? "/clinical" : "/analyse"))}).then(state => state.runs[0].id)`);
    await evaluate(`evoStageTrigger(${JSON.stringify(project)},"analyse","analysis_saved",${JSON.stringify(selected)})`);
  } else {
    await evaluate(`document.querySelector('.agent-question textarea').value = ${JSON.stringify(goal)};
                    document.querySelector('.agent-question').requestSubmit()`);
  }

  const completed = "!!document.querySelector('.agent-run > .kit-row [data-status=done]') && !!document.querySelector('.agent-child')";
  await waitFor(completed);
  await evaluate("document.querySelector('.agent-child').open = true");
  if (panel) {
    await waitFor("document.querySelectorAll('.agent-child').length === 3");
    await evaluate("document.querySelectorAll('.agent-child').forEach(child => { child.open = true; })");
    await waitFor("document.querySelector('[data-agent-feed]').innerText.includes('Manuscript review')");
    for (let i = 0; i < 3; i++) {
      await evaluate(`document.querySelectorAll('.agent-child')[${i}].querySelector('[data-agent-receipt]').click()`);
      await checkReceipt("passages");
    }
  }
  if (analysis) {
    await evaluate("document.querySelectorAll('.agent-child').forEach(child => { child.open = true; })");
    await waitFor("document.querySelector('[data-agent-feed]').innerText.includes('Interpretation of the saved analysis') && document.querySelector('[data-agent-feed]').innerText.includes('Audit verdict')");
  }
  if (design) {
    const label = mode === "cardio" ? "Statistician" : "Devil’s advocate";
    const headline = mode === "cardio" ? "184 mice" : "Admission lactate classification";
    await waitFor(`document.querySelector('.agent-child').innerText.includes(${JSON.stringify(label)}) && document.querySelector('.agent-child').innerText.includes(${JSON.stringify(headline)})`);
  }
  if (claims) {
    await waitFor("document.querySelector('[data-writing-reviews]')?.innerText.includes('Recovery was universal at discharge.') && !!document.querySelector('[data-write-dismiss]')");
    await evaluate("document.querySelector('[data-write-action=accept]').click()");
    await waitFor("document.querySelector('.write-page [role=alert]')?.textContent.includes('Edit or dismiss each flagged claim')");
    assert.equal(await evaluate("!!document.querySelector('.write-accepted')"), false);
    await evaluate("document.querySelector('[data-write-receipt=r1]').click()");
    await checkReceipt("Recovery was universal at discharge.", "Recovery was universal at discharge.");
    await evaluate("document.querySelector('[data-write-receipt=r2]').click()");
    await checkReceipt("No source documents universal recovery at discharge.", "No source documents universal recovery at discharge.");
  } else if (mode === "search") {
    await evaluate("[...document.querySelectorAll('.agent-child [data-agent-receipt]')].findLast(button => button.textContent === 'Combined search results').click()");
  } else if (!panel) {
    await evaluate(analysis ? "[...document.querySelectorAll('.agent-child [data-agent-receipt]')].find(b => b.textContent === 'Interpretation of results').click()" :
      "document.querySelector('.agent-child [data-agent-receipt]').click()");
  }
  if (!panel && !claims) {
    await checkReceipt(analysis ? "sentences" : design ? (mode === "cardio" ? "animal_total" : "outcome_window") :
      mode === "search" ? "pubmed" : "study_type");
  }
  await checkLayout("light", 1060, 900);
  await checkLayout("dark", 375, 820);
  await send("Page.reload");
  await waitFor(completed);
  if (claims) {
    const reason = "The researcher verified discharge outcomes in the follow-up report.";
    await evaluate("document.querySelector('[data-write-section=discussion]').click()");
    await waitFor("!!document.querySelector('[data-write-dismiss]')");
    await evaluate("document.querySelector('[data-write-dismiss]').click()");
    await waitFor("document.querySelector('.write-page [role=alert]')?.textContent.includes('Enter your reason')");
    await evaluate(`(() => {const button = document.querySelector('[data-write-dismiss]');
      button.closest('li').querySelector('textarea').value = ${JSON.stringify(reason)}; button.click(); })()`);
    await waitFor(`document.querySelector('[data-writing-reviews]')?.textContent.includes(${JSON.stringify("Dismissed · " + reason)})`);
    await evaluate("document.querySelector('[data-write-action=accept]').click()");
    await waitFor("document.querySelector('[data-write-section=discussion] [data-write-accepted]')?.textContent.trim() === 'Accepted' && document.querySelector('.write-accepted')?.textContent === 'Accepted'");
  }
  if (panel) {
    const reason = "The study protocol documents our rationale for this choice.";
    await waitFor("document.querySelectorAll('[data-write-response=rebutted]').length === 5");
    await evaluate(`(() => {const button = document.querySelector('[data-write-response=rebutted]');
      button.closest('li').querySelector('textarea').value = ${JSON.stringify(reason)}; button.click(); })()`);
    await waitFor(`document.querySelector('[data-writing-reviews]')?.innerText.includes(${JSON.stringify(reason)})`);
    const report = await evaluate(`fetch(document.querySelector('[data-writing-reviews] a[download]').href).then(r => r.text())`);
    assertNeutral(report, "Downloaded review checklist");
    assert.ok(report.includes("Author response · rebutted") && report.includes(reason));
    assert.ok(report.includes("Author response · pending") && report.includes("Evidence · "));
  }
  if (mode === "search") {
    await evaluate("document.querySelector('.agent-child').open = true; document.querySelector('[data-agent-action=screen-search]').click()");
    await waitFor("document.querySelector('[data-agent-action=screen-search]')?.textContent.includes('Records sent')");
  }
  assert.deepEqual(pageErrors, []);
  assert.ok(requests.every(url => url.startsWith(origin + "/") || url.startsWith("data:") || url.startsWith("about:")));
  console.log("Nested Hippo feed, receipt, reload and both screen sizes passed. Captured requests:", requests.length);
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
}).finally(() => browser.kill());
