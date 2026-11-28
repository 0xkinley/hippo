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
  tip:() => '',
});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../evolab/ui/frame.js'), 'utf8'), ui);

function item(ref, overrides = {}) {
  return {ref, title:`Comparison ${ref}`, fields:{exposure:'Light'}, source:'evidence', status:'current', receipts:[], ...overrides};
}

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
    ratings:{equity:{rating:'unknown', reason:'Representation was unclear.', receipts:['r1'], by:'Fixture reviewer'}},
    overrides:{equity:{rating:'ok', reason:'Check the registry fields.'}}};
  const html = ui.frameCompareView(state);
  assert.match(html, /Already studied/);
  assert.match(html, /Earlier gap check/);
  assert.match(html, /Fixture reviewer/);
  assert.match(html, /https:\/\/clinicaltrials\.gov\/study\/NCT01234567/);
  assert.match(html, /&lt;saved passage&gt;/);
  assert.match(html, /Researcher judgement · OK/);
  assert.match(html, /Representation was unclear\./);
  assert.doesNotMatch(html, /total score|overall score/i);
  assert.match(html, /data-frame-action="choose" data-frame-ref="one" disabled/);
});
