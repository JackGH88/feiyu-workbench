/* 新建脚本面板（直接创建 / 链接仿写）的关键交互。 */
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

class FakeClassList {
  constructor() {
    this.values = new Set();
  }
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

class FakeElement {
  constructor(name) {
    this.name = name;
    this.listeners = new Map();
    this.children = [];
    this.dataset = {};
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this._childrenBySelector = new Map();
    this._value = "";
    this._textContent = "";
    this._hidden = false;
    this._disabled = false;
  }
  get value() { return this._value; }
  set value(next) { this._value = String(next); }
  get textContent() { return this._textContent + this.children.map((child) => child.textContent).join(""); }
  set textContent(next) { this._textContent = String(next); }
  get hidden() { return this._hidden; }
  set hidden(next) { this._hidden = Boolean(next); }
  get disabled() { return this._disabled; }
  set disabled(next) { this._disabled = Boolean(next); }
  addEventListener(type, listener) {
    const list = this.listeners.get(type) || [];
    list.push(listener);
    this.listeners.set(type, list);
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  remove() {}
  focus() {}
  select() {}
  scrollIntoView() {}
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  closest() { return this.closestElement || this; }
  querySelector(selector) {
    if (!this._childrenBySelector.has(selector)) {
      this._childrenBySelector.set(selector, new FakeElement(selector));
    }
    return this._childrenBySelector.get(selector);
  }
  querySelectorAll() { return []; }
  click() { this.dispatch("click"); }
  dispatch(type, event = {}) {
    for (const listener of this.listeners.get(type) || []) {
      listener({ stopPropagation() {}, preventDefault() {}, target: this, ...event });
    }
  }
}

const elements = new Map();
function elementFor(id) {
  if (!elements.has(id)) elements.set(id, new FakeElement("#" + id));
  return elements.get(id);
}

const layout = new FakeElement(".tool-layout");
const modeButtons = ["link", "direct"].map((mode) => {
  const button = new FakeElement("[data-draft-mode=" + mode + "]");
  button.dataset.draftMode = mode;
  return button;
});
const libraryTabs = ["hook", "structure"].map((tab) => {
  const button = new FakeElement("[data-library-tab=" + tab + "]");
  button.dataset.libraryTab = tab;
  return button;
});
const formatTabs = ["video", "article"].map((format) => {
  const button = new FakeElement("[data-structure-format=" + format + "]");
  button.dataset.structureFormat = format;
  return button;
});
const assetKindTabs = ["hook", "structure"].map((kind) => {
  const button = new FakeElement("[data-asset-kind=" + kind + "]");
  button.dataset.assetKind = kind;
  return button;
});

const documentEvents = new FakeElement("document");
const document = {
  hidden: false,
  body: new FakeElement("body"),
  querySelector: (selector) => (selector === ".tool-layout" ? layout : elementFor(selector)),
  querySelectorAll: (selector) => {
    if (selector === "[data-draft-mode]") return modeButtons;
    if (selector === "[data-library-tab]") return libraryTabs;
    if (selector === "[data-structure-format]") return formatTabs;
    if (selector === "[data-asset-kind]") return assetKindTabs;
    return [];
  },
  createElement: (tag) => new FakeElement("<" + tag + ">"),
  createElementNS: (_ns, tag) => new FakeElement("<" + tag + ">"),
  getElementById: elementFor,
  addEventListener: (...args) => documentEvents.addEventListener(...args),
};

const toasts = [];
const fetchCalls = [];
/* The 去创作 prefill must survive a topic list that has not arrived yet. */
let topicsDeferred = false;
let topicLoadFails = false;
/* 选题库也会被选题页以外的模块写入，所以测试要能改写服务端的选题列表，
   模拟「本地缓存比服务端旧」这种第一次点「去创作」的场景。 */
const DEFAULT_TOPIC_ITEMS = [{ id: "topic-1", title: "本周选题", outline: "大纲", format: "video" }];
let topicItems = DEFAULT_TOPIC_ITEMS.slice();
/* The workspace endpoint is what the return poll reads back. */
let workspaceScript = null;
function fetch(url, options = {}) {
  fetchCalls.push({ url, options });
  const respond = (payload) => Promise.resolve({ ok: true, status: 200, json: async () => payload });
  if (url.endsWith("/workspace")) return respond({ script: workspaceScript });
  if (url.endsWith("/writing-assets")) return respond({ hooks: HOOKS.slice(), structures: STRUCTURES.slice() });
  if (url.endsWith("/topics")) {
    if (topicLoadFails) return Promise.reject(new Error("offline"));
    if (topicsDeferred) {
      topicsDeferred = false;
      return respond({ items: [] });
    }
    return respond({ items: topicItems.map((topic) => ({ ...topic })) });
  }
  if (url.endsWith("/writing-agent")) return respond({ scriptId: "script-new", taskId: "task-1", message: "已请求打开 Codex" });
  if (url.endsWith("/writing-agent/preview")) return respond({ prompt: "预览指令" });
  if (url.endsWith("/scripts/draft")) return respond({ id: "script-draft" });
  if (url.endsWith("/scripts")) return respond({ items: [{ id: "script-new" }] });
  if (url.includes("/writing-return/")) return respond({ id: "script-new" });
  if (url.endsWith("/memories")) {
    return respond({
      items: MEMORY_ITEMS.map((item) => ({ ...item })),
      errors: [],
      counts: {
        total: MEMORY_ITEMS.length,
        enabled: MEMORY_ITEMS.filter((item) => item.enabled).length,
      },
    });
  }
  throw new Error("Unexpected fetch: " + url);
}

/* 只有已启用的爆款文案可以按篇勾选；写作偏好不进入这个入口。 */
const MEMORY_ITEMS = [
  { id: "pref-content", title: "口语化", content: "使用短句，像聊天一样。", category: "preference", scope: "content", enabled: true },
  { id: "pref-both", title: "讲具体案例", content: "用可验证的例子。", category: "preference", scope: "both", enabled: true },
  { id: "pref-structure", title: "历史结构偏好", content: "旧偏好也应应用", category: "preference", scope: "structure", enabled: true },
  { id: "pref-disabled", title: "已停用", content: "不应显示", category: "preference", scope: "content", enabled: false },
  { id: "legacy-exp", title: "我的真实经历", category: "experience", enabled: true },
  { id: "exp-1", title: "第一次做 AI 视频的经历", category: "reference_copy", enabled: true, summary: "从脚本到剪辑" },
  { id: "exp-2", title: "已停用的经历", category: "reference_copy", enabled: false, summary: "" },
  { id: "pref-1", title: "开头先讲场景", category: "preference", enabled: true, summary: "" },
];

const HOOKS = [
  { id: "hook-quantified", kind: "hook", name: "量化冲击", description: "具体数字", example: "例：3 个步骤", content: "用量化开头", steps: [], format: "", builtin: true },
  { id: "hook-pain", kind: "hook", name: "先说你的难", description: "痛点扎心", example: "例：资料找半天", content: "先讲痛点", steps: [], format: "", builtin: true },
];
const STRUCTURES = [
  { id: "structure-video-problem", kind: "structure", name: "痛点解决型", format: "video", steps: ["痛点开场", "方法", "结尾"], content: "痛点开场 → 方法 → 结尾", builtin: true },
  { id: "structure-article-problem", kind: "structure", name: "图文痛点", format: "article", steps: ["痛点", "步骤"], content: "痛点 → 步骤", builtin: true },
];

const sandbox = {
  console,
  document,
  fetch,
  navigator: { clipboard: { writeText: async () => {} } },
  setTimeout: (callback) => { callback(); return 1; },
  clearTimeout() {},
  confirm: () => true,
  toast: [],
};
sandbox.WritingAssistants = {isConfigured: () => true, label: () => "Codex 生成"};
const tones = [];
let audioContext;
sandbox.AudioContext = class {
  constructor() { this.state = "suspended"; this.currentTime = 0; audioContext = this; }
  resume() { this.state = "running"; return Promise.resolve(); }
  createGain() { return { gain: { setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {}, disconnect() {} }; }
  createOscillator() { return { frequency: { setValueAtTime() {} }, connect() {}, disconnect() {},
    start() { tones.push(sandbox.loadedScript); }, stop() {} }; }
};
sandbox.CustomEvent = class { constructor(type, options) { this.type = type; this.detail = options.detail; } };
sandbox.dispatchEvent = event => browserEvents.dispatch(event.type, event);
sandbox.window = sandbox;
const browserEvents = new FakeElement("window");
sandbox.addEventListener = (...args) => browserEvents.addEventListener(...args);
sandbox.showToast = (message, type, duration) => toasts.push({ message, type, duration });
sandbox.readJson = async (response) => response.json();
sandbox.responseMessage = (error, fallback) => (error && error.message) || fallback;
sandbox.accounts = [{ id: "account-a", platform: "douyin" }];
sandbox.activeAccountId = "account-a";
sandbox.activeScriptId = "";
sandbox.activeScript = null;
sandbox.scripts = [];
sandbox.loadScripts = async (accountId, scriptId) => { sandbox.loadedScript = scriptId; if (workspaceScript?.id === scriptId) sandbox.activeScript = workspaceScript; };
sandbox.renderScriptList = () => { sandbox.listRendered = true; };
/* Polling helpers live in app.js; the panel only schedules through them, so the
   harness records the parked callback instead of running the real timer. */
const scheduledPolls = new Map();
sandbox.pollDelayFor = (baseDelay) => baseDelay;
sandbox.schedulePoll = (key, callback, delay) => {
  scheduledPolls.set(key, { callback, delay });
  return { key };
};
sandbox.cancelPoll = (key) => {
  scheduledPolls.delete(key);
  return null;
};
let topicsRefreshes = 0;
sandbox.topicsModule = { refresh: () => { topicsRefreshes += 1; } };
/* 创作 is a separate sidebar entry, so both creation paths hand the new script to 脚本. */
const moduleSwitches = [];
const openedScripts = [];
sandbox.selectWorkspaceModule = (module) => moduleSwitches.push(module);
sandbox.openScriptById = async (scriptId, accountId) => openedScripts.push([scriptId, accountId]);
let createViewActive = false;
sandbox.isCreateViewActive = () => createViewActive;

const source = fs.readFileSync("static/draft-panel.js", "utf8");
vm.runInNewContext(source, sandbox, { filename: "static/draft-panel.js" });

function hookCard(index) {
  const card = elementFor("draftHookList").children[index];
  const footer = card.children[card.children.length - 1];
  return footer.children[0];
}
function structureCard(index) {
  const card = elementFor("draftStructureList").children[index];
  const footer = card.children[card.children.length - 1];
  return footer.children[0];
}
function summaryTexts() {
  return elementFor("draftSelectionSummary").children.map((child) => (
    child.children.length ? child.children[0].textContent : child.textContent
  ));
}
function lastCall(suffix) {
  return [...fetchCalls].reverse().find((call) => call.url.endsWith(suffix));
}

/* 素材载入与选用 */
await sandbox.loadDraftPanelData("account-a");
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("draftHookList").children.length, 2, "内置开头钩子应渲染出来");
assert.equal(elementFor("draftPlatformSelect").value, "douyin", "创作助手默认选择抖音");
const beforeMaterialRefresh = fetchCalls.filter(call => call.url.endsWith("/writing-assets")).length;
browserEvents.dispatch("writing-assets:changed", { detail: { accountId: "other-account" } });
assert.equal(fetchCalls.filter(call => call.url.endsWith("/writing-assets")).length, beforeMaterialRefresh, "其他账号入库不会刷新当前素材库");
browserEvents.dispatch("writing-assets:changed", { detail: { accountId: "account-a" } });
await new Promise(resolve => setImmediate(resolve));
assert.equal(fetchCalls.filter(call => call.url.endsWith("/writing-assets")).length, beforeMaterialRefresh + 1, "拆解入库后立即刷新当前创作素材库");


hookCard(1).click();
assert.deepEqual(summaryTexts().slice(0, 1), ["开头钩子 · 先说你的难"], "选中钩子后应出现在创作方案里");
// 拆解入口复用同一弹窗，保存与取消都不能更换脚本已选模板。
for (const kind of ["hook", "structure", "ending"]) {
  const beforeSelection = summaryTexts();
  let saves = 0, savedBody, finishSave;
  let current = true;
  const context = { accountId: "account-a", kind,
    draft: { name: "反差引入", content: "钩子 → 展示", note: "先制造反差", example: "原文样例" },
    isCurrent: () => current,
    save: body => { saves++; savedBody = body; return new Promise(resolve => { finishSave = resolve; }); },
    onSaved: () => {},
  };
  assert.equal(sandbox.openWritingAssetDraft(context), true);
  assert.equal(elementFor("draftAssetNameInput").value, "反差引入");
  assert.equal(elementFor("draftAssetExampleInput").value, "原文样例");
  assert.ok(assetKindTabs.every(tab => tab.disabled));
  elementFor("cancelDraftAssetButton").click();
  assert.equal(saves, 0, "取消不发送保存");
  sandbox.openWritingAssetDraft(context);
  elementFor("draftAssetNameInput").value = "用户修改的名称";
  elementFor("saveDraftAssetButton").click();
  elementFor("saveDraftAssetButton").click();
  assert.equal(saves, 1, "重复点击只保存一次");
  assert.equal(savedBody.name, "用户修改的名称");
  assert.equal(savedBody.content, kind === "structure" ? "钩子 → 展示" : "原文样例");
  finishSave({ id: "saved-" + kind });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(elementFor("draftAssetModal").hidden, true);
  assert.deepEqual(summaryTexts(), beforeSelection, "外部入库不改变当前脚本选用");
  context.save = async () => { throw new Error("模拟保存失败"); };
  sandbox.openWritingAssetDraft(context);
  elementFor("saveDraftAssetButton").click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(elementFor("draftAssetModal").hidden, false);
  assert.equal(elementFor("draftAssetNameInput").value, "反差引入");
  assert.equal(elementFor("draftAssetModalError").textContent, "模拟保存失败");
  assert.equal(elementFor("saveDraftAssetButton").disabled, false);
  current = false;
  elementFor("saveDraftAssetButton").click();
  assert.equal(elementFor("draftAssetModal").hidden, true, "切换记录后不能提交旧草稿");
}


libraryTabs[1].click();
assert.equal(elementFor("draftStructureListPanel").hidden, false, "切到结构模板应显示结构列表");
assert.equal(elementFor("draftStructureList").children.length, 1, "视频形式只列出视频结构");
structureCard(0).click();
assert.deepEqual(summaryTexts().slice(0, 2), ["开头钩子 · 先说你的难", "内容结构 · 痛点解决型"]);

/* 形式切换会清掉不匹配的结构 */
function pickerOption(hostId, value) {
  const menu = elementFor(hostId).children[1];
  return menu.children.find((button) => button.dataset.option === value);
}
pickerOption("draftFormatPicker", "article").click();
assert.ok(toasts.some((item) => item.message.includes("视频结构模板")), "切到图文应提示结构不适用");
assert.deepEqual(summaryTexts().slice(0), ["开头钩子 · 先说你的难"], "不匹配的结构应被移除");
assert.equal(elementFor("draftFormatSelect").value, "article");

/* Agent生成：先校验主题，再带完整设置请求 */
toasts.length = 0;
elementFor("draftAgentButton").click();
assert.equal(lastCall("/writing-agent"), undefined, "没有主题时不应请求 Agent");
assert.ok(toasts.some((item) => item.message.includes("主题")), "缺少主题应提示填写主题");

elementFor("draftTopicInput").value = "如何用 AI 整理一周的工作资料";
elementFor("draftPointsInput").value = "我接单亏 8000 的经历";
elementFor("draftAdvancedInput").value = "少用专业词";
elementFor("draftAgentButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
const agentCall = lastCall("/writing-agent");
assert.ok(agentCall, "填写主题后应请求 Agent");
const agentBody = JSON.parse(agentCall.options.body);
assert.equal(agentCall.url, "/api/accounts/account-a/writing-agent");
assert.equal(agentBody.topic, "如何用 AI 整理一周的工作资料");
assert.equal(agentBody.contentFormat, "article");
assert.equal(agentBody.duration, "", "图文不应传时长");
assert.equal(agentBody.hook.name, "先说你的难");
assert.deepEqual(agentBody.hook.steps, []);
assert.equal(agentBody.scriptId, "", "首次生成不带脚本 ID");
assert.equal(sandbox.listRendered, true, "生成后应刷新脚本列表");

/* 同一次创建过程复用脚本 ID */
elementFor("draftAgentButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(JSON.parse(lastCall("/writing-agent").options.body).scriptId, "script-new");

/* 查看生成指令不创建脚本 */
const before = fetchCalls.filter((call) => call.url.endsWith("/writing-agent")).length;
elementFor("draftPromptButton").click();
await new Promise((resolve) => setImmediate(resolve));
assert.equal(lastCall("/writing-agent/preview").url, "/api/accounts/account-a/writing-agent/preview");
assert.equal(elementFor("draftPromptModalInput").value, "预览指令");
assert.equal(elementFor("draftPromptModal").hidden, false);
assert.equal(fetchCalls.filter((call) => call.url.endsWith("/writing-agent")).length, before, "预览不应打开 Codex");

/* 直接手写创建脚本并进入脚本 */
elementFor("draftManualButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
const manualCall = lastCall("/scripts/draft");
assert.equal(manualCall.url, "/api/accounts/account-a/scripts/draft");
assert.equal("scriptId" in JSON.parse(manualCall.options.body), false, "直接手写不带复用 ID");
assert.equal(sandbox.loadedScript, "script-draft", "创建后应打开新脚本");

/* 选题「去创作」：打开创作面板时把选题带进创作设置 */
elementFor("draftTopicInput").value = "";
elementFor("draftPointsInput").value = "";
sandbox.prefillDraftTopic("topic-1");
assert.equal(elementFor("draftTopicSelect").value, "topic-1", "关联选题应被选中");
assert.equal(elementFor("draftTopicInput").value, "本周选题", "主题应取选题标题");
assert.equal(elementFor("draftFormatSelect").value, "video", "形式应跟随选题");
assert.equal(elementFor("draftPointsInput").value, "一句话大纲：大纲", "大纲与素材应写进创作要点");

/* 从选题创建脚本后要刷新选题库，否则选题行还停在「待创作」 */
topicsRefreshes = 0;
elementFor("draftManualButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(topicsRefreshes, 1, "创建脚本后应让选题库重新读取");

/* 没关联选题时不需要刷新 */
elementFor("draftTopicSelect").value = "";
topicsRefreshes = 0;
elementFor("draftManualButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(topicsRefreshes, 0, "没有关联选题时不打扰选题库");

/* 本地缓存里没有时先重新读取一次，仍然找不到才提示，而不是静默失败 */
toasts.length = 0;
const topicReadsBefore = fetchCalls.filter((call) => call.url.endsWith("/topics")).length;
sandbox.prefillDraftTopic("topic-missing");
await new Promise((resolve) => setImmediate(resolve));
assert.ok(
  fetchCalls.filter((call) => call.url.endsWith("/topics")).length > topicReadsBefore,
  "缓存里找不到时应重新读取一次选题库再判断",
);
assert.ok(toasts.some((item) => item.message.includes("找不到")), "重新读取后仍然没有这条选题时才提示");

/* 缓存过期（选题是别处刚写入的）：重新读取后要正常带入，不能误报「找不到」 */
topicItems = DEFAULT_TOPIC_ITEMS.slice();
await sandbox.loadDraftPanelData("account-a");
await new Promise((resolve) => setImmediate(resolve));
topicItems = [...DEFAULT_TOPIC_ITEMS, { id: "topic-9", title: "别处刚建的选题", outline: "新大纲", format: "video" }];
toasts.length = 0;
elementFor("draftTopicInput").value = "";
sandbox.prefillDraftTopic("topic-9");
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("draftTopicSelect").value, "topic-9", "缓存过期时应重新读取并选中这条选题");
assert.equal(elementFor("draftTopicInput").value, "别处刚建的选题", "缓存过期时应把标题带进创作设置");
assert.ok(!toasts.some((item) => item.message.includes("找不到")), "缓存过期时不应误报找不到");
topicItems = DEFAULT_TOPIC_ITEMS.slice();

/* 选题列表还没返回时，带入要在列表到达后补上 */
topicsDeferred = true;
await sandbox.loadDraftPanelData("account-a");
await new Promise((resolve) => setImmediate(resolve));
elementFor("draftTopicInput").value = "";
sandbox.prefillDraftTopic("topic-1");
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("draftTopicInput").value, "本周选题", "选题列表到达后应补上带入");
assert.equal(elementFor("draftTopicSelect").value, "topic-1");

/* 创建后的落点：两条路径都要把新脚本交给脚本页 */
elementFor("draftTopicInput").value = "写一条关于 codex 的视频";
elementFor("draftManualButton").click();
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(openedScripts.at(-1), ["script-draft", "account-a"], "直接手写后应打开新建的脚本");
assert.equal(moduleSwitches.at(-1), "scripts", "直接手写后应切到脚本页");
assert.equal(sandbox.loadedScript, "script-draft", "直接手写后应刷新脚本列表");

elementFor("draftAgentButton").click();
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(openedScripts.at(-1), ["script-new", "account-a"], "Agent生成后应打开新脚本");
assert.equal(moduleSwitches.at(-1), "scripts", "Agent生成后应切到脚本页");

/* 连续回传自动同步；同一提交不重载编辑区。 */
const returnToasts = () => toasts.filter(item => /^✓ 脚本已/.test(item.message));
createViewActive = false;
workspaceScript = { id: "script-new", writingAgentTask: { taskId: "task-1", status: "applied", appliedAt: "first", submissionIds: ["1"] } };
sandbox.activeScript = { id: "script-new", writingAgentTask: { taskId: "task-1", status: "awaiting" } };
sandbox.activeScriptId = "script-new";
sandbox.loadedScript = "";
sandbox.resumeWritingReturnSync();
async function pollReturn() {
  scheduledPolls.get("writing-return").callback();
  for (let round = 0; round < 3; round += 1) await new Promise(resolve => setImmediate(resolve));
}
documentEvents.dispatch("pointerdown", { isTrusted: true });
await pollReturn();
assert.equal(sandbox.loadedScript, "script-new");
assert.ok(scheduledPolls.has("writing-return"), "首次回传后仍同步后续提交");
sandbox.loadedScript = "";
await pollReturn();
assert.equal(sandbox.loadedScript, "", "同一提交不重载编辑器");
workspaceScript = { ...workspaceScript, writingAgentTask: { ...workspaceScript.writingAgentTask, submissionIds: ["1", "2"] } };
await pollReturn();
assert.equal(sandbox.loadedScript, "script-new", "时间相同的新提交仍同步");
assert.equal(returnToasts().length, 0, "编辑器同步不再发通知，由全局通知器负责");
const normalLoad = sandbox.loadScripts;
workspaceScript = { ...workspaceScript, writingAgentTask: { ...workspaceScript.writingAgentTask, submissionIds: ["1", "2", "3"] } };
sandbox.loadScripts = async () => { throw new Error("display failed"); };
await pollReturn();
sandbox.loadScripts = normalLoad;
await pollReturn();
assert.equal(sandbox.activeScript.writingAgentTask.submissionIds.length, 3, "重试后显示新回传内容");
documentEvents.dispatch("keydown", { isTrusted: true });
await pollReturn();
workspaceScript = { ...workspaceScript, writingAgentTask: { ...workspaceScript.writingAgentTask, submissionIds: ["1", "2", "3", "4"] } };
document.hidden = true;
await pollReturn();
document.hidden = false;
await pollReturn();
workspaceScript = { ...workspaceScript, writingAgentTask: { ...workspaceScript.writingAgentTask, status: "pending_return" } };
await pollReturn();
// A successful request that did not actually update the editor is silent.
workspaceScript = { ...workspaceScript, writingAgentTask: { ...workspaceScript.writingAgentTask, status: "applied", submissionIds: ["1", "2", "3", "4", "5"] } };
sandbox.loadScripts = async () => {};
await pollReturn();
sandbox.loadScripts = normalLoad;
await pollReturn();
assert.equal(sandbox.activeScript.writingAgentTask.submissionIds.length, 5, "恢复加载后显示新回传内容");
await pollReturn();
// A response for the old selection must never refresh a newly selected script.
const originalFetch = sandbox.fetch;
let finishOldPoll;
sandbox.fetch = url => url.endsWith("/workspace")
  ? new Promise(resolve => { finishOldPoll = resolve; }) : originalFetch(url);
sandbox.loadedScript = "";
scheduledPolls.get("writing-return").callback();
sandbox.activeScriptId = "another-script";
sandbox.activeScript = { id: "another-script" };
finishOldPoll({ ok: true, json: async () => ({ script: workspaceScript }) });
for (let round = 0; round < 3; round += 1) await new Promise(resolve => setImmediate(resolve));
assert.equal(sandbox.loadedScript, "", "切换脚本后丢弃旧回传响应");
sandbox.fetch = originalFetch;
// Relaunching an assistant retains submission history but clears appliedAt.
sandbox.activeScriptId = "script-new";
sandbox.activeScript = {id: "script-new", writingAgentTask: {taskId: "task-2", status: "awaiting", submissionIds: ["old-return"]}};
workspaceScript = {id: "script-new", writingAgentTask: {taskId: "task-2", status: "applied", appliedAt: "new-time", submissionIds: ["old-return", "new-return"]}};
sandbox.resumeWritingReturnSync();
await pollReturn();
sandbox.fetch = url => url.endsWith("/workspace")
  ? new Promise(resolve => { finishOldPoll = resolve; }) : originalFetch(url);
scheduledPolls.get("writing-return").callback();
sandbox.activeAccountId = "account-b";
finishOldPoll({ok: true, json: async () => ({script: workspaceScript})});
for (let round = 0; round < 3; round += 1) await new Promise(resolve => setImmediate(resolve));
sandbox.fetch = originalFetch;
sandbox.activeAccountId = "account-a";
sandbox.activeScript = null;
sandbox.resumeWritingReturnSync();
assert.equal(scheduledPolls.has("writing-return"), false);
assert.ok(!fetchCalls.some(call => call.url.includes("/writing-return/")), "无需采用或忽略请求");

/* 爆款文案按篇勾选：默认不选，勾选后随创作要求一起提交。 */
sandbox.enterDraftPanel();
await sandbox.loadDraftPanelData("account-a");
await new Promise((resolve) => setImmediate(resolve));

assert.equal(elementFor("draftReferenceCopyList").children.length, 1, "只列出已启用的爆款文案");
assert.equal(elementFor("draftPreferencesSummary").textContent, "写作偏好 · 自动应用 4 条");
assert.equal(elementFor("draftPreferencesList").hidden, true);
elementFor("draftPreferencesView").dispatch("click");
assert.equal(elementFor("draftPreferencesList").hidden, false);
assert.equal(elementFor("draftPreferencesList").children.length, 4);
assert.equal(elementFor("draftPreferencesList").children[0].children[0].textContent, "使用短句，像聊天一样。");
assert.equal(elementFor("draftPreferencesView").textContent, "收起");
let managedPreferences = false;
sandbox.settingsModule = {openWritingPreferences: () => { managedPreferences = true; }};
elementFor("draftPreferencesManage").dispatch("click");
assert.equal(managedPreferences, true);

assert.equal(elementFor("draftReferenceCopyEmpty").hidden, true);
const experienceOption = elementFor("draftReferenceCopyList").children[0];
const experienceCheckbox = experienceOption.children[0].children[0];
assert.equal(experienceOption.children[0].children[1].textContent, MEMORY_ITEMS.find(i => i.id === "exp-1").title);
assert.equal(experienceOption.children[0].children[1].title, MEMORY_ITEMS.find(i => i.id === "exp-1").title);
experienceOption.children[1].click();
assert.equal(experienceOption.children[2].hidden, false);
assert.equal(experienceCheckbox.checked, false, "详情不应改变勾选");
experienceOption.children[1].click();
assert.equal(experienceOption.children[2].hidden, true);
assert.equal(experienceCheckbox.checked, false, "默认不勾选任何爆款文案");

elementFor("draftTopicInput").value = "如何用 AI 整理一周的工作资料";
elementFor("draftAgentButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(JSON.parse(lastCall("/writing-agent").options.body).referenceCopyIds, [], "不勾选时不带爆款文案");

experienceCheckbox.checked = true;
experienceCheckbox.dispatch("change");
elementFor("draftAgentButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(
  JSON.parse(lastCall("/writing-agent").options.body).referenceCopyIds,
  ["exp-1"],
  "勾选后应带上这一篇要用的爆款文案",
);

/* 新的一篇不沿用上一次的勾选。 */
sandbox.enterDraftPanel();
elementFor("draftAgentButton").click();
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
assert.deepEqual(JSON.parse(lastCall("/writing-agent").options.body).referenceCopyIds, [], "新的一篇默认不选");

/* V2 topic picker: filtering must not discard a hidden historical selection. */
const monday = new Date();
monday.setDate(monday.getDate() - (monday.getDay() + 6) % 7);
const currentWeek = [monday.getFullYear(), String(monday.getMonth() + 1).padStart(2, "0"), String(monday.getDate()).padStart(2, "0")].join("-");
topicItems = [
  { id: "fresh", title: "本周未用", weekStart: currentWeek, status: "pending_creation" },
  { id: "old", title: "历史 AI 灵感", weekStart: "2020-01-06", status: "pending_creation" },
  { id: "linked", title: "本周已有脚本", weekStart: currentWeek, status: "editing", scriptId: "existing-script" },
  { id: "published", title: "旧的已发布", weekStart: "2020-01-06", status: "published", scriptId: "published-script" },
];
sandbox.loadDraftPanelData("account-picker");
await new Promise(resolve => setImmediate(resolve));
const topicHost = elementFor("draftTopicPicker");
const topicMenu = topicHost.children[1];
const topicTop = topicMenu.children[0];
const topicSearch = topicTop.children[0].children[1];
const topicTabs = topicTop.children[1].children;
const topicResults = topicMenu.children[1];
const topicIds = () => topicResults.children.filter(item => item.dataset.topicId !== undefined).map(item => item.dataset.topicId);
assert.deepEqual(topicIds(), ["", "fresh"], "默认只展示本周待创作，排除关联脚本");
assert.equal(elementFor("draftTopicApplyButton").disabled, true);
topicTabs[1].click();
assert.deepEqual(topicIds(), ["", "fresh", "old"], "全部待创作包含历史选题");
topicSearch.value = "ai";
topicSearch.dispatch("input");
assert.deepEqual(topicIds(), ["", "old"], "搜索应忽略大小写，并遵守当前范围");
topicResults.children[1].click();
topicSearch.value = "";
topicSearch.dispatch("input");
topicTabs[0].click();
assert.equal(elementFor("draftTopicSelect").value, "old", "切换筛选不能清空已选历史选题");
elementFor("draftTopicApplyButton").click();
assert.equal(elementFor("draftTopicInput").value, "历史 AI 灵感");
topicTabs[2].click();
const scriptCreatesBefore = fetchCalls.filter(call => call.url.endsWith("/scripts/draft")).length;
topicResults.children.find(item => item.dataset.topicId === "linked").click();
await new Promise(resolve => setImmediate(resolve));
assert.deepEqual(openedScripts.at(-1), ["existing-script", "account-picker"], "已有脚本直接打开原脚本");
assert.equal(fetchCalls.filter(call => call.url.endsWith("/scripts/draft")).length, scriptCreatesBefore);
topicSearch.value = "没有匹配";
topicSearch.dispatch("input");
assert.match(topicResults.textContent, /没有找到匹配/);
topicResults.children.at(-1).children[1].click();
assert.equal(topicSearch.value, "");
topicResults.children[0].click();
assert.equal(elementFor("draftTopicSelect").value, "");
assert.equal(elementFor("draftTopicApplyButton").disabled, true);
topicItems = topicItems.filter(item => item.id === "old");
sandbox.loadDraftPanelData("account-next");
await new Promise(resolve => setImmediate(resolve));
assert.equal(topicTabs[0].getAttribute("aria-pressed"), "true", "工作台切换重置筛选");
assert.match(topicResults.textContent, /本周暂无待创作/);
topicResults.children.at(-1).children[1].click();
assert.deepEqual(topicIds(), ["", "old"], "本周空状态可以查看历史待创作");

topicLoadFails = true;
sandbox.loadDraftPanelData("account-offline");
await new Promise(resolve => setImmediate(resolve));
assert.match(topicResults.textContent, /选题读取失败/);
assert.doesNotMatch(topicResults.textContent, /本周暂无待创作/, "请求失败不能冒充没有选题");
assert.equal(elementFor("draftTopicApplyButton").disabled, true);
topicLoadFails = false;
topicResults.children.at(-1).children[1].click();
await new Promise(resolve => setImmediate(resolve));
assert.match(topicResults.textContent, /本周暂无待创作/, "重试成功恢复正常空状态");

console.log("frontend draft panel: ok");

/* A new draft must never inherit another draft's failed launch retry. */
const normalFetch = sandbox.fetch;
sandbox.fetch = async (url, options = {}) => {
  if (url.endsWith('/writing-agent')) {
    fetchCalls.push({url, options});
    return {ok: true, json: async () => ({opened:false,retryable:true,scriptId:'failed-script',taskId:'failed-task',message:'启动失败'})};
  }
  return normalFetch(url, options);
};
elementFor('draftTopicInput').value = '旧任务';
elementFor('draftAgentButton').click();
await new Promise(resolve => setImmediate(resolve));
elementFor('draftClearButton').click();
elementFor('draftTopicInput').value = '新任务';
sandbox.fetch = normalFetch;
elementFor('draftAgentButton').click();
await new Promise(resolve => setImmediate(resolve));
assert.equal(JSON.parse(lastCall('/writing-agent').options.body).topic, '新任务');
assert.equal(JSON.parse(lastCall('/writing-agent').options.body).scriptId, '');
assert.equal(fetchCalls.some(call => call.url.endsWith('/failed-task/retry')), false);

/* The unconfigured state opens settings before topic validation. */
let configuredOpened = false;
sandbox.WritingAssistants = {isConfigured: () => false, open: () => { configuredOpened = true; }, label: () => '待配置Agent'};
elementFor('draftTopicInput').value = '';
elementFor('draftAgentButton').click();
assert.equal(configuredOpened, true);

// Deleting the last account clears the creation context without requesting /null APIs.
const callsBeforeEmptyAccount = fetchCalls.length;
elementFor('draftTopicInput').value = '已删除工作台的草稿';
sandbox.loadDraftPanelData(null);
assert.equal(elementFor('draftTopicInput').value, '');
assert.equal(fetchCalls.length, callsBeforeEmptyAccount);
assert.equal(elementFor('pendingExperiencesModal').hidden, true);
assert.equal(elementFor('draftPendingButton').hidden, true);
