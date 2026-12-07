import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../static/workspace-navigation.js", import.meta.url), "utf8");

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
    this.children = [];
    this.dataset = {};
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this.style = {};
    this.textContent = "";
    this.hidden = false;
    this.disabled = false;
    this.offsetWidth = 160;
    this.boundingRect = { left: 10, top: 10, right: 170, bottom: 40, width: 160, height: 30 };
  }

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
  contains(node) { return node === this || this.children.some((child) => child.contains?.(node)); }
  closest(selector) {
    let node = this;
    while (node) {
      if (matches(node, selector)) return node;
      node = node.parentElement;
    }
    return null;
  }
  getBoundingClientRect() { return this.boundingRect; }
  append(...nodes) { for (const node of nodes) { node.parentElement = this; this.children.push(node); } }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) { return this.children.filter((child) => matches(child, selector)); }
}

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

function createSandbox({ saved = null } = {}) {
  const store = new Map();
  if (saved) store.set("workspaceModule.v1", saved);

  const ids = [
    "accountSwitcherButton", "accountSwitcherPopover", "modulePlaceholder", "topicsContent",
    "homeContent", "scriptSidebar", "workspaceContent", "modulePlaceholderTitle", "currentAccountName",
    "currentAccountAvatar", "currentAccountPlatform", "reviewContent",
    "monitorContent", "radarContent", "settingsContent",
  ];
  const elements = new Map(ids.map((id) => [id, new FakeElement("div", id)]));
  elements.get("modulePlaceholder").className = "module-placeholder";
  elements.get("topicsContent").className = "topics-content";
  elements.get("topicsContent").hidden = true;
  elements.get("homeContent").className = "home-content";
  elements.get("homeContent").hidden = true;
  elements.get("reviewContent").className = "review-content";
  elements.get("reviewContent").hidden = true;
  elements.get("settingsContent").className = "project-settings";
  elements.get("settingsContent").hidden = true;

  const layout = new FakeElement("div");
  layout.className = "tool-layout";
  const nav = new FakeElement("nav");
  nav.className = "workspace-navigation";
  nav.boundingRect = { left: 0, top: 0, right: 100, bottom: 100, width: 100, height: 100 };
  nav.clientHeight = 100;
  nav.scrollTop = 0;
  // 保持既有下标不变（下方用例按下标点击），末尾补上后来加入的监控、雷达与项目设置。
  const navigation = ["today", "topics", "create", "scripts", "review", "monitor", "radar", "settings"].map((module) => {
    const button = new FakeElement("button");
    button.dataset.workspaceModule = module;
    button.className = "workspace-navigation-button";
    return button;
  });
  for (const button of navigation) nav.append(button);
  layout.append(nav);

  const document = {
    body: new FakeElement("body"),
    listeners: new Map(),
    addEventListener(type, listener) {
      const listeners = this.listeners.get(type) || [];
      listeners.push(listener);
      this.listeners.set(type, listeners);
    },
    dispatch(type, event = {}) {
      for (const listener of this.listeners.get(type) || []) listener(event);
    },
    getElementById(id) { return elements.get(id) || null; },
    createElement(tag) { return new FakeElement(tag); },
    querySelector(selector) {
      if (matches(layout, selector)) return layout;
      return this.querySelectorAll(selector)[0] || null;
    },
    querySelectorAll(selector) {
      return [...elements.values(), ...navigation].filter((element) => matches(element, selector));
    },
  };

  const events = [];
  const sandbox = {
    console,
    document,
    Map,
    Set,
    Object,
    Number,
    String,
    Array,
    JSON,
    Math,
    Array_from: undefined,
    getComputedStyle: () => ({ visibility: "visible" }),
    localStorage: {
      getItem: (key) => (store.has(key) ? store.get(key) : null),
      setItem: (key, value) => { store.set(key, String(value)); },
    },
    CustomEvent: class {
      constructor(type, options = {}) { this.type = type; this.detail = options.detail; }
    },
    setTimeout: () => 0,
    clearTimeout: () => {},
  };
  sandbox.window = sandbox;
  sandbox.innerWidth = 1440;
  sandbox.innerHeight = 900;
  sandbox.accounts = [{ id: "acc-1", name: "杰", platform: "both" }];
  sandbox.activeAccountId = "acc-1";
  sandbox.platformLabel = (platform) => ({ douyin: "抖音", channels: "视频号", both: "抖音和视频号" })[platform] || "";
  sandbox.listeners = new Map();
  sandbox.addEventListener = (type, listener) => {
    const listeners = sandbox.listeners.get(type) || [];
    listeners.push(listener);
    if (type === "workspace-module-change") events.push(listener);
    sandbox.listeners.set(type, listeners);
  };
  sandbox.dispatchEvent = (event) => {
    for (const listener of sandbox.listeners.get(event.type) || []) listener(event);
  };
  sandbox.matchMedia = () => ({ matches: false });

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "static/workspace-navigation.js" });

  return { sandbox, elements, navigation, layout, nav, store, events, document };
}

// 首页 is the default view, with the planner and the script surfaces hidden.
{
  const { elements, navigation, layout } = createSandbox();
  assert.equal(layout.dataset.workspaceModule, "today");
  assert.equal(elements.get("homeContent").hidden, false);
  assert.equal(elements.get("workspaceContent").hidden, true);
  assert.equal(elements.get("scriptSidebar").hidden, true);
  assert.equal(elements.get("topicsContent").hidden, true);
  assert.equal(elements.get("modulePlaceholder").hidden, true, "the home page replaces the blank placeholder");
  assert.equal(navigation[0].getAttribute("aria-current"), "page");
}

// 选题 shows the planner, hides the script surfaces, and announces the change.
{
  const { elements, navigation, layout, store, events, sandbox } = createSandbox();
  const seen = [];
  sandbox.addEventListener("workspace-module-change", (event) => seen.push(event.detail.module));

  navigation[1].dispatch("click");

  assert.equal(layout.dataset.workspaceModule, "topics");
  assert.equal(elements.get("topicsContent").hidden, false);
  assert.equal(elements.get("homeContent").hidden, true);
  assert.equal(elements.get("workspaceContent").hidden, true);
  assert.equal(elements.get("scriptSidebar").hidden, true);
  assert.equal(elements.get("modulePlaceholder").hidden, true, "the planner replaces the blank placeholder");
  assert.equal(navigation[1].getAttribute("aria-current"), "page");
  assert.equal(navigation[2].getAttribute("aria-current"), null);
  assert.deepEqual(seen, ["topics"]);
  assert.equal(store.get("workspaceModule.v1"), "topics");
  assert.equal(typeof sandbox.selectWorkspaceModule, "function", "the planner hands off through this hook");
}

// Every navigation entry owns a surface now; the blank placeholder is only a fallback.
{
  const { elements, navigation } = createSandbox();
  navigation[0].dispatch("click");
  assert.equal(elements.get("homeContent").hidden, false);
  assert.equal(elements.get("modulePlaceholder").hidden, true);
  assert.equal(elements.get("topicsContent").hidden, true);
  assert.equal(elements.get("reviewContent").hidden, true);

  navigation[4].dispatch("click");
  assert.equal(elements.get("homeContent").hidden, true);
  assert.equal(elements.get("reviewContent").hidden, false, "the review page has its own surface");
  assert.equal(elements.get("modulePlaceholder").hidden, true);
  assert.equal(elements.get("modulePlaceholderTitle").textContent, "数据复盘");
  assert.equal(elements.get("topicsContent").hidden, true);

  // 创作 borrows the workspace column but none of the script-side surfaces.
  navigation[2].dispatch("click");
  assert.equal(elements.get("workspaceContent").hidden, false, "创作 shows the workspace column");
  assert.equal(elements.get("scriptSidebar").hidden, true, "创作 never shows the script list");
  assert.equal(elements.get("modulePlaceholder").hidden, true, "创作 is a real surface");
  assert.equal(elements.get("reviewContent").hidden, true);
  assert.equal(elements.get("modulePlaceholderTitle").textContent, "创作助手");

  navigation[3].dispatch("click");
  assert.equal(elements.get("scriptSidebar").hidden, false, "脚本 owns the list column");
  assert.equal(elements.get("workspaceContent").hidden, false);

  const restored = createSandbox({ saved: "topics" });
  assert.equal(restored.layout.dataset.workspaceModule, "topics");
  assert.equal(restored.elements.get("topicsContent").hidden, false);
  assert.equal(restored.elements.get("workspaceContent").hidden, true);
}

// Unknown module names fall back to the script workbench instead of a blank screen.
{
  const { elements, layout } = createSandbox({ saved: "unknown-module" });
  assert.equal(layout.dataset.workspaceModule, "scripts");
  assert.equal(elements.get("workspaceContent").hidden, false);
  assert.equal(elements.get("topicsContent").hidden, true);
}

// The switcher keeps its fixed brand mark while updating the active account.
{
  const page = fs.readFileSync(new URL("../static/index.html", import.meta.url), "utf8");
  const logo = page.match(/<img\b[^>]*id="currentAccountAvatar"[^>]*>/)?.[0];
  assert.ok(logo, "the workspace switcher uses an image instead of an account initial");
  assert.match(logo, /class="workspace-brand-logo"/);
  const logoUrl = new URL(logo.match(/src="([^"]+)"/)[1], "http://localhost");
  assert.equal(logoUrl.pathname, "/static/images/feiyu-logo.png");
  assert.ok(fs.existsSync(new URL("../static/images/feiyu-logo.png", import.meta.url)));
  const { elements, sandbox } = createSandbox();
  assert.equal(elements.get("currentAccountName").textContent, "杰");
  assert.equal(elements.get("currentAccountAvatar").textContent, "", "do not write initials into the brand image");
  assert.equal(elements.get("currentAccountPlatform").textContent, "工作台");
  sandbox.accounts.push({ id: "acc-2", name: "另一个工作台" });
  sandbox.activeAccountId = "acc-2";
  sandbox.refreshAccountSwitcher();
  assert.equal(elements.get("currentAccountName").textContent, "另一个工作台");
  assert.equal(elements.get("accountSwitcherButton").getAttribute("aria-label"), "切换工作台：另一个工作台");
  assert.equal(elements.get("currentAccountAvatar").textContent, "");
}

// 雷达是独立的一级模块：切过去显示雷达页面，不再落到空白占位。
{
  const { elements, navigation, layout, events, sandbox } = createSandbox();
  const seen = [];
  sandbox.addEventListener("workspace-module-change", (event) => seen.push(event.detail.module));

  navigation[6].dispatch("click");

  assert.equal(layout.dataset.workspaceModule, "radar");
  assert.equal(elements.get("radarContent").hidden, false);
  assert.equal(elements.get("monitorContent").hidden, true);
  assert.equal(elements.get("homeContent").hidden, true);
  assert.equal(elements.get("modulePlaceholder").hidden, true, "雷达 replaces the blank placeholder");
  assert.ok(seen.includes("radar"), "切换雷达要广播模块变化，雷达页据此加载数据");

  const restored = createSandbox({ saved: "radar" });
  assert.equal(restored.layout.dataset.workspaceModule, "radar");
  assert.equal(restored.elements.get("radarContent").hidden, false);
  assert.equal(restored.elements.get("modulePlaceholder").hidden, true);
}

// 项目设置也是独立一级模块：左下角齿轮切过去显示设置页面，不再落到空白占位。
{
  const { elements, navigation, layout, store, sandbox } = createSandbox();
  const seen = [];
  sandbox.addEventListener("workspace-module-change", (event) => seen.push(event.detail.module));

  navigation[7].dispatch("click");

  assert.equal(layout.dataset.workspaceModule, "settings");
  assert.equal(elements.get("settingsContent").hidden, false);
  assert.equal(elements.get("radarContent").hidden, true);
  assert.equal(elements.get("scriptSidebar").hidden, true);
  assert.equal(elements.get("workspaceContent").hidden, true);
  assert.equal(elements.get("modulePlaceholder").hidden, true, "项目设置有真实页面");
  assert.equal(navigation[7].getAttribute("aria-current"), "page");
  assert.ok(seen.includes("settings"), "切到项目设置要广播模块变化，设置页据此加载数据");
  assert.equal(store.get("workspaceModule.v1"), "settings");

  const restored = createSandbox({ saved: "settings" });
  assert.equal(restored.layout.dataset.workspaceModule, "settings");
  assert.equal(restored.elements.get("settingsContent").hidden, false);
  assert.equal(restored.elements.get("modulePlaceholder").hidden, true);
}

// The compact rail scrolls the selected first-level entry into view instead of
// leaving the active page below the fold.
{
  const { sandbox, navigation, nav } = createSandbox({ saved: "settings" });
  navigation[7].boundingRect = { left: 0, top: 120, right: 100, bottom: 150, width: 100, height: 30 };
  assert.equal(typeof sandbox.revealActiveWorkspaceNavigation, "function");
  sandbox.revealActiveWorkspaceNavigation();
  assert.equal(nav.scrollTop, 50, "an active entry below the rail is scrolled into view");
}

console.log("frontend workspace module wiring: ok");

// All dismissal paths must clear pending/revealed hold state.
{
  const { elements, sandbox } = createSandbox();
  const trigger = elements.get("accountSwitcherButton");
  const popover = elements.get("accountSwitcherPopover");
  let resets = 0;
  sandbox.resetAccountSwitcherInteraction = () => { resets += 1; };
  assert.equal(trigger.title, "切换工作台：杰");
  assert.equal(trigger.getAttribute("aria-label"), "切换工作台：杰");
  popover.hidden = true;
  trigger.dispatch("click");
  assert.equal(popover.hidden, false);
  trigger.dispatch("click");
  assert.equal(resets, 1);
  trigger.dispatch("click");
  sandbox.document.dispatch("keydown", { key: "Escape", preventDefault() {} });
  assert.equal(popover.hidden, true);
  assert.equal(resets, 2);
  trigger.dispatch("click");
  sandbox.document.dispatch("pointerdown", { target: new FakeElement() });
  assert.equal(popover.hidden, true);
  assert.equal(resets, 3);
}

// A paused recommendation route cannot be reopened by saved state or legacy callers.
{
  const { sandbox, layout, store } = createSandbox({ saved: 'topicRecommendations' });
  assert.equal(layout.dataset.workspaceModule, 'today');
  assert.equal(store.get('workspaceModule.v1'), 'today');
  sandbox.selectWorkspaceModule('topics');
  sandbox.selectWorkspaceModule('topicRecommendations');
  assert.equal(layout.dataset.workspaceModule, 'today');
  sandbox.restoreWorkspaceNavigation();
  assert.equal(layout.dataset.workspaceModule, 'today');
}
