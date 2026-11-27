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
