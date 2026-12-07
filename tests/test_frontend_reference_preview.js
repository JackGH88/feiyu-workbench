import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
const source = fs.readFileSync(new URL('../static/draft-panel.js', import.meta.url), 'utf8');
const start = source.indexOf('  async function previewPrompt()');
const end = source.indexOf('  /* ---------------------------------------------------------------- 回传结果 */', start);
test('late reference preview cannot open in a different account', async () => {
  let resolve;
  const context = vm.createContext({
    state: {busy: false, accountId: 'account-a'}, experienceRequestVersion: 1,
    creationNeedsTopic: () => false, draftPayload: () => ({referenceCopyIds: ['copy-a']}),
    renderControls() {}, focusTopic() {},
    fetch: () => new Promise(done => {resolve = done;}),
    window: {readJson: async response => response, showToast() {}, responseMessage: e => e.message},
    promptModalInput: {value: '', focus() {}}, promptModal: {hidden: true},
  });
  vm.runInContext(source.slice(start, end), context);
  const pending = context.previewPrompt();
  context.state.accountId = 'account-b';
  context.experienceRequestVersion += 1;
  resolve({prompt: 'account-a private reference'});
  await pending;
  assert.equal(context.promptModal.hidden, true);
  assert.equal(context.promptModalInput.value, '');
});
