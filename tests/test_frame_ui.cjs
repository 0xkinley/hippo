const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const ui = vm.createContext({
  escapeHTML:value => String(value ?? '').replace(/[<>&"']/g, character =>
    ({'<':'&lt;','>':'&gt;','&':'&amp;','"':'&quot;',"'":'&#39;'})[character]),
  lcPanel:(title, body) => `<section><h2>${title}</h2>${body}</section>`,
  lcHref:(id, stage = '') => `#research/${id}/${stage}`,
  lcJourneyHref:(project, stage) => `#research/${project.id}/${stage}`,
  tip:() => '',
});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../evolab/ui/frame.js'), 'utf8'), ui);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../evolab/ui/brief.js'), 'utf8'), ui);

function item(ref, overrides = {}) {
  return {ref, title:`Comparison ${ref}`, fields:{exposure:'Light'}, source:'evidence', status:'current', receipts:[], ...overrides};
}

test('Frame preserves the exact comparison carried over from Know outside the suggested list', () => {
  const project = {id:'fixture', study_flow:{question_fields:{population:'Population'}}};
  const focused = item('focused', {plan_id:'evidence-plan'});
  const html = ui.frameShortlistView(project, {pins:[], parked:[], recommendations:[item('other')], focused, ready:true, total:20});
  assert.match(html, /Comparison from Know/);
  assert.match(html, /data-frame-action="pin" data-frame-ref="focused"/);
  assert.match(html, /#research\/fixture\/know\/evidence-plan/);
});

test('Frame identifies the coverage of its starting evidence when more papers need review', () => {
  assert.match(ui.frameCoverageView({verified:16, included:17}), /16 verified extractions from 17 included papers/);
  assert.match(ui.frameCoverageView({verified:16, included:17}), /Later extractions may change these opportunities/);
  assert.equal(ui.frameCoverageView(null), '');
});

test('Brief alternatives highlight substantive differences and show citations and researcher edits', () => {
  const project = {id:'fixture', study_flow:{question_fields:{population:'Population', comparison:'Comparison'}}};
  const option = {id:'one', by:'Recorded model', edited_fields:['question.population'], brief:{title:'<Mapped alternative>',
    route:'animal_experiment', question:{population:'Mice', comparison:'Control'}, primary_outcome:{name:'Contractility'},
    prior_evidence:[{source:'PMID 123', quote:'The recorded <passage>.'}]}};
  const second = {...option, id:'two', brief:{...option.brief, title:'Other alternative', route:'public_data'}};
  const html = ui.briefOptions(project, {variants:[option, second], routes:[{id:'public_data',available:true}]});
  assert.match(html, /&lt;Mapped alternative&gt;/);
  assert.match(html, /<p data-brief-difference><strong>Study route<\/strong><br>Reanalyse published data/);
  assert.match(html, /Edited by you/);
  assert.match(html, /https:\/\/pubmed\.ncbi\.nlm\.nih\.gov\/123\//);
  assert.match(html, /The recorded &lt;passage&gt;\./);
  assert.match(html, /Discard alternative/);
});

test('Brief edits pick exact saved passages and filter feasibility choices to calculations', () => {
  const receipt = {id:'opaque-pub-key', source:'PMID 123', quote:'Baseline data were reported.', title:'Study title',tool:'frame_saved_evidence'};
  const calculation = {id:'opaque-calc-key', title:'Animal estimate',tool:'feasibility_calc'};
  const state = {receipts:[receipt,calculation]};
  const row = ui.briefRow('evidence', receipt, state);
  assert.match(row, /<select data-brief-passage>/);
  assert.match(row, /PMID 123 · Study title/);
  assert.match(row, /data-brief-row-field="quote" value="Baseline data were reported\."/);
  assert.doesNotMatch(row, /Animal estimate/);
  const choices = ui.briefReceiptChoices(state, [], true);
  assert.match(choices, /Animal estimate/);
  assert.doesNotMatch(choices, /Study title/);
});

test('Design distinguishes the saved design source from the new brief available for Design', () => {
  const project = {id:'fixture', journey:{history:{frame:[{fingerprint:'old',version:1,summary:'Original design source'}]}}};
  const state = {brief:{fingerprint:'new',version:2,title:'New brief'}};
  const html = ui.briefDesignSource(project, state, {brief_fingerprint:'old'});
  assert.match(html, /Started from <a href="[^"]+\/old">study brief v1/);
  assert.match(html, /Available now · <a href="[^"]+\/new">study brief v2/);
});

test('Lock screen renders unresolved checks, documented overrides and a written amendment reason', () => {
  const state = {selection:'current', draft:{brief:{title:'Existing study brief'}, amendment_reason:'New measurement rationale', amendment_post_data:true},
    guard:{required:true, warning:'Data already exists.'},
    checks:{items:[{field:'primary_outcome',message:'Define the outcome.',passed:false},
      {field:'gap_verdict',message:'Record a reason.',passed:false}, {field:'high_severity',message:'Review high issues',passed:false}],
    issues:[{id:'issue',reason:'Timing difference',severity:'high',receipts:['check:timing']}],
    warnings:[{field:'gap_verdict',message:'The gap check is still unresolved.'}]},
    receipts:[{id:'check:timing',title:'Timing receipt',source:'PMID 123',quote:'Recorded timing.'}]};
  const held = ui.briefLockChecklist(state);
  assert.match(held, /data-brief-lock disabled/);
  assert.match(held, /name="proceed_reason"[^>]*required/);
  assert.match(held, /name="acknowledged" value="issue" required/);
  assert.match(held, /name="reason"[^>]*required>New measurement rationale/);
  assert.match(held, /Recorded timing\./);
  assert.match(held, /The gap check is still unresolved\./);
  state.checks.items[0].passed = true;
  assert.doesNotMatch(ui.briefLockChecklist(state), /data-brief-lock disabled/);
});

test('Frame offers a choice of exactly the pinned items when swapping at the cap', () => {
  const pins = Array.from({length:5}, (_, i) => item(`test-${i}`));
  const prompt = ui.frameSwapView({pins}, {title:'<new comparison>'});
  assert.match(prompt, /Your shortlist is full \(5\)/);
  assert.match(prompt, /&lt;new comparison&gt;/);
  assert.equal((prompt.match(/name="replace"/g) || []).length, 5);
  for (const pin of pins) assert.match(prompt, new RegExp(`value="${pin.ref}"`));
});

test('Frame distinguishes comparisons with the same outcome in check, compare, swap and confirm', () => {
  const pins = [item('one', {title:'Recall', fields:{exposure:'Light', comparison:'Dim light', time_frame:'First visit'}}),
    item('two', {title:'Recall', fields:{exposure:'Noise', comparison:'Silence', time_frame:'Second visit'}})];
  const picks = {pins, checks:{}, challenges:{}};
  for (const html of [ui.frameCheckView(picks), ui.frameCompareView(picks)]) {
    assert.match(html, /aria-label="Recall · Light · vs Dim light · First visit"/);
    assert.match(html, /aria-label="Recall · Noise · vs Silence · Second visit"/);
  }
  const swap = ui.frameSwapView({pins}, {title:'A new idea'});
  assert.match(swap, /<small class="frame-context">Light · vs Dim light · First visit/);
  assert.match(ui.frameReasonView({warning:'Recorded reason required.'}, pins[1]), /Recall · Noise · vs Silence · Second visit/);
});

test('Frame displays challenge issues by severity with stable order for equal severities', () => {
  const opportunity = item('one');
  const challenge = {by:'Fixture reviewer', issues:[{severity:'low',reason:'A lower concern'},
    {severity:'high',reason:'The first major risk'}, {severity:'high',reason:'A second major risk'}]};
  const rows = ui.frameCompareRows(opportunity, {challenges:{one:challenge}});
  assert.match(rows.find(row => row[0] === 'Top risk')[1], /The first major risk/);
  const html = ui.frameChallenge(challenge);
  assert(html.indexOf('The first major risk') < html.indexOf('A second major risk'));
  assert(html.indexOf('A second major risk') < html.indexOf('A lower concern'));
  assert.equal(challenge.issues[0].severity, 'low');
});

test('Frame leaves parked comparisons available and labels missing evidence', () => {
  const project = {id:'fixture', study_flow:{question_fields:{population:'Population'}}};
  const parked = item('parked', {status:'missing', note:'Keep the same visit.'});
  const html = ui.frameShortlistView(project, {pins:[], parked:[parked], recommendations:[], ready:true, total:0});
  assert.match(html, /No longer in the evidence map/);
  assert.match(html, /Keep the same visit\./);
  assert.match(html, /data-frame-action="pin" data-frame-ref="parked">Pin again/);
  assert.match(html, /Add my own idea/);
  assert.match(html, /#research\/fixture\/know\/matrix/);
});

test('Frame compares original ratings and researcher judgement with safe cited passages', () => {
  const state = {pins:[item('one'), item('two')], lens:'public_health', checks:{}, challenges:{}};
  state.checks.one = {by:'Fixture reviewer', verdict:'already answered', stale:true, verdict_reason:'Saved publication',
    receipts:[{id:'r1', sources:[{source:'NCT01234567', quote:'<saved passage>'}]}], verdict_receipts:['r1'],
    ratings:{equity:{rating:'unknown', reason:'Representation was unclear.', receipts:['r1'], by:'Fixture reviewer',
      factors:['Place of residence', 'Socioeconomic status']}},
    overrides:{equity:{rating:'ok', reason:'Check the registry fields.'}}};
  const html = ui.frameCompareView(state);
  assert.match(html, /Already studied/);
  assert.match(html, /Earlier gap check/);
  assert.match(html, /Fixture reviewer/);
  assert.match(html, /https:\/\/clinicaltrials\.gov\/study\/NCT01234567/);
  assert.match(html, /&lt;saved passage&gt;/);
  assert.match(html, /Researcher judgement · OK/);
  assert.match(html, /Equity \(PROGRESS-Plus\)/);
  assert.match(html, /Place of residence · Socioeconomic status/);
  assert.match(html, /Representation was unclear\./);
  assert.doesNotMatch(html, /total score|overall score/i);
  assert.match(html, /data-frame-action="choose" data-frame-ref="one" disabled/);
});

test('Switching Frame lenses changes question prompts and shows equity only for public health', () => {
  const project = {id:'fixture', study_flow:{question_fields:{population:'Population', species:'Species'}}};
  const state = {pins:[item('district')], parked:[], recommendations:[], ready:true, total:0, checks:{district:{
    ratings:{equity:{rating:'unknown', reason:'More evidence is needed.', receipts:[]}}}}};
  const publicState = {...state, lens:'public_health'};
  const publicView = ui.frameShortlistView(project, publicState);
  assert.match(publicView, /Exposure or policy/);
  assert.match(publicView, /name="field-setting"/);
  assert.match(publicView, /name="field-population_scale"/);
  assert.match(ui.frameCheckView(publicState), /Equity \(PROGRESS-Plus\)/);
  assert.doesNotMatch(ui.frameCheckView(state), /PROGRESS-Plus/);
  assert.doesNotMatch(ui.frameShortlistView(project, state), /name="field-setting"/);
});
