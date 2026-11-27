// Chromium's FontFaceSet and computed styles alone cannot identify a glyph's
// rendered face. CDP supplies that last check on real text from this page.
const assert = require('node:assert/strict');

const expectedFaces = {
  'Bricolage Grotesque': ['bricolage-grotesque.woff2'],
  'Figtree': ['figtree.woff2'],
  'DM Mono': ['dm-mono-400.woff2', 'dm-mono-500.woff2']
};

function inspectPage(families) {
  const issues = new Set();
  const samples = new Map();
  const familyName = value => value.split(',')[0].trim().replace(/^["']|["']$/g, '');
  const rules = [...document.styleSheets].flatMap(sheet => [...sheet.cssRules]);
  const faces = rules.filter(rule => rule.type === CSSRule.FONT_FACE_RULE).map(rule => rule.style);
  for (const [family, files] of Object.entries(families)) {
    for (const file of files) {
      const expected = new URL('/fonts/' + file, location.href).href;
      const face = faces.find(style => {
        const url = /^url\(["']?([^"')]+)["']?\)/.exec(style.getPropertyValue('src'));
        return url && new URL(url[1], location.href).href === expected && familyName(style.fontFamily) === family;
      });
      if (!face || face.getPropertyValue('font-display') !== 'swap') issues.add('missing local swap face ' + file);
    }
    const fallbackName = family === 'Bricolage Grotesque' ? 'Bricolage fallback' : family + ' fallback';
    const fallbacks = faces.filter(face => familyName(face.fontFamily) === fallbackName);
    if (!fallbacks.length || fallbacks.some(face => !face.getPropertyValue('src').startsWith('local(') ||
      ['size-adjust', 'ascent-override', 'descent-override', 'line-gap-override'].some(prop => !face.getPropertyValue(prop)))) {
      issues.add('missing adjusted local fallback for ' + family);
    }
  }

  for (const file of ['bricolage-grotesque.woff2', 'figtree.woff2']) {
    const url = new URL('/fonts/' + file, location.href).href;
    const link = [...document.querySelectorAll('link[rel~=preload][as=font]')].find(el => el.href === url);
    const resource = performance.getEntriesByName(url).find(entry => entry.initiatorType === 'link' &&
      entry.decodedBodySize > 0 && (!entry.responseStatus || entry.responseStatus === 200 || entry.responseStatus === 304));
    if (!link || link.type !== 'font/woff2' || link.crossOrigin !== 'anonymous' || !resource) {
      issues.add('missing successful same-origin WOFF2 preload ' + file);
    }
  }

  function selector(el) {
    const path = [];
    for (let node = el; node; node = node.parentElement) {
      if (node.id) {
        path.unshift('#' + CSS.escape(node.id));
        break;
      }
      const index = node.parentElement ? [...node.parentElement.children].indexOf(node) + 1 : 1;
      path.unshift(node.localName + ':nth-child(' + index + ')');
    }
    return path.join(' > ');
  }

  const scope = document.querySelector('dialog:modal') || document.body;
  const loaded = new Set([...document.fonts].filter(face => face.status === 'loaded').map(face => familyName(face.family)));
  const supported = /^[\x20-\x7E\s°±µ·×éăŁ–—‘’“”…−≤≥]+$/u;
  for (const el of [scope, ...scope.querySelectorAll('*')]) {
    if (el.closest('script,style,.sr-only') || !el.checkVisibility({visibilityProperty:true, opacityProperty:true})) continue;
    const direct = [...el.childNodes].filter(node => node.nodeType === Node.TEXT_NODE)
      .map(node => node.textContent.trim()).filter(Boolean).join(' ');
    const control = el.matches('button,select,textarea,input:not([type=hidden]),summary,[role=button]');
    if ((!direct && !control && el !== document.body) || !el.getClientRects().length) continue;
    const style = getComputedStyle(el);
    const family = familyName(style.fontFamily);
    const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + ' ' + direct.slice(0, 42);
    if (!families[family]) {
      issues.add('unbundled computed font ' + family + ' on ' + name);
      continue;
    }
    let expected;
    if (el.matches('code,pre,kbd,samp,time,.mono,.lc-pmid,.lc-cite,.lab-stats dd,.rep-value,.privacy-hash,input[data-field=orcid]')) expected = 'DM Mono';
    else if (el.matches('h1,h2,h3,h4,h5,h6,.brand,.metric strong,.icu-hero-stat strong,.lc-review-counts dd,.lc-know-effect,.sim-benchmark dd,.sim-observed-values dd')) expected = 'Bricolage Grotesque';
    else if (control || el.matches('body,nav a')) expected = 'Figtree';
    if (expected && family !== expected) issues.add('expected ' + expected + ' on ' + name + ', got ' + family);
    // Only require a loaded face for matching, painted text. Checkbox widgets,
    // native date pickers and isolated symbols may have no Latin glyph to draw.
    if (!direct || !supported.test(direct) || el.closest('input,select,option,textarea')) continue;
    if (!loaded.has(family) || !document.fonts.check(style.fontWeight + ' 16px "' + family + '"', direct)) {
      issues.add('font failed to load ' + family + ' on ' + name);
    }
    // Leaf text permits an exact comparison without mixing a child's separate
    // font, icon, chemistry symbol or emoji into CDP's glyph counts.
    const key = [family, style.fontWeight, style.fontStyle].join('/');
    if (!samples.has(key) && !el.childElementCount) samples.set(key, {selector:selector(el), family, name});
  }
  return {issues:[...issues], samples:[...samples.values()]};
}

async function auditFonts(page, cdp) {
  await page.evaluate(() => document.fonts.ready.then(() => true));
  const {issues, samples} = await page.evaluate(inspectPage, expectedFaces);
  await cdp.send('DOM.enable');
  await cdp.send('CSS.enable');
  const {root} = await cdp.send('DOM.getDocument', {depth:0});
  const failures = await Promise.all(samples.map(async sample => {
    const {nodeId} = await cdp.send('DOM.querySelector', {nodeId:root.nodeId, selector:sample.selector});
    if (!nodeId) return 'missing rendered font sample ' + sample.name;
    const {fonts} = await cdp.send('CSS.getPlatformFontsForNode', {nodeId});
    const used = fonts.filter(font => font.glyphCount > 0);
    if (!used.length || used.some(font => !font.isCustomFont || !font.familyName.startsWith(sample.family))) {
      return 'rendered font on ' + sample.name + ' expected ' + sample.family + ', got ' +
        used.map(font => font.familyName + (font.isCustomFont ? ' (web)' : ' (fallback)')).join(', ');
    }
  }));
  return [...issues, ...failures.filter(Boolean)];
}

// Exercise both guards: a generic stack, and a declared Figtree style whose
// actual glyphs come from an OS font instead of the shipped WOFF2.
async function verifyFontGuard(page, cdp) {
  await page.evaluate(() => {
    const box = document.createElement('div');
    box.id = 'font-guard-fixture';
    box.innerHTML = '<span style="font-family:serif">Guard sample</span>' +
      '<span style="font:italic 547 16px Figtree">Latin guard sample</span>';
    document.body.append(box);
    const face = new FontFace('Figtree', 'local("Arial"),local("Liberation Sans"),local("DejaVu Sans")', {weight:'547', style:'italic'});
    document.fonts.add(face);
    window.fontGuardFixtureFace = face;
  });
  try {
    await page.locator('#font-guard-fixture').evaluate(el => el.getBoundingClientRect());
    const issues = await auditFonts(page, cdp);
    assert(issues.some(issue => issue.includes('unbundled computed font serif')), 'Missed unbundled computed stack.');
    assert(issues.some(issue => issue.includes('rendered font on span Latin guard sample')), 'Missed actual system fallback.');
  } finally {
    await page.evaluate(() => {
      document.getElementById('font-guard-fixture').remove();
      document.fonts.delete(window.fontGuardFixtureFace);
      delete window.fontGuardFixtureFace;
    });
  }
}

module.exports = {auditFonts, verifyFontGuard};
