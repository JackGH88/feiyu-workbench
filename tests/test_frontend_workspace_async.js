import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

class FakeClassList {
  constructor() { this.values = new Set(); }
  add(value) { this.values.add(value); }
  remove(value) { this.values.delete(value); }
  contains(value) { return this.values.has(value); }
  toggle(value, force) {
    const enabled = force === undefined ? !this.values.has(value) : Boolean(force);
    if (enabled) this.values.add(value);
    else this.values.delete(value);
    return enabled;
  }
}

class FakeStyle {
  constructor() { this.setCalls = []; }
  setProperty(name, value) {
    this[name] = String(value);
    this.setCalls.push([name, String(value)]);
  }
}

class FakeElement {
  constructor(name) {
    this.name = name;
    this.listeners = new Map();
    this.children = [];
    this.dataset = {};
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this._childrenBySelector = new Map();
    this.value = "";
    this.textContent = "";
    this._className = "";
    this.parentElement = null;
    this.hidden = false;
    this.disabled = false;
    this.scrollTop = 0;
    this.currentTime = 0;
    this.duration = Number.NaN;
    this.paused = true;
    this.style = new FakeStyle();
    this.boundingRect = null;
  }

  set className(value) {
    this._className = String(value);
    this.classList.values = new Set(this._className.split(/\s+/).filter(Boolean));
  }

  get className() { return this._className; }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  append(...children) {
    children.forEach((child) => { child.parentElement = this; });
    this.children.push(...children);
  }
  remove() {
    if (!this.parentElement) return;
    this.parentElement.children = this.parentElement.children.filter((child) => child !== this);
    this.parentElement = null;
  }
  contains(node) {
    return this === node || this.children.some((child) => child.contains(node));
  }
  replaceChildren(...children) {
    this.children.forEach((child) => { child.parentElement = null; });
    this.children = [];
    this.append(...children);
  }
  focus() { document.activeElement = this; }
  select() { this.selectionStart = 0; this.selectionEnd = this.value.length; }
  blur() {
    if (document.activeElement === this) document.activeElement = document.body;
  }
  play() {
    this.paused = false;
    this.dispatchEvent({ type: "play" });
    return Promise.resolve();
  }
  pause() {
    this.paused = true;
    this.dispatchEvent({ type: "pause" });
  }
  click() { return Promise.all(this.dispatchEvent({ type: "click", target: this })); }
  setPointerCapture() {}
  releasePointerCapture() {}
  getBoundingClientRect() {
    return this.boundingRect || { left: 20, width: 200, right: 220, top: 0, bottom: 24, height: 24 };
  }
  dispatchEvent(event) {
    return (this.listeners.get(event.type) || []).map((listener) => listener(event));
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  getAttribute(name) { return this.attributes.get(name) || null; }
  closest(selector) {
    if (selector === ".account-switcher-popover") return this._childrenBySelector.get(`closest:${selector}`) || null;
    if (selector === "button[data-stage]" && this.dataset.stage) return this;
    if (selector === "[data-move-account-id]" && this.dataset.moveAccountId) return this;
    return this.querySelector(`closest:${selector}`);
  }
  querySelector(selector) {
    if (!this._childrenBySelector.has(selector)) this._childrenBySelector.set(selector, new FakeElement(`${this.name} ${selector}`));
    return this._childrenBySelector.get(selector);
  }
  querySelectorAll(selector) {
    const descendants = this.children.flatMap((child) => [child, ...child.querySelectorAll("*")]);
    if (selector === "*") return descendants;
    if (selector === "button[data-stage]") return descendants.filter((item) => item.dataset.stage);
    if (selector.startsWith(".")) return descendants.filter((item) => item.classList.contains(selector.slice(1)));
    if (/^[a-z]+$/i.test(selector)) return descendants.filter((item) => item.name === `<${selector}>`);
    return [];
  }
}

const elements = new Map();
function elementFor(selector) {
  if (!elements.has(selector)) elements.set(selector, new FakeElement(selector));
  return elements.get(selector);
}

function buildSplitV10Dom() {
  const splitStage = elementFor("#splitStage");
  splitStage.className = "workflow-stage editor";
  const splitWorkbench = elementFor("#splitWorkbench");
  splitWorkbench.className = "workbench";
  splitWorkbench.dataset.visiblePanels = "video transcript";

  const splitVideoPanel = elementFor("#splitVideoPanel");
  splitVideoPanel.className = "panel video-panel";
  const video = new FakeElement(".video");
  video.className = "video";
  const duration = new FakeElement(".duration");
  duration.className = "duration";
  elements.set("#splitVideoPanel .duration", duration);
  video._childrenBySelector.set(".duration", duration);
  video.append(elementFor("#splitVideo"), elementFor("#splitPlaybackToggle"), duration);
  splitVideoPanel.append(video);

  const splitTranscriptPanel = elementFor("#splitTranscriptPanel");
  splitTranscriptPanel.className = "panel source-panel";
  splitTranscriptPanel.append(elementFor("#splitTranscript"));
  splitWorkbench.append(splitVideoPanel, splitTranscriptPanel);

  const timeline = new FakeElement(".timeline");
  timeline.className = "timeline";
  const track = elementFor("#splitTrack");
  track.className = "track";
  track.boundingRect = { left: 20, width: 200, right: 220, top: 0, bottom: 24, height: 24 };
  const clock = new FakeElement(".clock");
  clock.className = "clock";
  elements.set("#splitTrack .clock", clock);
  const ticks = new FakeElement(".ticks");
  ticks.className = "ticks";
  elements.set("#splitTrack .ticks", ticks);
  const playheadLabel = elementFor("#splitPlayhead span");
  const playhead = elementFor("#splitPlayhead");
  playhead.className = "playhead";
  playhead._childrenBySelector.set("span", playheadLabel);
  playhead.append(playheadLabel);
  const waveform = elementFor("#splitWaveform");
  waveform.boundingRect = { left: 96, width: 119, right: 215, top: 0, bottom: 24, height: 24 };
  track._childrenBySelector.set(".clock", clock);
  track.append(clock, ticks, waveform, playhead);
  timeline.append(track);
  splitStage.append(splitWorkbench, timeline);

  elementFor("#promptModal").hidden = true;
}

buildSplitV10Dom();

const documentListeners = new Map();
const document = {
  body: new FakeElement("document.body"),
  activeElement: null,
  querySelector: (selector) => [".split-video-panel", ".split-transcript-panel", ".split-rewrite-panel"].includes(selector)
    ? null
    : elementFor(selector),
  querySelectorAll: () => [],
  createElement: (tagName) => new FakeElement(`<${tagName}>`),
  addEventListener(type, listener) {
    const listeners = documentListeners.get(type) || [];
    listeners.push(listener);
    documentListeners.set(type, listeners);
  },
  removeEventListener(type, listener) {
    documentListeners.set(type, (documentListeners.get(type) || []).filter((item) => item !== listener));
  },
  dispatchEvent(event) {
    for (const listener of documentListeners.get(event.type) || []) listener(event);
  },
};

const fetchCalls = [];
let fetchOverride = null;
const resizeObservers = [];
class FakeResizeObserver {
  constructor(callback) {
    this.callback = callback;
    this.observed = [];
    resizeObservers.push(this);
  }
  observe(element) { this.observed.push(element); }
  trigger() { this.callback(this.observed.map((target) => ({ target }))); }
}
const timeoutCallbacks = new Map();
let nextTimeoutId = 0;
const localStorageEntries = new Map();
function response(payload) {
  return { ok: true, json: async () => payload };
}
function fetch(url, options = {}) {
  fetchCalls.push({ url, options });
  if (fetchOverride) return fetchOverride(url, options);
  if (url === "/api/accounts" && !options.method) return Promise.resolve(response({ items: [] }));
  throw new Error(`Unexpected fetch: ${options.method || "GET"} ${url}`);
}

const sandbox = {
  console,
  document,
  fetch,
  localStorage: {
    getItem: (key) => localStorageEntries.get(key) ?? null,
    setItem: (key, value) => localStorageEntries.set(key, String(value)),
    removeItem: (key) => localStorageEntries.delete(key),
  },
  confirm: () => true,
  navigator: { clipboard: { readText: async () => "" } },
  matchMedia: () => ({ matches: true }),
  ResizeObserver: FakeResizeObserver,
  resizeObservers,
  setTimeout(callback, delay) {
    const timeoutId = ++nextTimeoutId;
    timeoutCallbacks.set(timeoutId, { callback, delay });
    return timeoutId;
  },
  clearTimeout(timeoutId) { timeoutCallbacks.delete(timeoutId); },
  requestAnimationFrame(callback) {
    const frame = ++sandbox.animationFrameId;
    sandbox.animationFrames.set(frame, callback);
    return frame;
  },
  cancelAnimationFrame(frame) { sandbox.animationFrames.delete(frame); },
  animationFrameId: 0,
  animationFrames: new Map(),
};
/* app.js reacts to the sidebar's module changes, so the harness keeps those listeners. */
const windowListeners = new Map();
sandbox.addEventListener = (type, listener) => {
  const listeners = windowListeners.get(type) || [];
  listeners.push(listener);
  windowListeners.set(type, listeners);
};
sandbox.dispatchWindowEvent = (type, detail) => {
  for (const listener of windowListeners.get(type) || []) listener({ type, detail });
};
sandbox.flushTimers = () => {
  const callbacks = [...timeoutCallbacks.values()].map(({ callback }) => callback);
  timeoutCallbacks.clear();
  callbacks.forEach((callback) => callback());
};
sandbox.pendingTimerDelays = () => [...timeoutCallbacks.values()].map(({ delay }) => delay);
sandbox.cancelTimers = () => timeoutCallbacks.clear();
sandbox.runTimersAt = (delay) => {
  const matching = [...timeoutCallbacks.entries()].filter(([, entry]) => entry.delay === delay);
  matching.forEach(([id]) => timeoutCallbacks.delete(id));
  matching.forEach(([, entry]) => entry.callback());
  return matching.length;
};
sandbox.window = sandbox;

const source = fs.readFileSync("static/app.js", "utf8");
const testBridge = `
globalThis.__workspaceBridge = {
  seed({ accountItems, accountId, scriptId = null, script = null, scriptItems = [] }) {
    accounts = accountItems;
    scripts = scriptItems;
    activeAccountId = accountId;
    activeScriptId = scriptId;
    activeScript = script;
    pendingScriptId = null;
  },
  selectScript,
  loadAccounts,
  bootstrapWorkspace,
  openNewTaskForm,
  selectModule(module) {
    window.dispatchWindowEvent("workspace-module-change", { module });
  },
  selectScriptStatusFilter,
  renderScriptList,
  renderScriptActions: renderDeleteScriptControl,
  renderAccountList,
  toggleAccountSidebar,
  restoreAccountSidebar,
  loadAccountRewritePrompt,
  openPromptSettings,
  selectRewritePromptTemplate,
  saveAccountRewritePrompt,
  stripStructureDash,
  normalizeStructureSections,
  state: () => ({
    accounts, activeAccountId, activeScriptId, activeScript, scripts, activeSystemPrompt,
    rewritePromptTemplates, selectedRewritePromptTemplateId, promptModalTemplateId,
  }),
};
globalThis.__splitBridge = {
  renderSplitWorkbench,
  syncSplitVideoColumnSize,
  applySplitCompatibilityUpdate,
  setSplitActiveTime,
  configureLinkEditor,
  configureBlankEditor,
  renderStage,
  scriptStageLabel,
  setSplitStageAvailable,
  state: () => ({ activeTime, splitPanelVisibility, splitAnimationFrame, splitCompatibilityPollTimer }),
};
globalThis.__titleBridge = {
  renderTitleState,
  loadTitleStateForScript,
  generateTitles,
  resumeTitleGenerationPolling,
  selectTitleCandidate,
  savePublishDraft,
  restoreSelectedTitle,
  openTitlePromptSettings,
  saveTitlePromptSettings,
  renderTitleStateFor({ script, source }) {
    activeScript = script;
    titleSource = source;
    renderTitleState();
  },
  state: () => ({ titleState, titleSource }),
};
`;
vm.runInNewContext(`${source}\n${testBridge}`, sandbox, { filename: "static/app.js" });
await new Promise((resolve) => setImmediate(resolve));

// A first visit starts on the compact rail. Only an explicit expanded choice is
// restored as open; every other stored value falls back to collapsed.
{
  const accountSidebarLayout = elementFor(".tool-layout");
  const accountSidebarToggle = elementFor("#toggleAccountSidebar");
  assert.equal(accountSidebarLayout.classList.contains("is-account-collapsed"), true,
    "a fresh workspace starts with the account rail collapsed");
  assert.equal(accountSidebarToggle.getAttribute("aria-label"), "展开账号栏",
    "the bottom control offers expansion on first visit");

  sandbox.__workspaceBridge.toggleAccountSidebar();
  assert.equal(accountSidebarLayout.classList.contains("is-account-collapsed"), false,
    "the bottom control expands the rail");
  assert.equal(localStorageEntries.get("accountSidebarCollapsed"), "false",
    "expanding persists the explicit open choice");
  sandbox.runTimersAt(120);

  sandbox.__workspaceBridge.restoreAccountSidebar();
  assert.equal(accountSidebarLayout.classList.contains("is-account-collapsed"), false,
    "a saved open choice survives a reload");

  localStorageEntries.set("accountSidebarCollapsed", "true");
  sandbox.__workspaceBridge.restoreAccountSidebar();
  assert.equal(accountSidebarLayout.classList.contains("is-account-collapsed"), true,
    "a saved collapsed choice survives a reload");

  localStorageEntries.delete("accountSidebarCollapsed");
  sandbox.__workspaceBridge.restoreAccountSidebar();
  assert.equal(accountSidebarLayout.classList.contains("is-account-collapsed"), true,
    "a missing preference falls back to collapsed");

  // Existing account interaction cases below assume the full rail.
  sandbox.__workspaceBridge.toggleAccountSidebar();
  sandbox.runTimersAt(120);
  assert.equal(accountSidebarLayout.classList.contains("is-account-collapsed"), false,
    "the remaining account cases start from the expanded rail");
}

localStorageEntries.set("workspaceActiveSelection.v1", JSON.stringify({ accountId: "account-restored", scriptId: "script-third" }));
fetchOverride = (url) => {
  if (url === "/api/accounts") return Promise.resolve(response({ items: [
    { id: "account-first", name: "第一账号", platform: "douyin" },
    { id: "account-restored", name: "恢复账号", platform: "douyin" },
  ] }));
  if (url === "/api/accounts/account-restored/scripts") return Promise.resolve(response({ items: [
    { id: "script-first", accountId: "account-restored", source: "blank", stage: "edit", title: "第一条" },
    { id: "script-second", accountId: "account-restored", source: "blank", stage: "edit", title: "第二条" },
    { id: "script-third", accountId: "account-restored", source: "blank", stage: "edit", title: "第三条" },
  ] }));
  if (url === "/api/scripts/script-third/panel-state") return Promise.resolve(response({
    script: { id: "script-third", accountId: "account-restored", source: "blank", stage: "edit", title: "第三条" },
    task: null,
    coverState: { state: {} },
    titleState: { state: null, source: null, sourceReady: true },
  }));
  throw new Error(`Unexpected restored-selection fetch: ${url}`);
};
await sandbox.__workspaceBridge.loadAccounts();
assert.equal(sandbox.__workspaceBridge.state().activeAccountId, "account-restored", "refresh restores the last valid account instead of the first account");
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, "script-third", "refresh restores the last valid script instead of the first script");

// Bootstrap keeps the workspace hidden until the selected script's durable title state arrives.
let resolveBootstrapTitleState;
localStorageEntries.set("workspaceActiveSelection.v1", JSON.stringify({ accountId: "bootstrap-account", scriptId: "bootstrap-script" }));
sandbox.__workspaceBridge.seed({ accountItems: [], accountId: null });
fetchOverride = (url) => {
  if (url === "/api/accounts") return Promise.resolve(response({ items: [{ id: "bootstrap-account", name: "启动账号", platform: "both" }] }));
  if (url === "/api/accounts/bootstrap-account/scripts") return Promise.resolve(response({ items: [{ id: "bootstrap-script", accountId: "bootstrap-account", source: "blank", content: "启动脚本", stage: "title", title: "启动脚本" }] }));
  if (url === "/api/scripts/bootstrap-script/panel-state") return new Promise((resolve) => { resolveBootstrapTitleState = () => resolve(response({
    script: { id: "bootstrap-script", accountId: "bootstrap-account", source: "blank", content: "启动脚本", stage: "title", title: "启动脚本" },
    task: null,
    coverState: { state: {} },
    titleState: { state: null, source: null, sourceReady: true },
  })); });
  throw new Error(`Unexpected bootstrap fetch: ${url}`);
};
document.body.classList.add("is-app-loading");
const bootstrapPromise = sandbox.__workspaceBridge.bootstrapWorkspace();
await new Promise((resolve) => setImmediate(resolve));
assert.equal(document.body.classList.contains("is-app-loading"), true, "bootstrap keeps the workspace hidden while title state is pending");
resolveBootstrapTitleState();
await bootstrapPromise;
assert.equal(document.body.classList.contains("is-app-loading"), false, "bootstrap reveals the workspace after title state resolves");

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-new", name: "新建账号", platform: "douyin" }],
  accountId: "account-new",
  scriptId: "selected-script",
  script: { id: "selected-script", accountId: "account-new", source: "blank", stage: "edit", title: "已选脚本" },
  scriptItems: [
    { id: "selected-script", accountId: "account-new", source: "blank", stage: "edit", title: "已选脚本" },
    { id: "other-script", accountId: "account-new", source: "blank", stage: "edit", title: "其他脚本" },
  ],
});
sandbox.__workspaceBridge.renderScriptList();
const scriptCardsBeforeCreation = elementFor("#historyList").children.slice();
const selectionBeforeCreation = localStorageEntries.get("workspaceActiveSelection.v1");
sandbox.__workspaceBridge.openNewTaskForm();
/* 创作 is its own sidebar entry: the creation panel owns the column without dropping the
   script the 脚本 page has open, and leaving it restores that editor untouched. */
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, "selected-script", "创作 keeps the open script selected");
assert.equal(elementFor("#downloadForm").hidden, false, "the creation panel is visible in 创作");
assert.equal(elementFor("#taskWorkspace").hidden, true, "创作 hides the script editor");
assert.equal(elementFor("#workspaceStageHeader").hidden, true, "创作 hides the stage header");
assert.equal(scriptCardsBeforeCreation.length, 2, "the script list renders both scripts");
assert.deepEqual(elementFor("#historyList").children, scriptCardsBeforeCreation, "创作 rebuilds nothing in the script list");
assert.ok(scriptCardsBeforeCreation.some((item) => item.attributes.get("aria-pressed") === "true"), "创作 keeps the open script selected in the list");
assert.equal(elementFor("#deleteScriptButton").hidden, false, "创作 keeps the open script's actions");
assert.equal(
  localStorageEntries.get("workspaceActiveSelection.v1"),
  selectionBeforeCreation,
  "创作 never clears the persisted script selection",
);

sandbox.__workspaceBridge.selectModule("scripts");
assert.equal(elementFor("#downloadForm").hidden, true, "脚本 hides the creation panel");
assert.equal(elementFor("#taskWorkspace").hidden, false, "the open script editor comes back unchanged");
assert.equal(elementFor("#workspaceStageHeader").hidden, false, "脚本 shows the stage header again");
assert.equal(elementFor("#workspaceEmpty").hidden, true, "a selected script leaves the empty card hidden");

// Deleting a selected script is deliberately a two-click action, so a first
// click cannot remove a script's saved draft by accident.
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-delete", name: "删除账号", platform: "douyin" }],
  accountId: "account-delete",
  scriptId: "delete-script",
  script: { id: "delete-script", accountId: "account-delete", source: "blank", content: "待删除正文", stage: "cover", title: "待删除脚本" },
  scriptItems: [
    { id: "delete-script", accountId: "account-delete", source: "blank", content: "待删除正文", stage: "cover", title: "待删除脚本" },
    { id: "keep-script", accountId: "account-delete", source: "blank", content: "保留正文", stage: "edit", title: "保留脚本" },
  ],
});
elementFor("#deleteScriptButton").textContent = "删除";
let deleteRequestCount = 0;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/delete-script" && options.method === "DELETE") {
    deleteRequestCount += 1;
    return Promise.resolve(response({ deletedScriptId: "delete-script" }));
  }
  if (url === "/api/scripts/keep-script/panel-state" && !options.method) {
    return Promise.resolve(response({
      script: { id: "keep-script", accountId: "account-delete", source: "blank", content: "保留正文", stage: "edit", title: "保留脚本" },
      task: null,
      coverState: { state: {} },
      titleState: { state: null, source: null, sourceReady: true },
    }));
  }
  throw new Error(`Unexpected delete fetch: ${options.method || "GET"} ${url}`);
};
await Promise.all(elementFor("#deleteScriptButton").dispatchEvent({ type: "click", target: elementFor("#deleteScriptButton") }));
assert.equal(deleteRequestCount, 0, "the first delete click only arms confirmation");
assert.equal(elementFor("#deleteScriptButton").textContent, "确认删除", "the armed button asks for explicit confirmation");
await Promise.all(elementFor("#deleteScriptButton").dispatchEvent({ type: "click", target: elementFor("#deleteScriptButton") }));
assert.equal(deleteRequestCount, 1, "the confirmation click deletes exactly the selected script");
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, "keep-script", "deleting the selected script opens the first remaining script");
assert.deepEqual(sandbox.__workspaceBridge.state().scripts.map((script) => script.id), ["keep-script"], "deleting a script leaves other script cards intact");
assert.equal(elementFor("#downloadForm").hidden, true, "deleting the active script keeps the workspace open for the next script");
assert.equal(elementFor("#rewriteStage").hidden, false, "the next blank script opens its edit stage");

// The move menu must keep its trigger and options inside the global menu-dismissal boundary.
sandbox.__workspaceBridge.seed({
  accountItems: [
    { id: "account-move-source", name: "来源账号", platform: "both" },
    { id: "account-move-target", name: "目标账号", platform: "both" },
  ],
  accountId: "account-move-source",
  scriptId: "move-script",
  script: { id: "move-script", accountId: "account-move-source", source: "blank", stage: "edit", title: "待移动脚本" },
  scriptItems: [{ id: "move-script", accountId: "account-move-source", source: "blank", stage: "edit", title: "待移动脚本" }],
});
elementFor("#scriptMoveControl").append(elementFor("#scriptMoveButton"), elementFor("#scriptMoveMenu"));
elementFor("#scriptActionsControl").append(elementFor("#scriptMoveControl"));
sandbox.__workspaceBridge.renderScriptActions();
await Promise.all(elementFor("#scriptMoveButton").dispatchEvent({ type: "click", target: elementFor("#scriptMoveButton") }));
assert.equal(elementFor("#scriptMoveMenu").hidden, false, "clicking the move trigger opens its account menu");
document.dispatchEvent({ type: "pointerdown", target: elementFor("#scriptMoveButton") });
await Promise.all(elementFor("#scriptMoveButton").dispatchEvent({ type: "click", target: elementFor("#scriptMoveButton") }));
assert.equal(elementFor("#scriptMoveMenu").hidden, true, "clicking an open move trigger closes its menu instead of reopening it");

// Account deletion is intentionally hidden behind a five-second press. The
// revealed red action must describe its permanent impact before deletion.
sandbox.__workspaceBridge.seed({
  accountItems: [
    { id: "unclassified", name: "未归类", platform: "both", isSystem: true },
    { id: "account-remove", name: "待删除账号", platform: "douyin", isSystem: false },
  ],
  accountId: "account-remove",
  scriptId: "account-script",
  script: { id: "account-script", accountId: "account-remove", source: "blank", stage: "edit", title: "账号脚本" },
  scriptItems: [{ id: "account-script", accountId: "account-remove", source: "blank", stage: "edit", title: "账号脚本" }],
});
sandbox.__workspaceBridge.renderAccountList();
const systemAccountRow = elementFor("#accountList").children[0];
const deletableAccountRow = elementFor("#accountList").children[1];
assert.equal(systemAccountRow.children.length, 1, "the system account has no management action");
assert.equal(deletableAccountRow.children.length, 3, "a user account has its card plus hidden edit and delete actions");
const accountRecord = deletableAccountRow.children[0];
const revealedEditButton = deletableAccountRow.children[1];
const revealedDeleteButton = deletableAccountRow.children[2];
assert.equal(accountRecord.classList.contains("has-account-action"), false, "the account card no longer reserves title space for a more button");

const accountLayout = elementFor(".tool-layout");
accountLayout.classList.add("is-account-collapsed");
await Promise.all(accountRecord.dispatchEvent({
  type: "pointerdown", target: accountRecord, button: 0, pointerId: 40, pointerType: "mouse", preventDefault() {},
}));
assert.equal(deletableAccountRow.classList.contains("is-delete-holding"), false,
  "a collapsed desktop account avatar never starts the delete hold");
await Promise.all(accountRecord.dispatchEvent({ type: "keydown", target: accountRecord, key: "Enter", preventDefault() {} }));
assert.equal(deletableAccountRow.classList.contains("is-delete-holding"), false,
  "keyboard long-hold is also disabled while the desktop account sidebar is collapsed");
accountLayout.classList.remove("is-account-collapsed");

let accountDeleteRequests = 0;
let accountRenameRequests = 0;
fetchOverride = (url, options = {}) => {
  if (url === "/api/accounts/account-remove/name" && options.method === "PATCH") {
    accountRenameRequests += 1;
    const payload = JSON.parse(options.body);
    if (payload.name === "失败名称") {
      return Promise.resolve({ ok: false, json: async () => ({ detail: { message: "账号名称暂不可用" } }) });
    }
    assert.deepEqual(payload, { name: "已编辑账号" }, "editing sends only the trimmed account name");
    return Promise.resolve(response({ id: "account-remove", name: "已编辑账号", platform: "douyin", isSystem: false }));
  }
  if (url === "/api/accounts/account-remove/deletion-summary") {
    return Promise.resolve(response({
      account: { id: "account-remove", name: "待删除账号" },
      scriptCount: 2,
      coverTemplateCount: 1,
    }));
  }
  if (url === "/api/accounts/account-remove" && options.method === "DELETE") {
    accountDeleteRequests += 1;
    return Promise.resolve(response({
      deletedAccountId: "account-remove",
      deletedScriptIds: ["account-script", "other-account-script"],
      deletedScriptCount: 2,
      deletedCoverTemplateCount: 1,
    }));
  }
  if (url === "/api/accounts") return Promise.resolve(response({ items: [
    { id: "unclassified", name: "未归类", platform: "both", isSystem: true },
  ] }));
  if (url === "/api/accounts/unclassified/scripts") return Promise.resolve(response({ items: [] }));
  throw new Error(`Unexpected account deletion fetch: ${options.method || "GET"} ${url}`);
};

accountLayout.classList.add("is-account-collapsed");
accountRecord._childrenBySelector.set("closest:.account-switcher-popover", elementFor("#accountSwitcherPopover"));
await Promise.all(accountRecord.dispatchEvent({
  type: "pointerdown", target: accountRecord, button: 0, pointerId: 41, pointerType: "mouse", preventDefault() {},
}));
assert.equal(deletableAccountRow.classList.contains("is-delete-holding"), true, "the full account card in the popover supports delete hold even with the sidebar collapsed");
accountLayout.classList.remove("is-account-collapsed");
const holdTimerEntry = [...timeoutCallbacks.entries()].find(([, timer]) => timer.delay === 5000);
assert.ok(holdTimerEntry, "the delete hold waits for exactly five seconds");
timeoutCallbacks.delete(holdTimerEntry[0]);
holdTimerEntry[1].callback();
assert.equal(deletableAccountRow.classList.contains("is-delete-revealed"), true, "finishing the hold reveals the red delete action");
assert.equal(revealedEditButton.textContent, "编辑", "the first revealed action edits the account");
assert.equal(revealedDeleteButton.textContent, "删除", "the revealed action uses the compact delete label");
await Promise.all(revealedEditButton.dispatchEvent({ type: "click", target: revealedEditButton }));
assert.equal(elementFor("#accountEditModal").hidden, false, "clicking edit opens the account name dialog");
assert.equal(elementFor("#accountEditNameInput").value, "待删除账号", "the dialog pre-fills the current account name");
elementFor("#accountEditNameInput").value = "  已编辑账号  ";
await Promise.all(elementFor("#saveAccountEditButton").dispatchEvent({ type: "click", target: elementFor("#saveAccountEditButton") }));
assert.equal(accountRenameRequests, 1, "saving edits makes one name-only update request");
assert.equal(sandbox.__workspaceBridge.state().accounts.find((item) => item.id === "account-remove").name, "已编辑账号", "the saved name updates the account list state");
const refreshedEditButton = elementFor("#accountList").children[1].children[1];
await Promise.all(refreshedEditButton.dispatchEvent({ type: "click", target: refreshedEditButton }));
elementFor("#accountEditNameInput").value = "失败名称";
await Promise.all(elementFor("#saveAccountEditButton").dispatchEvent({ type: "click", target: elementFor("#saveAccountEditButton") }));
assert.equal(elementFor("#accountEditModal").hidden, false, "a failed save keeps the edit dialog open");
assert.equal(elementFor("#accountEditNameInput").value, "失败名称", "a failed save preserves the edited name for correction");
assert.equal(sandbox.__workspaceBridge.state().accounts.find((item) => item.id === "account-remove").name, "已编辑账号", "a failed save leaves the persisted account name unchanged");
sandbox.__workspaceBridge.renderAccountList();
sandbox.__workspaceBridge.toggleAccountSidebar();
assert.equal(deletableAccountRow.classList.contains("is-delete-revealed"), false,
  "collapsing the account sidebar clears an already revealed delete action");
sandbox.__workspaceBridge.toggleAccountSidebar();
assert.equal(accountLayout.classList.contains("is-account-collapsed"), false,
  "the account sidebar can return to its expanded deletion-enabled state");
await Promise.all(accountRecord.dispatchEvent({
  type: "pointerdown", target: accountRecord, button: 0, pointerId: 41, pointerType: "mouse", preventDefault() {},
}));
const restoredHoldTimerEntry = [...timeoutCallbacks.entries()].find(([, timer]) => timer.delay === 5000);
timeoutCallbacks.delete(restoredHoldTimerEntry[0]);
restoredHoldTimerEntry[1].callback();
assert.equal([...timeoutCallbacks.values()].some(timer => timer.delay === 5000 || timer.delay === 750), false,
  "a completed hold has no reveal timeout or expiring click protection");
await Promise.all(accountRecord.dispatchEvent({ type: "pointerup", target: accountRecord, pointerId: 41 }));
let holdClickStopped = false;
await Promise.all(accountRecord.dispatchEvent({ type: "click", target: accountRecord, preventDefault() {}, stopPropagation() { holdClickStopped = true; } }));
assert.equal(holdClickStopped, true, "release click must not bubble to the popover close handler");
assert.equal(sandbox.__workspaceBridge.state().activeAccountId, "account-remove", "releasing a completed hold does not select a different account");
await Promise.all(accountRecord.dispatchEvent({ type: "pointerleave", target: accountRecord, pointerId: 41 }));
assert.equal(deletableAccountRow.classList.contains("is-delete-revealed"), true, "leaving after release keeps actions visible");
sandbox.resetAccountSwitcherInteraction();
assert.equal(deletableAccountRow.classList.contains("is-delete-revealed"), false, "closing the popover clears revealed actions");

// A fresh gesture clears suppression left by a browser that emitted no click.
for (const key of ["Enter", " "]) {
  await Promise.all(accountRecord.dispatchEvent({ type: "keydown", target: accountRecord, key, preventDefault() {} }));
  const timer = [...timeoutCallbacks.entries()].find(([, value]) => value.delay === 5000);
  assert.ok(timer, "keyboard hold uses the same five-second threshold");
  timeoutCallbacks.delete(timer[0]); timer[1].callback();
  await Promise.all(accountRecord.dispatchEvent({ type: "keyup", target: accountRecord, key, preventDefault() {} }));
  assert.equal(deletableAccountRow.classList.contains("is-delete-revealed"), true, "keyboard release preserves the actions");
  sandbox.resetAccountSwitcherInteraction();
}
await Promise.all(accountRecord.dispatchEvent({ type: "pointerdown", target: accountRecord, button: 0, pointerId: 43, pointerType: "touch", preventDefault() {} }));
await Promise.all(accountRecord.dispatchEvent({ type: "pointerup", target: accountRecord, pointerId: 43 }));
assert.equal([...timeoutCallbacks.values()].some(timer => timer.delay === 5000), false, "short touch cancels the pending hold");
assert.equal(deletableAccountRow.classList.contains("is-delete-revealed"), false);
await Promise.all(accountRecord.dispatchEvent({ type: "pointerdown", target: accountRecord, button: 0, pointerId: 44, pointerType: "mouse", preventDefault() {} }));
sandbox.resetAccountSwitcherInteraction();
assert.equal([...timeoutCallbacks.values()].some(timer => timer.delay === 5000), false, "closing while pressed cancels the pending hold");

await Promise.all(accountRecord.dispatchEvent({
  type: "pointerdown", target: accountRecord, button: 0, pointerId: 42, pointerType: "touch", preventDefault() {},
}));
const secondHoldTimer = [...timeoutCallbacks.entries()].find(([, timer]) => timer.delay === 5000);
timeoutCallbacks.delete(secondHoldTimer[0]);
secondHoldTimer[1].callback();
await Promise.all(accountRecord.dispatchEvent({ type: "pointerup", target: accountRecord, pointerId: 42 }));
let touchReleaseStopped = false;
await Promise.all(accountRecord.dispatchEvent({ type: "click", target: accountRecord, stopPropagation() { touchReleaseStopped = true; } }));
assert.equal(touchReleaseStopped, true, "touch release also cannot close the popover");
assert.equal(deletableAccountRow.classList.contains("is-delete-revealed"), true);

await Promise.all(revealedDeleteButton.dispatchEvent({ type: "click", target: revealedDeleteButton }));
assert.equal(elementFor("#accountDeleteModal").hidden, false, "clicking the revealed action opens the existing confirmation dialog");
assert.match(elementFor("#accountDeleteModalDescription").textContent, /2 个脚本/,
  "the confirmation dialog discloses how many scripts will be removed");
assert.equal(accountDeleteRequests, 0, "opening the confirmation dialog does not delete the account");
await Promise.all(elementFor("#confirmAccountDeleteButton").dispatchEvent({ type: "click", target: elementFor("#confirmAccountDeleteButton") }));
assert.equal(accountDeleteRequests, 1, "confirming sends exactly one account deletion request");
assert.equal(sandbox.__workspaceBridge.state().activeAccountId, "unclassified", "deleting the active account selects the remaining system account");

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-link-delete", name: "链接删除账号", platform: "douyin" }],
  accountId: "account-link-delete",
  scriptId: "link-delete-script",
  script: { id: "link-delete-script", accountId: "account-link-delete", source: "link", processingStatus: "ready", stage: "split", title: "链接脚本" },
  scriptItems: [{ id: "link-delete-script", accountId: "account-link-delete", source: "link", processingStatus: "ready", stage: "split", title: "链接脚本" }],
});
elementFor("#deleteScriptButton").disabled = false;
await Promise.all(elementFor("#deleteScriptButton").dispatchEvent({ type: "click", target: elementFor("#deleteScriptButton") }));
assert.equal(elementFor("#deleteScriptButton").textContent, "确认删除", "ready link scripts can arm the shared delete action");

let resolveTaskPoll;
fetchOverride = (url) => {
  if (url === "/api/scripts/processing-script/panel-state") {
    return Promise.resolve(response({
      script: { id: "processing-script", accountId: "account-a", source: "link", taskId: "task-a", processingStatus: "processing", stage: "edit", title: "处理中脚本" },
      task: { taskId: "task-a", phase: "transcribing", message: "正在转写口播稿" },
      coverState: { state: {} },
      titleState: { state: null, source: { title: "已提取视频标题", topics: [] }, sourceReady: true },
    }));
  }
  if (url === "/api/tasks/task-a") return new Promise((resolve) => { resolveTaskPoll = resolve; });
  throw new Error(`Unexpected processing fetch: ${url}`);
};
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-a", name: "A", platform: "douyin" }],
  accountId: "account-a",
});
elementFor("#editStageButton").dataset.stage = "edit";
elementFor("#splitStageButton").dataset.stage = "split";
elementFor("#titleStageButton").dataset.stage = "title";
elementFor("#coverStageButton").dataset.stage = "cover";
elementFor("#publishStageButton").dataset.stage = "publish";
elementFor("#stageNavigator").append(
  elementFor("#editStageButton"),
  elementFor("#splitStageButton"),
  elementFor("#titleStageButton"),
  elementFor("#coverStageButton"),
  elementFor("#publishStageButton"),
);
await sandbox.__workspaceBridge.selectScript("processing-script", "account-a");
assert.equal(elementFor("#downloadForm").hidden, true, "processing selection keeps the import form hidden");
assert.equal(elementFor("#taskWorkspace").hidden, false, "processing selection shows the workspace status surface");
assert.equal(elementFor("#taskStatusBar").hidden, false, "processing selection shows the task status card");
assert.equal(elementFor("#taskStatusBar").dataset.phase, "transcribing", "processing selection renders the task's real phase");
assert.equal(elementFor("#stageNavigator").hidden, true, "processing selection keeps every stage hidden even when a title source is ready");
assert.equal(elementFor("#titleStageButton").hidden, true, "processing selection never exposes the title button");
assert.equal(elementFor("#scriptWorkflowStatusControl").hidden, true, "processing selection hides the workflow status action");
assert.equal(elementFor("#deleteScriptButton").hidden, true, "processing selection hides the script delete action");
assert.equal(typeof resolveTaskPoll, "function", "processing selection resumes polling the linked task");

resolveTaskPoll(response({ taskId: "task-a", phase: "failed", message: "转写失败" }));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#taskStatusBar").hidden, false, "failed task keeps its failure card visible");
assert.equal(elementFor("#taskStatusBar").dataset.phase, "failed", "failed task renders failure phase");
assert.equal(elementFor("#taskStatusText").textContent, "转写失败", "failed task renders its real failure message");
assert.equal(elementFor("#scriptWorkflowStatusControl").hidden, true, "failed task hides the workflow status action");
assert.equal(elementFor("#deleteScriptButton").hidden, true, "failed task relies on its dedicated delete-task action instead of showing the duplicate script delete action");
assert.equal(elementFor("#deleteTaskButton").hidden, false, "failed task status retains its dedicated delete action");

let failedTaskDeleteRequests = 0;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/processing-script/task" && options.method === "DELETE") {
    failedTaskDeleteRequests += 1;
    return Promise.resolve(response({ deletedScriptId: "processing-script" }));
  }
  throw new Error(`Unexpected failed-task deletion fetch: ${options.method || "GET"} ${url}`);
};
await Promise.all(elementFor("#deleteTaskButton").dispatchEvent({ type: "click", target: elementFor("#deleteTaskButton") }));
assert.equal(failedTaskDeleteRequests, 1, "deleting a failed task sends its dedicated DELETE request");
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, null, "deleting a failed task clears the selected script");
assert.equal(elementFor("#workspaceEmpty").hidden, false, "deleting the last script shows the 脚本 empty card");
assert.equal(elementFor("#downloadForm").hidden, true, "the empty card replaces the creation panel outside 创作");
assert.equal(elementFor("#workspaceEmptyTitle").textContent, "已删除这条失败任务", "the empty card names what emptied the list");

elementFor("#workspaceEmptyCreateButton").dispatchEvent({ type: "click", target: elementFor("#workspaceEmptyCreateButton") });
assert.equal(elementFor("#downloadForm").hidden, false, "去创作 opens the creation panel");
assert.equal(elementFor("#workspaceEmpty").hidden, true, "去创作 leaves the empty card behind");

/* A filter that hides every script keeps the 脚本 column on the empty card, with its own copy. */
sandbox.__workspaceBridge.selectModule("scripts");
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-filter", name: "筛选账号", platform: "douyin" }],
  accountId: "account-filter",
  scriptId: "filter-script",
  script: { id: "filter-script", accountId: "account-filter", source: "blank", stage: "edit", workflowStatus: "pending", title: "待处理脚本" },
  scriptItems: [
    { id: "filter-script", accountId: "account-filter", source: "blank", stage: "edit", workflowStatus: "pending", title: "待处理脚本" },
  ],
});
sandbox.__workspaceBridge.renderScriptList();
sandbox.__workspaceBridge.selectScriptStatusFilter("published");
assert.equal(elementFor("#workspaceEmpty").hidden, false, "a filter with no matches shows the empty card");
assert.equal(elementFor("#workspaceEmptyTitle").textContent, "当前筛选下没有脚本", "the empty card names the active filter");
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, null, "a filter with no matches clears the selected script");
sandbox.__workspaceBridge.selectScriptStatusFilter("all");

let staleFailedTaskDeleteRequests = 0;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/stale-failed-script/panel-state") {
    return Promise.resolve(response({
      script: { id: "stale-failed-script", accountId: "account-a", source: "link", taskId: "stale-failed-task", processingStatus: "processing", stage: "edit", title: "状态尚未同步" },
      task: { taskId: "stale-failed-task", phase: "failed", message: "音频提取失败" },
      coverState: { state: {} },
      titleState: { state: null, source: null, sourceReady: true },
    }));
  }
  if (url === "/api/scripts/stale-failed-script/task" && options.method === "DELETE") {
    staleFailedTaskDeleteRequests += 1;
    return Promise.resolve(response({ deletedScriptId: "stale-failed-script" }));
  }
  throw new Error(`Unexpected stale failure fetch: ${options.method || "GET"} ${url}`);
};
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-a", name: "A", platform: "douyin" }],
  accountId: "account-a",
  scriptItems: [{ id: "stale-failed-script", accountId: "account-a", source: "link", taskId: "stale-failed-task", processingStatus: "processing", stage: "edit", title: "状态尚未同步" }],
});
await sandbox.__workspaceBridge.selectScript("stale-failed-script", "account-a");
assert.equal(sandbox.__workspaceBridge.state().activeScript.processingStatus, "failed", "a failed task normalizes the active script state before actions run");
assert.equal(elementFor("#scriptWorkflowStatusControl").hidden, true, "a stale failed task hides the workflow status action");
await Promise.all(elementFor("#deleteTaskButton").dispatchEvent({ type: "click", target: elementFor("#deleteTaskButton") }));
assert.equal(staleFailedTaskDeleteRequests, 1, "a stale failed task still sends its dedicated DELETE request");
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, null, "deleting a stale failed task returns to the new-script view");

fetchOverride = (url) => {
  if (url === "/api/scripts/blank-script/panel-state") {
    return Promise.resolve(response({
      script: { id: "blank-script", accountId: "account-b", source: "blank", content: "", stage: "edit", title: "空白脚本" },
      task: null,
      coverState: { state: {} },
      titleState: { state: null, source: null, sourceReady: true },
    }));
  }
  throw new Error(`Unexpected platform fetch: ${url}`);
};
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-b", name: "B", platform: "channels" }],
  accountId: "account-b",
});
await sandbox.__workspaceBridge.selectScript("blank-script", "account-b");
assert.equal(elementFor("#scriptWorkflowStatusControl").hidden, false, "selecting a saved blank script restores its workflow status action");
assert.equal(elementFor("#deleteScriptButton").hidden, false, "selecting a non-failed script restores its script delete action");

const selectedBlankScript = sandbox.__workspaceBridge.state().activeScript;
const nextBlankScript = { id: "slow-next-script", accountId: "account-b", source: "blank", stage: "edit", title: "下一个脚本" };
sandbox.__workspaceBridge.seed({
  accountItems: sandbox.__workspaceBridge.state().accounts,
  accountId: "account-b",
  scriptId: selectedBlankScript.id,
  script: selectedBlankScript,
  scriptItems: [selectedBlankScript, nextBlankScript],
});
sandbox.__workspaceBridge.renderScriptList();
const currentCard = elementFor("#historyList").children.find((card) => card.classList.contains("is-active"));
const requestsBeforeRepeatedClicks = fetchCalls.length;
for (let i = 0; i < 10; i += 1) {
  const clickResult = currentCard.click();
  assert.equal(elementFor("#scriptWorkflowStatusControl").hidden, false, "repeated selected-card clicks keep workflow actions visible");
  assert.equal(elementFor("#deleteScriptButton").hidden, false, "repeated selected-card clicks keep delete visible");
  await clickResult;
}
assert.equal(fetchCalls.length, requestsBeforeRepeatedClicks, "selected-card clicks do not reload or reset the workspace");

let resolvePendingWorkspace;
fetchOverride = (url) => {
  if (url === "/api/scripts/slow-next-script/panel-state") {
    return new Promise((resolve) => { resolvePendingWorkspace = resolve; });
  }
  throw new Error(`Unexpected pending workspace fetch: ${url}`);
};
const pendingSelection = sandbox.__workspaceBridge.selectScript("slow-next-script", "account-b");
const pendingCard = elementFor("#historyList").children.find((card) => !card.classList.contains("is-active"));
const requestsBeforePendingClicks = fetchCalls.length;
for (let i = 0; i < 10; i += 1) await pendingCard.click();
assert.equal(fetchCalls.length, requestsBeforePendingClicks, "repeated pending-card clicks reuse the ongoing selection");
await new Promise((resolve) => setImmediate(resolve));
for (const id of ["#newScriptButton", "#scriptWorkflowStatusControl", "#scriptMoveControl", "#deleteScriptButton"]) {
  assert.equal(elementFor(id).hidden, false, `${id} keeps its space while switching scripts`);
}
for (const id of ["#scriptWorkflowStatusButton", "#scriptMoveButton", "#deleteScriptButton"]) {
  assert.equal(elementFor(id).disabled, true, `${id} cannot act on the previous script during loading`);
}
resolvePendingWorkspace(response({
  script: { id: "slow-next-script", accountId: "account-b", source: "blank", content: "", stage: "edit", title: "下一个脚本" },
  task: null,
  coverState: { state: {} },
  titleState: { state: null, source: null, sourceReady: true },
}));
await pendingSelection;
assert.equal(elementFor("#scriptWorkflowStatusControl").hidden, false, "a completed replacement script restores its workflow action after selection finishes");
assert.equal(elementFor("#deleteScriptButton").hidden, false, "a completed replacement script restores its delete action after selection finishes");
for (const id of ["#scriptWorkflowStatusButton", "#scriptMoveButton", "#deleteScriptButton"]) {
  assert.equal(elementFor(id).disabled, false, `${id} is usable after loading succeeds`);
}
fetchOverride = async () => { throw new Error("selection network failure"); };
await assert.rejects(sandbox.__workspaceBridge.selectScript("failed-next-script", "account-b"), /selection network failure/);
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, "slow-next-script", "a failed switch keeps the previous script selected");
for (const id of ["#scriptWorkflowStatusButton", "#scriptMoveButton", "#deleteScriptButton"]) {
  assert.equal(elementFor(id).disabled, true, `${id} stays locked until the target is retried`);
}

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-b", name: "B", platform: "both" }],
  accountId: "account-b",
  scriptId: "stage-script",
  script: { id: "stage-script", accountId: "account-b", source: "blank", stage: "edit", title: "阶段脚本" },
  scriptItems: [{ id: "stage-script", accountId: "account-b", source: "blank", stage: "edit", title: "阶段脚本" }],
});

const stageResolvers = new Map();
fetchOverride = (url, options) => {
  if (url !== "/api/scripts/stage-script/stage" || options.method !== "PATCH") throw new Error(`Unexpected stage fetch: ${options.method || "GET"} ${url}`);
  const stage = JSON.parse(options.body).stage;
  return new Promise((resolve) => stageResolvers.set(stage, resolve));
};
const stageListener = elementFor("#stageNavigator").listeners.get("click")?.[0];
assert.equal(typeof stageListener, "function", "production stage click handler must be registered");
const coverButton = new FakeElement("cover button");
coverButton.dataset.stage = "cover";
const publishButton = new FakeElement("publish button");
publishButton.dataset.stage = "publish";
const coverRequest = stageListener({ target: { closest: () => coverButton } });
const publishRequest = stageListener({ target: { closest: () => publishButton } });
stageResolvers.get("publish")(response({ id: "stage-script", accountId: "account-b", source: "blank", stage: "publish", title: "阶段脚本" }));
await publishRequest;
stageResolvers.get("cover")(response({ id: "stage-script", accountId: "account-b", source: "blank", stage: "cover", title: "阶段脚本" }));
await coverRequest;
assert.equal(sandbox.__workspaceBridge.state().activeScript.stage, "publish", "slower earlier PATCH must not overwrite the latest stage intent");
assert.equal(elementFor("#publishStage").hidden, false, "latest publish stage remains visible");
assert.equal(elementFor("#coverStage").hidden, true, "stale cover response remains hidden");

const readyTask = {
  taskId: "task-split",
  phase: "complete",
  title: "可拆片视频",
  videoFile: "task-split/片段 1.mp4",
  duration: 20,
  rewrite: "拆片仿写稿",
  waveformPeaks: Array.from({ length: 160 }, (_, index) => ((index * 37) % 100) / 100),
  transcriptSegments: [
    { start: 0, end: 5, text: "第一句" },
    { start: 5, end: 12, text: "第二句" },
  ],
};
elementFor("#splitWorkbench").boundingRect = { left: 0, width: 756, right: 756, top: 0, bottom: 360, height: 360 };
sandbox.__splitBridge.syncSplitVideoColumnSize();
assert.equal(elementFor("#splitWorkbench").style["--split-video-width"], "203px", "the 9:16 video grid column is derived from the workbench height instead of intrinsic max-content sizing");
assert.deepEqual(
  elementFor("#splitWorkbench").style.setCalls,
  [["--split-video-width", "203px"], ["--split-video-height", "360px"]],
  "runtime portrait dimensions use CSSStyleDeclaration.setProperty so Safari receives the custom properties",
);
const asrTimedTask = {
  ...readyTask,
  transcriptSegments: [
    { start: 1.24, end: 4.78, text: "第一段真实口播。" },
    { start: 5.31, end: 9.14, text: "第二段真实口播。" },
  ],
};
const blankScript = { id: "blank-split", source: "blank", content: "空白稿" };
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-compat", name: "兼容账号", platform: "douyin" }],
  accountId: "account-compat",
  scriptId: "compat-script",
  script: { id: "compat-script", accountId: "account-compat", source: "link", stage: "edit", taskId: "task-split" },
  scriptItems: [],
});
sandbox.__splitBridge.configureLinkEditor({ ...readyTask, safariCompatibility: "pending" });
assert.equal(sandbox.__splitBridge.state().splitCompatibilityPollTimer, null, "compatibility polling waits until the split stage is opened");
sandbox.__splitBridge.renderStage("split");
assert.notEqual(sandbox.__splitBridge.state().splitCompatibilityPollTimer, null, "opening split starts compatibility polling for a pending historical video");
assert.equal(elementFor("#editStageButton").hidden, true, "link scripts hide the edit stage tab");
assert.equal(elementFor("#editStageSeparator").hidden, true, "link scripts hide the separator after the edit tab");
assert.equal(elementFor("#rewriteStage").hidden, true, "link scripts hide the edit rewrite module");
sandbox.__splitBridge.renderStage("edit");
assert.notEqual(sandbox.__splitBridge.state().splitCompatibilityPollTimer, null, "link scripts have no edit stage, so an edit request falls forward onto split");
assert.equal(elementFor("#splitStage").hidden, false, "the edit fallback lands link scripts on the split workbench");
sandbox.__splitBridge.renderStage("title");
assert.equal(sandbox.__splitBridge.state().splitCompatibilityPollTimer, null, "leaving split stops compatibility polling");
assert.equal(elementFor("#splitStage").hidden, true, "the title stage replaces the split workbench");

// 拆片 moved to the 拆解视频 module: the tab never appears, so a link script without
// split content falls forward from edit onto the title stage.
sandbox.__splitBridge.setSplitStageAvailable(false);
elementFor("#writeStageButton").hidden = true;
elementFor("#writeStageSeparator").hidden = true;
sandbox.__splitBridge.renderStage("edit");
assert.equal(elementFor("#titleStage").hidden, false, "a link script without split content falls forward from edit onto the title stage");
assert.equal(elementFor("#writeStage").hidden, true, "the write stage is unavailable whenever split content is unavailable");
assert.equal(elementFor("#rewriteStage").hidden, true, "the edit module stays hidden even when split is unavailable");
assert.equal(elementFor("#splitStage").hidden, true, "a link script without split content never shows the split workbench");
elementFor("#writeStageButton").hidden = false;
elementFor("#writeStageSeparator").hidden = false;

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-blank-edit", name: "空白账号", platform: "douyin" }],
  accountId: "account-blank-edit",
  scriptId: "blank-edit-script",
  script: { id: "blank-edit-script", accountId: "account-blank-edit", source: "blank", stage: "edit", content: "空白稿" },
  scriptItems: [],
});
sandbox.__splitBridge.configureBlankEditor({ id: "blank-edit-script", source: "blank", content: "空白稿" });
sandbox.__splitBridge.renderStage("edit");
assert.equal(elementFor("#editStageButton").hidden, false, "blank scripts keep the edit stage tab");
assert.equal(elementFor("#editStageSeparator").hidden, false, "blank scripts keep the separator after the edit tab");
assert.equal(elementFor("#rewriteStage").hidden, false, "blank scripts keep the edit rewrite module");
assert.equal(elementFor("#splitStage").hidden, true, "blank scripts never show the split workbench");

sandbox.__splitBridge.configureLinkEditor(readyTask);
assert.equal(elementFor("#splitStageButton").hidden, true, "the split tab stays retired even for a ready link script");
assert.equal(elementFor("#splitStageSeparator").hidden, true, "the retired split tab never draws its separator");
assert.equal(sandbox.__splitBridge.scriptStageLabel("split"), "拆片", "persisted split stages use the split label");
assert.equal(elementFor("#splitStage").classList.contains("editor"), true, "split stage keeps the direct v10 editor class");
assert.equal(elementFor("#splitTrack").parentElement.classList.contains("timeline"), true, "timeline remains outside the workbench grid");
assert.equal(elementFor("#splitVideo").parentElement.classList.contains("video"), true, "real media renders inside the v10 video frame");
assert.equal(elementFor("#splitTranscript").children[0].classList.contains("caption"), true, "SRT rows use the v10 caption wrapper");
assert.equal(elementFor("#splitTranscript").children[0].children[0].textContent, "00:00 — 00:05", "SRT rows render their time range");
assert.ok(elementFor("#splitWaveform").children.length >= 24, "the timeline renders a useful number of waveform amplitude bars");
assert.ok(
  new Set(elementFor("#splitWaveform").children.map((bar) => bar.style.height)).size > 6,
  "waveform bars use varied amplitudes instead of uniform ruler ticks",
);
elementFor("#splitVideo").currentTime = 7;
elementFor("#splitVideo").paused = false;
sandbox.__splitBridge.applySplitCompatibilityUpdate({
  ...readyTask,
  safariCompatibility: "ready",
  videoFile: "task-split/片段 1.safari.mp4",
});
assert.match(elementFor("#splitVideo").src, /%E7%89%87%E6%AE%B5%201\.safari\.mp4$/, "a ready Safari copy replaces the active media source");
elementFor("#splitVideo").dispatchEvent({ type: "loadedmetadata" });
assert.equal(elementFor("#splitVideo").currentTime, 7, "switching to the Safari copy restores the current playback position");
assert.equal(elementFor("#splitVideo").paused, false, "switching to the Safari copy resumes an active playback session");
elementFor("#splitVideo").pause();
// 编辑阶段的「提示词」入口已移除，脚本内容的提示词配置只在编写阶段提供。
assert.equal(
  elementFor("#promptSettingsButton").listeners.get("click"),
  undefined,
  "the retired 编辑 prompt action binds no click handler",
);
await Promise.all(elementFor("#writeContentPromptButton").dispatchEvent({ type: "click" }));
// 编写阶段的「提示词」打开脚本内容环节的组装内容弹窗，不再是账号级的仿写系统提示词弹窗。
assert.equal(
  elementFor("#writePromptModal").hidden,
  false,
  "the 编写 prompt action opens the 脚本内容 assembled-context dialog",
);
assert.equal(elementFor("#promptModal").hidden, true, "the account-level rewrite prompt dialog stays closed");
elementFor("#writePromptModal").hidden = true;

const splitPlaybackToggle = elementFor("#splitPlaybackToggle");
assert.equal(splitPlaybackToggle.hidden, false, "a playable task exposes its playback control");
await Promise.all(splitPlaybackToggle.dispatchEvent({ type: "click" }));
assert.equal(elementFor("#splitVideo").paused, false, "clicking the playback control starts the video");
assert.equal(splitPlaybackToggle.hidden, false, "playing keeps the pause control available for CSS hover reveal");
assert.equal(splitPlaybackToggle.getAttribute("aria-label"), "暂停视频", "playing state exposes the pause action");
assert.equal(splitPlaybackToggle.classList.contains("is-playing"), true, "the circular v10 control exposes its playing state");
assert.equal(splitPlaybackToggle.textContent, "", "the hidden control does not render a pause glyph over the frame");
await Promise.all(elementFor("#splitVideo").dispatchEvent({ type: "click" }));
assert.equal(elementFor("#splitVideo").paused, true, "clicking the playing video frame pauses the video");
assert.equal(splitPlaybackToggle.hidden, false, "pausing restores the central play control");
assert.equal(splitPlaybackToggle.classList.contains("is-playing"), false, "pausing clears the circular control state");
assert.equal(splitPlaybackToggle.textContent, "", "paused circular control returns to the CSS play glyph");

const fullscreenButton = elementFor("#splitFullscreenToggle");
const fullscreenVideo = elementFor("#splitVideo");
const fullscreenContainer = fullscreenVideo.parentElement;
let fullscreenRequests = 0;
fullscreenContainer.requestFullscreen = async () => {
  fullscreenRequests += 1;
  document.fullscreenElement = fullscreenContainer;
  document.dispatchEvent({ type: "fullscreenchange" });
};
document.exitFullscreen = async () => {
  document.fullscreenElement = null;
  document.dispatchEvent({ type: "fullscreenchange" });
};
fullscreenVideo.currentTime = 7;
await fullscreenVideo.play();
await fullscreenButton.click();
assert.equal(fullscreenRequests, 1, "fullscreen uses the existing video container");
assert.equal(fullscreenButton.getAttribute("aria-label"), "退出全屏", "fullscreen offers an exit action");
assert.equal(fullscreenVideo.currentTime, 7, "entering fullscreen preserves progress");
assert.equal(fullscreenVideo.paused, false, "entering fullscreen preserves playback");
await fullscreenButton.click();
assert.equal(document.fullscreenElement, null, "the fullscreen button exits fullscreen");
assert.equal(fullscreenVideo.currentTime, 7, "exiting fullscreen preserves progress");
assert.equal(fullscreenVideo.paused, false, "exiting fullscreen preserves playback");
await fullscreenButton.click();
await document.exitFullscreen(); // Native Escape triggers the same fullscreenchange event.
assert.equal(fullscreenButton.getAttribute("aria-label"), "全屏播放", "native exit resets the button");
fullscreenVideo.pause();
fullscreenContainer.requestFullscreen = async () => { throw new Error("denied"); };
await fullscreenButton.click();
assert.equal(document.fullscreenElement, null, "rejected fullscreen does not leave stale fullscreen state");
assert.equal(fullscreenVideo.paused, true, "rejected fullscreen preserves paused state");

sandbox.__splitBridge.setSplitActiveTime(10, { seekVideo: true });
assert.equal(elementFor("#splitVideo").currentTime, 10, "setting active time seeks the video");
assert.equal(sandbox.__splitBridge.state().activeTime, 10, "setting active time updates shared state");
assert.equal(elementFor("#splitVideo").parentElement.querySelector(".duration").textContent, "00:10 / 00:20", "video badge shows current and total time");
assert.equal(elementFor("#splitTrack").querySelector(".clock").textContent, "00:10", "timeline clock follows the active time");
assert.equal(elementFor("#splitPlayhead").querySelector("span").textContent, "00:10", "playhead label follows the active time");

sandbox.__splitBridge.configureLinkEditor(asrTimedTask);
const firstTimedCaption = elementFor("#splitTranscript").children[0].children[1];
firstTimedCaption.dispatchEvent({ type: "click" });
assert.equal(elementFor("#splitVideo").currentTime, 1.24, "caption sync seeks to the saved ASR start timestamp without estimating it");
sandbox.__splitBridge.configureLinkEditor(readyTask);

const firstCaption = elementFor("#splitTranscript").children[0].children[1];
firstCaption.dispatchEvent({ type: "click" });
assert.equal(elementFor("#splitVideo").currentTime, 0, "clicking a caption seeks to its start time");
assert.equal(firstCaption.parentElement.classList.contains("is-active"), true, "caption click selects its v10 caption row");
assert.equal(elementFor("#splitPlayhead").style.left, "76px", "caption click moves the playhead to the waveform start");

const splitTrack = elementFor("#splitTrack");
sandbox.__splitBridge.setSplitActiveTime(0);
assert.equal(elementFor("#splitPlayhead").style.left, "76px", "time zero aligns the playhead with the waveform start");
sandbox.__splitBridge.setSplitActiveTime(20);
assert.equal(elementFor("#splitPlayhead").style.left, "195px", "task duration aligns the playhead with the waveform end");
await elementFor("#splitVideo").play();
splitTrack.dispatchEvent({ type: "pointerdown", pointerId: 6, clientX: 155.5, preventDefault() {} });
document.dispatchEvent({ type: "pointerup", pointerId: 6, clientX: 155.5 });
assert.equal(elementFor("#splitVideo").currentTime, 10, "dragging the audio track seeks while video is playing");
assert.equal(elementFor("#splitVideo").paused, false, "dragging the audio track preserves active playback");
elementFor("#splitVideo").pause();

// Media seeking is asynchronous in browsers. Keep reporting the old playback
// time until the simulated seek completes, so the playback animation frame can
// reproduce the drag race that occurs in a real video element.
const dragRaceVideo = elementFor("#splitVideo");
const originalCurrentTimeDescriptor = Object.getOwnPropertyDescriptor(dragRaceVideo, "currentTime");
let reportedDragRaceTime = 0;
let requestedDragRaceTime = null;
Object.defineProperty(dragRaceVideo, "currentTime", {
  configurable: true,
  get() { return reportedDragRaceTime; },
  set(value) { requestedDragRaceTime = Number(value); },
});
sandbox.__splitBridge.configureLinkEditor(readyTask);
elementFor("#splitStage").hidden = false;
await dragRaceVideo.play();
splitTrack.dispatchEvent({ type: "pointerdown", pointerId: 61, clientX: 96, preventDefault() {} });
document.dispatchEvent({ type: "pointermove", pointerId: 61, clientX: 155.5 });
const latestPlaybackFrame = [...sandbox.animationFrames.entries()].at(-1);
sandbox.animationFrames.delete(latestPlaybackFrame[0]);
latestPlaybackFrame[1]();
document.dispatchEvent({ type: "pointerup", pointerId: 61, clientX: 155.5 });
// A seek completion from an earlier pointer move must not release the final
// target while the video still reports its old playback position.
dragRaceVideo.dispatchEvent({ type: "seeked" });
const staleSeekPlaybackFrame = [...sandbox.animationFrames.entries()].at(-1);
sandbox.animationFrames.delete(staleSeekPlaybackFrame[0]);
staleSeekPlaybackFrame[1]();
assert.equal(
  sandbox.__splitBridge.state().activeTime,
  10,
  "a stale seek completion cannot revert a released playing-track drag to the old playback time",
);
assert.equal(requestedDragRaceTime, 10, "releasing a playing track drag commits its final target to the video");
assert.equal(dragRaceVideo.paused, false, "releasing a playing track drag does not pause playback");
reportedDragRaceTime = 10;
dragRaceVideo.dispatchEvent({ type: "seeked" });
reportedDragRaceTime = 12;
const resumedPlaybackFrame = [...sandbox.animationFrames.entries()].at(-1);
sandbox.animationFrames.delete(resumedPlaybackFrame[0]);
resumedPlaybackFrame[1]();
assert.equal(
  sandbox.__splitBridge.state().activeTime,
  12,
  "playback synchronization resumes after the released target has been reached",
);
Object.defineProperty(dragRaceVideo, "currentTime", originalCurrentTimeDescriptor);
dragRaceVideo.currentTime = 10;
dragRaceVideo.pause();

elementFor("#splitStage").hidden = false;
sandbox.__splitBridge.setSplitActiveTime(10);
assert.equal(elementFor("#splitPlayhead").style.left, "135.5px", "paused playhead starts at the measured lane midpoint");
assert.equal(sandbox.resizeObservers.length, 2, "the timeline and the script structure observe responsive width changes");
const splitTrackObserver = sandbox.resizeObservers.find((observer) => observer.observed.includes(splitTrack));
assert.ok(splitTrackObserver, "the timeline observes responsive track width changes");
splitTrack.boundingRect = { left: 20, width: 300, right: 320, top: 0, bottom: 24, height: 24 };
elementFor("#splitWaveform").boundingRect = { left: 96, width: 219, right: 315, top: 0, bottom: 24, height: 24 };
splitTrackObserver.trigger();
assert.equal(elementFor("#splitPlayhead").style.left, "185.5px", "paused playhead follows the resized waveform lane without playback");
splitTrack.boundingRect = { left: 20, width: 200, right: 220, top: 0, bottom: 24, height: 24 };
elementFor("#splitWaveform").boundingRect = { left: 96, width: 119, right: 215, top: 0, bottom: 24, height: 24 };
sandbox.resizeObservers[0].trigger();
splitTrack.dispatchEvent({ type: "pointerdown", pointerId: 7, clientX: 96, preventDefault() {} });
assert.equal(elementFor("#splitVideo").currentTime, 0, "seeking at the waveform start maps to time zero");
document.dispatchEvent({ type: "pointermove", pointerId: 7, clientX: 215 });
assert.equal(elementFor("#splitVideo").currentTime, 20, "seeking at the waveform end maps to task duration");
document.dispatchEvent({ type: "pointermove", pointerId: 7, clientX: 185.25 });
document.dispatchEvent({ type: "pointerup", pointerId: 7, clientX: 185.25 });
assert.equal(elementFor("#splitVideo").currentTime, 15, "dragging the track seeks video using track width");
assert.equal(sandbox.__splitBridge.state().activeTime, 15, "dragging updates the shared active time");
assert.equal(elementFor("#splitTranscript").children[1].classList.contains("is-active"), true, "dragging selects the matching v10 caption row");

let spacePrevented = false;
document.activeElement = elementFor("#splitWorkbench");
await Promise.all((documentListeners.get("keydown") || []).map((listener) => listener({
  code: "Space",
  target: new FakeElement("page body"),
  preventDefault() { spacePrevented = true; },
})));
assert.equal(spacePrevented, true, "spacebar prevents page scrolling while controlling split playback");
assert.equal(elementFor("#splitVideo").paused, false, "spacebar starts playback in the split workbench");
assert.equal(document.activeElement, document.body, "spacebar clears workbench focus so the browser does not draw a focus ring around the split panels");
await Promise.all((documentListeners.get("keydown") || []).map((listener) => listener({
  code: "Space",
  target: new FakeElement("page body"),
  preventDefault() {},
})));
assert.equal(elementFor("#splitVideo").paused, true, "spacebar pauses playback in the split workbench");

elementFor("#splitVideo").duration = 40;
elementFor("#splitVideo").dispatchEvent({ type: "loadedmetadata" });
splitTrack.dispatchEvent({ type: "pointerdown", pointerId: 8, clientX: 185.25, preventDefault() {} });
document.dispatchEvent({ type: "pointerup", pointerId: 8, clientX: 185.25 });
assert.equal(
  elementFor("#splitVideo").currentTime,
  30,
  "track seeking prefers the loaded 40-second media duration over 20-second metadata and 12-second captions",
);
assert.equal(elementFor("#splitPlayhead").style.left, "165.25px", "media duration keeps the playhead synchronized within the waveform lane");
assert.equal(elementFor("#splitVideoPanel .duration").textContent, "00:30 / 00:40", "loaded media duration updates the v10 time badge");

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-split", name: "拆片账号", platform: "douyin" }],
  accountId: "account-split",
  scriptId: "split-script",
  script: { id: "split-script", accountId: "account-split", source: "link", taskId: "task-split", stage: "edit", title: "可拆片视频" },
  scriptItems: [{ id: "split-script", accountId: "account-split", source: "link", taskId: "task-split", stage: "edit", title: "可拆片视频" }],
});
sandbox.__splitBridge.configureLinkEditor(readyTask);
fetchOverride = (url, options) => {
  if (url !== "/api/scripts/split-script/stage" || options.method !== "PATCH") throw new Error(`Unexpected split-stage fetch: ${options.method || "GET"} ${url}`);
  assert.equal(JSON.parse(options.body).stage, "split", "the actual split button persists the split stage");
  return Promise.resolve(response({
    id: "split-script", accountId: "account-split", source: "link", taskId: "task-split", stage: "split", title: "可拆片视频",
  }));
};
const actualSplitButton = elementFor("#splitStageButton");
actualSplitButton.dataset.stage = "split";
await Promise.all(elementFor("#stageNavigator").dispatchEvent({ type: "click", target: actualSplitButton }));
assert.equal(elementFor("#splitStage").hidden, false, "clicking the actual split button opens the split workbench");
assert.equal(sandbox.__workspaceBridge.state().activeScript.stage, "split", "the actual split button stores the returned split stage");
await Promise.all(splitPlaybackToggle.dispatchEvent({ type: "click" }));
elementFor("#splitVideo").currentTime = 6;
const playbackFrameId = Math.max(...sandbox.animationFrames.keys());
const playbackFrame = sandbox.animationFrames.get(playbackFrameId);
sandbox.animationFrames.delete(playbackFrameId);
playbackFrame();
assert.equal(elementFor("#splitPlayhead").style.left, "111.7px", "video playback advances the v10 playhead within the waveform lane");
assert.equal(elementFor("#splitTranscript").children[1].classList.contains("is-active"), true, "video playback selects the matching v10 caption row");

// The split right panel switches between the SRT list and the writing
// structure; both surfaces read and write one shared structure record.
const splitStructureState = {
  structure: {
    topic: "用 AI Agent 自动完成数字人视频",
    sections: [{ name: "反差开场", purpose: "用反差制造悬念", keyPoint: "这条视频不是我拍的" }],
  },
  content: "",
};
let writingStateFetches = 0;
fetchOverride = (url, options) => {
  if (url === "/api/scripts/split-script/writing-state" && !options.method) {
    writingStateFetches += 1;
    return Promise.resolve(response({
      state: splitStructureState,
      prompts: { structure: "", content: "" },
      profile: null,
      memory: null,
      source: { ready: true },
      generation: null,
    }));
  }
  throw new Error(`Unexpected split structure fetch: ${options.method || "GET"} ${url}`);
};

assert.equal(elementFor("#splitTranscriptTab").getAttribute("aria-selected"), "true", "the transcript tab is selected by default");
assert.equal(elementFor("#splitTranscriptMeta").hidden, false, "the SRT time label belongs to the transcript tab");
assert.equal(elementFor("#splitStructureActions").hidden, true, "structure actions stay hidden while the transcript tab is active");
assert.equal(elementFor("#splitStructureBody").hidden, true, "the structure body stays hidden while the transcript tab is active");

await Promise.all(elementFor("#splitStructureTab").dispatchEvent({ type: "click" }));
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#splitStructureTab").getAttribute("aria-selected"), "true", "the structure tab reports itself as selected");
assert.equal(elementFor("#splitStructureTab").classList.contains("is-active"), true, "the active structure tab reuses the shared pill state");
assert.equal(elementFor("#splitTranscriptTab").getAttribute("aria-selected"), "false", "selecting the structure tab deselects the transcript tab");
assert.equal(elementFor("#splitTranscriptTab").tabIndex, -1, "the inactive tab leaves the keyboard tab order");
assert.equal(elementFor("#splitTranscriptMeta").hidden, true, "the SRT time label hides behind the structure tab");
assert.equal(elementFor("#splitTranscript").hidden, true, "the SRT list hides behind the structure tab");
assert.equal(elementFor("#splitStructureActions").hidden, false, "the structure tab exposes its header actions in the panel corner");
assert.equal(elementFor("#splitStructureBody").hidden, false, "the structure tab renders the structure body");
const splitStructureBody = elementFor("#splitStructureBody");
const splitTopicRow = splitStructureBody.children[0];
const splitSectionItem = splitStructureBody.children[1].children[0];
const splitNameLine = splitSectionItem.children[0];
const splitNameInput = splitNameLine.children[1];
assert.equal(splitTopicRow.className, "write-structure-topic", "the split structure body keeps the writing topic row");
assert.equal(splitTopicRow.children[0].textContent, "选题", "the split structure body mirrors the writing topic label");
assert.equal(splitTopicRow.children[1].name, "<textarea>", "the topic is edited straight inside the panel");
assert.equal(splitTopicRow.children[1].value, splitStructureState.structure.topic, "the split structure body renders the saved topic");
assert.equal(splitNameLine.children[0].textContent, "1.", "the section keeps its breakdown order as a plain text index");
assert.equal(splitNameInput.value, "反差开场", "the section title renders as inline editable text");
const splitPurposeLine = splitSectionItem.children[1];
const splitKeyLine = splitSectionItem.children[2];
assert.equal(splitPurposeLine.children[0].textContent, "–", "the purpose line leads with a plain dash");
assert.equal(splitPurposeLine.children[1].value, "用反差制造悬念", "the section purpose renders as inline editable text");
assert.equal(splitKeyLine.children[0].textContent, "–", "the key point line drops the 要点 label for the same plain dash");
assert.equal(splitKeyLine.children[1].value, "这条视频不是我拍的", "the section key point renders inline behind its dash");
for (const line of [splitNameLine, splitPurposeLine, splitKeyLine]) {
  assert.equal(line.children[0].classList.contains("write-structure-marker"), true, "every line shares one marker column so the three lines stay aligned");
}
assert.equal(splitStructureBody.children[3].textContent, "已自动保存", "a freshly loaded structure reports itself saved");
assert.equal(writingStateFetches, 1, "opening the structure tab loads the writing state once");

await Promise.all(splitSectionItem.children[0].children[2].children[1].dispatchEvent({ type: "click" }));
assert.equal(splitStructureBody.children[1].children.length, 1, "the last remaining paragraph cannot be deleted");

const structureSaves = [];
fetchOverride = (url, options) => {
  if (url !== "/api/scripts/split-script/writing-structure" || options.method !== "PUT") {
    throw new Error(`Unexpected structure save fetch: ${options.method || "GET"} ${url}`);
  }
  const payload = JSON.parse(options.body);
  structureSaves.push(payload);
  return Promise.resolve(response({ state: { structure: payload, content: "" } }));
};
splitNameInput.value = "反差开场（重写）";
await Promise.all(splitNameInput.dispatchEvent({ type: "input" }));
assert.equal(splitStructureBody.children[3].textContent, "待保存…", "typing reports the pending autosave without a save button");
assert.equal(structureSaves.length, 0, "an inline edit waits for the debounce instead of writing on every keystroke");
assert.equal(sandbox.runTimersAt(600), 1, "the debounced inline edit starts exactly one autosave");
await new Promise((resolve) => setImmediate(resolve));
assert.equal(structureSaves.length, 1, "the autosave writes the structure back on its own");
assert.equal(structureSaves[0].sections[0].name, "反差开场（重写）", "the autosave keeps the edited section title");
assert.equal(structureSaves[0].topic, splitStructureState.structure.topic, "the autosave keeps the untouched topic");
assert.equal(splitStructureBody.children[3].textContent, "已自动保存", "the panel reports the finished autosave");
assert.equal(writingStateFetches, 1, "editing the structure in the split panel does not reload the writing state");

const splitAddButton = splitStructureBody.children[2].children[0];
assert.equal(splitAddButton.textContent, "＋ 新增段落", "the panel offers a plain text way to add a paragraph");
await Promise.all(splitAddButton.dispatchEvent({ type: "click" }));
const splitSections = splitStructureBody.children[1].children;
assert.equal(splitSections.length, 2, "the added paragraph joins the plain text list");
assert.equal(splitSections[1].children[0].children[0].textContent, "2.", "the new paragraph takes the next order number");
assert.equal(document.activeElement, splitSections[1].children[0].children[1], "a new paragraph focuses its own title field");
assert.equal(splitStructureBody.children[3].textContent, "填写完整后自动保存", "an empty paragraph holds the autosave until it is filled in");

// Leaving the structure tab keeps the in-progress buffer, so a half-typed
// paragraph is not thrown away by a glance at the SRT list.
await Promise.all(elementFor("#splitTranscriptTab").dispatchEvent({ type: "click" }));
assert.equal(elementFor("#splitStructureBody").hidden, true, "switching to the transcript tab hides the inline structure");
await Promise.all(elementFor("#splitStructureTab").dispatchEvent({ type: "click" }));
await new Promise((resolve) => setImmediate(resolve));
const splitBodyAfterTab = elementFor("#splitStructureBody");
assert.equal(splitBodyAfterTab.children[1].children.length, 2, "returning to the structure tab keeps the pending paragraph");
assert.equal(splitBodyAfterTab.children[1].children[1].children[0].children[1].value, "", "the pending paragraph still shows what the user left in it");
assert.equal(splitBodyAfterTab.children[3].textContent, "填写完整后自动保存", "the returned panel still explains why nothing was saved");
assert.equal(writingStateFetches, 1, "returning to the structure tab does not reload the writing state");

// The panel draws the dash itself, so a dash typed into the saved text is
// cleaned up on load instead of being shown twice.
assert.equal(sandbox.__workspaceBridge.stripStructureDash("-  用反差制造悬念"), "用反差制造悬念", "a typed dash is stripped from the line text");
assert.equal(sandbox.__workspaceBridge.stripStructureDash("– 要点"), "要点", "an en dash is stripped too");
assert.equal(sandbox.__workspaceBridge.stripStructureDash("用反差制造悬念"), "用反差制造悬念", "ordinary text is left untouched");
assert.equal(sandbox.__workspaceBridge.stripStructureDash("-"), "-", "a lone dash is kept so the line never becomes an unsavable empty field");
const cleaned = sandbox.__workspaceBridge.normalizeStructureSections([
  { name: "反差开场", purpose: "-  用反差制造悬念", keyPoint: "-  这条视频不是我拍的" },
]);
assert.equal(cleaned.changed, true, "a typed dash is reported as a cleanup");
assert.equal(JSON.stringify(cleaned.sections[0]), JSON.stringify({ name: "反差开场", purpose: "用反差制造悬念", keyPoint: "这条视频不是我拍的" }), "the cleaned section keeps the name and drops only the dash");

// Regenerating flushes the pending inline edit first, so the new structure
// cannot silently drop a paragraph the user just typed.
const regenerateOrder = [];
fetchOverride = (url, options) => {
  if (url === "/api/scripts/split-script/writing-structure" && options.method === "PUT") {
    regenerateOrder.push("PUT");
    return Promise.resolve(response({ state: { structure: JSON.parse(options.body), content: "" } }));
  }
  if (url === "/api/scripts/split-script/writing-generate" && options.method === "POST") {
    regenerateOrder.push("POST");
    return Promise.resolve(response({ generation: { jobId: "job-1", status: "running", node: "structure" } }));
  }
  throw new Error(`Unexpected regenerate fetch: ${options.method || "GET"} ${url}`);
};
const regeneratedSection = splitBodyAfterTab.children[1].children[1];
regeneratedSection.children[0].children[1].value = "第二段标题";
await Promise.all(regeneratedSection.children[0].children[1].dispatchEvent({ type: "input" }));
regeneratedSection.children[1].children[1].value = "第二段作用";
await Promise.all(regeneratedSection.children[1].children[1].dispatchEvent({ type: "input" }));
regeneratedSection.children[2].children[1].value = "第二段要点";
await Promise.all(regeneratedSection.children[2].children[1].dispatchEvent({ type: "input" }));
assert.equal(regenerateOrder.length, 0, "typing alone does not save yet");
await Promise.all(elementFor("#splitStructureGenerateButton").dispatchEvent({ type: "click" }));
elementFor("#writePromptModalInput").value = "重新拆解";
await Promise.all(elementFor("#saveWritePromptButton").dispatchEvent({ type: "click" }));
for (let tick = 0; tick < 4; tick += 1) await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(regenerateOrder, ["PUT", "POST"], "regenerating saves the pending inline structure edit before starting the model");

await Promise.all(elementFor("#splitTranscriptTab").dispatchEvent({ type: "click" }));
assert.equal(elementFor("#splitTranscript").hidden, false, "returning to the transcript tab restores the SRT list");
assert.equal(elementFor("#splitStructureBody").hidden, true, "returning to the transcript tab hides the structure body");
assert.equal(elementFor("#splitStructureActions").hidden, true, "returning to the transcript tab hides the structure actions");
assert.equal(writingStateFetches, 1, "switching back to the transcript tab does not reload the writing state");

fetchOverride = (url, options) => {
  if (url !== "/api/scripts/split-script/stage" || options.method !== "PATCH") throw new Error(`Unexpected stage exit fetch: ${options.method || "GET"} ${url}`);
  const stage = JSON.parse(options.body).stage;
  return Promise.resolve(response({
    ...sandbox.__workspaceBridge.state().activeScript,
    stage,
  }));
};
const coverStageButton = elementFor("#coverStageButton");
coverStageButton.dataset.stage = "cover";
await Promise.all(elementFor("#stageNavigator").dispatchEvent({ type: "click", target: coverStageButton }));
assert.equal(elementFor("#splitVideo").paused, true, "leaving split pauses the video instead of only cancelling animation");
assert.equal(sandbox.__splitBridge.state().splitAnimationFrame, null, "leaving split cancels the playback synchronization frame");
elementFor("#splitVideo").currentTime = 9;
await Promise.all(elementFor("#stageNavigator").dispatchEvent({ type: "click", target: actualSplitButton }));
assert.equal(sandbox.__splitBridge.state().activeTime, 9, "returning to split synchronizes from the paused video's current time");
assert.equal(elementFor("#splitPlayhead").style.left, "129.55px", "returning to split safely restores the playhead on the waveform lane");

sandbox.__splitBridge.configureLinkEditor(readyTask);
for (const [panel, toggle, panelSelector] of [
  ["video", "#toggleSplitVideo", "#splitVideoPanel"],
  ["transcript", "#toggleSplitTranscript", "#splitTranscriptPanel"],
]) {
  elementFor(toggle).dispatchEvent({ type: "click" });
  assert.equal(elementFor(panelSelector).hidden, true, `hiding ${panel} leaves its persistent control available`);
  assert.equal(elementFor(toggle).getAttribute("aria-pressed"), "false", `hidden ${panel} control uses its gray inactive state`);
  elementFor(toggle).dispatchEvent({ type: "click" });
  assert.equal(elementFor(panelSelector).hidden, false, `persistent ${panel} control restores the hidden panel`);
  assert.equal(elementFor(toggle).getAttribute("aria-pressed"), "true", `restored ${panel} control returns to its visible state`);
  assert.equal(elementFor("#splitWorkbench").dataset.visiblePanels, "video transcript", `restoring ${panel} restores the v10 grid state`);
  assert.equal(elementFor("#splitTrack").parentElement.classList.contains("timeline"), true, `toggling ${panel} does not move the timeline`);
}

for (const [panel, toggle, panelSelector] of [
  ["structure", "#toggleWriteStructure", "#writeStructurePanel"],
  ["content", "#toggleWriteContent", "#writeContentPanel"],
]) {
  elementFor(toggle).dispatchEvent({ type: "click" });
  assert.equal(elementFor(panelSelector).hidden, true, `hiding ${panel} leaves its header control available to restore it`);
  assert.equal(elementFor(toggle).getAttribute("aria-pressed"), "false", `hidden ${panel} control uses its gray inactive state`);
  elementFor(toggle).dispatchEvent({ type: "click" });
  assert.equal(elementFor(panelSelector).hidden, false, `persistent ${panel} control restores the hidden write panel`);
  assert.equal(elementFor(toggle).getAttribute("aria-pressed"), "true", `restored ${panel} control returns to its visible state`);
  assert.equal(elementFor("#writeWorkbench").dataset.visiblePanels, "structure content", `restoring ${panel} restores the two-column write grid`);
}

let rewriteRequested = false;
fetchOverride = (url, options) => {
  if (url === "/api/tasks/task-split/rewrite" && options.method === "POST") {
    rewriteRequested = true;
    return Promise.resolve(response({}));
  }
  if (url === "/api/scripts/split-script/workspace" && !options.method) {
    return Promise.resolve(response({
      script: { ...sandbox.__workspaceBridge.state().activeScript, processingStatus: "ready", stage: "split" },
      task: readyTask,
    }));
  }
  throw new Error(`Unexpected v10 rewrite fetch: ${options.method || "GET"} ${url}`);
};
await Promise.all(elementFor("#generateRewritesButton").dispatchEvent({ type: "click" }));
assert.equal(rewriteRequested, true, "the v10 rewrite action reuses the existing generation flow");
sandbox.__splitBridge.configureBlankEditor(blankScript);
assert.equal(elementFor("#splitStageButton").hidden, true, "blank scripts do not expose the split stage");
assert.equal(elementFor("#splitStageSeparator").hidden, true, "blank scripts also hide the separator after split");

sandbox.__splitBridge.configureLinkEditor({ taskId: "empty-link", phase: "complete", transcriptSegments: [] });
assert.equal(elementFor("#splitStageButton").hidden, true, "completed link scripts without transcript or rewrite content do not expose the split stage");
assert.equal(elementFor("#splitVideo").hidden, true, "tasks without media hide the video content");
assert.equal(elementFor("#splitPlaybackToggle").hidden, true, "tasks without media hide the playback control");
assert.equal(elementFor("#splitFullscreenToggle").hidden, true, "tasks without media hide fullscreen");
assert.equal(elementFor("#splitTranscript").hidden, true, "tasks without segments hide the SRT list");
assert.equal(elementFor("#splitTrack").hidden, true, "tasks without a valid duration hide the timeline track");

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-save", name: "保存账号", platform: "douyin" }],
  accountId: "account-save",
  scriptId: "link-save",
  script: { id: "link-save", accountId: "account-save", source: "link", taskId: "task-save", stage: "split" },
});
sandbox.__splitBridge.configureLinkEditor({ ...readyTask, taskId: "task-save" });
const saveResolvers = [];
const savedContents = [];
fetchOverride = (url, options) => {
  if (url !== "/api/tasks/task-save/rewrite" || options.method !== "PUT") throw new Error(`Unexpected rewrite save: ${url}`);
  savedContents.push(JSON.parse(options.body).content);
  return new Promise((resolve) => saveResolvers.push(resolve));
};
const rewriteEditor = elementFor("#rewriteDraft");
rewriteEditor.value = "先保存的旧稿";
rewriteEditor.dispatchEvent({ type: "input" });
assert.ok(sandbox.pendingTimerDelays().includes(400), "link rewrite autosave uses the specified 400ms debounce");
sandbox.flushTimers();
assert.deepEqual(savedContents, ["先保存的旧稿"], "first autosave writes the first draft");
rewriteEditor.value = "后保存的新稿";
rewriteEditor.dispatchEvent({ type: "input" });
sandbox.flushTimers();
assert.deepEqual(savedContents, ["先保存的旧稿"], "later edits wait for the in-flight autosave instead of issuing an out-of-order request");
saveResolvers.shift()(response({}));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(savedContents, ["先保存的旧稿", "后保存的新稿"], "the latest draft saves after the stale request settles");
assert.match(elementFor("#saveRewriteDraftStatus").textContent, /自动保存中/, "stale acknowledgements do not mark a newer draft as saved");
saveResolvers.shift()(response({}));
await new Promise((resolve) => setImmediate(resolve));
assert.match(elementFor("#saveRewriteDraftStatus").textContent, /已保存/, "only the latest acknowledged draft becomes saved");

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-mirror", name: "同步账号", platform: "douyin" }],
  accountId: "account-mirror",
  scriptId: "link-mirror",
  script: { id: "link-mirror", accountId: "account-mirror", source: "link", taskId: "task-mirror", stage: "edit" },
});
sandbox.__splitBridge.configureLinkEditor({ ...readyTask, taskId: "task-mirror", rewrite: "旧的拆片草稿" });
const mirroredSaves = [];
fetchOverride = (url, options) => {
  if (url === "/api/tasks/task-mirror/rewrite" && options.method === "PUT") {
    mirroredSaves.push(JSON.parse(options.body).content);
    return Promise.resolve(response({ rewrite: mirroredSaves.at(-1), rewriteAvailable: true }));
  }
  throw new Error(`Unexpected mirrored rewrite fetch: ${options.method || "GET"} ${url}`);
};
elementFor("#rewriteDraft").value = "编辑页保存的新稿";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
assert.deepEqual(mirroredSaves, [], "main-editor input waits for the autosave debounce");
sandbox.flushTimers();
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(mirroredSaves, ["编辑页保存的新稿"], "the debounced edit save writes the newest rewrite content");
assert.equal(elementFor("#rewriteDraft").value, "编辑页保存的新稿", "a successful edit save keeps the saved content canonical");

fetchOverride = (url, options) => {
  if (url !== "/api/tasks/task-mirror/rewrite" || options.method !== "PUT") throw new Error(`Unexpected failed autosave: ${url}`);
  return Promise.resolve({
    ok: false,
    json: async () => ({ detail: { message: "保存服务暂时不可用" } }),
  });
};
elementFor("#rewriteDraft").value = "会保留失败状态的草稿";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
sandbox.flushTimers();
await new Promise((resolve) => setImmediate(resolve));
assert.match(elementFor("#saveRewriteDraftStatus").textContent, /自动保存失败/, "a failed autosave replaces the in-progress status with a persistent error");

let linkMainRetryAttempts = 0;
fetchOverride = (url, options) => {
  if (url !== "/api/tasks/task-mirror/rewrite" || options.method !== "PUT") throw new Error(`Unexpected link main retry: ${url}`);
  linkMainRetryAttempts += 1;
  return Promise.resolve({
    ok: false,
    json: async () => ({ detail: { message: "保存服务暂时不可用" } }),
  });
};
elementFor("#rewriteDraft").value = "链接稿失败后保留";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
await Promise.all(elementFor("#rewriteDraft").dispatchEvent({ type: "blur" }));
assert.equal(elementFor("#rewriteDraft").value, "链接稿失败后保留", "a failed link autosave keeps the typed draft in place");
await Promise.all(elementFor("#rewriteDraft").dispatchEvent({ type: "blur" }));
assert.equal(linkMainRetryAttempts, 2, "blurring an unchanged failed link draft retries through the rewrite queue");

sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-edit-race", name: "编辑竞态账号", platform: "douyin" }],
  accountId: "account-edit-race",
  scriptId: "link-edit-race",
  script: { id: "link-edit-race", accountId: "account-edit-race", source: "link", taskId: "task-edit-race", stage: "edit" },
});
sandbox.__splitBridge.configureLinkEditor({ ...readyTask, taskId: "task-edit-race", rewrite: "初始稿" });
const editRaceBodies = [];
const editRaceResolvers = [];
fetchOverride = (url, options) => {
  if (url === "/api/tasks/task-edit-race/rewrite" && options.method === "PUT") {
    editRaceBodies.push(JSON.parse(options.body).content);
    return new Promise((resolve) => editRaceResolvers.push(resolve));
  }
  throw new Error(`Unexpected edit race fetch: ${options.method || "GET"} ${url}`);
};
elementFor("#rewriteDraft").value = "待响应的编辑稿";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
sandbox.flushTimers();
assert.deepEqual(editRaceBodies, ["待响应的编辑稿"], "the regular edit save starts first");
elementFor("#rewriteDraft").value = "更新的编辑稿";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
sandbox.flushTimers();
assert.deepEqual(editRaceBodies, ["待响应的编辑稿"], "newer content waits behind the pending edit PUT");
editRaceResolvers.shift()(response({ rewrite: "待响应的编辑稿" }));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(editRaceBodies, ["待响应的编辑稿", "更新的编辑稿"], "the queued PUT starts only after the earlier PUT settles");
assert.equal(elementFor("#rewriteDraft").value, "更新的编辑稿", "the stale response cannot replace newer editor content");
editRaceResolvers.shift()(response({ rewrite: "更新的编辑稿" }));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#rewriteDraft").value, "更新的编辑稿", "the newest save remains canonical after both responses");

// Main-editor blank drafts debounce, flush on blur, and ignore stale acknowledgements.
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-main-autosave", name: "正文自动保存", platform: "douyin" }],
  accountId: "account-main-autosave",
  scriptId: "blank-main-autosave",
  script: { id: "blank-main-autosave", accountId: "account-main-autosave", source: "blank", content: "初始稿", stage: "edit" },
});
const contentSaveCalls = [];
const contentSaveResolvers = [];
let failNextContentSave = false;
fetchOverride = (url, options) => {
  if (url !== "/api/scripts/blank-main-autosave/content" || options.method !== "PUT") throw new Error(`Unexpected main draft fetch: ${options.method || "GET"} ${url}`);
  contentSaveCalls.push({ options, content: JSON.parse(options.body).content });
  if (failNextContentSave) return Promise.resolve({ ok: false, json: async () => ({ detail: { message: "正文保存失败" } }) });
  return new Promise((resolve) => contentSaveResolvers.push(resolve));
};
elementFor("#rewriteDraft").value = "新的文案";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
assert.equal(contentSaveCalls.length, 0, "main-editor input waits for the 400ms autosave debounce");
assert.ok(sandbox.pendingTimerDelays().includes(400), "main-editor autosave uses the specified 400ms debounce");
sandbox.flushTimers();
assert.deepEqual(JSON.parse(contentSaveCalls[0].options.body), { content: "新的文案" }, "the main editor saves blank-script content through the content endpoint");
elementFor("#rewriteDraft").value = "更新的文案";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
sandbox.flushTimers();
contentSaveResolvers.shift()(response({ id: "blank-main-autosave", accountId: "account-main-autosave", source: "blank", content: "新的文案" }));
await new Promise((resolve) => setImmediate(resolve));
assert.match(elementFor("#saveRewriteDraftStatus").textContent, /自动保存中/, "a late blank save cannot mark a newer editor version as saved");
assert.equal(elementFor("#rewriteDraft").value, "更新的文案", "a late blank save cannot overwrite newer typed text");
contentSaveResolvers.shift()(response({ id: "blank-main-autosave", accountId: "account-main-autosave", source: "blank", content: "更新的文案" }));
await new Promise((resolve) => setImmediate(resolve));
assert.match(elementFor("#saveRewriteDraftStatus").textContent, /已保存/, "the newest blank save marks the main editor as saved");
failNextContentSave = true;
elementFor("#rewriteDraft").value = "失焦后保留的失败草稿";
elementFor("#rewriteDraft").dispatchEvent({ type: "input" });
await Promise.all(elementFor("#rewriteDraft").dispatchEvent({ type: "blur" }));
assert.equal(contentSaveCalls.at(-1).content, "失焦后保留的失败草稿", "blur flushes the pending main-editor save without waiting for the debounce");
assert.equal(elementFor("#rewriteDraft").value, "失焦后保留的失败草稿", "a failed main autosave keeps the typed draft in place");
assert.match(elementFor("#saveRewriteDraftStatus").textContent, /自动保存失败/, "a failed main autosave reports its persistent error state");
failNextContentSave = false;
const unchangedBlankRetry = elementFor("#rewriteDraft").dispatchEvent({ type: "blur" });
assert.equal(contentSaveCalls.length, 4, "blurring an unchanged failed blank draft retries the content PUT");
contentSaveResolvers.shift()(response({ id: "blank-main-autosave", accountId: "account-main-autosave", source: "blank", content: "失焦后保留的失败草稿" }));
await Promise.all(unchangedBlankRetry);

// ---- Title stage: empty state, accessible selection, custom publish draft, restore ----
const titleCandidates = [
  { id: "candidate-1", title: "候选标题一", description: "抖音作品描述一", topics: ["#话题一"] },
  { id: "candidate-2", title: "候选标题二", description: "抖音作品描述二", topics: ["#话题二", "#第二话题"] },
  { id: "candidate-3", title: "候选标题三", description: "抖音作品描述三", topics: ["#话题三"] },
];
const channelCandidates = [
  { id: "channel-1", shortTitle: "视频号短标题一", description: "视频号描述一", topics: ["#视频号话题一"] },
  { id: "channel-2", shortTitle: "视频号短标题二", description: "视频号描述二", topics: ["#视频号话题二"] },
  { id: "channel-3", shortTitle: "视频号短标题三", description: "视频号描述三", topics: ["#视频号话题三"] },
];
let titleApiState = null;
let deferredTitleStateResolve = null;
let deferTitleState = false;
let deferTitleSelection = false;
let deferredTitleSelectionResolve = null;
let deferTitleGeneration = false;
let deferredTitleGenerationResolve = null;
let failPublishDraft = false;
let deferFailedTitleSelection = false;
let deferredFailedTitleSelectionResolve = null;
let titleStateRequests = 0;
const titleSelectionRequests = [];
const publishDraftBodies = [];
const generatedTitleState = { platforms: {
  douyin: { candidates: titleCandidates, selectedId: "candidate-1", publishDraft: { title: "候选标题一", description: "抖音作品描述一", topics: ["#话题一"], isCustomized: false } },
  channels: { candidates: channelCandidates, selectedId: "channel-1", publishDraft: { shortTitle: "视频号短标题一", description: "视频号描述一", topics: ["#视频号话题一"], isCustomized: false } },
} };
let titleGeneration = null;
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-title", name: "标题账号", platform: "douyin" }],
  accountId: "account-title",
  scriptId: "script-title",
  script: { id: "script-title", accountId: "account-title", source: "blank", content: "", stage: "title", title: "空白稿" },
});
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-title/title-state" && !options.method) {
    titleStateRequests += 1;
    if (deferTitleState) return new Promise((resolve) => { deferredTitleStateResolve = resolve; });
    return Promise.resolve(response({ state: titleApiState, source: null, sourceReady: true, generation: titleGeneration }));
  }
  if (url === "/api/scripts/script-title/content" && options.method === "PUT") {
    const content = JSON.parse(options.body).content;
    return Promise.resolve(response({ ...sandbox.__workspaceBridge.state().activeScript, content }));
  }
  if (url === "/api/scripts/script-title/title-generate" && options.method === "POST") {
    titleGeneration = { jobId: "title-job-refresh", status: "running" };
    return Promise.resolve(response({ generation: titleGeneration }));
  }
  if (url === "/api/scripts/script-title/title-selection" && options.method === "PATCH") {
    const body = JSON.parse(options.body);
    titleSelectionRequests.push(body);
    const candidate = (body.platform === "channels" ? channelCandidates : titleCandidates).find((item) => item.id === body.candidateId);
    const mainField = body.platform === "channels" ? "shortTitle" : "title";
    const nextState = { platforms: {
      ...titleApiState.platforms,
      [body.platform]: { ...titleApiState.platforms[body.platform], selectedId: candidate.id, publishDraft: { [mainField]: candidate[mainField], description: candidate.description, topics: candidate.topics, isCustomized: false } },
    } };
    if (deferFailedTitleSelection) return new Promise((resolve) => { deferredFailedTitleSelectionResolve = () => resolve({ ok: false, json: async () => ({ detail: { message: "选择保存失败" } }) }); });
    if (deferTitleSelection) return new Promise((resolve) => { deferredTitleSelectionResolve = () => resolve(response({ state: nextState })); });
    titleApiState = nextState;
    return Promise.resolve(response({ state: titleApiState }));
  }
  if (url === "/api/scripts/script-title/publish-draft" && options.method === "PUT") {
    const body = JSON.parse(options.body);
    publishDraftBodies.push(body);
    if (failPublishDraft) return Promise.resolve({ ok: false, json: async () => ({ detail: { message: "发布草稿保存失败" } }) });
    const { platform, ...draft } = body;
    titleApiState = { platforms: { ...titleApiState.platforms, [platform]: { ...titleApiState.platforms[platform], publishDraft: { ...draft, isCustomized: true } } } };
    return Promise.resolve(response({ state: titleApiState }));
  }
  if (url === "/api/scripts/script-title/publish-draft/restore-selected-title" && options.method === "POST") {
    const platform = JSON.parse(options.body).platform;
    const candidate = (platform === "channels" ? channelCandidates : titleCandidates)[1];
    const mainField = platform === "channels" ? "shortTitle" : "title";
    titleApiState = { platforms: { ...titleApiState.platforms, [platform]: { ...titleApiState.platforms[platform], selectedId: candidate.id, publishDraft: { [mainField]: candidate[mainField], description: candidate.description, topics: candidate.topics, isCustomized: false } } } };
    return Promise.resolve(response({ state: titleApiState }));
  }
  if (url === "/api/title-settings" && !options.method) return Promise.resolve(response({ systemPrompt: "生成三个短标题" }));
  if (url === "/api/title-settings" && options.method === "PUT") return Promise.resolve(response({ systemPrompt: JSON.parse(options.body).systemPrompt }));
  throw new Error(`Unexpected title fetch: ${options.method || "GET"} ${url}`);
};
await sandbox.__titleBridge.loadTitleStateForScript();
assert.equal(elementFor("#titleGenerateButton").disabled, false, "a blank script can generate titles from its title without saved body content");
assert.equal(elementFor("#douyinTitleGroup").hidden, true, "no Douyin candidates keeps the Douyin group hidden");
assert.equal(elementFor("#channelsTitleGroup").hidden, true, "no Channels candidates keeps the Channels group hidden");

// A deferred title-state sync never draws its own status line; the generate button carries the state.
deferTitleState = true;
const deferredSyncLoad = sandbox.__titleBridge.loadTitleStateForScript();
assert.equal(elementFor("#titleGenerationHint").textContent, "", "loading keeps the hint line clear instead of a one-off sync message");
assert.equal(elementFor("#titleGenerateButton").textContent, "正在同步标题状态…", "the generate button reflects the sync state");
assert.equal(elementFor("#titleGenerateButton").disabled, true, "sync disables generation");
assert.equal(elementFor("#douyinTitleGroup").hidden, true, "no candidates keeps the Douyin group hidden during sync");
assert.equal(elementFor("#channelsTitleGroup").hidden, true, "no candidates keeps the Channels group hidden during sync");
deferredTitleStateResolve(response({ state: null, source: null, sourceReady: true }));
await deferredSyncLoad;
deferTitleState = false;
assert.doesNotMatch(elementFor("#titleGenerationHint").textContent, /同步标题状态/, "a settled title-state load never leaves a sync message on the hint line");
assert.equal(elementFor("#titleGenerateButton").textContent, "生成标题", "the button returns to its idle label after sync");
assert.equal(elementFor("#publishChannelsShortTitleInput").disabled, false, "a loaded blank script allows manually entering a Channels publish draft without generated titles");
sandbox.__titleBridge.renderTitleStateFor({
  script: { id: "blank-source-hidden", source: "blank", content: "空白脚本", stage: "title" },
  source: null,
});
assert.equal(elementFor("#titleSourceDetails").hidden, true, "blank scripts hide the original-title details while keeping title candidates available");
sandbox.__titleBridge.renderTitleStateFor({
  script: { id: "link-source-visible", source: "link", content: "链接脚本", stage: "title" },
  source: { title: "链接原标题", topics: ["#链接话题"] },
});
assert.equal(elementFor("#titleSourceDetails").hidden, false, "link scripts with extracted title data show the original-title details");
sandbox.__titleBridge.renderTitleStateFor({
  script: { id: "script-title", source: "blank", content: "", stage: "title", title: "空白稿" },
  source: null,
});
assert.equal(elementFor("#titleGenerateButton").disabled, false, "a blank script remains ready to generate without saving a body");
const generationPromise = Promise.all(elementFor("#titleGenerateButton").dispatchEvent({ type: "click" }));
await generationPromise;
assert.equal(elementFor("#titleGenerateButton").textContent, "正在生成标题…", "the generate button shows the in-flight state");
assert.equal(elementFor("#titleGenerationHint").textContent, "", "generation never draws its own hint line");
assert.ok(sandbox.pendingTimerDelays().includes(1500), "a started title task schedules a durable-state poll");
await sandbox.__titleBridge.loadTitleStateForScript();
assert.equal(elementFor("#titleGenerateButton").textContent, "正在生成标题…", "a refreshed title stage restores the persisted running state");
titleApiState = generatedTitleState;
titleGeneration = null;
sandbox.flushTimers();
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#douyinTitleCandidateList").children.length, 3, "generated state renders the three Douyin candidates without a mock fallback");
assert.equal(elementFor("#channelsTitleCandidateList").children.length, 3, "generated state renders the three Video Channels candidates without a mock fallback");
assert.equal(elementFor("#douyinTitleGroup").hidden, false, "generated Douyin candidates reveal the Douyin group");
assert.equal(elementFor("#channelsTitleGroup").hidden, false, "generated Channels candidates reveal the Channels group");
for (const listId of ["#douyinTitleCandidateList", "#channelsTitleCandidateList"]) {
  const list = elementFor(listId);
  assert.equal(list.children[0].getAttribute("role"), "radio", `${listId} candidate selection uses radio semantics`);
  assert.equal(list.children[0].getAttribute("aria-checked"), "true", `${listId} keeps an independent selected candidate`);
  assert.equal(list.children[0].getAttribute("tabindex"), "0", `${listId} has its own roving tab stop`);
  assert.equal(list.children[1].getAttribute("tabindex"), "-1", `${listId} removes unselected choices from tab order`);
}
const retainedTitleCards = elementFor("#douyinTitleCandidateList").children.slice();
elementFor("#douyinTitleCandidateList").scrollTop = 80;
sandbox.__titleBridge.renderTitleState();
assert.equal(elementFor("#douyinTitleCandidateList").children[0], retainedTitleCards[0], "unchanged title refresh preserves candidate nodes");
assert.equal(elementFor("#douyinTitleCandidateList").scrollTop, 80, "unchanged title refresh preserves scrolling");
const douyinSelectedCard = elementFor("#douyinTitleCandidateList").children[1];
douyinSelectedCard.dispatchEvent({ type: "click" });
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(titleSelectionRequests.at(-1), { platform: "douyin", candidateId: "candidate-2" }, "Douyin selection sends its platform and candidate id");
assert.equal(elementFor("#douyinTitleCandidateList").children[1], douyinSelectedCard, "Douyin selection updates cards without remounting");
assert.equal(elementFor("#douyinTitleCandidateList").children[0].querySelectorAll("em").length, 0, "a previously selected Douyin candidate no longer shows the selected badge");
assert.equal(elementFor("#douyinTitleCandidateList").children[1].querySelectorAll("em").length, 1, "the newly selected Douyin candidate shows one selected badge");
assert.equal(elementFor("#douyinTitleCandidateList").children[1].querySelectorAll("em")[0].textContent, "✓ 已选中", "the selection badge identifies the selected candidate");
const channelsSelectedCard = elementFor("#channelsTitleCandidateList").children[2];
channelsSelectedCard.dispatchEvent({ type: "click" });
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(titleSelectionRequests.at(-1), { platform: "channels", candidateId: "channel-3" }, "Video Channels selection is independent");
assert.equal(sandbox.__titleBridge.state().titleState.platforms.douyin.selectedId, "candidate-2", "Douyin selection remains committed after Channels selection");
assert.equal(elementFor("#publishDouyinTitleInput").value, "候选标题二", "Douyin publish draft uses the selected Douyin title");
assert.equal(elementFor("#publishChannelsShortTitleInput").value, "视频号短标题三", "Channels publish draft uses the selected short title");
assert.equal(elementFor("#publishDouyinTitleCount").textContent, "5/30", "Douyin candidate titles render their character count against the 30-character limit");
assert.equal(elementFor("#publishChannelsShortTitleCount").textContent, "7/16", "Channels candidate titles render their character count against the 16-character limit");
assert.equal(elementFor("#publishDouyinDescriptionInput").value, "抖音作品描述二 #话题二 #第二话题", "Douyin publish description appends the selected candidate topics at the end");
assert.equal(elementFor("#publishChannelsDescriptionInput").value, "视频号描述三 #视频号话题三", "Channels publish description appends the selected candidate topics at the end");
elementFor("#publishDouyinTitleInput").value = "我 的抖音标题";
elementFor("#publishDouyinDescriptionInput").value = "我的抖音描述 #手动话题一 #手动话题二";
for (const id of ["#publishDouyinTitleInput", "#publishDouyinDescriptionInput"]) elementFor(id).dispatchEvent({ type: "input" });
assert.equal(elementFor("#publishDouyinTitleCount").textContent, "7/30", "Douyin character count includes spaces after a manual edit");
await Promise.all(elementFor("#saveDouyinPublishDraftButton").dispatchEvent({ type: "click" }));
assert.deepEqual(publishDraftBodies.at(-1), { platform: "douyin", title: "我 的抖音标题", description: "我的抖音描述", topics: ["#手动话题一", "#手动话题二"] }, "Douyin save keeps topics stored separately while editing them inline at the end of the description");
assert.equal(elementFor("#publishChannelsShortTitleInput").value, "视频号短标题三", "Douyin saving does not disturb Channels editor buffer");
elementFor("#publishChannelsShortTitleInput").value = "视频 号自定义短标题";
elementFor("#publishChannelsDescriptionInput").value = "视频号自定义描述 #视频号自定义话题";
for (const id of ["#publishChannelsShortTitleInput", "#publishChannelsDescriptionInput"]) elementFor(id).dispatchEvent({ type: "input" });
assert.equal(elementFor("#publishChannelsShortTitleCount").textContent, "10/16", "Channels character count includes spaces after a manual edit");
await Promise.all(elementFor("#saveChannelsPublishDraftButton").dispatchEvent({ type: "click" }));
assert.deepEqual(publishDraftBodies.at(-1), { platform: "channels", shortTitle: "视频 号自定义短标题", description: "视频号自定义描述", topics: ["#视频号自定义话题"] }, "Channels save uses shortTitle and keeps inline topics separate");
await Promise.all(elementFor("#restoreDouyinSelectedTitleButton").dispatchEvent({ type: "click" }));
assert.equal(elementFor("#publishDouyinTitleInput").value, "候选标题二", "restoring Douyin only restores the selected Douyin candidate");
assert.equal(elementFor("#publishDouyinTitleCount").textContent, "5/30", "restoring Douyin also restores its character count");
assert.equal(elementFor("#publishChannelsShortTitleInput").value, "视频 号自定义短标题", "restoring Douyin leaves Channels editor unchanged");
elementFor("#publishDouyinTitleInput").value = "未保存的抖音标题";
elementFor("#publishDouyinDescriptionInput").value = "未保存的抖音描述 #未保存话题";
for (const id of ["#publishDouyinTitleInput", "#publishDouyinDescriptionInput"]) elementFor(id).dispatchEvent({ type: "input" });
await sandbox.__titleBridge.loadTitleStateForScript();
assert.equal(elementFor("#publishDouyinTitleInput").value, "未保存的抖音标题", "same-script title reload retains an unsaved Douyin title edit");
assert.equal(elementFor("#publishDouyinDescriptionInput").value, "未保存的抖音描述 #未保存话题", "same-script title reload retains an unsaved Douyin description edit with its inline topics");
failPublishDraft = true;
await Promise.all(elementFor("#saveDouyinPublishDraftButton").dispatchEvent({ type: "click" }));
failPublishDraft = false;
assert.equal(elementFor("#publishDouyinTitleInput").value, "未保存的抖音标题", "a failed Douyin save preserves the dirty local buffer");
deferTitleSelection = true;
const deferredDouyinCard = elementFor("#douyinTitleCandidateList").children[2];
deferredDouyinCard.dispatchEvent({ type: "click" });
assert.equal(elementFor("#douyinTitleCandidateList").children[2], deferredDouyinCard, "a deferred Douyin selection keeps its candidate card mounted");
assert.equal(elementFor("#douyinTitleCandidateList").children[0].disabled, true, "a deferred selection disables conflicting choices");
deferredTitleSelectionResolve();
await new Promise((resolve) => setImmediate(resolve));
deferTitleSelection = false;
assert.equal(elementFor("#douyinTitleCandidateList").children[2], deferredDouyinCard, "a completed deferred Douyin selection keeps candidate DOM nodes mounted");
assert.equal(document.activeElement, deferredDouyinCard, "a completed deferred selection restores keyboard focus to its selected card");
await sandbox.__titleBridge.openTitlePromptSettings();
assert.equal(elementFor("#titlePromptModal").hidden, false, "title prompt settings use their own modal");
assert.equal(elementFor("#titlePromptModalInput").value, "生成三个短标题", "the title prompt modal loads title settings rather than script settings");
elementFor("#titlePromptModalInput").value = "新的标题提示词";
await sandbox.__titleBridge.saveTitlePromptSettings();
assert.equal(elementFor("#titlePromptModal").hidden, true, "saving title settings closes only the title prompt modal");

// A persisted failure from an earlier run must not sit on the hint line while the
// script still shows usable titles; only a failure observed live gets surfaced.
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-stale-title", name: "陈旧标题账号", platform: "both" }],
  accountId: "account-stale-title",
  scriptId: "script-stale-title",
  script: { id: "script-stale-title", accountId: "account-stale-title", source: "blank", content: "", stage: "title", title: "陈旧失败脚本" },
});
let staleGeneration = { jobId: "stale-job", status: "failed", error: { code: "title_generation_failed", message: "该能力暂未开放，请稍后再试。" } };
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-stale-title/title-state" && !options.method) {
    return Promise.resolve(response({ state: generatedTitleState, source: null, sourceReady: true, generation: staleGeneration }));
  }
  if (url === "/api/scripts/script-stale-title/title-generate" && options.method === "POST") {
    staleGeneration = { jobId: "fresh-job", status: "running" };
    return Promise.resolve(response({ generation: staleGeneration }));
  }
  throw new Error(`Unexpected stale-title fetch: ${options.method || "GET"} ${url}`);
};
await sandbox.__titleBridge.loadTitleStateForScript();
assert.equal(elementFor("#douyinTitleCandidateList").children.length, 3, "a stored earlier failure still renders the candidates it left behind");
assert.equal(elementFor("#titleGenerationHint").textContent, "", "a stored failure never draws the hint line over usable title candidates");
assert.equal(elementFor("#titleGenerateButton").disabled, false, "stale failure keeps regeneration available when candidates exist");

elementFor("#toast").textContent = "";
await sandbox.__titleBridge.generateTitles();
assert.ok(sandbox.pendingTimerDelays().includes(1500), "a started regeneration schedules its durable-state poll");
staleGeneration = { jobId: "fresh-job", status: "failed", error: { code: "title_generation_failed", message: "该能力暂未开放，请稍后再试。" } };
sandbox.runTimersAt(1500);
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#toast").textContent, "该能力暂未开放，请稍后再试。", "a live regeneration failure surfaces as a toast");
assert.equal(elementFor("#titleGenerationHint").textContent, "", "a failed regeneration keeps the hint line clear while candidates remain");
sandbox.cancelTimers();

// A migrated Douyin-only state keeps its candidate nodes and keyboard focus while Channels remains pending.
const legacyDouyinState = { platforms: {
  douyin: { candidates: titleCandidates, selectedId: "candidate-1", publishDraft: { title: "候选标题一", description: "抖音作品描述一", topics: ["#话题一"], isCustomized: false } },
} };
let resolveLegacySelection;
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "legacy-account", name: "旧版账号", platform: "douyin" }],
  accountId: "legacy-account",
  scriptId: "legacy-script",
  script: { id: "legacy-script", accountId: "legacy-account", source: "blank", content: "旧版脚本", stage: "title", title: "旧版脚本" },
});
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/legacy-script/title-state" && !options.method) return Promise.resolve(response({ state: legacyDouyinState, source: null }));
  if (url === "/api/scripts/legacy-script/title-selection" && options.method === "PATCH") {
    assert.deepEqual(JSON.parse(options.body), { platform: "douyin", candidateId: "candidate-2" }, "legacy selection keeps the Douyin request contract");
    return new Promise((resolve) => { resolveLegacySelection = () => resolve(response({ state: { platforms: { douyin: { ...legacyDouyinState.platforms.douyin, selectedId: "candidate-2", publishDraft: { title: "候选标题二", description: "抖音作品描述二", topics: ["#话题二", "#第二话题"], isCustomized: false } } } } })); });
  }
  throw new Error(`Unexpected legacy title fetch: ${options.method || "GET"} ${url}`);
};
await sandbox.__titleBridge.loadTitleStateForScript();
assert.equal(elementFor("#channelsTitleGroup").hidden, true, "legacy state hides the Channels group until candidates exist");
assert.equal(elementFor("#douyinTitleGroup").hidden, false, "legacy Douyin candidates keep the Douyin group visible");
assert.match(elementFor("#channelsTitleCandidateList").children[0].textContent, /视频号标题待生成/, "legacy state keeps the Channels group in its pending state");
const legacyNextCard = elementFor("#douyinTitleCandidateList").children[1];
elementFor("#douyinTitleCandidateList").children[0].focus();
elementFor("#douyinTitleCandidateList").children[0].dispatchEvent({ type: "keydown", key: "ArrowRight", preventDefault() {} });
resolveLegacySelection();
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#douyinTitleCandidateList").children[1], legacyNextCard, "legacy selection does not remount existing Douyin candidate nodes");
assert.equal(document.activeElement, legacyNextCard, "legacy ArrowRight selection restores focus to the live selected candidate");

// A deferred selection from the old script cannot move focus inside a new script with matching candidate ids.
const scriptAState = { platforms: {
  douyin: { candidates: titleCandidates, selectedId: "candidate-1", publishDraft: { title: "候选标题一", description: "抖音作品描述一", topics: ["#话题一"], isCustomized: false } },
} };
const scriptBState = { platforms: {
  douyin: { candidates: titleCandidates, selectedId: "candidate-2", publishDraft: { title: "候选标题二", description: "抖音作品描述二", topics: ["#话题二"], isCustomized: false } },
} };
let resolveStaleSelection;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/focus-script-a/title-state" && !options.method) return Promise.resolve(response({ state: scriptAState, source: null }));
  if (url === "/api/scripts/focus-script-a/title-selection" && options.method === "PATCH") return new Promise((resolve) => { resolveStaleSelection = () => resolve(response({ state: scriptAState })); });
  if (url === "/api/scripts/focus-script-b/title-state" && !options.method) return Promise.resolve(response({ state: scriptBState, source: null }));
  throw new Error(`Unexpected focus-isolation fetch: ${options.method || "GET"} ${url}`);
};
sandbox.__workspaceBridge.seed({ accountItems: [{ id: "focus-account", name: "焦点账号", platform: "douyin" }], accountId: "focus-account", scriptId: "focus-script-a", script: { id: "focus-script-a", accountId: "focus-account", source: "blank", content: "脚本 A", stage: "title" } });
await sandbox.__titleBridge.loadTitleStateForScript();
const oldScriptSelectedCard = elementFor("#douyinTitleCandidateList").children[0];
oldScriptSelectedCard.focus();
oldScriptSelectedCard.dispatchEvent({ type: "keydown", key: "ArrowRight", preventDefault() {} });
assert.equal(typeof resolveStaleSelection, "function", "old-script selection is pending before the script switch");
sandbox.__workspaceBridge.seed({ accountItems: [{ id: "focus-account", name: "焦点账号", platform: "douyin" }], accountId: "focus-account", scriptId: "focus-script-b", script: { id: "focus-script-b", accountId: "focus-account", source: "blank", content: "脚本 B", stage: "title" } });
await sandbox.__titleBridge.loadTitleStateForScript();
const newScriptSelectedCard = elementFor("#douyinTitleCandidateList").children[1];
assert.notEqual(document.activeElement, newScriptSelectedCard, "a stale focus target from script A cannot focus the same candidate id in script B");
resolveStaleSelection();

// Blank-script titles are edited in place, while imported link titles remain read-only.
let titleSave;
let failNextTitleSave = false;
let deferTitleSave = false;
let resolveDeferredTitleSave;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/blank-title/panel-state") return Promise.resolve(response({
    script: { id: "blank-title", accountId: "account-a", source: "blank", stage: "edit", title: "旧标题" },
    task: null,
    coverState: { state: {} },
    titleState: { state: null, source: null, sourceReady: true },
  }));
  if (url === "/api/scripts/blank-title/title" && options.method === "PUT") {
    titleSave = { url, options };
    if (failNextTitleSave) return Promise.resolve({ ok: false, json: async () => ({ detail: { message: "标题保存失败" } }) });
    if (deferTitleSave) return new Promise((resolve) => { resolveDeferredTitleSave = () => resolve(response({ id: "blank-title", accountId: "account-a", source: "blank", stage: "edit", title: JSON.parse(options.body).title })); });
    return Promise.resolve(response({ id: "blank-title", accountId: "account-a", source: "blank", stage: "edit", title: JSON.parse(options.body).title }));
  }
  if (url === "/api/scripts/link-title/panel-state") return Promise.resolve(response({
    script: { id: "link-title", accountId: "account-a", source: "link", stage: "edit", title: "链接标题" },
    task: { title: "链接标题" },
    coverState: { state: {} },
    titleState: { state: null, source: null, sourceReady: true },
  }));
  throw new Error(`Unexpected title-edit fetch: ${options.method || "GET"} ${url}`);
};
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-a", name: "A", platform: "douyin" }],
  accountId: "account-a",
  scriptItems: [{ id: "blank-title", accountId: "account-a", source: "blank", stage: "edit", title: "旧标题" }],
});
await sandbox.__workspaceBridge.selectScript("blank-title", "account-a");
elementFor("#workspaceTitle").dispatchEvent({ type: "click" });
assert.equal(elementFor("#workspaceTitleInput").hidden, false, "clicking a blank-script title opens its inline editor");
assert.equal(document.activeElement, elementFor("#workspaceTitleInput"), "opening the title editor moves focus into the input");
elementFor("#workspaceTitleInput").value = "夏季凉席开场";
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} }));
assert.deepEqual(JSON.parse(titleSave.options.body), { title: "夏季凉席开场" }, "Enter saves the edited title");
assert.equal(elementFor("#workspaceTitle").textContent, "夏季凉席开场", "a successful title save updates the visible workspace title");

elementFor("#workspaceTitle").dispatchEvent({ type: "click" });
elementFor("#workspaceTitleInput").value = "失焦保存标题";
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "blur" }));
assert.equal(elementFor("#workspaceTitle").textContent, "失焦保存标题", "blurring the inline editor saves its title");

const titleSaveCountBeforeEscape = fetchCalls.length;
elementFor("#workspaceTitle").dispatchEvent({ type: "click" });
elementFor("#workspaceTitleInput").value = "应当取消";
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} }));
assert.equal(elementFor("#workspaceTitle").textContent, "失焦保存标题", "Escape restores the previously visible title");
assert.equal(fetchCalls.length, titleSaveCountBeforeEscape, "Escape does not send a title-save request");

const titlePutCountBeforeEmpty = fetchCalls.filter((call) => call.url === "/api/scripts/blank-title/title" && call.options.method === "PUT").length;
elementFor("#workspaceTitle").dispatchEvent({ type: "click" });
elementFor("#workspaceTitleInput").value = "   ";
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} }));
assert.equal(
  fetchCalls.filter((call) => call.url === "/api/scripts/blank-title/title" && call.options.method === "PUT").length,
  titlePutCountBeforeEmpty,
  "an empty title does not send a PUT request",
);
assert.equal(elementFor("#workspaceTitleInput").hidden, true, "an empty title immediately closes the inline editor");
assert.equal(elementFor("#workspaceTitle").textContent, "失焦保存标题", "an empty title immediately restores the most recent valid title");

deferTitleSave = true;
elementFor("#workspaceTitle").dispatchEvent({ type: "click" });
elementFor("#workspaceTitleInput").value = "保存中标题";
const inFlightTitleSave = elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} });
assert.equal(elementFor("#workspaceTitleInput").disabled, true, "a pending title save disables the editor");
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} }));
assert.equal(elementFor("#workspaceTitleInput").hidden, false, "Escape cannot cancel a pending title save");
resolveDeferredTitleSave();
await Promise.all(inFlightTitleSave);
deferTitleSave = false;
assert.equal(elementFor("#workspaceTitle").textContent, "保存中标题", "a pending save still updates the title after Escape is pressed");
assert.equal(elementFor("#workspaceTitleInput").hidden, true, "the editor closes after its pending save succeeds");
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} }));
assert.equal(elementFor("#workspaceTitle").textContent, "保存中标题", "Escape after a completed save does nothing");

failNextTitleSave = true;
elementFor("#workspaceTitle").dispatchEvent({ type: "click" });
elementFor("#workspaceTitleInput").value = "失败后保留";
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} }));
failNextTitleSave = false;
assert.equal(elementFor("#workspaceTitleInput").hidden, false, "a failed title save leaves the inline editor open");
assert.equal(elementFor("#workspaceTitleInput").value, "失败后保留", "a failed title save preserves the typed input");
await Promise.all(elementFor("#workspaceTitleInput").dispatchEvent({ type: "keydown", key: "Escape", preventDefault() {} }));

// Account prompt reads are isolated and a delayed response from an account that
// is no longer active cannot overwrite the latest account's prompt.
let resolveOldPrompt;
let resolveNewPrompt;
const promptTemplates = [
  { id: "general", name: "通用仿写", systemPrompt: "通用提示词" },
  { id: "retention", name: "高留存口播", systemPrompt: "高留存提示词" },
  { id: "story", name: "故事化表达", systemPrompt: "故事提示词" },
];
sandbox.__workspaceBridge.seed({ accountItems: [{ id: "prompt-old" }, { id: "prompt-new" }], accountId: "prompt-old" });
fetchOverride = (url, options = {}) => {
  if (url === "/api/accounts/prompt-old/rewrite-prompt" && !options.method) {
    return new Promise((resolve) => { resolveOldPrompt = () => resolve(response({ systemPrompt: "旧账号提示词", templates: promptTemplates, selectedTemplateId: "general" })); });
  }
  if (url === "/api/accounts/prompt-new/rewrite-prompt" && !options.method) {
    return new Promise((resolve) => { resolveNewPrompt = () => resolve(response({ systemPrompt: "通用提示词", templates: promptTemplates, selectedTemplateId: "general" })); });
  }
  if (url === "/api/accounts/prompt-new/rewrite-prompt" && options.method === "PUT") {
    assert.deepEqual(JSON.parse(options.body), { templateId: "retention", systemPrompt: "保存后的多行提示词\n第二行" });
    return Promise.resolve(response({
      systemPrompt: "保存后的多行提示词\n第二行",
      selectedTemplateId: "retention",
      templates: [
        promptTemplates[0],
        { ...promptTemplates[1], systemPrompt: "保存后的多行提示词\n第二行" },
        promptTemplates[2],
      ],
    }));
  }
  throw new Error(`Unexpected prompt persistence fetch: ${options.method || "GET"} ${url}`);
};
const oldPromptLoad = sandbox.__workspaceBridge.loadAccountRewritePrompt("prompt-old");
sandbox.__workspaceBridge.seed({ accountItems: [{ id: "prompt-old" }, { id: "prompt-new" }], accountId: "prompt-new" });
const newPromptLoad = sandbox.__workspaceBridge.loadAccountRewritePrompt("prompt-new");
resolveNewPrompt();
await newPromptLoad;
resolveOldPrompt();
await oldPromptLoad;
assert.equal(sandbox.__workspaceBridge.state().activeSystemPrompt, "通用提示词", "a stale account prompt response cannot overwrite the active account");
sandbox.__workspaceBridge.openPromptSettings();
elementFor("#promptModalInput").value = "保存后的多行提示词\n第二行";
sandbox.confirm = () => false;
sandbox.__workspaceBridge.selectRewritePromptTemplate("retention");
assert.equal(elementFor("#promptModalInput").value, "保存后的多行提示词\n第二行", "declining the warning keeps the unsaved template text in place");
sandbox.confirm = () => true;
sandbox.__workspaceBridge.selectRewritePromptTemplate("retention");
assert.equal(elementFor("#promptModalInput").value, "高留存提示词", "accepting the warning loads the selected template text");
elementFor("#promptModalInput").value = "保存后的多行提示词\n第二行";
await sandbox.__workspaceBridge.saveAccountRewritePrompt();
assert.equal(sandbox.__workspaceBridge.state().activeSystemPrompt, "保存后的多行提示词\n第二行", "saving persists the active account prompt before updating local state");
assert.equal(sandbox.__workspaceBridge.state().selectedRewritePromptTemplateId, "retention", "saving the selected template makes it the prompt used for later rewrites");

await sandbox.__workspaceBridge.selectScript("link-title", "account-a");
elementFor("#workspaceTitle").dispatchEvent({ type: "click" });
assert.equal(elementFor("#workspaceTitleInput").hidden, true, "link-script titles do not expose the inline editor");

// The sidebar orders scripts by creation time (newest first) and ignores edits,
// so editing an older script never reshuffles its position.
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "sort-account", name: "排序账号", platform: "douyin" }],
  accountId: "sort-account",
  scriptId: "script-old",
  script: { id: "script-old", accountId: "sort-account", source: "blank", content: "x", stage: "edit" },
  scriptItems: [
    { id: "script-old", accountId: "sort-account", source: "blank", title: "旧脚本", stage: "edit", createdAt: "2026-08-01T00:00:00", updatedAt: "2026-08-01T00:00:00" },
    { id: "script-new", accountId: "sort-account", source: "blank", title: "新建脚本", stage: "edit", createdAt: "2026-08-11T00:00:00", updatedAt: "2026-08-11T00:00:00" },
    { id: "script-just-edited", accountId: "sort-account", source: "blank", title: "刚编辑的旧脚本", stage: "edit", createdAt: "2026-07-01T00:00:00", updatedAt: "2026-08-12T00:00:00" },
  ],
});
sandbox.__workspaceBridge.renderScriptList();
const orderedScripts = elementFor("#historyList").children.filter((button) => button.className.includes("history-record"));
assert.equal(orderedScripts[0].children[0].textContent, "新建脚本", "the newest created script is listed first");
assert.equal(orderedScripts[1].children[0].textContent, "旧脚本", "an older created script comes second");
assert.equal(orderedScripts[2].children[0].textContent, "刚编辑的旧脚本", "an edited script stays at its creation position");

// Durable-state polling is throttled: a failing endpoint backs off instead of
// retrying at the base rate, and a hidden tab parks its poll instead of issuing
// background requests.
sandbox.__workspaceBridge.seed({
  accountItems: [{ id: "account-throttle", name: "节流账号", platform: "douyin" }],
  accountId: "account-throttle",
  scriptId: "script-throttle",
  script: { id: "script-throttle", accountId: "account-throttle", source: "blank", content: "", stage: "title", title: "节流脚本" },
});
let throttleGeneration = null;
let titleStateShouldFail = false;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-throttle/title-state" && !options.method) {
    if (titleStateShouldFail) return Promise.reject(new Error("标题状态网关不可用"));
    return Promise.resolve(response({ state: null, source: null, sourceReady: true, generation: throttleGeneration }));
  }
  if (url === "/api/scripts/script-throttle/title-generate" && options.method === "POST") {
    throttleGeneration = { jobId: "throttle-job", status: "running" };
    return Promise.resolve(response({ generation: throttleGeneration }));
  }
  throw new Error(`Unexpected throttle fetch: ${options.method || "GET"} ${url}`);
};
sandbox.cancelTimers();
await sandbox.__titleBridge.generateTitles();
assert.equal(sandbox.pendingTimerDelays().includes(1500), true, "a running title job schedules its first poll at the base delay");

document.visibilityState = "hidden";
assert.equal(sandbox.runTimersAt(1500), 1, "the base-delay poll is the one under test");
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(sandbox.pendingTimerDelays().length, 0, "a hidden tab parks the title poll instead of scheduling a background request");
document.visibilityState = "visible";
document.dispatchEvent({ type: "visibilitychange" });
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(sandbox.pendingTimerDelays(), [1500], "returning to the tab resumes the parked poll at the base delay");

titleStateShouldFail = true;
sandbox.runTimersAt(1500);
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(sandbox.pendingTimerDelays(), [3000], "a failed title poll retries with exponential backoff");

const settle = async () => {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
};
for (const [expectedDelay, nextDelay] of [[3000, 6000], [6000, 8000], [8000, 8000]]) {
  sandbox.runTimersAt(expectedDelay);
  await settle();
  assert.deepEqual(sandbox.pendingTimerDelays(), [nextDelay], `a failing poll at ${expectedDelay}ms retries at ${nextDelay}ms`);
}

titleStateShouldFail = false;
sandbox.runTimersAt(8000);
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(sandbox.pendingTimerDelays(), [1500], "a recovered title poll returns to the base delay");
sandbox.cancelTimers();
document.visibilityState = "visible";

console.log("frontend async processing, platform, and stage races: ok");

// Saving script status invalidates the cached topic list, including after navigation.
{
  let invalidations = 0;
  sandbox.topicsModule = { invalidate() { invalidations += 1; } };
  const script = { id: "topic-linked", accountId: "account-topic", workflowStatus: "pending", source: "blank", stage: "edit" };
  sandbox.__workspaceBridge.seed({ accountId: script.accountId, scriptId: script.id, script, scriptItems: [script] });
  fetchOverride = async (url) => {
    assert.equal(url, "/api/scripts/topic-linked/workflow-status");
    return response({ ...script, workflowStatus: "editing" });
  };
  const target = { closest: () => ({ dataset: { workflowStatus: "editing" } }) };
  await Promise.all(elementFor("#scriptWorkflowStatusMenu").dispatchEvent({ type: "click", target }));
  assert.equal(invalidations, 1, "successful status changes invalidate topic cache");
  assert.equal(sandbox.__workspaceBridge.state().activeScript.workflowStatus, "editing");
}

// Creation sends a workspace name and stage only; a pending request prevents duplicate submission.
for (const stage of ["existing", "new"]) {
  elementFor("#accountNameInput").value = "  跨平台工作台  ";
  elementFor('[name="onboardingStage"]:checked').value = stage;
  let rejectCreation;
  fetchOverride = (url, options) => {
    assert.equal(url, "/api/accounts");
    assert.deepEqual(JSON.parse(options.body), { name: "跨平台工作台", onboardingStage: stage });
    return new Promise((resolve, reject) => { rejectCreation = reject; });
  };
  const pending = elementFor("#saveAccountCreateButton").dispatchEvent({ type: "click" });
  assert.equal(elementFor("#saveAccountCreateButton").disabled, true);
  rejectCreation(new Error("isolated test failure"));
  await Promise.all(pending);
  assert.equal(elementFor("#saveAccountCreateButton").disabled, false);
  assert.equal(elementFor("#accountNameInput").value, "  跨平台工作台  ");
}
console.log("workspace creation: platform-free payload, stages, pending state and failure recovery passed");

// Empty-account lifecycle: late responses must not resurrect deleted context.
{
let resolveOldPrompt;
const moduleClears = [];
sandbox.homeModule = { onAccountChange: id => moduleClears.push(id) };
sandbox.__workspaceBridge.seed({accountItems: [{id:'last',name:'最后一个',isSystem:false}], accountId:'last', scriptId:'old-script'});
fetchOverride = url => {
  if (url.endsWith('/rewrite-prompt')) return new Promise(resolve => { resolveOldPrompt = resolve; });
  throw new Error(`Unexpected late request ${url}`);
};
const latePrompt = sandbox.__workspaceBridge.loadAccountRewritePrompt('last');
let resolveOldList;
fetchOverride = () => new Promise(resolve => { resolveOldList = resolve; });
const lateList = sandbox.__workspaceBridge.loadAccounts();
fetchOverride = () => Promise.resolve(response({items:[]}));
await sandbox.__workspaceBridge.loadAccounts();
resolveOldList(response({items:[{id:'last',name:'已删除工作台'}]}));
await lateList;
assert.equal(sandbox.workspaceAccountState, 'empty');
assert.equal(elementFor('.tool-layout').hidden, true);
assert.equal(elementFor('.tool-layout').inert, true);
assert.equal(elementFor('#workspaceGateCreate').hidden, false);
assert.equal(sandbox.__workspaceBridge.state().activeAccountId, null);
assert.equal(sandbox.__workspaceBridge.state().activeScriptId, null);
assert.deepEqual(moduleClears, [null]);
assert.deepEqual(JSON.parse(localStorageEntries.get('workspaceActiveSelection.v1')), {accountId:'',scriptId:''});
const promptBeforeLateResponse = sandbox.__workspaceBridge.state().activeSystemPrompt;
resolveOldPrompt(response({systemPrompt:'旧工作台的迟到响应'}));
await latePrompt;
assert.equal(sandbox.__workspaceBridge.state().activeSystemPrompt, promptBeforeLateResponse);
fetchOverride = () => Promise.resolve({ok:false,json:async()=>({message:'读取失败'})});
await sandbox.__workspaceBridge.bootstrapWorkspace();
assert.equal(sandbox.workspaceAccountState, 'error');
assert.equal(elementFor('#workspaceGateCreate').hidden, true);
assert.equal(elementFor('#workspaceGateRetry').hidden, false);
assert.equal(elementFor('.tool-layout').hidden, true);
fetchOverride = () => Promise.resolve(response({items:[]}));
await sandbox.__workspaceBridge.bootstrapWorkspace();
assert.equal(sandbox.workspaceAccountState, 'empty');
await Promise.all(elementFor('#workspaceGateCreate').dispatchEvent({type:'click'}));
assert.equal(elementFor('#accountCreateModal').hidden, false);
await Promise.all(elementFor('#cancelAccountCreateButton').dispatchEvent({type:'click'}));
assert.equal(elementFor('#accountCreateModal').hidden, true);
assert.equal(sandbox.workspaceAccountState, 'empty');
console.log('workspace availability: empty context, late response, failure/retry and cancelled creation passed');

}
