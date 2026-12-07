/* 新建脚本页面的提交契约：链接仿写已经独立成「拆解视频」，这个页面只保留
   直接创建，提交时必须阻止默认行为，并且不能再创建任何任务。 */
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
    this._className = "";
    this._hidden = false;
    this._disabled = false;
    this.scrollTop = 0;
  }

  get value() { return this._value; }
  set value(value) { this._value = value; }
  get textContent() { return this._textContent; }
  set textContent(value) { this._textContent = value; }
  get className() { return this._className; }
  set className(value) { this._className = value; }
  get hidden() { return this._hidden; }
  set hidden(value) { this._hidden = Boolean(value); }
  get disabled() { return this._disabled; }
  set disabled(value) { this._disabled = Boolean(value); }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  focus() {}
  blur() {}
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  closest() { return null; }
  matches() { return false; }

  querySelector(selector) {
    if (!this._childrenBySelector.has(selector)) {
      this._childrenBySelector.set(selector, new FakeElement(`${this.name} ${selector}`));
    }
    return this._childrenBySelector.get(selector);
  }

  querySelectorAll() { return []; }
}

const elements = new Map();
function elementFor(selector) {
  if (!elements.has(selector)) elements.set(selector, new FakeElement(selector));
  return elements.get(selector);
}

const document = {
  body: new FakeElement("document.body"),
  documentElement: new FakeElement("document.documentElement"),
  querySelector: elementFor,
  createElement: (tagName) => new FakeElement(`<${tagName}>`),
  addEventListener() {},
};

const fetchCalls = [];
function fetch(url, options = {}) {
  fetchCalls.push({ url, options });
  if (url === "/api/accounts" && !options.method) {
    return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
  }
  throw new Error(`Unexpected fetch from the creation page: ${options.method || "GET"} ${url}`);
}

const storage = new Map();
const sandbox = {
  console,
  document,
  fetch,
  localStorage: {
    getItem: (key) => storage.get(key) ?? null,
    setItem: (key, value) => storage.set(key, String(value)),
  },
  navigator: { clipboard: { readText: async () => "" } },
  setTimeout: () => 1,
  clearTimeout() {},
  requestAnimationFrame(callback) { callback(); },
};
sandbox.window = sandbox;
const windowEvents = new EventTarget();
sandbox.addEventListener = windowEvents.addEventListener.bind(windowEvents);
sandbox.removeEventListener = windowEvents.removeEventListener.bind(windowEvents);
sandbox.dispatchEvent = windowEvents.dispatchEvent.bind(windowEvents);

const source = fs.readFileSync("static/app.js", "utf8");
const testBridge = `
globalThis.__testBridge = {
  switchContext(accountId, scriptId) {
    activeAccountId = accountId;
    activeScriptId = scriptId;
    pendingScriptId = null;
  },
};
`;
vm.runInNewContext(`${source}\n${testBridge}`, sandbox, { filename: "static/app.js" });
await new Promise((resolve) => setImmediate(resolve));

const form = elementFor("#downloadForm");
const submitHandler = form.listeners.get("submit")?.[0];
assert.equal(typeof submitHandler, "function", "the creation form still guards its submit event");

fetchCalls.length = 0;
sandbox.__testBridge.switchContext("account-a", null);
let prevented = 0;
const outcome = submitHandler({ preventDefault() { prevented += 1; } });
await outcome;
assert.equal(prevented, 1, "a stray submit is prevented so the page never navigates");
assert.deepEqual(fetchCalls, [], "the creation page never creates a download task");

const markup = fs.readFileSync("static/index.html", "utf8");
for (const removed of ["shareText", "submitButton", "pasteButton", "clearButton", "draftModeLinkButton", "draftLinkPanel"]) {
  assert.equal(markup.includes(`id="${removed}"`), false, `the retired 链接仿写 control ${removed} must not come back`);
}
assert.equal(markup.includes("draft-panel-mode-row"), false, "新建脚本 no longer renders a mode switch row");

assert.match(markup, /<nav class="workspace-navigation"[\s\S]*?data-workspace-module="split"/, "拆解视频 has its own navigation entry");
assert.ok(markup.includes("id=\"breakdownForm\""), "拆解视频 owns the share-link form");
assert.ok(markup.includes("/static/breakdown.js"), "the 拆解视频 module ships its own script");

const breakdownSource = fs.readFileSync("static/breakdown.js", "utf8");
assert.ok(breakdownSource.includes("/breakdowns`"), "拆解视频 creates records against the breakdown endpoint");
assert.ok(breakdownSource.includes("/analyze`"), "拆解视频 analyses the transcript in place");
assert.ok(breakdownSource.includes("/topic`"), "拆解视频 writes the analysis into 选题库");

/* 脚本里的「生成封面」与封面下的「生成标题」都走平台能力：未登录时点击就要弹登录框，
   不能先发请求、再让失败信息落在预览区。判断标准是登录检查被调用且没有发出请求。 */
{
  const click = async (selector) => {
    const handler = elementFor(selector).listeners.get("click")?.[0];
    assert.equal(typeof handler, "function", `${selector} 仍绑定点击回调`);
    await handler();
    await new Promise((resolve) => setImmediate(resolve));
  };

  let prompts = 0;
  sandbox.accountModule = { requireLogin: async () => { prompts += 1; return false; } };
  elementFor("#toast").textContent = "";
  fetchCalls.length = 0;

  await click("#coverGenerateButton");
  assert.equal(prompts, 1, "点击「生成封面」先判断登录状态");
  assert.deepEqual(fetchCalls, [], "未登录时不发起封面生成请求");
  assert.equal(elementFor("#toast").textContent.includes("提示词"), false, "未登录时不该先提示填写提示词");

  prompts = 0;
  await click("#coverTitleGenerateButton");
  assert.equal(prompts, 1, "点击封面里的「生成标题」同样先判断登录状态");
  assert.deepEqual(fetchCalls, [], "未登录时不发起封面标题请求");

  prompts = 0;
  await click("#titleGenerateButton");
  assert.equal(prompts, 1, "点击标题阶段的「生成标题」同样先判断登录状态");
  assert.deepEqual(fetchCalls, [], "未登录时不发起标题生成请求");
  assert.equal(
    elementFor("#titleGenerationHint").textContent.includes("请先登录"),
    false,
    "未登录时不该在标题区留下「请先登录」提示",
  );
}

/* 已登录时登录检查放行，原有校验照常生效。 */
{
  sandbox.accountModule = { requireLogin: async () => true };
  elementFor("#toast").textContent = "";
  fetchCalls.length = 0;
  const handler = elementFor("#coverGenerateButton").listeners.get("click")[0];
  await handler();
  await new Promise((resolve) => setImmediate(resolve));
  assert.ok(elementFor("#toast").textContent.includes("提示词"), "已登录且没填提示词时照常提示");
  assert.deepEqual(fetchCalls, [], "校验没过时依然不发请求");

  elementFor("#toast").textContent = "";
  const titleHandler = elementFor("#titleGenerateButton").listeners.get("click")[0];
  await titleHandler();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(elementFor("#toast").textContent, "请先选择脚本。", "已登录时登录检查放行，原有校验照常生效");
}

console.log("frontend creation form: ok");
