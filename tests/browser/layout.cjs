const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright-core');
const geometry = require('./layout-geometry.cjs');
const {assertPublicPage} = require('./ai_identity.cjs');
const {auditFonts, verifyFontGuard} = require('./layout-fonts.cjs');

async function verifyGuard(browser) {
  const page = await browser.newPage({viewport:{width:375,height:812}});
  await page.setContent('<!doctype html><style>button{width:44px;height:44px}#cut{white-space:nowrap;overflow:hidden}svg{width:16px;height:16px}</style>' +
    '<button id="cut">Long unbroken label</button><button id="short" style="height:30px">OK</button>' +
    '<button id="over" style="margin-left:-8px">OK</button><div style="width:400px;height:1px">Overflow</div>' +
    '<h1 style="white-space:nowrap;width:40px">UnbrokenHeadingExample</h1>' +
    '<svg class="ui-icon"></svg><svg class="ui-icon" style="margin-left:-5px"></svg>' +
    '<details><summary style="width:60px;height:44px">Details</summary><button id="inside" style="height:1px">A</button></details>');
  const issues = await page.evaluate(geometry);
  for (const pattern of [/page scroll/, /clipped heading h1/, /clipped label button#cut/, /small target button#short/, /overlap button#short.*button#over/, /overlap svg.*svg/]) {
    assert(issues.some(issue => pattern.test(issue)), 'Geometry checks missed ' + pattern + ' in ' + JSON.stringify(issues));
  }
  assert(!issues.some(issue => issue.includes('#inside')), 'Closed disclosure contents should be skipped.');
  await page.close();
}

async function main() {
  const [origin, clinical, lab, chrome, capture, out] = process.argv.slice(2);
  const systemChrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
  const executablePath = chrome || (fs.existsSync(systemChrome) ? systemChrome : undefined);
  const browser = await chromium.launch({executablePath, headless:true});
  const errors = [];
  const cases = [
    ['Home','home','#home-archive'],
    ['Project','research/' + clinical,'.lc-level-map'],
    ['Ask','research/' + clinical + '/ask','#lc-ask'],
    ['Know','research/' + clinical + '/know','#lc-job'],
    ['Design','research/' + clinical + '/design','select[name=consent_status]'],
    ['Simulate','research/' + lab + '/simulate','#m2-sim-stage .panel'],
    ['Expected results','research/' + clinical + '/simulate','#chart-rates .panel'],
    ['Analyse','research/' + lab + '/analyse','#lab-stage'],
    ['Write','research/' + lab + '/write','[data-write-section]'],
    ['Library','library','#library-datasets'],
    ['Methods guide','methods','#method-topic'],
    ['Where your data goes','data-flow/' + clinical,'.data-steps'],
    ['Account controls','privacy','[data-privacy-view] .panel'],
    ['Privacy notice','/privacy','#ai-provider-notice'],
    ['Pilot terms','/terms','.policy-page']
  ];
  try {
    await verifyGuard(browser);
    if (capture) fs.mkdirSync(out, {recursive:true});
    for (const width of [375,768,1280]) for (const theme of ['light','dark']) {
      const page = await browser.newPage({viewport:{width,height:width === 375 ? 812 : 900}, deviceScaleFactor:1,
        reducedMotion:'reduce', colorScheme:theme});
      await page.addInitScript(choice => localStorage.setItem('evolab-theme',choice), theme);
      await page.route('**/*', route => {
        const request = route.request();
        if (new URL(request.url()).origin === origin) return route.continue();
        if (request.resourceType() === 'font' || request.resourceType() === 'stylesheet') {
          errors.push('External typography request: ' + new URL(request.url()).hostname);
        }
        return route.abort();
      });
      const cdp = await page.context().newCDPSession(page);
      await cdp.send('DOM.enable');
      await cdp.send('CSS.enable');
      const check = async label => {
        const found = await page.evaluate(geometry);
        if (capture !== 'before') {
          found.push(...await auditFonts(page, cdp));
          try { await assertPublicPage(script => page.evaluate(script)); }
          catch (error) { found.push(error.message.split('\n')[0]); }
        }
        for (const issue of found) errors.push(width + ' ' + theme + ' ' + label + ': ' + issue);
      };
      const screenshot = async (kind, selector) => {
        if (!capture || !((theme === 'light' && width === 1280) || (theme === 'dark' && width === 375))) return;
        if (kind === 'stages') await page.evaluate(() => window.scrollTo(0, 0));
        else await page.locator(selector).first().evaluate(el => window.scrollTo(0, Math.max(0, el.getBoundingClientRect().top + scrollY - 106)));
        await page.screenshot({path:path.join(out, [capture,kind,width].join('-') + '.png'), animations:'disabled'});
      };
      for (const [label,hash,selector] of cases) {
        await page.goto(origin + (hash.startsWith('/') ? hash : '/#' + hash));
        await page.locator(selector).first().waitFor({state:'attached'});
        if (hash.startsWith('research/')) await page.locator('[data-agent-panel]').waitFor();
        await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
        if (!hash.startsWith('/')) assert.equal(await page.locator('html').getAttribute('data-theme'),theme);
        if (label === 'Home' && capture !== 'before') {
          if (theme === 'light' && width === 375) await verifyFontGuard(page, cdp);
          await page.waitForFunction(() => {
            const use = document.querySelector('#new-research svg use');
            return use && (use.getBBox().width || use.getBBox().height);
          });
        }
        await check(label);
        if (label === 'Design') {
          const heights = await page.locator('#clinical-protocol-form select:visible').evaluateAll(els => els.map(el => el.getBoundingClientRect().height));
          if (heights.length < 2 || Math.max(...heights) - Math.min(...heights) > 1) {
            errors.push(width + ' ' + theme + ' Design: inconsistent select heights ' + heights.join(', '));
          }
        }
        if (label === 'Project') {
          await screenshot('stages','.lc-level-map');
          if (capture !== 'before' && width === 375) {
            const heading = page.locator('main h1').first();
            const original = await heading.textContent();
            await heading.evaluate(el => { el.textContent = 'LongProjectIdentifier'.repeat(8); });
            await check('Long unbroken project title');
            await heading.evaluate((el, title) => { el.textContent = title; }, original);
          }
          const notebook = page.locator('.evo-card details').filter({has:page.locator('[data-evo-notebook]')}).locator('summary');
          await notebook.click();
          await check('Open project notebook');
          await notebook.click();
          const steps = page.locator('[data-agent-disclosure^="steps-"] > summary').first();
          await steps.click();
          await check('Project with agent steps');
          if (capture !== 'before') {
            assert.doesNotMatch(await page.locator('[data-agent-disclosure^="steps-"][open]').innerText(),
              /"(?:name|status|run_id|output)"\s*:|\bcall[ _]subagent\b/i);
          }
          await screenshot('steps','[data-agent-disclosure^="steps-"][open]');
          const chip = page.locator('[data-agent-disclosure^="steps-"][open] [data-agent-receipt]').first();
          await chip.click();
          await page.locator('.agent-receipt-drawer:modal').waitFor();
          await check('Receipt dialog');
          await page.keyboard.press('Escape');
        }
        if (label === 'Methods guide') {
          // Exercise visible card contents as well as the collapsed list.
          const summary = page.locator('.method-list details > summary').first();
          if (await summary.count()) { await summary.click(); await check('Open method'); }
        }
        if (label === 'Where your data goes' && capture !== 'before') {
          const choice = page.locator('.data-flow-project');
          await choice.locator('summary').click();
          await check('Project chooser with full questions');
          const selected = choice.locator('a[aria-current=page]');
          assert.equal(await selected.getAttribute('href'), '#data-flow/' + clinical);
          assert((await choice.locator('summary').innerText()).includes((await selected.innerText()).trim()));
        }
      }
      await page.close();
    }
  } finally { await browser.close(); }
  if (errors.length) {
    console.error(errors.join('\n'));
    console.error(errors.length + ' geometry failures across the matrix.');
    if (capture !== 'before') process.exitCode = 1;
  } else console.log('All ' + (cases.length * 6) + ' page/theme/viewport combinations and expanded control checks passed.');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
