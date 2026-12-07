import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const source = fs.readFileSync(new URL('../static/app.js', import.meta.url), 'utf8');
function harness(save) {
  const start = source.indexOf('async function openWritingAgent()');
  assert.ok(start >= 0, 'Agent handler must exist');
  const end = source.indexOf('\nfunction ', start + 1);
  const calls = [];
  const context = vm.createContext({
    writingAgentOpening: false, activeScriptId: 'script-a', activeAccountId: 'account-a',
    activeScript: {source: 'link'}, writingStateRequestVersion: 1,
    writingStateLoadError: '', writingSourceReady: true,
    currentStructureDraft: () => null, writingGenerationBlockReason: () => '', hasWritingStructure: () => true,
    hasWritingSource: () => true,
    flushStructureDraft: async () => true,
    writeContentSaveTimer: null, writeContentSaveInFlight: false, writeContentDirty: true,
    writingAssistantRetries: new Map(),
    window: {clearTimeout() {}, WritingAssistants: {isConfigured: () => true}}, writeContentDraft: {readOnly: false},
    renderWriteGenerationControls() {}, showToast: (...args) => calls.push(['toast', ...args]),
    responseMessage: (error) => error.message,
    saveWritingContent: async () => { calls.push(['save']); const result = await save(context); return result; },
    fetch: async (url) => {calls.push(['open', url]); return {};},
    readJson: async () => ({message: '请手动发送'}),
  });
  vm.runInContext(source.slice(start, end), context);
  return {context, calls};
}

test('waits for save, prevents duplicate opens, and preserves current script identity', async () => {
  let finish;
  const {context, calls} = harness(async (ctx) => {
    await new Promise(resolve => {finish = resolve;});
    ctx.writeContentDirty = false;
    return {saved: true};
  });
  const first = context.openWritingAgent();
  await context.openWritingAgent();
  assert.deepEqual(calls, [['save']]);
  assert.equal(context.writeContentDraft.readOnly, true);
  finish(); await first;
  assert.deepEqual(calls.filter(x => x[0] === 'open'), [['open', '/api/scripts/script-a/writing-agent']]);
  assert.equal(context.writingAgentOpening, false);
  assert.equal(context.writeContentDraft.readOnly, false);
});

test('does not launch after a failed save', async () => {
  const {context, calls} = harness(async () => ({saved: false, error: new Error('save failed')}));
  await context.openWritingAgent();
  assert.equal(calls.some(x => x[0] === 'open'), false);
});

test('does not launch while a structure edit is still unsaved or incomplete', async () => {
  const {context, calls} = harness(async () => ({saved: true}));
  context.flushStructureDraft = async () => false;
  await context.openWritingAgent();
  assert.equal(calls.some(x => x[0] === 'open'), false, 'an incomplete structure blocks the Agent launch');
  assert.equal(calls.some(x => x[0] === 'toast' && String(x[1]).includes('脚本结构')), true, 'the user is told the structure is what blocks the launch');
  assert.equal(context.writeContentDraft.readOnly, false, 'the blocked launch releases the editor again');
  assert.equal(context.writingAgentOpening, false, 'the blocked launch releases the guard');
});

test('switching script while save is pending cancels the launch', async () => {
  const {context, calls} = harness(async ctx => {
    ctx.activeScriptId = 'script-b'; ctx.writeContentDirty = false;
    return {saved: true};
  });
  await context.openWritingAgent();
  assert.equal(calls.some(x => x[0] === 'open'), false);
});

test('Agent waits for the real autosave and flushes newer queued edits', async () => {
  const {context, calls} = harness(async () => { throw new Error('stub must not run'); });
  let acknowledge;
  const savedBodies = [];
  Object.assign(context, {
    writeContentSavePromise: null, writeContentSaveQueued: false, writeContentSaveSession: 1,
    writeContentSaveStatus: '', writingState: {},
    renderWriteContentSaveState() {}, applyWritingState() {}, scheduleWriteContentSave() {},
    fetch: async (url, options) => {
      if (url.endsWith('writing-content')) {
        savedBodies.push(JSON.parse(options.body).content);
        if (savedBodies.length === 1) await new Promise(resolve => {acknowledge = resolve;});
      } else calls.push(['open', url]);
      return {};
    },
  });
  vm.runInContext(source.slice(source.indexOf('async function saveWritingContent()'), source.indexOf('\nfunction resetWritingStateForScript()')), context);
  context.writeContentDraft.value = '旧稿';
  const pending = context.saveWritingContent();
  context.writeContentDraft.value = '刚输入的新稿';
  context.writeContentDirty = true;
  const launch = context.openWritingAgent();
  assert.equal(calls.some(x => x[0] === 'open'), false);
  acknowledge(); await pending; await launch;
  assert.deepEqual(savedBodies, ['旧稿', '刚输入的新稿']);
  assert.equal(calls.filter(x => x[0] === 'open').length, 1);
});
