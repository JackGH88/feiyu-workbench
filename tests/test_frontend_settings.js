/* 记忆管理默认页与账号定位弹窗：账号隔离、草稿守卫和异步请求回归。 */
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../static/settings.js", import.meta.url), "utf8");
const ME = "acc-1";
const OTHER = "acc-2";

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

class FakeElement {
  constructor(tag = "div", id = "") {
    this.tagName = String(tag).toUpperCase();
    this.id = id;
    this.listeners = new Map();
    this.dataset = {};
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this.style = {};
    this.value = "";
    this.textContent = "";
    this.type = "text";
    this.maxLength = 0;
    this.hidden = false;
    this.open = false;
    this.disabled = false;
    this.title = "";
    this.placeholder = "";
    this.checked = false;
    this.children = [];
  }

  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }

  get className() { return [...this.classList.values].join(" "); }
  set className(value) { this.classList.values = new Set(String(value).split(/\s+/).filter(Boolean)); }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  dispatch(type, event = {}) {
    for (const listener of this.listeners.get(type) || []) {
      listener({ target: this, preventDefault() {}, stopPropagation() {}, ...event });
    }
  }

  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  removeAttribute(name) { this.attributes.delete(name); }
  focus() { this.focused = true; }
  showModal() { this.open = true; }
  close() { this.open = false; }

  querySelectorAll(selector) { return registry.filter((element) => matches(element, selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

let registry = [];

function matches(element, selector) {
  const trimmed = String(selector || "").trim();
  if (!trimmed) return false;
  if (trimmed.startsWith(".")) return trimmed.slice(1).split(".").every((name) => element.classList.contains(name));
  if (trimmed.startsWith("#")) return element.id === trimmed.slice(1);
  const dataMatch = /^\[data-([a-z-]+)(?:="([^"]*)")?\]$/.exec(trimmed);
  if (dataMatch) {
    const key = dataMatch[1].replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
    if (!(key in element.dataset)) return false;
    return dataMatch[2] === undefined || String(element.dataset[key]) === dataMatch[2];
  }
  return element.tagName === trimmed.toUpperCase();
}

const IDS = [
  "positioningModal", "projectSettingsOpenPositioning", "positioningModalClose", "positioningModalScope",
  "projectSettingsEnhancePositioning", "settingsContent", "projectSettingsPanelPositioning", "projectSettingsPositioningEmpty",
  "projectSettingsBusinessPositioning", "projectSettingsAudience", "projectSettingsPositioningMessage",
  "projectSettingsSavePositioning",
  "projectSettingsMemoryWorkspace", "projectSettingsPanelMemory", "projectSettingsMemoryPath", "projectSettingsMemoryChoose",
  "projectSettingsMemoryStatus", "projectSettingsMemoryOpenFolder", "projectSettingsMemoryOpenObsidian",
  "projectSettingsMemorySave", "projectSettingsMemoryCounts", "projectSettingsMemoryFilters",
  "projectSettingsMemoryPager", "projectSettingsMemoryRefresh", "projectSettingsMemoryEmpty", "projectSettingsMemoryList",
  "projectSettingsMemoryMessage", "memoryModal", "memoryModalTitle",
  "memoryModalSource", "memoryModalName", "memoryModalNameField", "memoryModalBody",
  "memoryModalEnabled", "memoryModalError", "memoryModalSave", "memoryModalCancel",
];

function positioningView(overrides = {}) {
  return {
    profile: { businessPositioning: "卖课程", targetAudience: "新手" },
    hasPositioning: true,
    hasAudience: true,
    maxLength: 2000,
    ...overrides,
  };
}

function createSandbox({ openPositioning = true, confirmResult = true, routes: initialRoutes = [], storage = { getItem: () => null, setItem: () => {} } } = {}) {
  const elements = new Map();
  registry = [];
  for (const id of IDS) {
    const element = new FakeElement(id === "projectSettingsBusinessPositioning" || id === "projectSettingsAudience" ? "textarea" : "div", id);
    elements.set(id, element);
    registry.push(element);
  }
  for (const filter of ["all", "preference", "reference_copy"]) {
    const button = new FakeElement("button");
    button.dataset.memoryFilter = filter;
    elements.get("projectSettingsMemoryFilters").append(button);
    registry.push(button);
  }
  const requests = [];
  const routes = new Map();
  const deferred = new Map();
  const moduleChanges = [];
  const confirms = [];

  function respond(key, payload, { ok = true } = {}) { routes.set(key, { ok, payload }); }
  function respondDeferred(key) {
    let resolve;
    const promise = new Promise((settle) => { resolve = settle; });
    deferred.set(key, { promise, resolve });
    return resolve;
  }

  async function fetchStub(url, options = {}) {
    const method = options.method || "GET";
    const body = options.body ? JSON.parse(options.body) : null;
    requests.push({ url, method, body });
    const key = `${method} ${url}`;
    if (deferred.has(key)) await deferred.get(key).promise;
    const route = routes.get(key);
    if (!route) throw new Error(`unexpected request: ${key}`);
    return { ok: route.ok !== false, status: route.ok === false ? 400 : 200, json: async () => route.payload };
  }

  const document = {
    getElementById(id) { return elements.get(id) || null; },
    querySelectorAll(selector) { return registry.filter((element) => matches(element, selector)); },
    createElement(tag) { return new FakeElement(tag); },
  };

  const sandbox = {
    console, document, fetch: fetchStub, Map, Set, Object, Number, String, Array, JSON, Math,
    setTimeout: () => 0,
    clearTimeout: () => {},
    localStorage: storage,
    confirm: (message) => { confirms.push(message); return confirmResult; },
    accounts: [{ id: ME, name: "杰" }, { id: OTHER, name: "另一个" }],
    activeAccountId: ME,
    listeners: new Map(),
  };
  sandbox.window = sandbox;
  sandbox.addEventListener = (type, listener) => {
    const listeners = sandbox.listeners.get(type) || [];
    listeners.push(listener);
    sandbox.listeners.set(type, listeners);
  };
  sandbox.dispatchEvent = (event) => {
    for (const listener of sandbox.listeners.get(event.type) || []) listener(event);
  };
  sandbox.selectWorkspaceModule = (module) => moduleChanges.push(module);
  sandbox.CustomEvent = class { constructor(type, options = {}) { this.type = type; this.detail = options.detail; } };

  /* 先登记响应；定位测试默认显式打开弹窗，落地页测试传 openPositioning: false。 */
  for (const entry of initialRoutes) respond(entry[0], entry[1], entry[2] || {});

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "static/settings.js" });

  if (openPositioning) sandbox.settingsModule.openPositioning();
  return { sandbox, elements, requests, respond, respondDeferred, moduleChanges, confirms, document };
}

/* fetch → json → readJson → api → 调用方，一条链跨好几个微任务，给足次数再断言。 */
const flush = async (times = 20) => { for (let index = 0; index < times; index += 1) await Promise.resolve(); };
const changeModule = (sandbox, module) => sandbox.dispatchEvent({ type: "workspace-module-change", detail: { module } });

// Landing ignores the legacy tab and does not fetch positioning until explicitly opened.
{
  const page = createSandbox({ openPositioning: false, storage: {getItem:()=>"positioning"}, routes: [
    [`GET /api/accounts/${ME}/positioning`,positioningView()],
    [`GET /api/memory-settings?accountId=${ME}`,{}],
    [`GET /api/accounts/${ME}/memories`,{items:[],errors:[],counts:{total:0,enabled:0}}],
  ] });
  changeModule(page.sandbox,"settings"); await flush();
  assert.equal(page.elements.get("positioningModal").open,false);
  assert.equal(page.elements.get("projectSettingsPanelMemory").hidden,false);
  assert.equal(page.requests.some(r=>r.url.endsWith("/positioning")),false);
  page.elements.get("projectSettingsOpenPositioning").dispatch("click"); await flush();
  assert.equal(page.elements.get("positioningModal").open,true);
  assert.equal(page.elements.get("positioningModalScope").textContent,"当前账号：杰");
  assert.equal(page.elements.get("projectSettingsBusinessPositioning").value,"卖课程");
}

// 定位：占位内容按空展示，真实内容原样回填，保存提交两个字段。
{
  const { elements, requests, respond, sandbox } = createSandbox({
    routes: [
      [`GET /api/accounts/${ME}/positioning`, positioningView({
        profile: { businessPositioning: "【待完善】商业定位：…", targetAudience: "【待完善】目标人群：…" },
        hasPositioning: false,
        hasAudience: false,
      })],
    ],
  });
  await flush();
  changeModule(sandbox, "settings");
  elements.get("projectSettingsOpenPositioning").dispatch("click");
  await flush();

  assert.equal(elements.get("projectSettingsBusinessPositioning").value, "", "占位文案按未填写展示");
  assert.equal(elements.get("projectSettingsAudience").value, "");
  assert.equal(elements.get("projectSettingsBusinessPositioning").maxLength, 2000);
  assert.equal(elements.get("projectSettingsPositioningEmpty").hidden, true);

  respond(`PUT /api/accounts/${ME}/positioning`, positioningView());
  elements.get("projectSettingsBusinessPositioning").value = "卖课程";
  elements.get("projectSettingsAudience").value = "新手";
  elements.get("projectSettingsSavePositioning").dispatch("click");
  await flush();

  const put = requests.at(-1);
  assert.equal(put.method, "PUT");
  assert.equal(put.url, `/api/accounts/${ME}/positioning`);
  assert.deepEqual(put.body, { businessPositioning: "卖课程", targetAudience: "新手" });
  assert.match(elements.get("projectSettingsPositioningMessage").textContent, /定位已保存/);
  assert.equal(elements.get("projectSettingsPositioningMessage").classList.contains("is-success"), true);
}

// 没有账号时给引导并停用保存。
{
  const { elements, sandbox } = createSandbox({ routes: [[`GET /api/accounts/${ME}/positioning`, positioningView()]] });
  await flush();
  sandbox.activeAccountId = null;
  sandbox.settingsModule.onAccountChange("");
  changeModule(sandbox, "settings");
  elements.get("projectSettingsOpenPositioning").dispatch("click");
  await flush();

  assert.equal(elements.get("projectSettingsPositioningEmpty").hidden, false);
  assert.equal(elements.get("projectSettingsSavePositioning").disabled, true);
  assert.equal(elements.get("projectSettingsBusinessPositioning").disabled, true);
}

// 未保存草稿：切换账号要拦下来，离开设置要问一次并切回来。
{
  const { elements, sandbox } = createSandbox({
    routes: [[`GET /api/accounts/${ME}/positioning`, positioningView()]],
  });
  await flush();
  changeModule(sandbox, "settings");
  elements.get("projectSettingsOpenPositioning").dispatch("click");
  await flush();

  assert.equal(sandbox.settingsModule.confirmAccountChange(), true, "没有改动时不问");

  const {
    sandbox: blocked,
    elements: blockedElements,
    confirms: blockedConfirms,
    moduleChanges: blockedModuleChanges,
  } = createSandbox({
    confirmResult: false,
    routes: [[`GET /api/accounts/${ME}/positioning`, positioningView()]],
  });
  await flush();
  changeModule(blocked, "settings");
  blockedElements.get("projectSettingsOpenPositioning").dispatch("click");
  await flush();
  blockedElements.get("projectSettingsAudience").value = "改了但没保存";

  assert.equal(blocked.settingsModule.confirmAccountChange(), false, "取消后账号切换必须被拦下");
  assert.match(blockedConfirms.at(-1), /切换账号后将丢失/);

  blockedModuleChanges.length = 0;
  changeModule(blocked, "radar");
  assert.deepEqual(blockedModuleChanges, ["settings"], "取消后回到项目设置");
}

// 迟到响应：切换账号后返回的旧定位不能写进新账号的页面。
{
  const { elements, sandbox, respondDeferred } = createSandbox({
    routes: [[`GET /api/accounts/${ME}/positioning`, positioningView()]],
  });
  await flush();
  changeModule(sandbox, "settings");

  /* 先让当前账号的读取挂起，再切到另一个账号：旧响应回来时账号已经变了。 */
  const resolveFirst = respondDeferred(`GET /api/accounts/${ME}/positioning`);
  sandbox.settingsModule.onAccountChange(ME);
  await flush();
  sandbox.activeAccountId = OTHER;
  sandbox.settingsModule.onAccountChange(OTHER);
  resolveFirst(positioningView({ profile: { businessPositioning: "旧账号的定位", targetAudience: "旧" } }));
  await flush();

  assert.equal(elements.get("projectSettingsBusinessPositioning").value, "", "旧账号的响应被丢弃");
  assert.equal(elements.get("projectSettingsAudience").value, "");
}

/* ---------------------------------------------------------------- 记忆管理 */

const MEMORY_VIEW = {
  directory: "/example/user/Documents/Obsidian/创作记忆",
  defaultDirectory: "/example/user/本地文件/抖音视频下载器/workspace/memories",
  exists: true,
  writable: true,
  isObsidian: true,
  accountId: ME,
  accountDirectory: "/example/user/Documents/Obsidian/创作记忆/" + ME,
  accountExists: true,
  accountError: "",
  error: "",
};

function memoryItem(overrides = {}) {
  return {
    id: "m-1",
    title: "开头先讲具体场景",
    category: "preference",
    scope: "content",
    enabled: true,
    source: "manual",
    summary: "用具体的使用场景开场。",
    content: "用具体的使用场景开场。",
    path: "acc-1/开头-abc.md",
    ...overrides,
  };
}

function memoryList(items, overrides = {}) {
  return {
    items,
    errors: [],
    counts: { total: items.length, enabled: items.filter((item) => item.enabled).length },
    directoryError: "",
    ...overrides,
  };
}

function memoryRoutes(payload = memoryList([]), view = MEMORY_VIEW) {
  return [
    [`GET /api/accounts/${ME}/positioning`, positioningView()],
    [`GET /api/memory-settings?accountId=${ME}`, view],
    [`GET /api/accounts/${ME}/memories`, payload],
  ];
}

/* 打开记忆管理：目录状态、列表行与当前账号都按服务端数据渲染。 */
{
  const items = [
    memoryItem(),
    memoryItem({ id: "m-2", title: "爆款文案", category: "reference_copy", source: "pending-experience" }),
    memoryItem({ id: "m-3", title: "停用项", enabled: false, source: "migrated" }),
  ];
  const { elements, requests, sandbox } = createSandbox({ routes: memoryRoutes(memoryList(items)) });
  await flush();
  changeModule(sandbox, "settings");

  await flush();

  assert.equal(elements.get("projectSettingsPanelMemory").hidden, false);
  assert.equal(elements.get("positioningModal").open, true, "定位弹窗不替换底层记忆页");
  assert.equal(elements.get("projectSettingsMemoryPath").value, MEMORY_VIEW.accountDirectory);
  assert.equal(elements.get("projectSettingsMemoryStatus").textContent, "目录可用");
  assert.equal(elements.get("projectSettingsMemoryStatus").classList.contains("is-ok"), true);
  assert.equal(elements.get("projectSettingsMemoryCounts").textContent, "共 3 条 · 已启用 2 条 · 当前账号");
  const rows = elements.get("projectSettingsMemoryList").children;
  assert.equal(rows.length, 3);
  assert.equal(rows[2].classList.contains("is-disabled"), true, "停用的记忆降级显示");
  /* 状态文字在滑动开关之后：checkbox → 开关轨道 → 「启用 / 已停用」。 */
  assert.equal(rows[1].children[1].children[0].children[2].textContent, "启用");
  assert.equal(
    rows[2].children[1].children[0].children[2].textContent,
    "已暂停",
    "停用的记忆用同一套开关，只是状态和文案不同",
  );
  assert.deepEqual(
    requests.filter((item) => item.url.endsWith("/memories")).map((item) => item.method),
    ["GET"],
  );
}

/* 目录不可用时不显示假的可用状态，并把原因写进提示。 */
{
  const broken = { ...MEMORY_VIEW, exists: false, writable: false, accountExists: false, accountError: "目录不存在，请重新选择。", error: "目录不存在，请重新选择。" };
  const { elements, sandbox } = createSandbox({
    routes: memoryRoutes(memoryList([], { errors: [{ file: "", reason: "目录不存在，请重新选择。" }] }), broken),
  });
  await flush();
  changeModule(sandbox, "settings");

  await flush();

  assert.equal(elements.get("projectSettingsMemoryStatus").textContent, "目录不存在，请重新选择。");
  assert.equal(elements.get("projectSettingsMemoryStatus").classList.contains("is-error"), true);
  assert.equal(elements.get("projectSettingsMemoryStatus").classList.contains("is-ok"), false);
  assert.equal(elements.get("projectSettingsMemoryOpenFolder").disabled, true, "目录不可用时不提供打开入口");
  assert.equal(elements.get("projectSettingsMemoryMessage").textContent, "目录不存在，请重新选择。");
}

/* 分类筛选与启停：筛选只影响显示，启停会写回服务端。 */
{
  const items = [
    memoryItem(),
    memoryItem({ id: "m-2", title: "爆款文案", category: "reference_copy" }),
  ];
  const { elements, requests, sandbox, respond } = createSandbox({ routes: memoryRoutes(memoryList(items)) });
  await flush();
  changeModule(sandbox, "settings");

  await flush();

  const filters = elements.get("projectSettingsMemoryFilters").children;
  filters[2].dispatch("click");
  assert.equal(elements.get("projectSettingsMemoryList").children.length, 1, "只看爆款文案");
  assert.equal(filters[2].classList.contains("is-active"), true);
  filters[0].dispatch("click");
  assert.equal(elements.get("projectSettingsMemoryList").children.length, 2);

  const toggle = elements.get("projectSettingsMemoryList").children[0].children[1].children[0].children[0];
  toggle.checked = false;
  const toggleParts = elements.get("projectSettingsMemoryList").children[0].children[1].children[0].children;
  assert.equal(toggleParts[0].type, "checkbox", "状态仍由 checkbox 承载，方便无障碍读取");
  assert.equal(
    toggleParts[1].classList.contains("project-settings-memory-switch"),
    true,
    "勾选框旁边是滑动开关的轨道，而不是原生打勾样式",
  );
  assert.equal(toggleParts[2].textContent, "启用");
  respond(`PATCH /api/accounts/${ME}/memories/m-1`, memoryItem({ enabled: false }));
  respond(`GET /api/accounts/${ME}/memories`, memoryList([memoryItem({ enabled: false }), items[1]]));
  toggle.dispatch("change");
  /* PATCH 之后还会重新读取目录和列表，给足微任务次数。 */
  await flush(80);

  const patch = requests.find((item) => item.method === "PATCH");
  assert.deepEqual(patch.body, { enabled: false });
  assert.equal(elements.get("projectSettingsMemoryList").children[0].classList.contains("is-disabled"), true);
}

/* 编辑已有记忆：从列表行进入弹窗，只提交标题、正文和启用状态，保留已有分类和环节。 */
{
  const items = [memoryItem({ id: "m-7", title: "原记忆", category: "experience", scope: "content" })];
  const { elements, requests, sandbox, respond } = createSandbox({ routes: memoryRoutes(memoryList(items)) });
  await flush();
  changeModule(sandbox, "settings");

  await flush();

  const row = elements.get("projectSettingsMemoryList").children[0];
  row.children[1].children[1].dispatch("click");
  assert.equal(elements.get("memoryModal").hidden, false);
  assert.equal(elements.get("memoryModalTitle").textContent, "编辑记忆");
  assert.equal(elements.get("memoryModalName").value, "原记忆", "编辑时回填已有内容");
  elements.get("memoryModalName").value = "改过的标题";
  elements.get("memoryModalBody").value = "区分亲测结果与公开信息。";
  respond(`PUT /api/accounts/${ME}/memories/m-7`, memoryItem({ id: "m-7", title: "改过的标题", category: "experience" }));
  respond(`GET /api/accounts/${ME}/memories`, memoryList([memoryItem({ id: "m-7", title: "改过的标题", category: "experience" })]));
  elements.get("memoryModalSave").dispatch("click");
  await flush(80);

  const saved = requests.find((item) => item.method === "PUT");
  assert.deepEqual(saved.body, {
    title: "改过的标题",
    content: "区分亲测结果与公开信息。",
    enabled: true,
  });
  assert.equal(elements.get("memoryModal").hidden, true, "保存成功后收起弹窗");
  assert.equal(
    requests.some((item) => item.method === "POST"),
    false,
    "页面不再提供手工新增记忆的入口",
  );

  /* 空标题不提交，弹窗留在原地。 */
  elements.get("projectSettingsMemoryList").children[0].children[1].children[1].dispatch("click");
  elements.get("memoryModalName").value = "";
  elements.get("memoryModalBody").value = "只有正文";
  elements.get("memoryModalSave").dispatch("click");
  await flush();
  assert.equal(requests.filter((item) => item.method === "PUT").length, 1);
  assert.match(elements.get("memoryModalError").textContent, /标题和记忆内容/);
  elements.get("memoryModalCancel").dispatch("click");
  assert.equal(elements.get("memoryModal").hidden, true);
}

/* 迟到响应：切换账号后返回的旧账号记忆不能写进新账号的页面。 */
{
  const { elements, sandbox, respondDeferred, respond } = createSandbox({ routes: memoryRoutes(memoryList([])) });
  await flush();
  changeModule(sandbox, "settings");

  const resolveFirst = respondDeferred(`GET /api/accounts/${ME}/memories`);

  await flush();

  sandbox.activeAccountId = OTHER;
  respond(`GET /api/accounts/${OTHER}/memories`, memoryList([memoryItem({ id: "other-1", title: "另一个账号的记忆", content: "另一个账号的记忆" })]));
  sandbox.settingsModule.onAccountChange(OTHER);
  await flush();
  resolveFirst(memoryList([memoryItem({ id: "stale-1", title: "旧账号的记忆", content: "旧账号的记忆" })]));
  await flush();

  const titles = elements.get("projectSettingsMemoryList").children
    .map((row) => row.children[0].children[0].textContent);
  assert.deepEqual(titles, ["另一个账号的记忆"], "旧账号的响应被丢弃");
}

/* 目录草稿：改了路径没保存时，切换账号要先确认。 */
{
  const { elements, sandbox, confirms } = createSandbox({ confirmResult: false, routes: memoryRoutes(memoryList([])) });
  await flush();
  changeModule(sandbox, "settings");

  await flush();

  elements.get("projectSettingsMemoryPath").value = "/example/user/Documents/Obsidian/新目录";
  assert.equal(sandbox.settingsModule.confirmAccountChange(), false, "未保存的目录修改必须被拦下");
  assert.match(confirms.at(-1), /记忆文件夹路径还有未保存的修改/);
  assert.equal(elements.get("projectSettingsPanelMemory").hidden, false, "回到记忆管理页");
}

console.log("frontend project settings: ok");

// 完善读取未保存草稿，等待中禁止重复请求，生成只填表，仍需显式保存。
{
  const result = { businessPositioning: "完善后的商业定位", targetAudience: "完善后的人群" };
  const key = `POST /api/accounts/${ME}/positioning/enhance`;
  const { elements: e, sandbox, requests, respondDeferred, respond, confirms } = createSandbox({ routes: [
    [`GET /api/accounts/${ME}/positioning`, positioningView()], [key, result],
  ] });
  await flush();
  changeModule(sandbox, "settings");
  e.get("projectSettingsBusinessPositioning").value = "尚未保存的定位";
  e.get("projectSettingsAudience").value = "";
  const done = respondDeferred(key);
  e.get("projectSettingsEnhancePositioning").dispatch("click");
  e.get("projectSettingsEnhancePositioning").dispatch("click");
  e.get("projectSettingsSavePositioning").dispatch("click");
  assert.equal(requests.filter(r => r.method === "POST").length, 1);
  assert.deepEqual(requests.at(-1).body, { businessPositioning: "尚未保存的定位", targetAudience: "" });
  assert.equal(e.get("projectSettingsEnhancePositioning").textContent, "完善中…");
  for (const id of ["projectSettingsBusinessPositioning", "projectSettingsAudience", "projectSettingsSavePositioning"]) {
    assert.equal(e.get(id).disabled, true);
  }
  done(); await flush();
  assert.equal(e.get("projectSettingsBusinessPositioning").value, result.businessPositioning);
  assert.equal(e.get("projectSettingsAudience").value, result.targetAudience);
  assert.equal(e.get("projectSettingsSavePositioning").disabled, false);
  assert.equal(requests.some(r => r.method === "PUT"), false);
  assert.match(e.get("projectSettingsPositioningMessage").textContent, /已完善，请检查后保存/);
  sandbox.settingsModule.confirmAccountChange();
  assert.match(confirms.at(-1), /未保存/);
  respond(`PUT /api/accounts/${ME}/positioning`, positioningView({ profile: result }));
  e.get("projectSettingsSavePositioning").dispatch("click"); await flush();
  assert.deepEqual(requests.at(-1).body, result);
}

// 空白、未加载和缺少账号都不能发起生成；模型/服务错误保留输入。
for (const invalid of [null, { businessPositioning: "", targetAudience: "x" },
  { businessPositioning: "字".repeat(2001), targetAudience: "x" }]) {
  const key = `POST /api/accounts/${ME}/positioning/enhance`;
  const { elements: e, sandbox, requests, respond } = createSandbox({ routes: [
    [`GET /api/accounts/${ME}/positioning`, positioningView()],
  ] });
  assert.equal(e.get("projectSettingsEnhancePositioning").disabled, true);
  await flush(); changeModule(sandbox, "settings");
  e.get("projectSettingsBusinessPositioning").value = " ";
  e.get("projectSettingsAudience").value = "";
  e.get("projectSettingsEnhancePositioning").dispatch("click"); await flush();
  assert.equal(requests.some(r => r.method === "POST"), false);
  e.get("projectSettingsBusinessPositioning").value = "保留原文";
  respond(key, invalid || { detail: { message: "积分不足" } }, { ok: Boolean(invalid) });
  e.get("projectSettingsEnhancePositioning").dispatch("click"); await flush();
  assert.equal(e.get("projectSettingsBusinessPositioning").value, "保留原文");
  assert.equal(e.get("projectSettingsAudience").value, "");
  assert.equal(e.get("projectSettingsEnhancePositioning").disabled, false);
  assert.equal(e.get("projectSettingsPositioningMessage").classList.contains("is-error"), true);
  sandbox.activeAccountId = null; sandbox.settingsModule.onAccountChange("");
  assert.equal(e.get("projectSettingsEnhancePositioning").disabled, true);
}

// 离开后再回来、切换到另一个账号再回来，旧请求都不能写入或解锁新请求。
for (const leave of ["module", "account"]) {
  const key = `POST /api/accounts/${ME}/positioning/enhance`;
  const { elements: e, sandbox, respondDeferred, respond } = createSandbox({ routes: [
    [`GET /api/accounts/${ME}/positioning`, positioningView()],
    [`GET /api/accounts/${OTHER}/positioning`, positioningView()],
    [key, { businessPositioning: "迟到的旧结果", targetAudience: "旧" }],
  ] });
  await flush(); changeModule(sandbox, "settings");
  const first = respondDeferred(key);
  e.get("projectSettingsEnhancePositioning").dispatch("click");
  if (leave === "module") { changeModule(sandbox, "radar"); changeModule(sandbox, "settings"); sandbox.settingsModule.openPositioning(); await flush(); }
  else {
    sandbox.activeAccountId = OTHER; sandbox.settingsModule.onAccountChange(OTHER); await flush();
    sandbox.activeAccountId = ME; sandbox.settingsModule.onAccountChange(ME); await flush();
  }
  const before = e.get("projectSettingsBusinessPositioning").value;
  const second = respondDeferred(key);
  e.get("projectSettingsEnhancePositioning").dispatch("click");
  first(); await flush();
  assert.equal(e.get("projectSettingsBusinessPositioning").value, before);
  assert.equal(e.get("projectSettingsEnhancePositioning").textContent, "完善中…");
  respond(key, { businessPositioning: "新结果", targetAudience: "新" });
  second(); await flush();
  assert.equal(e.get("projectSettingsBusinessPositioning").value, "新结果");
}
console.log("positioning enhancement frontend tests passed");

// A delayed directory response must not overwrite the new workspace path.
{
  const view = owner => ({ ...MEMORY_VIEW, accountId: owner, accountDirectory: `/memories/${owner}`,
    accountExists: true, accountError: "" });
  const aKey = `GET /api/memory-settings?accountId=${ME}`;
  const page = createSandbox({ routes: [
    [`GET /api/accounts/${ME}/positioning`, positioningView()],
    [aKey, view(ME)],
    [`GET /api/memory-settings?accountId=${OTHER}`, view(OTHER)],
    [`GET /api/accounts/${OTHER}/memories`, { items: [], errors: [], counts: {total: 0, enabled: 0} }],
  ] });
  await flush();
  changeModule(page.sandbox, "settings");
  const done = page.respondDeferred(aKey);
  changeModule(page.sandbox, "settings");
  page.sandbox.activeAccountId = OTHER;
  page.sandbox.settingsModule.onAccountChange(OTHER);
  await flush();
  assert.match(page.elements.get("projectSettingsMemoryPath").value, /acc-2/);
  done(); await flush();
  assert.match(page.elements.get("projectSettingsMemoryPath").value, /acc-2/);
}
// Clear the previous workspace's visible rows before the next request completes.
{
  const view = { ...MEMORY_VIEW, accountId: ME, accountDirectory: `/memories/${ME}`, accountExists: true };
  const key = `GET /api/memory-settings?accountId=${OTHER}`;
  const page = createSandbox({ routes: [...memoryRoutes(memoryList([memoryItem()]), view),
    [key, {...view, accountId: OTHER, accountDirectory: `/memories/${OTHER}`}],
    [`GET /api/accounts/${OTHER}/memories`, memoryList([])],
  ] });
  await flush(); changeModule(page.sandbox, "settings");
  changeModule(page.sandbox, "settings"); await flush();
  assert.equal(page.elements.get("projectSettingsMemoryList").children.length, 1);
  const done = page.respondDeferred(key);
  page.sandbox.activeAccountId = OTHER;
  page.sandbox.settingsModule.onAccountChange(OTHER);
  assert.equal(page.elements.get("projectSettingsMemoryList").children.length, 0);
  assert.equal(page.elements.get("projectSettingsMemoryOpenFolder").disabled, true);
  done(); await flush();
}

// Save the actual workspace path, and enable save only for a changed path.
{
  const target = "/new-memory/" + ME;
  const page = createSandbox({ routes: [...memoryRoutes(),
    ["PUT /api/memory-settings", {...MEMORY_VIEW, accountDirectory: target}],
  ] });
  await flush(); changeModule(page.sandbox, "settings");
  changeModule(page.sandbox, "settings"); await flush();
  const field = page.elements.get("projectSettingsMemoryPath");
  const save = page.elements.get("projectSettingsMemorySave");
  assert.equal(save.disabled, true);
  field.value = target; field.dispatch("input");
  assert.equal(save.disabled, false);
  assert.equal(page.elements.get("projectSettingsMemoryStatus").textContent, "目录已更改，待保存");
  page.respond(`GET /api/memory-settings?accountId=${ME}`, {...MEMORY_VIEW, accountDirectory: target});
  save.dispatch("click"); await flush();
  assert.deepEqual(page.requests.find(r => r.method === "PUT").body, {directory: target, accountId: ME});
  assert.equal(field.value, target);
  assert.equal(save.disabled, true);
}
// A picker completing after a workspace switch must not replace the new path.
{
  const page = createSandbox({ routes: [...memoryRoutes(),
    ["POST /api/memory-settings/choose", {directory: "/late-path"}],
    [`GET /api/memory-settings?accountId=${OTHER}`, {...MEMORY_VIEW, accountId: OTHER, accountDirectory: "/memories/" + OTHER}],
    [`GET /api/accounts/${OTHER}/memories`, memoryList([])],
  ] });
  await flush(); changeModule(page.sandbox, "settings");
  changeModule(page.sandbox, "settings"); await flush();
  const done = page.respondDeferred("POST /api/memory-settings/choose");
  page.elements.get("projectSettingsMemoryChoose").dispatch("click");
  page.sandbox.activeAccountId = OTHER; page.sandbox.settingsModule.onAccountChange(OTHER); await flush();
  done(); await flush();
  assert.equal(page.elements.get("projectSettingsMemoryPath").value, "/memories/" + OTHER);
}
console.log("workspace directory save and stale picker tests passed");

// Writing preferences have a recoverable delete action, with a second click to confirm.
{
  const page = createSandbox({routes: [...memoryRoutes(memoryList([memoryItem()])),
    [`DELETE /api/accounts/${ME}/memories/m-1`, {deletedMemoryId: "m-1"}],
  ]});
  await flush(); changeModule(page.sandbox, "settings");
  changeModule(page.sandbox, "settings"); await flush();
  const row = page.elements.get("projectSettingsMemoryList").children[0];
  const remove = row.children[1].children.find(e => e.textContent === "删除");
  assert.ok(remove);
  remove.dispatch("click");
  assert.equal(page.requests.some(r => r.method === "DELETE"), false);
  page.respond(`GET /api/accounts/${ME}/memories`, memoryList([]));
  remove.dispatch("click"); await flush(60);
  assert.equal(page.elements.get("projectSettingsMemoryList").children.length, 0);
}

// Preferences show only their full body and edit without a separate title.
{
  const item = memoryItem({title: "重复标题", content: "实际正文\n第二行", summary: "截断摘要"});
  const page = createSandbox({routes: [...memoryRoutes(memoryList([item])),
    [`PUT /api/accounts/${ME}/memories/m-1`, item],
  ]});
  await flush(); changeModule(page.sandbox, "settings");
  changeModule(page.sandbox, "settings"); await flush();
  const row = page.elements.get("projectSettingsMemoryList").children[0];
  assert.equal(row.children[0].children[0].textContent, item.content);
  assert.equal(row.children[0].children.length, 2);
  row.children[1].children[1].dispatch("click");
  assert.equal(page.elements.get("memoryModalNameField").hidden, true);
  assert.equal(page.elements.get("memoryModalBody").focused, true);
  page.elements.get("memoryModalName").value = "";
  page.elements.get("memoryModalBody").value = "修改后的完整正文";
  page.elements.get("memoryModalSave").dispatch("click"); await flush(80);
  assert.deepEqual(page.requests.find(r => r.method === "PUT").body,
    {content:"修改后的完整正文",enabled:true});
}

// Reference copies keep their title visible and expand the separate body.
{
  const item = memoryItem({category:"reference_copy", title:"保存的视频标题", content:"文案正文\n全文第二行"});
  const page = createSandbox({routes:[...memoryRoutes(memoryList([item])), [`PUT /api/accounts/${ME}/memories/m-1`, item]]});
  await flush(); changeModule(page.sandbox,"settings");
  changeModule(page.sandbox, "settings"); await flush();
  const row = page.elements.get("projectSettingsMemoryList").children[0];
  const copy = row.children[0];
  assert.equal(copy.children[0].textContent,item.title);
  assert.equal(copy.children[2].textContent,item.content);
  assert.equal(copy.children[2].hidden,true);
  const expand = copy.children.find(e=>e.textContent==="展开查看全文");
  assert.ok(expand);
  expand.dispatch("click");
  assert.equal(expand.textContent,"收起");
  assert.equal(copy.children[2].hidden,false);
  assert.equal(expand.getAttribute("aria-expanded"),"true");
  expand.dispatch("click");
  assert.equal(expand.textContent,"展开查看全文");
  row.children[1].children[1].dispatch("click");
  assert.equal(page.elements.get("memoryModalNameField").hidden,false);
  assert.equal(page.elements.get("memoryModalName").value,item.title);
  page.elements.get("memoryModalBody").value = "只修改正文";
  page.elements.get("memoryModalSave").dispatch("click"); await flush(80);
  assert.deepEqual(page.requests.find(r => r.method === "PUT").body,
    {title:item.title,content:"只修改正文",enabled:true});
}

// Closing a dirty modal can be cancelled; reopening reads the latest persisted profile.
{
  const p=createSandbox({confirmResult:false,routes:memoryRoutes()}); await flush();
  const field=p.elements.get('projectSettingsBusinessPositioning');
  field.value='未保存的修改';
  p.elements.get('positioningModal').dispatch('cancel');
  assert.equal(p.elements.get('positioningModal').open,true);
  assert.equal(field.value,'未保存的修改');
  assert.equal(p.confirms.length,1);
  field.value='卖课程';
  p.elements.get('positioningModalClose').dispatch('click');
  assert.equal(p.elements.get('positioningModal').open,false);
  p.respond(`GET /api/accounts/${ME}/positioning`,positioningView({profile:{businessPositioning:'从账号准备更新',targetAudience:'新受众'}}));
  p.sandbox.settingsModule.openPositioning();await flush();
  assert.equal(field.value,'从账号准备更新');
}

// A late save after closing/reopening must not overwrite the new draft or release a newer save.
{
  const key=`PUT /api/accounts/${ME}/positioning`;
  const p=createSandbox({routes:[...memoryRoutes(),[key,positioningView({profile:{businessPositioning:'旧请求',targetAudience:'旧'}})]]});await flush();
  const field=p.elements.get('projectSettingsBusinessPositioning');
  const first=p.respondDeferred(key);
  field.value='旧请求';p.elements.get('projectSettingsSavePositioning').dispatch('click');
  p.elements.get('positioningModalClose').dispatch('click');
  p.sandbox.settingsModule.openPositioning();await flush();
  field.value='新请求';const second=p.respondDeferred(key);
  p.elements.get('projectSettingsSavePositioning').dispatch('click');
  first();await flush();
  assert.equal(field.value,'新请求');
  assert.equal(p.elements.get('projectSettingsSavePositioning').disabled,true);
  p.respond(key,positioningView({profile:{businessPositioning:'新请求',targetAudience:'新'}}));
  second();await flush();
  assert.equal(field.value,'新请求');
  assert.equal(p.elements.get('projectSettingsSavePositioning').disabled,false);
}
console.log('positioning modal close, reopening and stale save tests passed');

// Pagination follows the filtered list; refresh/deletion clamps the page and account changes reset it.
{
  const items=Array.from({length:21},(_,i)=>memoryItem({id:`page-${i}`,category:i<13?'preference':'reference_copy'}));
  const p=createSandbox({openPositioning:false,routes:memoryRoutes(memoryList(items))});
  changeModule(p.sandbox,'settings');await flush();
  const list=p.elements.get('projectSettingsMemoryList'),pager=p.elements.get('projectSettingsMemoryPager');
  assert.equal(list.children.length,10);
  assert.equal(pager.children[0].disabled,true);
  pager.children[2].dispatch('click');
  assert.equal(list.children.length,10);
  assert.equal(list.children[0].dataset.memoryId,'page-10');
  pager.children[2].dispatch('click');
  assert.equal(list.children.length,1);
  assert.equal(pager.children[2].disabled,true);
  p.respond(`GET /api/accounts/${ME}/memories`,memoryList(items.slice(0,20)));
  p.elements.get('projectSettingsMemoryRefresh').dispatch('click');await flush();
  assert.equal(list.children.length,10);
  assert.equal(pager.children[1].textContent,'第 2 / 2 页 · 共 20 条');
  p.elements.get('projectSettingsMemoryFilters').children.find(b=>b.dataset.memoryFilter==='reference_copy').dispatch('click');
  assert.equal(list.children.length,7);
  assert.equal(pager.hidden,true);
  p.elements.get('projectSettingsMemoryFilters').children.find(b=>b.dataset.memoryFilter==='all').dispatch('click');
  assert.equal(list.children[0].dataset.memoryId,'page-0');
  pager.children[2].dispatch('click');
  p.sandbox.activeAccountId=OTHER;p.sandbox.settingsModule.onAccountChange(OTHER);
  assert.equal(list.children.length,0);
  assert.equal(pager.hidden,true);
  p.sandbox.activeAccountId=ME;p.sandbox.settingsModule.onAccountChange(ME);await flush();
  assert.equal(list.children[0].dataset.memoryId,'page-0');
}
console.log('memory pagination, filter, deletion clamp and account reset passed');
