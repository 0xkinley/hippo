const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const {assertNeutral} = require("./browser/ai_identity.cjs");

function scanUI(folder) {
  for (const entry of fs.readdirSync(folder, {withFileTypes:true})) {
    const source = path.join(folder, entry.name);
    if (entry.isDirectory() && entry.name !== "vendor") scanUI(source);
    if (entry.isFile() && /\.(html|js|css)$/.test(entry.name)) {
      assertNeutral(fs.readFileSync(source, "utf8"), path.relative(__dirname, source));
    }
  }
}

test("application UI strings, including tooltips and static pages, contain no AI tool names", () => {
  for (const folder of ["evolab/ui", "design"]) {
    scanUI(path.join(__dirname, "..", folder));
  }
  for (const tool of ["GPT-4.1", "claude-example", "Gemini", "Llama", "OpenAI", "Azure", "Bedrock", "Ollama"]) {
    assert.throws(() => assertNeutral('<button title="' + tool + '">Review</button>', "Tooltip"), /contains an AI identity/);
  }
});
