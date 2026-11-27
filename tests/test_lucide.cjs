const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const {createUiContext} = require('./ui-context.cjs');

const ui = path.join(__dirname, '../evolab/ui');
const vendor = path.join(ui, 'vendor/lucide');
const sources = fs.readdirSync(ui).filter(file => /\.(?:js|html|css)$/.test(file))
  .map(file => [file, fs.readFileSync(path.join(ui, file), 'utf8')]);

test('the sprite contains exactly the referenced Lucide symbols and matches the vendored checksums', () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(vendor, 'manifest.json'), 'utf8'));
  assert.deepEqual(Object.keys(manifest.files).sort(), ['LICENSE', 'lucide.svg']);
  for (const [file, digest] of Object.entries(manifest.files)) {
    assert.equal(createHash('sha256').update(fs.readFileSync(path.join(vendor, file))).digest('hex'), digest, file);
  }
  const sprite = fs.readFileSync(path.join(vendor, 'lucide.svg'), 'utf8');
  assert.ok(sprite.includes('@license lucide-static v' + manifest.version));
  const referenced = new Set();
  for (const [, source] of sources) {
    for (const match of source.matchAll(/(?:\buiIcon\(\s*|\bdata-ui-icon=)["']([a-z][a-z0-9-]*)["']/g)) {
      referenced.add(match[1]);
    }
  }
  assert.deepEqual(Array.from(sprite.matchAll(/<symbol id="([^"]+)">/g), m => m[1]), [...referenced].sort());
});

test('static controls and dynamic renderers use accessible, consistently sized local SVGs', () => {
  const index = sources.find(([file]) => file === 'index.html')[1];
  const scripts = [...index.matchAll(/<script src="([^"]+)" defer>/g)].map(m => m[1]);
  assert.equal(scripts[0], '/icons.js');
  const markers = [{dataset:{uiIcon:'x'}}, {dataset:{uiIcon:'folder', iconSize:'24'}}];
  const context = createUiContext({document:{querySelectorAll(selector) {
    assert.equal(selector, '[data-ui-icon]');
    return markers;
  }}});
  for (const size of [16, 20, 24]) {
    const svg = context.uiIcon('folder', size);
    assert.ok(svg.includes('width="' + size + '" height="' + size + '"'));
    for (const attr of ['viewBox="0 0 24 24"', 'aria-hidden="true"', 'focusable="false"', 'fill="none"',
      'stroke="currentColor"', 'stroke-width="2"', 'href="/icons/lucide.svg#folder"']) assert.ok(svg.includes(attr), attr);
  }
  assert.equal(markers[0].outerHTML, context.uiIcon('x', 16));
  assert.equal(markers[1].outerHTML, context.uiIcon('folder', 24));
});

// Preserve the hippo logo and scientific notation while checking each authored UI template.
function glyphs(line) {
  const text = line
    .replace(/\b8 × 8\b|slope × Σ|dates × |100 × \(|0\.1×|rounded \+ "×"|interval width ×/g, '')
    .replace(/&#(?:x([a-f\d]+)|(\d+));|\\u\{([a-f\d]+)\}|\\u([a-f\d]{4})/gi, (token, hex, decimal, braced, unit) => {
      const value = decimal ? Number(decimal) : parseInt(hex || braced || unit, 16);
      return value <= 0x10ffff ? String.fromCodePoint(value) : token;
    });
  return text.match(/[\p{Extended_Pictographic}\p{Regional_Indicator}\u2190-\u21ff\u2500-\u27bf\u20e3\ufe0e\ufe0f＋×•]|&(?:times|larr|rarr|uarr|darr|nearr|check|cross|starf|#x2713);/giu) || [];
}

test('UI templates use Lucide instead of Unicode icons', () => {
  const issues = [];
  for (const [file, source] of sources) {
    source.split('\n').forEach((line, index) => {
      const matches = glyphs(line);
      if (matches.length) issues.push(file + ':' + (index + 1) + ' ' + matches.join(' '));
    });
  }
  assert.deepEqual(issues, []);
});

test('the guard catches icon glyphs and emoji while retaining scientific notation', () => {
  for (const glyph of ['↗', '✓', '▤', '×', '📄', '&#10003;', '&times;', '\\u{1f916}', '\\u2713', '✺']) {
    assert.ok(glyphs('<button>' + glyph + '</button>').length > 0, glyph);
  }
  assert.deepEqual(glyphs('8 × 8; EF(t) = reference − slope × Σ doseᵢ'), []);
});
