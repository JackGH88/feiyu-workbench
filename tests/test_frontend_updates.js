const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/app.js', 'utf8').split('// Save existing editor drafts before a process restart; never discard failed saves.')[1].split('window.addEventListener("focus"')[0];
function setup(overrides = {}) {
  const calls = [];
  const context = {
    window: {settingsModule: {hasUnsavedChanges: () => false}},
    commitWorkspaceTitleEdit: async () => {}, workspaceTitleEdit: null,
    flushStructureDraft: async () => true, flushRewriteDraftSave: async () => {},
    linkRewriteSaveInFlight: null, linkRewriteQueuedSave: null, writeContentSaveInFlight: false,
    rewriteDraftDirty: false, writeContentDirty: false, saveWritingContent: async () => {},
    titlePlatforms: ['douyin', 'channels'],
    publishDraftBufferKey: platform => 'account.script.' + platform,
    publishDraftBuffers: new Map(), saveWorkspaceActiveSelection: () => calls.push('selection'),
    savePublishDraft: async platform => {
      calls.push(platform);
      context.publishDraftBuffers.get(context.publishDraftBufferKey(platform)).dirty = false;
    }, setTimeout, ...overrides,
  };
  vm.runInNewContext(source, context);
  return {context, calls};
}
test('flushes publish buffers by platform, not their compound map key', async () => {
  const {context, calls} = setup({publishDraftBuffers: new Map([['account.script.douyin', {dirty: true}]])});
  await context.window.prepareWorkbenchUpdate();
  assert.deepEqual(calls, ['douyin', 'selection']);
});
test('failed editor saves block update', async () => {
  const {context} = setup({rewriteDraftDirty: true});
  await assert.rejects(context.window.prepareWorkbenchUpdate(), /保存失败/);
});
test('unsaved settings are preserved, without invoking discard confirmation', async () => {
  const {context} = setup({window: {settingsModule: {hasUnsavedChanges: () => true}}});
  await assert.rejects(context.window.prepareWorkbenchUpdate(), /未保存/);
});

const updateSource = fs.readFileSync('static/updates.js', 'utf8');
function updateDialog() {
  function node() {
    const classes = new Set();
    const handlers = {};
    return {textContent: '', open: false, dataset: {},
      classList: {toggle(name, value) { value ? classes.add(name) : classes.delete(name); }, remove(name) { classes.delete(name); }, contains: name => classes.has(name)},
      addEventListener(name, fn) { handlers[name] = fn; },
      fire(name) { return handlers[name]?.({}); },
      setAttribute() {}, removeAttribute() {}, contains() { return false; },
      showModal() { this.open = true; }, close() { this.open = false; this.fire('close'); }};
  }
  const elements = Object.fromEntries(['current', 'latest', 'checked', 'notes', 'message', 'check', 'copy', 'download', 'icon', 'title', 'subtitle', 'distribution', 'notesTitle', 'action', 'actionTitle', 'actionHint', 'fallback', 'prompt'].map(key => {
    const element = node(); element.dataset.update = key; return [key, element];
  }));
  const dialog = node(), entry = node(), label = node(), close = node();
  dialog.querySelectorAll = () => Object.values(elements);
  dialog.querySelector = () => close;
  let status = {current: {version: '0.1.0', development: true}, latest: {tag: 'v0.1.0', notes: 'release'}, checkedAt: 1, checkError: 'Git 操作失败', available: false, job: {}, operationToken: 'test'};
  let finish;
  vm.runInNewContext(updateSource, {
    document: {documentElement: node(), getElementById: id => id === 'workbenchUpdateButton' ? entry : id === 'workbenchVersionLabel' ? label : null,
      createElement: () => dialog, body: {append() {}}, addEventListener() {}, querySelectorAll: () => []},
    window: {}, location: {reload() {}}, AbortSignal, setTimeout: () => 1, clearTimeout() {},
    fetch: async url => {
      if (url.endsWith('/check')) return new Promise(resolve => { finish = result => { status = result; resolve({ok: true, json: async () => result}); }; });
      return {ok: true, json: async () => status};
    },
  });
  return {elements, entry, close, status, finish: result => finish(result)};
}
const settle = () => new Promise(resolve => setImmediate(resolve));
test('opening the dialog does not replay a stored check failure as a red error', async () => {
  const ui = updateDialog(); await settle(); ui.entry.fire('click'); await settle();
  assert.equal(ui.elements.message.classList.contains('is-error'), false);
  assert.match(ui.elements.message.textContent, /暂时无法检查/);
  assert.equal(ui.elements.copy.hidden, true);
});
test('manual check shows progress, reports its failure, and reopening clears the red alert', async () => {
  const ui = updateDialog(); await settle(); ui.entry.fire('click'); await settle();
  const pending = ui.elements.check.fire('click'); await settle();
  assert.match(ui.elements.message.textContent, /正在检查/);
  assert.equal(ui.elements.message.classList.contains('is-error'), false);
  assert.equal(ui.elements.check.disabled, true);
  ui.finish(ui.status); await pending;
  assert.equal(ui.elements.message.classList.contains('is-error'), true);
  assert.match(ui.elements.message.textContent, /检查失败/);
  ui.close.fire('click'); ui.entry.fire('click'); await settle();
  assert.equal(ui.elements.message.classList.contains('is-error'), false);
});
test('successful manual check clears the stored error and enables the available update', async () => {
  const ui = updateDialog(); await settle();
  const pending = ui.elements.check.fire('click'); await settle();
  ui.finish({...ui.status, checkError: '', available: true}); await pending;
  assert.equal(ui.elements.message.classList.contains('is-error'), false);
  assert.equal(ui.elements.copy.hidden, false);
});

for (const distribution of ['source', 'desktop']) {
  test(`${distribution}: available release shows the matching action; latest hides upgrade controls`, async () => {
    const ui = updateDialog(); await settle();
    let pending = ui.elements.check.fire('click'); await settle();
    const latest = {tag: 'v0.2.0', notes: 'Release notes', downloadUrl: 'https://example.com/app.dmg'};
    ui.finish({...ui.status, distribution, checkError: '', available: true, latest}); await pending;
    assert.equal(ui.elements.title.textContent, '发现新版本');
    assert.equal(ui.elements.action.hidden, false);
    assert.equal(ui.elements.copy.hidden, distribution === 'desktop');
    assert.equal(ui.elements.download.hidden, distribution !== 'desktop');
    if (distribution === 'desktop') assert.equal(ui.elements.download.href, latest.downloadUrl);
    pending = ui.elements.check.fire('click'); await settle();
    ui.finish({...ui.status, distribution, checkError: '', available: false, latest, current: {version: '0.2.0'}}); await pending;
    assert.equal(ui.elements.title.textContent, '已是最新版本');
    assert.equal(ui.elements.action.hidden, true);
    assert.equal(ui.elements.copy.hidden, true);
    assert.equal(ui.elements.download.hidden, true);
  });
}
test('missing release and failed checks never claim the installed version is latest', async () => {
  const ui = updateDialog(); await settle();
  assert.equal(ui.elements.title.textContent, '暂时无法检查更新');
  const pending = ui.elements.check.fire('click'); await settle();
  ui.finish({...ui.status, checkError: '', latest: null}); await pending;
  assert.equal(ui.elements.title.textContent, '暂无正式版本');
});
