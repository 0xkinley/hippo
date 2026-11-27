const assert = require("node:assert/strict");

const identity = /gpt-|claude-|gemini|llama|openai|azure|bedrock|ollama/i;

function assertNeutral(text, surface) {
  const match = String(text).match(identity);
  assert.ok(!match, surface + " contains an AI identity: " + match?.[0]);
}

// Runs in the browser. Include collapsed receipts, tooltips, accessible names
// and current form values, which innerText alone would miss.
function researcherPage(pattern) {
  const root = document.documentElement.cloneNode(true);
  root.querySelectorAll("script,style").forEach(el => el.remove());
  const exceptions = [];
  if (location.pathname === "/privacy") {
    const notice = root.querySelector("p#ai-provider-notice");
    const legal = /^(?:AI assistance is currently off or unavailable\.|This installation is configured to use (?:OpenAI|Azure OpenAI|Ollama on the developer machine) for AI features\.)$/;
    if (!notice || !legal.test(notice.textContent)) throw Error("Expected one provider sentence in the privacy notice");
    notice.remove();
  }
  if (/^#research\/[^/]+\/write(?:\/|$)/.test(location.hash)) exceptions.push("[data-ai-disclosure-details]");
  if (/^#privacy(?:\/|$)/.test(location.hash)) exceptions.push("[data-owner-ai-usage]");
  const exempt = exceptions.join(",");
  if (exempt) root.querySelectorAll(exempt).forEach(el => el.remove());
  const values = [...document.querySelectorAll("input,select,textarea")]
    .filter(el => !exempt || !el.closest(exempt)).map(el => el.value);
  // Report only the offending identity to a failing test, even for local file inputs.
  return {route: location.pathname + location.hash, match: [root.outerHTML, ...values].join("\n").match(pattern)?.[0]};
}

async function assertNeutralPage(evaluate) {
  const result = await evaluate("(" + researcherPage.toString() + ")(" + identity.toString() + ")");
  assert.ok(!result.match, result.route + " contains an AI identity: " + result.match);
}

module.exports = {assertNeutral, assertNeutralPage};

// Inspect labels and current values, including closed disclosures. DOM plumbing
// and submitted option IDs are private implementation details.
const metering = /\$|(?<![a-z0-9])(?:USD|tokens?|budgets?|costs?|run[ _-]limits?)(?![a-z0-9])/i;
const oldBrand = /evolab|\bEvo\b/i;

function researcherStrings({brand, usage}) {
  const root = document.documentElement.cloneNode(true);
  root.querySelectorAll('script,style,noscript').forEach(el => el.remove());
  const strings = () => {
    const values = [];
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) values.push(walker.currentNode.data);
    for (const el of root.querySelectorAll('*')) {
      for (const attr of ['aria-label','aria-description','title','alt','placeholder','download']) {
        if (el.hasAttribute(attr)) values.push(el.getAttribute(attr));
      }
      if (el.matches('input:not([type]),input:is([type=text],[type=search],[type=email],[type=url],[type=button],[type=submit]),textarea')) values.push(el.value);
    }
    return values;
  };
  const errors = [];
  function check(pattern) {
    const expression = new RegExp(pattern, 'i');
    for (const value of strings()) if (expression.test(value)) errors.push(value.trim().slice(0, 130));
  }
  check(brand);
  if (location.hash === '#privacy') root.querySelectorAll('[data-owner-ai-usage]').forEach(el => el.remove());
  check(usage);
  return errors;
}

async function assertPublicPage(evaluate) {
  await assertNeutralPage(evaluate);
  const args = {brand:oldBrand.source, usage:metering.source};
  const found = await evaluate('(' + researcherStrings.toString() + ')(' + JSON.stringify(args) + ')');
  assert.deepEqual(found, [], 'Researcher-visible wording: ' + found.join(' | '));
}

module.exports.assertPublicPage = assertPublicPage;
module.exports.metering = metering;
module.exports.oldBrand = oldBrand;
