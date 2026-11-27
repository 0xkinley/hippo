// Run with: python tests/browser/layout.py --public-routes
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {chromium} = require('playwright-core');
const {assertPublicPage} = require('./ai_identity.cjs');
const {auditFonts} = require('./layout-fonts.cjs');

async function main() {
  const [origin, chrome, ids] = process.argv.slice(2);
  const id = JSON.parse(ids);
  const systemChrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
  const browser = await chromium.launch({executablePath:chrome || (fs.existsSync(systemChrome) ? systemChrome : undefined)});
  const failures = [];
  let checks = 0;
  try {
    const page = await browser.newPage({viewport:{width:1280,height:900}, reducedMotion:'reduce'});
    const cdp = await page.context().newCDPSession(page);
    page.setDefaultTimeout(8000);
    function fail(message) { failures.push(message); console.error(message); }
    page.on('pageerror', error => fail(page.url() + ' script error: ' + error.message));
    await page.route('**/*', route => new URL(route.request().url()).origin === origin ? route.continue() : route.abort());
    async function check(label) {
      ++checks;
      try {
        await assertPublicPage(source => page.evaluate(source));
        const fonts = await auditFonts(page, cdp);
        assert.deepEqual(fonts, []);
      } catch (error) { fail(label + ': ' + error.message.split('\n').slice(0, 9).join('\n')); }
    }
    // A fresh navigation ensures selectors cannot match an earlier route's view.
    async function visit(hash, selector, project) {
      await page.goto('about:blank');
      const url = new URL('/', origin);
      if (project) url.searchParams.set('project', project);
      url.hash = hash;
      await page.goto(url.href);
      await page.locator(selector).first().waitFor({state:'attached'}).catch(async error => {
        throw Error(hash + ' (' + project + ') ' + error.message + '\n' +
          (await page.locator('#content, #notice').allTextContents()).join(' ').slice(0, 220) + '\n' + failures.join('\n'));
      });
      await check(hash + (project ? ' ' + project : ''));
    }

    await visit('home', '#home-archive');
    await page.locator('#home-archive > summary').click();
    await page.locator('#home-nerd > summary').click();
    await check('Open archive and demos');
    await page.locator('[data-action=archived-dataset]').click();
    await page.waitForFunction(() => document.querySelector('#planner-status').textContent.includes('rule-based'));
    await page.locator('#research-form [name=question]').fill('Which baseline measurement predicts the outcome?');
    await page.locator('details:has(#saved-dataset) > summary').click();
    await page.locator('#saved-dataset option').first().waitFor({state:'attached'});
    await page.locator('[data-action=attach-saved]').click();
    await page.locator('#research-form [name=target]').selectOption('outcome');
    await page.locator('#budget-options > summary').click();
    await check('Dataset intake and experiment settings');
    await page.keyboard.press('Escape');

    await page.locator('[data-action=study-example]').click();
    for (const value of ['eicu','icu-memory','digits']) {
      await page.locator('#study-form label:has(input[value="' + value + '"])').click();
      assert(await page.locator('#study-form input[value="' + value + '"]').isChecked());
      await check('Example study ' + value);
    }
    await page.locator('#start-study').click();
    await page.locator('#project-dialog:modal').waitFor();
    await check('Digit experiment setup');
    await page.keyboard.press('Escape');
    await page.locator('#new-research').click();
    await page.locator('button[data-study-type]').first().waitFor();
    await check('Choose study type');
    await page.locator('button[data-study-type]').first().click();
    await check('New project question');
    await page.keyboard.press('Escape');
    await page.locator('[data-site-feedback]').click();
    await check('Feedback');
    await page.keyboard.press('Escape');

    await visit('tour', '[data-tour-start]');
    await page.locator('[data-tour-start]').click();
    await page.locator('#tour-step').waitFor();
    for (let step = 0; step < 5; ++step) {
      if (step) await page.locator('[data-tour-step="' + step + '"]').click();
      await check('Tour step ' + (step + 1));
    }

    await visit('library', '#library-datasets li');
    await visit('review/' + id.review, '.pubmed-results');
    await visit('review/' + 'f'.repeat(64), '#content > [role=alert]');
    await visit('scientist', '.scientist-hero');
    await visit('memory', '.filters-row');
    await page.locator('[data-filter=negative]').click();
    await check('Filtered study memory');

    const archiveRoutes = {
      digits:['#tree','.timeline-log','#sort-trials','.versions, .evidence-list','.evidence-list','.publish-grid, .intro h1'],
      dataset:['#tree','.timeline-log','#sort-trials','.versions, .evidence-list','.evidence-list','.intro h1'],
      icu:['.icu-steps','.icu-steps','.ledger','#content .panel-head h2','#content .panel-head h2','.intro h1'],
      memory:['.icu-hero','.icu-hero','.memory-table','.memory-table','#content .panel-head h2','.intro h1'],
      crossSite:['.rep-overview','.recent','.rep-chart','.basket-plan, .panel-head h2','.hero-actions','.intro h1'],
    };
    const tabs = ['overview','timeline','experiments','workflow','evidence','publish'];
    for (const [kind, selectors] of Object.entries(archiveRoutes)) {
      for (const [index, tab] of tabs.entries()) await visit(tab, selectors[index], id[kind]);
    }
    await visit('experiments/delong', '.dl-view', id.crossSite);
    await visit('evidence/exp-01', '.evidence-back', id.digits);
    await visit('evidence/unavailable', '.panel', id.icu);
    await visit('experiments', '#sort-trials', id.digits);
    await page.locator('[data-trial=exp-01]').click();
    await page.locator('#detail-dialog:modal').waitFor();
    await check('Trial details and evidence link');
    await visit('overview', '.icu-steps', id.icu);
    for (const step of [1,2,3,4]) {
      await page.locator('nav [data-icu-step="' + step + '"]').click();
      await check('ICU walkthrough ' + step);
    }
    await visit('methods/groups/available', '#method-count');
    await visit('research/' + id.lab + '/design', '#m2-design-stage');
    await visit('research/' + id.chart + '/analyse', '.lc-stage-hero');
    await visit('research/' + id.chart + '/screening', '#lc-screening');
    await visit('research/' + id.lab + '/simulate/dose-response', '.ef-lab');
    await visit('research/' + id.lab + '/simulate/playback', '#m2-sim-stage');
  } finally { await browser.close(); }
  assert.deepEqual(failures, [], 'Public route failures:\n' + failures.join('\n'));
  console.log('All ' + checks + ' extended researcher routes, disclosures and dialog states passed.');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
