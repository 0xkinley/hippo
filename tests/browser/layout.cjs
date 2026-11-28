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

async function verifyApiRecovery(browser, origin) {
  const page = await browser.newPage();
  let unavailable = true;
  try {
    await page.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin !== origin) return route.abort();
      if (unavailable && url.pathname === '/api/research-projects') {
        return route.fulfill({status:502, contentType:'text/html', body:'<!DOCTYPE html><h1>Bad Gateway</h1>'});
      }
      return route.continue();
    });
    await page.goto(origin + '/#home');
    const notice = page.locator('#notice');
    await notice.waitFor({state:'visible'});
    assert.match(await notice.textContent(), /server is temporarily unavailable/);
    unavailable = false;
    await notice.waitFor({state:'hidden'});
    await page.locator('#home-archive').waitFor({state:'attached'});
  } finally {
    await page.close();
  }
}

async function checkOpportunityCards(page) {
  return page.evaluate(() => {
    const host = document.createElement('section');
    host.className = 'panel lc-panel lc-opportunities';
    const row = {species:'rat', intervention:'D-allulose (0.3 g/kg body weight per day) with a high-fat diet',
      comparator:'an isocaloric high-fat diet without supplementation', time_point:'at the end of the intervention'};
    const review = {priority:'check', reason:'Read the original paper.', opportunity:'Compare the reported measurements.'};
    const cards = [{row, cell:{review}, i:0, j:0}];
    const matrix = {columns:['Activation of vagal afferents']};
    host.innerHTML = '<div class="panel-body">' + opportunityCards(matrix, cards) + opportunityCards(matrix, cards, true) + '</div>';
    document.querySelector('main').append(host);
    const issues = [];
    for (const card of host.querySelectorAll('.lc-lead')) {
      const box = card.getBoundingClientRect();
      const rect = selector => card.querySelector(selector).getBoundingClientRect();
      const title = rect('.lc-lead-title'), context = rect('.lc-lead-context');
      const action = rect('.lc-lead-cta'), reason = rect('.lc-lead-reason');
      if (title.width < Math.min(150, box.width / 2) || context.top < title.bottom - 1 ||
          Math.abs(context.left - title.left) > 1 || reason.top < context.bottom - 1) {
        issues.push('Opportunity title and comparison text need a readable left column.');
      }
      if (innerWidth <= 550 ? action.top < reason.bottom - 1 : action.left < context.right - 1) {
        issues.push('Opportunity action overlaps the comparison or interrupts the mobile reading order.');
      }
    }
    host.remove();
    return issues;
  });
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
  if (capture !== 'before') cases.splice(4, 0, ['Frame','research/' + lab + '/frame','.lc-started-from']);
  try {
    await verifyGuard(browser);
    if (capture !== 'before') await verifyApiRecovery(browser, origin);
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
        if (hash.startsWith('research/') && label !== 'Frame') await page.locator('[data-agent-panel]').waitFor();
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
        if (capture !== 'before' && width === 375 && hash.startsWith('research/')) {
          await page.locator('.lc-paper-meter').waitFor();
          if (label !== 'Project') {
            await page.locator('.lc-started-from').waitFor();
            await page.locator('.lc-next').waitFor();
            assert.equal(await page.locator('.lc-next').evaluate(bar => getComputedStyle(bar).position), 'sticky');
          }
          assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 375,
            'Journey controls must fit at 375px in ' + theme + ' on ' + label);
        }
        if (capture !== 'before' && label === 'Ask' && await page.getByRole('button', {name:/Edit \(creates version/}).count()) {
          await page.getByRole('button', {name:/Edit \(creates version/}).click();
          await check('Edit next question version');
        }
        if (capture !== 'before' && label === 'Frame') {
          await page.getByText('Designed before Frame existed.', {exact:true}).waitFor();
          const create = page.locator('.lc-journey-action summary');
          await create.click();
          await check('Legacy brief draft controls');
          await create.click();
          const frame = page.locator('#frame-stage');
          await frame.getByRole('button', {name:'Shortlist', exact:true}).waitFor();
          for (const title of ['Synthetic feasibility comparison', 'Synthetic evidence comparison']) {
            if (await frame.getByRole('heading', {name:title, exact:true}).count()) continue;
            await frame.getByText('Add my own idea', {exact:true}).click();
            await frame.getByLabel('What would you like to study?').fill(title);
            await frame.getByRole('button', {name:'Add to the shortlist'}).click();
            await frame.getByRole('heading', {name:title, exact:true}).waitFor();
          }
          await check('Populated Frame shortlist');
          if (width === 375 && theme === 'dark') {
            const projectId = hash.split('/')[1];
            const endpoint = origin + '/api/research-projects/' + projectId + '/frame';
            const saved = await page.evaluate(pathname => fetch(pathname).then(response => response.json()), endpoint);
            let completed = false;
            const current = route => route.fulfill({json:{...saved, job:{id:'local-layout-fixture', action:'check',
              status:completed ? 'done' : 'running', done:completed ? 2 : 0, total:2, message:'Fixture gap check.'}}});
            await page.route(endpoint, current);
            await page.route(endpoint + '/check', current);
            try {
              await frame.getByRole('button', {name:'Go ahead: check the gaps'}).click();
              await frame.locator('[data-frame-action="check"]').click();
              await frame.locator('[data-frame-status="running"]').waitFor();
              await frame.getByRole('button', {name:'Shortlist', exact:true}).click();
              const note = frame.locator('.frame-note').first();
              await note.locator('summary').click();
              await note.getByLabel('Research note').fill('Unsaved note while the check finishes.');
              await frame.getByText('Add my own idea', {exact:true}).click();
              await frame.getByLabel('Review lens').selectOption('public_health');
              const idea = frame.getByLabel('What would you like to study?');
              await idea.fill('An unsaved idea during this check.');
              await idea.evaluate(element => element.setSelectionRange(3, 10));
              completed = true;
              await frame.locator('[data-frame-status="done"]').waitFor();
              assert.equal(await idea.inputValue(), 'An unsaved idea during this check.');
              assert.equal(await note.getByLabel('Research note').inputValue(), 'Unsaved note while the check finishes.');
              assert.equal(await frame.getByLabel('Review lens').inputValue(), 'public_health');
              assert.deepEqual(await idea.evaluate(element => [element === document.activeElement, element.selectionStart,
                element.selectionEnd, element.closest('details').open]), [true, 3, 10, true]);
              assert(await note.evaluate(element => element.open));
            } finally {
              await page.unroute(endpoint, current);
              await page.unroute(endpoint + '/check', current);
            }
          }
          await frame.getByRole('button', {name:'Compare', exact:true}).click();
          const board = frame.getByRole('region', {name:'Side-by-side comparison'});
          assert.equal(await board.locator('.frame-compare-card').count(), 2);
          if (width === 375) {
            const scroll = await board.evaluate(element => {
              element.scrollLeft = element.scrollWidth;
              return {board:element.scrollLeft, page:document.documentElement.scrollWidth};
            });
            assert(scroll.board > 0, 'Frame comparisons must swipe inside their own board');
            assert.equal(scroll.page, 375, 'Frame compare must not scroll the page sideways');
          }
          await check('Frame comparison board');
        }
        if (label === 'Know') {
          for (const issue of await checkOpportunityCards(page)) errors.push(width + ' ' + theme + ' Know: ' + issue);
        }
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
            const part = page.locator('.lc-paper-meter [data-state="ready"] button').first();
            await part.click();
            await page.locator('.lc-paper-dialog:modal [data-paper-text] section').first().waitFor();
            await check('Paper preview dialog');
            await page.keyboard.press('Escape');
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
