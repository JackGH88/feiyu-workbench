import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../static/topics.js", import.meta.url), "utf8");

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
  constructor(tag = "div") {
    this.tagName = String(tag).toUpperCase();
    this.listeners = new Map();
    this.children = [];
    this.dataset = {};
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this.style = {};
    this.value = "";
    this.textContent = "";
    this.parentElement = null;
    this.hidden = false;
    this.disabled = false;
    this.offsetWidth = 190;
    this.offsetHeight = 240;
    this.boundingRect = { left: 100, top: 180, right: 300, bottom: 200, width: 200, height: 20 };
  }

  get className() { return [...this.classList.values].join(" "); }
  set className(value) { this.classList.values = new Set(String(value).split(/\s+/).filter(Boolean)); }

  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }

  removeEventListener(type, listener) {
    this.listeners.set(type, (this.listeners.get(type) || []).filter((item) => item !== listener));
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
  closest(selector) {
    let node = this;
    while (node) {
      if (matchesSelector(node, selector)) return node;
      node = node.parentElement;
    }
    return null;
  }
  contains(node) { return node === this || this.children.some((child) => child.contains?.(node)); }
  getBoundingClientRect() { return this.boundingRect; }
  scrollIntoView() {}

  append(...nodes) {
    for (const node of nodes) {
      if (node === undefined || node === null) continue;
      node.parentElement = this;
      this.children.push(node);
    }
  }

  replaceChildren(...nodes) {
    for (const child of this.children) child.parentElement = null;
    this.children = [];
    this.append(...nodes);
  }

  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }

  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (matchesSelector(child, selector)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
}

function matchesSelector(element, selector) {
  const trimmed = String(selector || "").trim();
  if (!trimmed) return false;
  if (trimmed.startsWith(".")) return element.classList.contains(trimmed.slice(1));
  if (trimmed.includes(" ")) {
    const [ancestor, target] = trimmed.split(/\s+(?=[^\s]*$)/);
    return element.closest(ancestor) !== null && matchesSelector(element, target);
  }
  if (trimmed.startsWith("#")) return element.id === trimmed.slice(1);
  const dataMatch = /^\[data-([a-z-]+)(?:="([^"]*)")?\]$/.exec(trimmed);
  if (dataMatch) {
    const key = dataMatch[1].replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
    if (!(key in element.dataset)) return false;
    return dataMatch[2] === undefined || String(element.dataset[key]) === dataMatch[2];
  }
  return element.tagName === trimmed.toUpperCase();
}

function createSandbox({ now = "2026-09-17T10:00:00+08:00" } = {}) {
  const elements = new Map();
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
    getElementById(id) {
      if (!elements.has(id)) {
        const element = new FakeElement("div");
        element.id = id;
        elements.set(id, element);
      }
      return elements.get(id);
    },
    createElement(tag) { return new FakeElement(tag); },
    createElementNS(_namespace, tag) { return new FakeElement(tag); },
    querySelectorAll(selector) {
      return [...elements.values()].filter((element) => matchesSelector(element, selector));
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
  };
  for (const id of ["topicEditModal", "topicTargetsModal", "topicDeleteModal"]) {
    document.getElementById(id).className = "prompt-modal";
  }
  // 选题分类 / 内容形式 are picker buttons over hidden inputs; give every field its
  // control host so the module can build the dropdown exactly as the page does.
  for (const [key, inputId] of [
    ["category", "topicCategorySelect"], ["format", "topicFormatSelect"],
    ["editCategory", "topicEditCategorySelect"], ["editFormat", "topicEditFormatSelect"],
  ]) {
    const field = new FakeElement("div");
    field.dataset.topicPicker = key;
    const host = new FakeElement("div");
    host.className = "topics-select-control";
    field.append(host);
    const input = document.getElementById(inputId);
    input.type = "hidden";
    input.value = key.endsWith("Format") || key === "format" ? "video" : "highlight";
    field.append(input);
    document.body.append(field);
    elements.set("picker-" + key, host);
  }

  const requests = [];
  const calls = { moduleSwitch: [], statusFilter: [], accountSelect: [] };
  const toasts = [];

  const sandbox = {
    console,
    document,
    Date: class extends Date {
      constructor(...args) {
        if (args.length === 0) super(now);
        else super(...args);
      }
      static now() { return new Date(now).getTime(); }
    },
    Map,
    Object,
    Number,
    String,
    Boolean,
    Array,
    JSON,
    Math,
    RegExp,
    Promise,
    Error,
    setTimeout: () => 0,
    clearTimeout: () => {},
  };

  sandbox.window = sandbox;
  sandbox.innerWidth = 1440;
  sandbox.innerHeight = 900;
  sandbox.listeners = new Map();
  sandbox.addEventListener = (type, listener) => {
    const listeners = sandbox.listeners.get(type) || [];
    listeners.push(listener);
    sandbox.listeners.set(type, listeners);
  };
  sandbox.dispatch = (type, event = {}) => {
    for (const listener of sandbox.listeners.get(type) || []) listener(event);
  };
  sandbox.selectWorkspaceModule = (module) => { calls.moduleSwitch.push(module); };
  sandbox.selectScriptStatusFilter = (status) => { calls.statusFilter.push(status); };
  sandbox.selectAccount = async (accountId, scriptId) => { calls.accountSelect.push([accountId, scriptId]); };
  sandbox.workflowStatusLabel = (status) => ({
    pending: "待处理", editing: "待拍摄", ready_to_publish: "待发布", published: "已发布",
  })[status] || "待处理";
  sandbox.showToast = (message, type = "info") => { toasts.push({ message, type }); };
  sandbox.responseMessage = (error, fallback) => error?.detail?.message || error?.message || fallback;
  sandbox.readJson = async (response) => {
    const payload = await response.json();
    if (!response.ok) throw payload;
    return payload;
  };

  function topicListPayload() {
    return {
      items: [
        {
          id: "topic-a", accountId: "acc-1", weekStart: "2026-09-14", title: "让 Codex 整理每天的 AI 资讯",
          outline: "展示整理过程", category: "highlight", format: "video", publishDate: "2026-09-18",
          materials: "运行录屏", status: "pending_creation", scriptId: "",
          createdAt: "2026-09-17T01:00:00+00:00", updatedAt: "2026-09-17T01:00:00+00:00",
        },
        {
          id: "topic-b", accountId: "acc-1", weekStart: "2026-09-14", title: "三个值得收藏的提示词",
          outline: "", category: "daily", format: "article", publishDate: "2026-09-15",
          materials: "", status: "published", scriptId: "script-9",
          createdAt: "2026-09-16T01:00:00+00:00", updatedAt: "2026-09-16T01:00:00+00:00",
        },
        {
          id: "topic-c", accountId: "acc-1", weekStart: "2026-09-21", title: "下周的选题",
          outline: "", category: "test", format: "video", publishDate: "",
          materials: "", status: "pending_creation", scriptId: "",
          createdAt: "2026-09-16T02:00:00+00:00", updatedAt: "2026-09-16T02:00:00+00:00",
        },
      ],
      plans: {
        "2026-09-14": {
          weekStart: "2026-09-14",
          targets: { highlight: 2, daily: 2, series: 0, test: 1 },
          confirmedAt: "2026-09-17T02:00:00+00:00",
          updatedAt: "2026-09-17T02:00:00+00:00",
        },
      },
      defaultTargets: { highlight: 2, daily: 2, series: 0, test: 1 },
    };
  }

  function planResponse(scope, targets) {
    return {
      weekStart: scope.topicsModule.state.weekStart,
      targets: targets || scope.topicsModule.helpers.targetsForWeek(),
      confirmedAt: "2026-09-17T02:00:00+00:00",
      updatedAt: "2026-09-17T02:00:00+00:00",
    };
  }

  sandbox.routes = [
    { method: "GET", match: (url) => /^\/api\/accounts\/[^/]+\/topics$/.test(url), reply: () => ({ payload: topicListPayload() }) },
    {
      method: "POST",
      match: (url) => /^\/api\/accounts\/[^/]+\/topics$/.test(url),
      reply: (request, scope) => ({
        payload: {
          id: "topic-new",
          accountId: scope.topicsModule.state.accountId,
          weekStart: request.body.weekStart,
          title: request.body.title,
          outline: request.body.outline || "",
          category: request.body.category || "highlight",
          format: request.body.format || "video",
          publishDate: request.body.publishDate || "",
          materials: request.body.materials || "",
          status: "pending_creation",
          scriptId: "",
          createdAt: "2026-09-17T03:00:00+00:00",
          updatedAt: "2026-09-17T03:00:00+00:00",
        },
      }),
    },
    {
      method: "PATCH",
      match: (url) => /^\/api\/topics\/[^/]+$/.test(url),
      reply: (request, scope) => {
        const topicId = request.url.split("/").pop();
        const topic = scope.topicsModule.state.topics.find((item) => item.id === topicId) || {};
        return { payload: { ...topic, ...request.body } };
      },
    },
    {
      method: "POST",
      match: (url) => /^\/api\/topics\/[^/]+\/script$/.test(url),
      reply: (request, scope) => {
        const topicId = request.url.split("/")[3];
        const topic = scope.topicsModule.state.topics.find((item) => item.id === topicId);
        return {
          payload: {
            created: true,
            topic: { ...topic, scriptId: "script-1", status: topic.status === "pending_creation" ? "editing" : topic.status },
            script: { id: "script-1", title: topic.title, accountId: topic.accountId },
          },
        };
      },
    },
    {
      method: "PUT",
      match: (url) => /^\/api\/accounts\/[^/]+\/topic-plans\/[^/]+$/.test(url),
      reply: (request, scope) => ({ payload: { ...planResponse(scope, request.body.targets), confirmedAt: "" } }),
    },
    {
      method: "POST",
      match: (url) => /^\/api\/accounts\/[^/]+\/topic-plans\/[^/]+\/confirm$/.test(url),
      reply: (request, scope) => ({ payload: planResponse(scope) }),
    },
    { method: "DELETE", match: (url) => /^\/api\/topics\/[^/]+$/.test(url), reply: () => ({ status: 204, payload: {} }) },
  ];

  sandbox.fetch = async (url, options = {}) => {
    const request = { url: String(url), options, body: options.body ? JSON.parse(options.body) : null };
    requests.push(request);
    const method = request.options.method || "GET";
    const route = sandbox.routes.find((item) => item.method === method && item.match(request.url));
    const result = route ? route.reply(request, sandbox) : { status: 200, payload: {} };
    return {
      ok: (result.status || 200) < 400,
      status: result.status || 200,
      json: async () => result.payload,
    };
  };

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "static/topics.js" });
  return { sandbox, requests, calls, toasts, elements, document };
}

const settle = async () => {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
};

// Week math: Monday boundaries in local time, including month and year rollover.
{
  const { sandbox } = createSandbox();
  const { weekStartOf, shiftWeek, formatWeekRange, overdueDays } = sandbox.topicsModule.helpers;
  assert.equal(weekStartOf(new Date(2026, 8, 17)), "2026-09-14", "a Thursday maps to that week's Monday");
  assert.equal(weekStartOf(new Date(2026, 8, 14)), "2026-09-14", "a Monday maps to itself");
  assert.equal(weekStartOf(new Date(2026, 8, 20)), "2026-09-14", "a Sunday still belongs to the preceding Monday");
  assert.equal(shiftWeek("2026-09-14", -1), "2026-09-07");
  assert.equal(shiftWeek("2026-09-28", 1), "2026-10-05", "shifting across a month boundary keeps the weekday");
  assert.equal(shiftWeek("2026-12-28", 1), "2027-01-04", "shifting across a year boundary keeps the weekday");
  assert.equal(formatWeekRange("2026-09-14"), "09.14 — 09.20");
  assert.equal(overdueDays({ publishDate: "2026-09-15", status: "pending" }), 2);
  assert.equal(overdueDays({ publishDate: "2026-09-15", status: "published" }), 0, "published topics stop warning");
  assert.equal(overdueDays({ publishDate: "2026-09-18", status: "pending" }), 0, "future dates are not overdue");
  const noScript = sandbox.topicsModule.helpers.primaryActionFor({ scriptId: "", status: "pending_creation" });
  assert.equal(noScript.label + "/" + noScript.kind, "去创作/create", "a topic without a script opens 去创作");
  assert.equal(sandbox.topicsModule.helpers.primaryActionFor({ scriptId: "s", status: "editing" }).label, "继续写");
  assert.equal(sandbox.topicsModule.helpers.primaryActionFor({ scriptId: "s", status: "published" }).label, "查看脚本");
  assert.equal(sandbox.topicsModule.helpers.statusLabel("pending_creation"), "待创作");
  assert.equal(sandbox.topicsModule.helpers.statusLabel("pending"), "待处理", "script statuses keep their names");
}

// Switching accounts loads that account's week and renders the weekly summary.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  assert.deepEqual(requests.map((request) => request.url), ["/api/accounts/acc-1/topics"]);
  assert.equal(sandbox.topicsModule.state.weekStart, "2026-09-14", "the planner opens on the current week");
  assert.equal(elements.get("topicsSummaryCount").textContent, "2 / 5", "only the current week counts");
  assert.equal(elements.get("topicsSummaryHint").textContent, "再补 3 条，完成本周选题目标。");
  assert.equal(elements.get("topicsListCount").textContent, "2 条");
  assert.equal(elements.get("topicsWeekRange").textContent, "09.14 — 09.20");
  assert.equal(elements.get("topicsTableBody").children.length, 2, "next week's topic stays out of this week");
  assert.equal(elements.get("topicProgressList").children.length, 4, "every category gets a progress row");
  assert.ok(elements.get("topicsEmptyState").hidden);
}

// Adding a topic posts every field and invalidates the confirmed week.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  const { dom } = sandbox.topicsModule;
  dom.title.value = "  用 Codex 拆解爆款结构  ";
  dom.outline.value = "拆开头、推进和结尾";
  dom.category.value = "series";
  dom.format.value = "article";
  dom.publishDate.value = "2026-09-19";
  dom.materials.value = "参考链接";
  sandbox.topicsModule.actions.submitTopic({ preventDefault() {} });
  await settle();

  const created = requests.find((request) => request.options.method === "POST");
  assert.equal(created.url, "/api/accounts/acc-1/topics");
  assert.deepEqual(created.body, {
    title: "用 Codex 拆解爆款结构",
    outline: "拆开头、推进和结尾",
    category: "series",
    format: "article",
    publishDate: "2026-09-19",
    materials: "参考链接",
    weekStart: "2026-09-14",
  });
  assert.equal(elements.get("topicsTableBody").children.length, 3, "the new topic renders immediately");
  assert.equal(elements.get("topicsSummaryCount").textContent, "3 / 5");
  assert.equal(sandbox.topicsModule.state.plans["2026-09-14"].confirmedAt, "", "adding a topic needs a new confirmation");
  assert.equal(elements.get("topicConfirmButton").disabled, false);
  assert.match(elements.get("topicConfirmState").textContent, /有更新/);
  assert.equal(dom.title.value, "", "the title clears for the next entry");
  assert.equal(dom.category.value, "series", "category and format stay for fast entry");
}

// A blank title never reaches the API.
{
  const { sandbox, requests, toasts } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();
  const before = requests.length;

  sandbox.topicsModule.dom.title.value = "   ";
  sandbox.topicsModule.actions.submitTopic({ preventDefault() {} });
  await settle();

  assert.equal(requests.length, before, "no request is sent without a title");
  assert.deepEqual(toasts.at(-1), { message: "请填写选题标题", type: "error" });
}

// Category tabs filter the list and leave the week totals alone.
{
  const { sandbox, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  const tabs = elements.get("topicCategoryTabs").children;
  assert.deepEqual(tabs.map((tab) => tab.textContent), ["全部 2", "重点 1", "日常 1", "系列 0", "测试 0"]);
  assert.equal(tabs[0].classList.contains("is-active"), true);

  sandbox.topicsModule.actions.selectCategory("daily");
  assert.equal(elements.get("topicsTableBody").children.length, 1);
  assert.equal(elements.get("topicsTableBody").children[0].dataset.topicRow, "topic-b");
  assert.equal(elements.get("topicsListCount").textContent, "1 条");
  assert.equal(elements.get("topicsSummaryCount").textContent, "2 / 5", "totals still describe the whole week");

  sandbox.topicsModule.actions.selectCategory("series");
  assert.ok(elements.get("topicsTableWrap").hidden, "an empty category hides the table");
  assert.equal(elements.get("topicsTableBody").children.length, 0, "hidden rows are dropped instead of left behind");
  assert.equal(elements.get("topicsEmptyState").textContent, "这个分类下本周还没有选题。");
}

// Editing targets, then confirming the week.
{
// The 选题分类 / 内容形式 fields open the same surface as the row ⋯ menu.
{
  const { sandbox, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  const { pickers, dom } = sandbox.topicsModule;
  const category = pickers.category;
  const format = pickers.format;
  assert.deepEqual(Object.keys(pickers).sort(), ["category", "editCategory", "editFormat", "format"],
    "every picker field gets a control");
  assert.equal(category.control.id, "topicCategorySelectButton");
  assert.equal(category.value.textContent, "重点", "the control shows the stored value");
  assert.ok(category.control.classList.contains("am-input"), "the control keeps the input look");
  assert.ok(category.control.classList.contains("topics-select-button"));
  assert.ok(category.menu.classList.contains("topics-select-menu"), "the popup is not a native select");
  assert.equal(category.menu.hidden, true, "the menu starts closed");
  assert.equal(category.control.getAttribute("aria-expanded"), "false");
  assert.equal(dom.category.type, "hidden", "the hidden input still owns the value");
  assert.equal(elements.get("topicCategorySelect").tagName, "DIV");

  category.control.dispatch("click");
  assert.equal(category.menu.hidden, false);
  assert.equal(category.control.getAttribute("aria-expanded"), "true");
  assert.deepEqual(category.menu.children.map((button) => button.textContent), ["✓ 重点", "日常", "系列", "测试"]);
  assert.deepEqual(category.menu.children.map((button) => button.getAttribute("aria-checked")), ["true", "false", "false", "false"]);
  assert.deepEqual(category.menu.children.map((button) => button.getAttribute("role")), ["menuitemradio", "menuitemradio", "menuitemradio", "menuitemradio"]);
  assert.equal(category.menu.children[0].classList.contains("is-current"), true);
  assert.equal(category.menu.children[0].dataset.topicOption, "highlight");

  // Only one dropdown stays open.
  format.control.dispatch("click");
  assert.equal(category.menu.hidden, true, "opening another picker closes the first");
  assert.equal(format.menu.hidden, false);
  assert.deepEqual(format.menu.children.map((button) => button.textContent), ["✓ 视频", "图文"]);

  // Choosing an option writes the hidden input, the label, and the draft.
  format.menu.children[1].dispatch("click");
  assert.equal(format.menu.hidden, true, "choosing closes the menu");
  assert.equal(format.control.getAttribute("aria-expanded"), "false");
  assert.equal(dom.format.value, "article");
  assert.equal(format.value.textContent, "图文");
  assert.equal(sandbox.topicsModule.state.drafts.get("acc-1|2026-09-14").format, "article", "the choice joins the pending draft");

  // Escape and outside clicks close it; a click inside keeps it open.
  category.control.dispatch("click");
  assert.equal(category.menu.hidden, false);
  sandbox.document.dispatch("keydown", { key: "Escape" });
  assert.equal(category.menu.hidden, true, "Escape closes the dropdown");
  assert.equal(category.control.focused, true, "focus returns to the control");

  category.control.dispatch("click");
  sandbox.document.dispatch("pointerdown", { target: category.control });
  assert.equal(category.menu.hidden, false, "a click on the control keeps its own menu");
  sandbox.document.dispatch("pointerdown", { target: new FakeElement("div") });
  assert.equal(category.menu.hidden, true, "an outside click closes the dropdown");

  // Arrow keys move through the options without leaving the menu.
  category.control.dispatch("click");
  const optionButtons = category.menu.children;
  sandbox.document.activeElement = optionButtons[1];
  category.menu.dispatch("keydown", { key: "ArrowDown" });
  assert.equal(optionButtons[2].focused, true, "ArrowDown moves to the next option");
  sandbox.document.activeElement = optionButtons[2];
  category.menu.dispatch("keydown", { key: "End" });
  assert.equal(optionButtons[3].focused, true, "End jumps to the last option");
  sandbox.document.activeElement = optionButtons[3];
  category.menu.dispatch("keydown", { key: "ArrowDown" });
  assert.equal(optionButtons[0].focused, true, "ArrowDown wraps to the first option");
  assert.equal(category.menu.hidden, false, "keyboard navigation keeps the menu open");
}

// The edit dialog prefills its pickers from the topic being edited.
{
  const { sandbox } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  sandbox.topicsModule.actions.openTopicEditor("topic-b");
  const { pickers, dom } = sandbox.topicsModule;

  assert.equal(dom.editCategory.value, "daily");
  assert.equal(pickers.editCategory.value.textContent, "日常");
  assert.equal(dom.editFormat.value, "article");
  assert.equal(pickers.editFormat.value.textContent, "图文");
  assert.equal(dom.editTitle.value, "三个值得收藏的提示词");

  pickers.editCategory.menu.hidden && pickers.editCategory.open();
  assert.deepEqual(pickers.editCategory.menu.children.map((button) => button.textContent), ["重点", "✓ 日常", "系列", "测试"]);
  pickers.editCategory.menu.children[3].dispatch("click");
  assert.equal(dom.editCategory.value, "test");
  assert.equal(pickers.editCategory.value.textContent, "测试");
}


  const { sandbox, requests, toasts, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  sandbox.topicsModule.actions.openTargetsEditor();
  const { dom } = sandbox.topicsModule;
  assert.equal(dom.targetInputs.highlight.value, "2", "stored targets prefill the dialog");
  assert.equal(elements.get("topicTargetsModal").hidden, false);
  dom.targetInputs.highlight.value = "4";
  dom.targetInputs.daily.value = "";
  dom.targetInputs.series.value = "1";
  dom.targetInputs.test.value = "0";
  sandbox.topicsModule.actions.saveTargets();
  await settle();

  const put = requests.find((request) => request.options.method === "PUT");
  assert.equal(put.url, "/api/accounts/acc-1/topic-plans/2026-09-14");
  assert.deepEqual(put.body, { targets: { highlight: 4, daily: 0, series: 1, test: 0 } });
  assert.equal(sandbox.topicsModule.state.plans["2026-09-14"].confirmedAt, "");
  assert.equal(elements.get("topicTargetsModal").hidden, true);
  assert.equal(requests.filter((request) => request.options.method === "PUT").length, 1);

  dom.targetInputs.highlight.value = "80";
  sandbox.topicsModule.actions.saveTargets();
  await settle();
  assert.match(toasts.at(-1).message, /0—50/);
  assert.equal(requests.filter((request) => request.options.method === "PUT").length, 1, "invalid targets are not sent");

  for (const category of ["highlight", "daily", "series", "test"]) dom.targetInputs[category].value = "0";
  sandbox.topicsModule.actions.saveTargets();
  await settle();
  assert.equal(elements.get("topicsSummaryCount").textContent, "2 / 0");
  assert.equal(elements.get("topicsSummaryHint").textContent, "还没有设置本周目标，点击「设置目标」填写计划数量。");
  assert.equal(elements.get("topicProgressList").children[0].children[2].textContent, "1 条", "an untargeted category still shows its count");
  dom.targetInputs.highlight.value = "2";
  dom.targetInputs.daily.value = "2";
  dom.targetInputs.series.value = "0";
  dom.targetInputs.test.value = "1";
  sandbox.topicsModule.actions.saveTargets();
  await settle();

  sandbox.topicsModule.actions.confirmWeekPlan();
  await settle();
  const confirm = requests.find((request) => /confirm$/.test(request.url));
  assert.equal(confirm.url, "/api/accounts/acc-1/topic-plans/2026-09-14/confirm");
  assert.notEqual(sandbox.topicsModule.state.plans["2026-09-14"].confirmedAt, "");
  assert.equal(elements.get("topicConfirmButton").disabled, true, "a confirmed plan hides the confirm action");
  assert.match(elements.get("topicConfirmState").textContent, /已于 \d+月\d+日/);
}

// Week navigation keeps unsent drafts and restores them on return.
{
  const { sandbox, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  const { dom } = sandbox.topicsModule;
  dom.title.value = "下周想做的选题";
  dom.outline.value = "顺手写的草稿";
  sandbox.topicsModule.actions.selectWeek("2026-09-21");
  assert.equal(elements.get("topicsWeekRange").textContent, "09.21 — 09.27");
  assert.equal(elements.get("topicsTableBody").children.length, 1, "the other week lists its own topics");
  assert.equal(dom.title.value, "", "a new week starts with an empty form");
  assert.equal(elements.get("topicProgressList").children[2].children[2].textContent, "未设目标", "an unset series target is labeled");
  assert.equal(elements.get("topicsSummaryHint").textContent, "再补 4 条，完成本周选题目标。", "an unplanned week falls back to the default targets");
  assert.equal(sandbox.topicsModule.state.defaultTargets.highlight, 2, "defaults come from the API payload");
  assert.equal(elements.get("topicsCurrentWeekButton").disabled, false);

  sandbox.topicsModule.actions.selectWeek("2026-09-14");
  assert.equal(dom.title.value, "下周想做的选题", "the draft comes back with its week");
  assert.equal(dom.outline.value, "顺手写的草稿");
  assert.equal(elements.get("topicsCurrentWeekButton").disabled, true, "the current week is flagged");
}

// The row menu only moves or deletes a topic; status changes belong to the workflow.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  const row = elements.get("topicsTableBody").children[0];
  const more = row.querySelector('[data-topic-menu="topic-a"]');
  assert.ok(more, "each row exposes a more-actions button");
  more.dispatch("click");
  assert.equal(elements.get("topicRowMenu").hidden, false);
  const placedLeft = elements.get("topicRowMenu").style.left;
  assert.ok(placedLeft, "the menu is positioned next to its row");
  sandbox.dispatch("scroll");
  assert.equal(elements.get("topicRowMenu").hidden, false, "scrolling keeps the menu open instead of dismissing it");
  assert.equal(elements.get("topicRowMenu").style.left, placedLeft, "the menu stays glued to its row");
  const menuButtons = elements.get("topicRowMenu").children.filter((node) => node.tagName === "BUTTON");
  assert.deepEqual(menuButtons.map((button) => button.textContent), [
    "移到下一周", "删除选题",
  ], "the menu has no status editing actions");
  assert.equal(elements.get("topicRowMenu").querySelector('[data-topic-status]'), null);
  assert.equal(requests.some((request) => request.options.method === "PATCH"), false);

  more.dispatch("click");
  sandbox.topicsModule.actions.updateTopicStatus("topic-a", "ready_to_publish");
  await settle();
  assert.ok(elements.get("topicsTableBody").querySelector('[data-topic-publish="topic-a"]'), "待发布 offers 标记已发布");
  sandbox.topicsModule.actions.updateTopicStatus("topic-a", "published");
  await settle();
  assert.equal(sandbox.topicsModule.state.topics.find((topic) => topic.id === "topic-a").status, "published");

  const movedRow = elements.get("topicsTableBody").children[0];
  movedRow.querySelector('[data-topic-menu="topic-a"]').dispatch("click");
  elements.get("topicRowMenu").children.filter((node) => node.tagName === "BUTTON")[0].dispatch("click");
  await settle();
  const movePatch = requests.filter((request) => request.options.method === "PATCH").at(-1);
  assert.deepEqual(movePatch.body, { weekStart: "2026-09-21" });
  assert.equal(sandbox.topicsModule.state.topics.find((topic) => topic.id === "topic-a").weekStart, "2026-09-21");
}

// A topic without a script shows 待创作 and hands 去创作 off to the creation view.
{
  const { sandbox, requests, calls, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  const row = elements.get("topicsTableBody").children[0];
  const status = row.children[4].children[0];
  assert.equal(status.children[1].textContent, "待创作", "a script-less topic is not 待处理");
  assert.ok(status.children[0].classList.contains("is-pending-creation"), "待创作 uses its own dot");

  const primary = row.querySelector('[data-topic-create="topic-a"]');
  assert.ok(primary, "the row offers 去创作 instead of 写脚本");
  assert.equal(primary.textContent, "去创作");
  assert.equal(primary.classList.contains("am-primary-action"), true, "去创作 keeps the primary weight");

  const handedOff = [];
  sandbox.openNewScriptPanel = () => handedOff.push("panel");
  sandbox.prefillDraftTopic = (topicId) => handedOff.push(topicId);
  primary.dispatch("click");
  await settle();

  assert.equal(requests.some((request) => /\/script$/.test(request.url)), false, "去创作 does not create a script yet");
  assert.deepEqual(calls.moduleSwitch, ["create"], "去创作 switches to the 创作 module");
  assert.deepEqual(handedOff, ["panel", "topic-a"], "the creation view opens prefilled with the topic");

  // A linked topic keeps its old behavior: the button opens that script for editing.
  const linkedRow = elements.get("topicsTableBody").children[1];
  const linkedButton = linkedRow.querySelector('[data-topic-script="topic-b"]');
  assert.ok(linkedButton, "a linked topic keeps opening its script");
  assert.equal(linkedRow.children[4].children[0].children[1].textContent, "已发布", "a linked topic keeps its script status");
  assert.equal(linkedRow.querySelector('[data-topic-create="topic-b"]'), null, "a linked topic is not offered 去创作");

  linkedButton.dispatch("click");
  await settle();

  assert.ok(requests.some((request) => request.url === "/api/topics/topic-b/script"), "the linked button opens the script");
  assert.deepEqual(calls.accountSelect.at(-1), ["acc-1", "script-1"], "and selects that script for editing");
  assert.equal(calls.moduleSwitch.at(-1), "scripts");
}

// The script handoff clears the script filter and selects the linked script.
{
  const { sandbox, requests, calls, toasts } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  sandbox.topicsModule.actions.openTopicScript("topic-a");
  await settle();

  const link = requests.find((request) => /\/script$/.test(request.url));
  assert.equal(link.url, "/api/topics/topic-a/script");
  assert.equal(sandbox.topicsModule.state.topics.find((topic) => topic.id === "topic-a").scriptId, "script-1");
  assert.deepEqual(calls.moduleSwitch, ["scripts"], "the planner hands off to the script module");
  assert.deepEqual(calls.statusFilter, ["all"], "the script filter is cleared so the script stays visible");
  assert.deepEqual(calls.accountSelect, [["acc-1", "script-1"]]);
  assert.deepEqual(toasts.at(-1), { message: "已创建关联脚本", type: "success" });
}

// Editing a topic patches the fields and snaps the week field to a Monday.
{
  const { sandbox, requests, toasts, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  sandbox.topicsModule.actions.openTopicEditor("topic-a");
  const { dom } = sandbox.topicsModule;
  assert.equal(elements.get("topicEditModal").hidden, false);
  assert.equal(dom.editTitle.value, "让 Codex 整理每天的 AI 资讯");
  assert.equal(dom.editWeek.value, "2026-09-14");
  assert.match(elements.get("topicEditWeekHint").textContent, /09.14 — 09.20/);

  dom.editTitle.value = "改过的标题";
  dom.editWeek.value = "2026-09-22";
  sandbox.topicsModule.actions.saveTopicEditor();
  await settle();

  const patch = requests.find((request) => request.options.method === "PATCH");
  assert.equal(patch.body.title, "改过的标题");
  assert.equal(patch.body.weekStart, "2026-09-21", "a mid-week date snaps to that week's Monday");
  assert.equal(elements.get("topicEditModal").hidden, true);
  assert.equal(sandbox.topicsModule.state.topics.find((topic) => topic.id === "topic-a").weekStart, "2026-09-21");
  assert.equal(elements.get("topicsTableBody").children.length, 1, "the topic left the current week");
  assert.match(toasts.at(-1).message, /移动到其他周/);
}

// Deleting keeps the linked script and warns about it.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  sandbox.topicsModule.actions.openTopicDeleteModal("topic-b");
  assert.equal(elements.get("topicDeleteModal").hidden, false);
  assert.match(elements.get("topicDeleteModalDescription").textContent, /脚本会保留在脚本页/);
  sandbox.topicsModule.actions.confirmTopicDelete();
  await settle();

  const remove = requests.find((request) => request.options.method === "DELETE");
  assert.equal(remove.url, "/api/topics/topic-b");
  assert.equal(sandbox.topicsModule.state.topics.some((topic) => topic.id === "topic-b"), false);
  assert.equal(elements.get("topicDeleteModal").hidden, true);
}

// Account switches never leak topics or drafts between accounts.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();
  assert.equal(elements.get("topicsTableBody").children.length, 2);

  sandbox.topicsModule.dom.title.value = "acc-1 的草稿";
  sandbox.topicsModule.onAccountChange("acc-2");
  assert.equal(sandbox.topicsModule.state.topics.length, 0, "the previous account's topics are dropped immediately");
  await settle();
  assert.equal(requests.at(-1).url, "/api/accounts/acc-2/topics");
  assert.equal(sandbox.topicsModule.dom.title.value, "", "another account starts with its own empty draft");

  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();
  assert.equal(sandbox.topicsModule.dom.title.value, "acc-1 的草稿", "each account keeps its own draft");
}

// The loaded week is not refetched on every module visit, and the section carries no
// search box or status filter because that part of the scope was removed.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();
  const before = requests.length;

  sandbox.dispatch("workspace-module-change", { detail: { module: "scripts" } });
  sandbox.dispatch("workspace-module-change", { detail: { module: "topics" } });
  await settle();
  assert.equal(requests.length, before, "switching modules keeps the loaded data");

  const markup = fs.readFileSync(new URL("../static/index.html", import.meta.url), "utf8");
  const section = markup.slice(markup.indexOf('id="topicsContent"'), markup.indexOf('id="scriptSidebar"'));
  assert.ok(section.includes("topicsTableBody"), "the section renders the weekly list");
  assert.equal(section.includes("搜索选题"), false, "the weekly list has no search box");
  assert.equal(section.includes("状态：全部"), false, "the weekly list has no status filter");
  assert.equal(section.includes("topicStatusFilter"), false);
  assert.ok(elements.get("topicCategoryTabs").children.length === 5, "category tabs remain the only filter");
}

// 首页灵感、拆解视频和监控都能直接写入选题库，但都不在本模块里：它们只登记「过期」。
// 选题页正开着时当场补读一次；已经切走时把补读推给下一次进入，切页本身不多花请求。
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.topicsModule.onAccountChange("acc-1");
  await settle();

  const visibleBefore = requests.length;
  sandbox.topicsModule.invalidate();
  await settle();
  assert.equal(requests.length, visibleBefore + 1, "an open planner re-reads the week as soon as another page writes a topic");
  assert.equal(requests.at(-1).url, "/api/accounts/acc-1/topics");

  elements.get("topicsContent").hidden = true;
  const hiddenBefore = requests.length;
  sandbox.topicsModule.invalidate();
  await settle();
  assert.equal(requests.length, hiddenBefore, "a closed planner only records the staleness, it does not fetch");

  sandbox.dispatch("workspace-module-change", { detail: { module: "topics" } });
  await settle();
  assert.equal(requests.length, hiddenBefore + 1, "coming back to 选题 reads the week exactly once");
  assert.equal(requests.at(-1).url, "/api/accounts/acc-1/topics");

  sandbox.dispatch("workspace-module-change", { detail: { module: "scripts" } });
  sandbox.dispatch("workspace-module-change", { detail: { module: "topics" } });
  await settle();
  assert.equal(requests.length, hiddenBefore + 1, "the staleness flag clears after the catch-up read");
}

console.log("frontend weekly topic planning: ok");

// Advice prefill is a draft: cancellation preserves prior work and creates no topic.
{
  const {sandbox, requests}=createSandbox();
  const topics=sandbox.topicsModule;
  topics.onAccountChange('acc-1'); await settle();
  topics.dom.title.value='原来的草稿';
  const before=requests.length;
  topics.actions.beginAdviceDraft({id:'advice',topicTitle:'会议纪要',angle:'先看结果',references:[]},'acc-1');
  assert.equal(topics.dom.title.value,'会议纪要');
  assert.equal(topics.dom.category.value,'test');
  assert.equal(topics.dom.format.value,'video');
  assert.equal(topics.dom.publishDate.value,'');
  assert.equal(requests.length,before);
  topics.actions.cancelAdviceDraft();
  assert.equal(topics.dom.title.value,'原来的草稿');
  assert.equal(requests.length,before);
  topics.actions.beginAdviceDraft({id:'advice',topicTitle:'会议纪要',references:[]},'acc-1');
  topics.onAccountChange('acc-2');await settle();
  assert.equal(topics.state.adviceDraft,null);
  assert.equal(topics.dom.title.value,'');
}
