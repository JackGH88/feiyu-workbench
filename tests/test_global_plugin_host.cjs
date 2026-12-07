const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/plugin-host.js', 'utf8');
const deferred = () => { let resolve; const promise = new Promise(r => resolve = r); return {promise, resolve}; };
class Node {
  constructor(tag = '') { this.tagName = tag; this.children = []; this.events = {}; this.dataset = {}; this.attrs = {}; this.classList = {add(){}, remove(){}}; }
  set textContent(value) { this.text = value; this.children = []; }
  get textContent() { return (this.text || '') + this.children.map(n => n.textContent).join(''); }
  appendChild(node) { this.children.push(node); node.parent = this; return node; }
  append(...nodes) { nodes.forEach(n => this.appendChild(n)); }
  replaceChildren(...nodes) { this.children = []; this.text = ''; this.append(...nodes); }
  setAttribute(key, value) { this.attrs[key] = value; }
  removeAttribute(key) { delete this.attrs[key]; }
  addEventListener(type, fn) { this.events[type] = fn; }
  async fire(type) { return this.events[type]?.({preventDefault(){}}); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(n => n !== this); }
  showModal() { this.open = true; }
  close() { this.open = false; this.events.close?.(); }
  focus() {}
  querySelector() { return null; }
}
const descendants = node => [node, ...node.children.flatMap(descendants)];
function setup() {
  let account = 'a', accept = true, handler;
  let items = [{id: 'demo', name: '示例插件', installed: true, enabled: true}];
  const requests = [], prompts = [], events = [], listeners = {}, revisions = [], restarts = [];
  const root = new Node(), body = new Node();
  const document = {readyState: 'loading', visibilityState: 'visible', body, head: new Node(),
    createElement: tag => new Node(tag), createTextNode: text => { const n = new Node(); n.textContent = text; return n; },
    createDocumentFragment: () => new Node(), getElementById: id => id === 'pluginsContent' ? root : null,
    querySelectorAll: () => [], querySelector: () => null, addEventListener(type, fn) { listeners[type] = fn; }};
  const box = {document, console, AbortController, FormData, CustomEvent: class {constructor(type){this.type = type;}},
    WorkbenchScriptContext: () => ({accountId: account}), addEventListener(type, fn){listeners[type] = fn;},
    dispatchEvent: event => events.push(event.type), confirm: text => {prompts.push(text); return accept;},
    localStorage: {setItem(key, newValue){revisions.push({key, newValue});}},
    WorkbenchRestart: {start(){restarts.push(true);}},
    setTimeout(){}, clearTimeout(){}, showToast(){}, location: {reload(){}},
    fetch: async (url, options) => { requests.push({url, options}); return handler ? handler(url, options) : {ok:true, json: async () => ({plugins:items})}; }};
  box.window = box;
  vm.runInNewContext(source, box);
  return {host:box.WorkbenchPlugins, document, root, body, requests, prompts, events, listeners, revisions, restarts,
    account(value){account = value;}, accept(value){accept = value;}, items(value){items = value;}, handler(value){handler = value;}};
}
const find = (node, predicate) => descendants(node).find(predicate);

test('host confirms old detail uninstall, cancel stops success path, new endpoint retains account query', async () => {
  const s = setup(); let detail;
  s.host.registerPlugin({id:'demo', hostApiVersion:'1', renderDetail(_, host){detail = host;}});
  await s.host.refreshAll();
  await find(s.root, n => n.className === 'pm-card-details').fire('click');
  s.accept(false); const count = s.requests.length;
  await assert.rejects(detail.api.uninstall('demo'), e => e.code === 'cancelled');
  assert.equal(s.requests.length, count);
  for (const text of ['所有工作台', '凭据', '任务数据', '媒体文件', '均保留', '重新安装后默认停用']) assert.ok(s.prompts[0].includes(text));
  s.accept(true);
  s.items([{id:'demo', installed:false, enabled:false}]);
  await detail.api.uninstall('demo');
  const request = s.requests.find(r => r.options.method === 'POST');
  assert.equal(request.url, '/api/plugins/packages/demo/uninstall?accountId=a');
  assert.deepEqual(JSON.parse(request.options.body), {confirmed:true});
  assert.equal(s.host.isAvailable('demo'), false);
  assert.equal(s.requests.at(-1).options.method, 'GET');
});

test('install and import refresh global views; credentials and toggles keep current account endpoints', async () => {
  const s = setup(); await s.host.refreshAll();
  for (const mutate of [() => s.host.api.install('demo'), () => s.host.api.confirmPackage('token')]) {
    const before = s.requests.length; await mutate();
    assert.equal(s.requests.length, before + 2);
    assert.equal(s.requests.at(-1).url, '/api/plugins?accountId=a');
  }
  await s.host.api.enable('demo'); await s.host.api.disable('demo'); await s.host.api.setCredential('demo', 'secret');
  assert.deepEqual(s.requests.slice(-3).map(r => r.url), ['/api/plugins/demo/enable?accountId=a', '/api/plugins/demo/disable?accountId=a', '/api/plugins/demo/credentials?accountId=a']);
});

test('foreground refresh coalesces events, preserves unchanged detail, and updates changed package views', async () => {
  const s = setup(); let renders = 0;
  s.host.registerPlugin({id:'demo', hostApiVersion:'1', renderDetail(){renders++;}});
  s.listeners.DOMContentLoaded(); await s.host.refreshAll();
  await find(s.root, n => n.className === 'pm-card-details').fire('click');
  assert.equal(renders, 1);
  const before = s.requests.length, eventCount = s.events.length;
  const held = deferred(); s.handler(() => held.promise);
  const refreshing = s.listeners.focus(); s.listeners.visibilitychange();
  assert.equal(s.requests.length, before + 1);
  held.resolve({ok:true,json:async()=>({plugins:s.host.getViews()})}); await refreshing;
  assert.equal(renders, 1); assert.equal(s.events.length, eventCount);
  s.handler(null); s.items([{id:'demo', name:'示例插件', installed:false, enabled:false}]);
  await s.listeners.visibilitychange();
  assert.equal(s.host.isAvailable('demo'), false); assert.equal(renders, 2);
  s.document.visibilityState = 'hidden'; const count = s.requests.length;
  await s.listeners.focus(); assert.equal(s.requests.length, count);
});

test('stale details and in-flight package mutations cannot affect switched workspace', async () => {
  const s = setup(); let detail;
  s.host.registerPlugin({id:'demo', hostApiVersion:'1', renderDetail(_, host){detail = host;}});
  await s.host.refreshAll(); await find(s.root, n => n.className === 'pm-card-details').fire('click');
  const oldDetail = detail, held = deferred();
  s.handler(() => held.promise); const mutation = s.host.api.install('demo');
  s.account('b'); s.handler(null); s.items([]); await s.host.onAccountChange();
  const count = s.requests.length;
  held.resolve({ok:true, json:async()=>({installed:true})});
  await assert.rejects(mutation, e => e.code === 'stale_workspace');
  assert.equal(s.requests.length, count); assert.equal(s.host.getViews().length, 0);
  s.account('a'); await s.host.onAccountChange();
  await assert.rejects(oldDetail.api.uninstall('demo'), e => e.code === 'stale_workspace');
  assert.equal(s.prompts.length, 0);
});

test('import UI explains global install and waits for all tasks before restart', async () => {
  const s = setup(); await s.host.refreshAll();
  assert.equal(find(s.root, n => n.className === 'pm-subtitle').textContent, '插件统一安装和升级；启用状态、平台配置和任务数据按工作台独立保存。');
  await find(s.root, n => n.text === '导入插件').fire('click');
  const modal = s.body.children.at(-1);
  assert.ok(modal.textContent.includes('为所有工作台统一安装或升级'));
  s.handler(url => ({ok:true,json:async()=>url.includes('/check') ? {token:'token',action:'upgrade',manifest:{name:'插件',version:'2'}} : url.includes('/confirm') ? {restartRequired:true} : {plugins:[]}}));
  const file = find(modal, n => n.type === 'file'); file.files = [new Blob(['zip'])];
  await file.fire('change');
  assert.ok(modal.textContent.includes('等待所有工作台的任务结束后再重启'));
  const trust = find(modal, n => n.type === 'checkbox'); trust.checked = true; await trust.fire('change');
  await find(modal, n => n.text === '确认升级').fire('click');
  assert.ok(modal.textContent.includes('插件已为所有工作台导入'));
  assert.ok(modal.textContent.includes('等待所有工作台的任务结束后再重启'));
});

test('rejected global uninstall preserves views and does not refresh as a success', async () => {
  const s = setup(); await s.host.refreshAll();
  s.handler(() => ({ok:false, status:409, json:async()=>({detail:{code:'tasks_running', message:'任务尚未结束'}})}));
  const count = s.requests.length;
  await assert.rejects(s.host.api.uninstall('demo'), e => e.code === 'tasks_running');
  assert.equal(s.requests.length, count + 1);
  assert.equal(s.host.isAvailable('demo'), true);
});

test('failed foreground checks preserve views and an open detail; later checks recover', async () => {
  const s = setup(); let renders = 0;
  s.host.registerPlugin({id:'demo', hostApiVersion:'1', renderDetail(){renders++;}});
  s.listeners.DOMContentLoaded(); await s.host.refreshAll();
  await find(s.root, n => n.className === 'pm-card-details').fire('click');
  s.handler(() => {throw new Error('offline');});
  await s.listeners.focus();
  assert.equal(s.host.isAvailable('demo'), true); assert.equal(renders, 1);
  s.handler(null); s.items([]); await s.listeners.focus();
  assert.equal(s.host.getViews().length, 0);
  assert.equal(find(s.body, n => n.id === 'pluginDetailDialog').open, false);
});

for (const pendingVersion of [undefined, '2.0']) {
  test(`legacy migration notice and single restart action in card/detail (pendingVersion=${pendingVersion})`, async () => {
    const s = setup();
    s.items([{id:'demo', name:'示例插件', installed:true, enabled:true, migrationPending:true, restartRequired:true, pendingVersion}]);
    await s.host.refreshAll();
    await find(s.root, n => n.className === 'pm-card-details').fire('click');
    const detail = find(s.body, n => n.id === 'pluginDetailDialog');
    for (const container of [s.root, detail]) {
      const notices = descendants(container).filter(n => n.className === 'pm-callout');
      assert.equal(notices.length, 1);
      assert.ok(notices[0].textContent.includes('等待旧版任务结束'));
      assert.ok(notices[0].textContent.includes('所有工作台的任务结束后再重启'));
      assert.ok(notices[0].textContent.includes('完成全局插件迁移'));
      if (pendingVersion) assert.ok(notices[0].textContent.includes(pendingVersion));
      const buttons = descendants(container).filter(n => n.className?.includes('pm-restart-button'));
      assert.equal(buttons.length, 1);
      await buttons[0].fire('click');
    }
    assert.equal(s.restarts.length, 2);
  });
}

test('successful package changes notify other workspace tabs without remounting unchanged detail', async () => {
  const sender = setup(), receiver = setup(); let renders = 0;
  receiver.account('b');
  receiver.host.registerPlugin({id:'demo', hostApiVersion:'1', renderDetail(){renders++;}});
  receiver.listeners.DOMContentLoaded(); await receiver.host.refreshAll();
  await find(receiver.root, n => n.className === 'pm-card-details').fire('click');
  for (const mutate of [() => sender.host.api.install('demo'), () => sender.host.api.confirmPackage('token'), () => sender.host.api.uninstall('demo')]) {
    const before = sender.revisions.length;
    await mutate(); assert.equal(sender.revisions.length, before + 1);
    await receiver.listeners.storage(sender.revisions.at(-1));
    assert.equal(receiver.requests.at(-1).url, '/api/plugins?accountId=b');
    assert.equal(renders, 1);
  }
  assert.equal(new Set(sender.revisions.map(r => r.newValue)).size, 3);
  receiver.items([{id:'demo', installed:false, enabled:false}]);
  await sender.host.api.uninstall('demo');
  await receiver.listeners.storage(sender.revisions.at(-1));
  assert.equal(receiver.host.isAvailable('demo'), false); assert.equal(renders, 2);
  const count = sender.revisions.length;
  await sender.host.api.enable('demo'); await sender.host.api.setCredential('demo', 'key');
  sender.accept(false); await assert.rejects(sender.host.api.uninstall('demo'));
  sender.handler(() => ({ok:false, status:409, json:async()=>({detail:{message:'busy'}})}));
  await assert.rejects(sender.host.api.install('demo'));
  assert.equal(sender.revisions.length, count, 'account changes, cancellation and errors do not emit global revisions');
});

test('package revision during an in-flight check triggers a follow-up; hidden tabs wait for visibility', async () => {
  const s = setup(); s.listeners.DOMContentLoaded(); await s.host.refreshAll();
  const held = deferred(), before = s.requests.length;
  s.handler(() => held.promise);
  const refreshing = s.listeners.focus();
  const revision = {key:'workbench.plugins.global-revision', newValue:'next'};
  s.listeners.storage(revision);
  assert.equal(s.requests.length, before + 1);
  s.handler(null); s.items([]);
  held.resolve({ok:true,json:async()=>({plugins:[{id:'demo', installed:true, enabled:true}]})});
  await refreshing;
  assert.equal(s.requests.length, before + 2);
  assert.equal(s.host.getViews().length, 0);
  s.document.visibilityState = 'hidden'; const count = s.requests.length;
  await s.listeners.storage(revision); assert.equal(s.requests.length, count);
  s.document.visibilityState = 'visible'; await s.listeners.visibilitychange();
  assert.equal(s.requests.length, count + 1);
  await s.listeners.storage({key:'unrelated', newValue:'x'});
  await s.listeners.storage({key:revision.key, newValue:null});
  assert.equal(s.requests.length, count + 1);
});
