import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../static/home.js", import.meta.url), "utf8");
const NOW = new Date(2026, 8, 17, 10, 0, 0);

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
    this.value = "";
    this.textContent = "";
    this.parentElement = null;
    this.hidden = false;
    this.disabled = false;
    this.maxLength = 0;
    this.offsetWidth = 148;
    this.boundingRect = { left: 100, top: 180, right: 300, bottom: 200, width: 200, height: 20 };
  }

  get className() { return [...this.classList.values].join(" "); }
  set className(value) { this.classList.values = new Set(String(value).split(" ").filter(Boolean)); }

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

function attributeMatch(element, body) {
  const equalIndex = body.indexOf("=");
  const rawKey = equalIndex < 0 ? body : body.slice(0, equalIndex);
  const rawValue = equalIndex < 0 ? null : body.slice(equalIndex + 1).split(String.fromCharCode(34)).join("");
  const key = rawKey.trim();
  const attributeValue = key.indexOf("data-") === 0
    ? element.dataset[key.slice(5).replace(/-([a-z])/g, (_match, letter) => letter.toUpperCase())]
    : element.getAttribute(key);
  if (attributeValue === undefined || attributeValue === null) return false;
  return rawValue === null || String(attributeValue) === rawValue;
}

function matchesSelector(element, selector) {
  const trimmed = String(selector || "").trim();
  if (!trimmed) return false;
  const space = trimmed.indexOf(" ");
  if (space > 0) {
    const ancestor = trimmed.slice(0, space);
    const target = trimmed.slice(space + 1).trim();
    return element.closest(ancestor) !== null && matchesSelector(element, target);
  }
  if (trimmed.charAt(0) === ".") return element.classList.contains(trimmed.slice(1));
  if (trimmed.charAt(0) === "#") return element.id === trimmed.slice(1);
  if (trimmed.charAt(0) === "[") return attributeMatch(element, trimmed.slice(1, -1));
  return element.tagName === trimmed.toUpperCase();
}

function topicTask() {
  return {
    id: "topic:topic-a", kind: "topic", title: "我的 AI 工作流", date: "2026-09-16", status: "ready_to_publish",
    topicId: "topic-a", scriptId: "script-1", note: "", linkType: "", linkId: "", linkTitle: "", linkMissing: false,
    done: false, completedAt: "", overdueDays: 1,
    createdAt: "2026-09-15T01:00:00+00:00", updatedAt: "2026-09-15T01:00:00+00:00",
  };
}

function manualTask() {
  return {
    id: "task-1", kind: "manual", title: "补拍会议纪要的操作演示", date: "2026-09-17", note: "",
    linkType: "topic", linkId: "topic-a", linkTitle: "AI 会议纪要", linkMissing: false, done: false,
    completedAt: "", overdueDays: 0,
    createdAt: "2026-09-17T00:00:00+00:00", updatedAt: "2026-09-17T00:00:00+00:00",
  };
}

function ideaPending() {
  return {
    id: "idea-1", accountId: "acc-1", text: "试试用 AI 整理客户需求", source: "评论区",
    topicId: "", topicTitle: "", topicMissing: false, convertedAt: "",
    createdAt: "2026-09-17T01:12:00+00:00", updatedAt: "2026-09-17T01:12:00+00:00",
  };
}

function ideaConverted() {
  return {
    id: "idea-2", accountId: "acc-1", text: "做一期自动化前后的效率对比", source: "",
    topicId: "topic-b", topicTitle: "效率对比", topicMissing: false, convertedAt: "2026-09-16T06:00:00+00:00",
    createdAt: "2026-09-16T06:08:00+00:00", updatedAt: "2026-09-16T06:08:00+00:00",
  };
}

function overviewPayload() {
  return {
    accountId: "acc-1",
    date: "2026-09-17",
    weekStart: "2026-09-14",
    stats: {
      topicCount: 24,
      scriptCount: 18,
      statusCounts: { pending: 5, editing: 4, ready_to_publish: 3, published: 6 },
      pendingInspirationCount: 8,
    },
    todayTasks: { items: [topicTask(), manualTask()], count: 3, previewLimit: 5 },
    inspirations: { items: [ideaPending(), ideaConverted()], total: 4, pendingCount: 8 },
    linkOptions: {
      topics: [{ id: "topic-a", title: "AI 会议纪要" }],
      scripts: [{ id: "script-1", title: "我的 AI 工作流" }],
    },
    week: { weekStart: "2026-09-14", target: 5, published: 3, editing: 1, readyToPublish: 1, percent: 60 },
  };
}

function createSandbox({ failHome = false } = {}) {
  const elements = new Map();
  const document = {
    body: new FakeElement("body"),
    activeElement: null,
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
        const element = new FakeElement("div", id);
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
  for (const id of ["homeTaskModal", "homeTaskListModal", "homeInspirationModal", "homeConvertModal", "homeRescheduleModal"]) {
    document.getElementById(id).className = "prompt-modal";
  }
  for (const [key, inputId, value] of [
    ["link", "homeTaskLinkSelect", ""],
    ["category", "homeConvertCategorySelect", "daily"],
    ["format", "homeConvertFormatSelect", "video"],
  ]) {
    const field = new FakeElement("div");
    field.dataset.homePicker = key;
    const host = new FakeElement("div");
    host.className = "topics-select-control";
    field.append(host);
    const input = document.getElementById(inputId);
    input.type = "hidden";
    input.value = value;
    field.append(input);
    document.body.append(field);
    elements.set("picker-" + key, host);
  }
  // The workbench already shows the active account name in its switcher, and the
  // home page reads that label instead of an app-private list.
  document.getElementById("currentAccountName").textContent = "杰";

  const requests = [];
  const calls = { moduleSwitch: [], statusFilter: [] };
  const toasts = [];

  const sandbox = {
    console,
    document,
    Date: class extends Date {
      constructor(...args) {
        if (args.length === 0) super(NOW.getTime());
        else super(...args);
      }
      static now() { return NOW.getTime(); }
    },
    Map,
    Object,
    Number,
    String,
    Boolean,
    Array,
    JSON,
    Math,
    Promise,
    Error,
    isNaN,
    NumberIsFinite: Number.isFinite,
    setTimeout: () => 0,
    clearTimeout: () => {},
  };
  sandbox.window = sandbox;
  sandbox.innerWidth = 1440;
  sandbox.innerHeight = 900;
  sandbox.accounts = [{ id: "acc-1", name: "杰", platform: "both" }];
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
  sandbox.openNewScriptPanel = () => { calls.openedCreatePanel = (calls.openedCreatePanel || 0) + 1; };
  sandbox.topicsModule = {
    state: { loaded: true },
    refresh: async () => {},
    invalidate: () => { calls.topicInvalidations = (calls.topicInvalidations || 0) + 1; },
    actions: {
      openTopicScript: async (topicId) => { calls.openedTopic = topicId; },
      openTopicCreation: async (topicId) => { calls.openedTopicCreation = topicId; },
      selectWeek: (week) => { calls.selectedWeek = week; },
    },
  };
  sandbox.showToast = (message, type = "info") => { toasts.push({ message, type }); };
  sandbox.responseMessage = (error, fallback) => (error && error.detail && error.detail.message) || (error && error.message) || fallback;
  sandbox.readJson = async (response) => {
    const payload = await response.json();
    if (!response.ok) throw payload;
    return payload;
  };

  sandbox.fetch = async (url, options = {}) => {
    const request = { url: String(url), options, body: options.body ? JSON.parse(options.body) : null };
    requests.push(request);
    const method = options.method || "GET";
    if (method === "GET" && request.url.indexOf("/home/tasks?") > 0) {
      const page = Number(request.url.split("page=")[1].split("&")[0]);
      return {
        ok: true,
        status: 200,
        json: async () => ({
          items: page === 1 ? [topicTask(), manualTask()] : [topicTask()],
          total: 2, page, pageCount: 2, pageSize: 6, scope: "pending",
        }),
      };
    }
    if (method === "GET" && request.url.indexOf("/home?") > 0) {
      if (failHome) return { ok: false, status: 500, json: async () => ({ detail: { message: "首页读取失败" } }) };
      return { ok: true, status: 200, json: async () => overviewPayload() };
    }
    if (method === "POST" && request.url.indexOf("/inspirations") > 0 && request.url.indexOf("/topic") > 0) {
      return { ok: true, status: 200, json: async () => ({ created: true, topic: { id: "topic-new" }, inspiration: ideaPending() }) };
    }
    if (method === "DELETE") return { ok: true, status: 204, json: async () => ({}) };
    return { ok: true, status: 200, json: async () => request.body || {} };
  };

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "static/home.js" });
  return { sandbox, requests, calls, toasts, elements, document };
}

const settle = async () => {
  await new Promise((resolve) => setImmediate(resolve));
  await new Promise((resolve) => setImmediate(resolve));
};

// Date math and labels: Monday weeks, relative days, stamps, and action labels.
{
  const { sandbox } = createSandbox();
  const helpers = sandbox.homeModule.helpers;
  assert.equal(helpers.weekStartOf(new Date(2026, 8, 17)), "2026-09-14", "a Thursday maps to that week Monday");
  assert.equal(helpers.weekStartOf(new Date(2026, 8, 20)), "2026-09-14", "a Sunday still belongs to the preceding Monday");
  assert.equal(helpers.relativeDayLabel("2026-09-17"), "今天");
  assert.equal(helpers.relativeDayLabel("2026-09-16"), "昨天");
  assert.equal(helpers.relativeDayLabel("2026-09-14"), "9月14日");
  const stamp = new Date("2026-09-17T01:12:00+00:00");
  const expectedStamp = "今天 " + String(stamp.getHours()).padStart(2, "0") + ":" + String(stamp.getMinutes()).padStart(2, "0");
  assert.equal(helpers.formatStamp("2026-09-17T01:12:00+00:00"), expectedStamp);
  assert.equal(helpers.taskActionLabel({ kind: "topic", status: "pending_creation", scriptId: "" }), "去创作");
  assert.equal(helpers.taskActionLabel({ kind: "topic", status: "pending", scriptId: "script-1" }), "继续编写");
  assert.equal(helpers.taskActionLabel({ kind: "topic", status: "editing", scriptId: "script-1" }), "查看拍摄稿");
  assert.equal(helpers.taskActionLabel(topicTask()), "发布准备");
  assert.equal(helpers.taskActionLabel(manualTask()), "标记完成");
  assert.equal(helpers.taskActionLabel({ kind: "manual", done: true }), "重新打开");
  assert.equal(helpers.taskMetaText(topicTask()), "待发布 · 计划昨天发布");
  assert.equal(helpers.taskMetaText(manualTask()), "手动任务 · 今天完成 · 关联：AI 会议纪要");
  const page = helpers.paginate([1, 2, 3, 4, 5], 2, 2);
  assert.equal(page.pageCount, 3);
  assert.equal(page.page, 2);
  assert.deepEqual(page.items, [3, 4]);
}

// The account switch loads the overview, names the page after the account, and renders every panel.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();

  assert.equal(requests.length, 1);
  assert.equal(requests[0].url.indexOf("/api/accounts/acc-1/home?today=2026-09-17&weekStart=2026-09-14"), 0);
  assert.equal(elements.get("homeTitle").textContent, "工作概况");
  assert.equal(elements.get("homeDate").textContent, "9月17日 · 星期四");

  const stats = elements.get("homeStatsList").children;
  assert.equal(stats.length, 5, "选题和四种内容状态");
  assert.deepEqual(stats.map((node) => node.children[0].textContent), ["选题", "待处理", "待拍摄", "待发布", "已发布"]);
  assert.deepEqual(stats.map((node) => node.children[1].textContent), ["24", "5", "4", "3", "6"]);

  const rows = elements.get("homeTaskList").children;
  assert.equal(rows.length, 2);
  assert.equal(rows[0].children[0].children[0].textContent, "我的 AI 工作流");
  assert.equal(rows[0].children[0].children[1].textContent, "待发布 · 计划昨天发布");
  assert.equal(rows[0].children[0].children[1].children[0].textContent, "逾期 1 天", "the overdue tag only follows the metadata line");
  assert.equal(rows[0].children[1].children[0].textContent, "发布准备 →");
  assert.equal(rows[1].children[1].children[0].textContent, "标记完成 →");
  assert.equal(elements.get("homeTaskCount").textContent, "3 项待办");
  assert.equal(elements.get("homeTaskEmpty").hidden, true);

  assert.equal(elements.get("homeWeekProgress").textContent, "3 / 5");
  assert.equal(elements.get("homeWeekPercent").textContent, "60%");
  assert.equal(elements.get("homeWeekBar").style.width, "60%");
  assert.deepEqual(elements.get("homeWeekMeta").children.map((node) => node.children[0].textContent), ["待拍摄", "待发布"]);

  const ideas = elements.get("homeInspirationList").children;
  assert.equal(ideas.length, 2);
  assert.equal(ideas[0].children[0].children[0].textContent, "试试用 AI 整理客户需求");
  assert.equal(ideas[0].children[1].children[0].textContent, "转为选题");
  assert.equal(ideas[1].children[1].children[0].textContent, "已转入选题");
}

// Without a target the week reports 未设目标 instead of a percentage.
{
  const { sandbox, elements } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();
  sandbox.homeModule.state.week = { weekStart: "2026-09-14", target: 0, published: 0, editing: 0, readyToPublish: 0, percent: null };
  sandbox.homeModule.render();
  assert.equal(elements.get("homeWeekProgress").textContent, "0 / 0");
  assert.equal(elements.get("homeWeekPercent").textContent, "未设目标");
  assert.equal(elements.get("homeWeekBar").style.width, "0%");
}

// Statistics and the task menu hand off to the other modules instead of duplicating them.
{
  const { sandbox, elements, calls } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();

  sandbox.homeModule.actions.handleStatClick("topicCount");
  assert.deepEqual(calls.moduleSwitch, ["topics"]);
  sandbox.homeModule.actions.handleStatClick("status:editing");
  assert.deepEqual(calls.moduleSwitch, ["topics", "scripts"]);
  assert.deepEqual(calls.statusFilter, ["editing"]);
  sandbox.homeModule.actions.handleStatClick("scriptCount");
  assert.deepEqual(calls.statusFilter, ["editing", "all"]);
  sandbox.homeModule.actions.handleStatClick("pendingInspirationCount");
  assert.equal(elements.get("homeInspirationModal").hidden, false);

  const topicRow = elements.get("homeTaskList").children[0];
  topicRow.children[1].children[1].dispatch("click");
  const menu = elements.get("homeTaskRowMenu");
  assert.equal(menu.hidden, false);
  assert.deepEqual(menu.children.map((node) => node.textContent), ["发布准备", "修改日期", "查看选题"]);
  topicRow.children[1].children[1].dispatch("click");
  assert.equal(menu.hidden, true, "the same trigger closes the menu again");

  const manualRow = elements.get("homeTaskList").children[1];
  manualRow.children[1].children[1].dispatch("click");
  assert.deepEqual(menu.children.map((node) => node.textContent), ["标记完成", "编辑", "修改日期", "删除"]);
  assert.equal(menu.children[3].classList.contains("is-danger"), true);

  sandbox.homeModule.actions.openTopicsWeek();
  assert.equal(calls.selectedWeek, "2026-09-14");
}

// Completing, rescheduling, and deleting write through the workspace API and then reload.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();
  const manual = sandbox.homeModule.state.tasks[1];

  await sandbox.homeModule.actions.toggleTask(manual);
  let patches = requests.filter((request) => request.options.method === "PATCH");
  assert.equal(patches[patches.length - 1].url, "/api/manual-tasks/task-1");
  assert.deepEqual(patches[patches.length - 1].body, { done: true });
  assert.equal(requests.filter((request) => request.url.indexOf("/home?") > 0).length, 2, "every write reloads the overview");

  sandbox.homeModule.actions.openReschedule(sandbox.homeModule.state.tasks[0]);
  assert.equal(elements.get("homeRescheduleModal").hidden, false);
  assert.equal(elements.get("homeRescheduleDateInput").value, "2026-09-16");
  elements.get("homeRescheduleDateInput").value = "2026-09-20";
  await sandbox.homeModule.actions.saveReschedule();
  patches = requests.filter((request) => request.options.method === "PATCH");
  assert.equal(patches[patches.length - 1].url, "/api/topics/topic-a");
  assert.deepEqual(patches[patches.length - 1].body, { publishDate: "2026-09-20" });
  assert.equal(elements.get("homeRescheduleModal").hidden, true);

  await sandbox.homeModule.actions.deleteTask(manual);
  const removed = requests.filter((request) => request.options.method === "DELETE").pop();
  assert.equal(removed.url, "/api/manual-tasks/task-1");
}

// The task editor creates and updates manual tasks, and keeps the link picker in sync.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();

  sandbox.homeModule.actions.openTaskEditor(null);
  assert.equal(elements.get("homeTaskModalTitle").textContent, "添加任务");
  assert.equal(elements.get("homeTaskDateInput").value, "2026-09-17");
  assert.equal(elements.get("homeTaskDeleteButton").hidden, true);
  elements.get("homeTaskTitleInput").value = "  整理素材  ";
  elements.get("homeTaskNoteInput").value = " 备注 ";
  sandbox.homeModule.pickers.link.select("topic:topic-a", { silent: true });
  await sandbox.homeModule.actions.saveTask();
  const created = requests.filter((request) => request.options.method === "POST").pop();
  assert.equal(created.url, "/api/accounts/acc-1/manual-tasks");
  assert.deepEqual(created.body, {
    title: "整理素材", date: "2026-09-17", note: "备注", linkType: "topic", linkId: "topic-a",
  });
  assert.equal(elements.get("homeTaskModal").hidden, true);

  sandbox.homeModule.actions.openTaskEditor(sandbox.homeModule.state.tasks[1]);
  assert.equal(elements.get("homeTaskModalTitle").textContent, "编辑任务");
  assert.equal(elements.get("homeTaskTitleInput").value, "补拍会议纪要的操作演示");
  assert.equal(elements.get("homeTaskLinkSelect").value, "topic:topic-a");
  assert.equal(elements.get("homeTaskDeleteButton").hidden, false);
  elements.get("homeTaskTitleInput").value = "";
  await sandbox.homeModule.actions.saveTask();
  assert.equal(elements.get("homeTaskModalError").hidden, false);
  assert.equal(elements.get("homeTaskModalError").textContent, "任务内容不能为空。");
}

// Saving an idea never calls a model, and converting opens a prefilled topic form.
{
  const { sandbox, requests, elements, toasts, calls } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();

  elements.get("homeInspirationInput").value = "记一下新的想法";
  elements.get("homeInspirationSourceInput").value = "评论";
  await sandbox.homeModule.actions.saveInspiration();
  const saved = requests.filter((request) => request.options.method === "POST").pop();
  assert.equal(saved.url, "/api/accounts/acc-1/inspirations");
  assert.deepEqual(saved.body, { text: "记一下新的想法", source: "评论" });
  assert.equal(elements.get("homeInspirationInput").value, "");
  assert.equal(elements.get("homeInspirationSourceInput").value, "");

  sandbox.homeModule.actions.openConvertModal(sandbox.homeModule.state.inspirations[0]);
  assert.equal(elements.get("homeConvertModal").hidden, false);
  assert.equal(elements.get("homeConvertTitleInput").value, "试试用 AI 整理客户需求");
  assert.equal(elements.get("homeConvertOutlineInput").value, "试试用 AI 整理客户需求");
  assert.equal(elements.get("homeConvertCategorySelect").value, "daily");
  assert.equal(elements.get("homeConvertFormatSelect").value, "video");
  assert.equal(elements.get("homeConvertWeekInput").value, "2026-09-14");

  await sandbox.homeModule.actions.confirmConvert();
  const converted = requests.filter((request) => request.options.method === "POST").pop();
  assert.equal(converted.url, "/api/inspirations/idea-1/topic");
  assert.equal(converted.body.title, "试试用 AI 整理客户需求");
  assert.equal(converted.body.category, "daily");
  assert.equal(converted.body.weekStart, "2026-09-14");
  assert.equal(converted.body.publishDate, "");
  assert.equal(elements.get("homeConvertModal").hidden, true);
  assert.equal(calls.topicInvalidations, 1, "writing a topic tells 选题 to catch up on its next visit");
  assert.equal(toasts[toasts.length - 1].message, "已加入选题库");
}

// A topic task without a script says 去创作 and opens the creation view, not the script.
{
  const { sandbox, elements, calls } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();

  sandbox.homeModule.state.tasks = [{ ...topicTask(), status: "pending_creation", scriptId: "" }];
  sandbox.homeModule.state.taskCount = 1;
  sandbox.homeModule.render();

  const row = elements.get("homeTaskList").children[0];
  const action = row.children[1].children[0];
  assert.equal(action.textContent, "去创作 →", "an unstarted topic offers 去创作");
  assert.equal(row.children[0].children[1].textContent, "待创作 · 计划昨天发布", "the meta line names 待创作");

  action.dispatch("click");
  await settle();

  assert.equal(calls.openedTopicCreation, "topic-a", "首页 hands the topic to the creation view");
  assert.equal(calls.openedTopic, undefined, "去创作 never opens the script-page entry");
  assert.deepEqual(calls.moduleSwitch, [], "the topics module owns the module switch");
}

// 新建脚本 reuses the workspace create flow instead of duplicating it.
{
  const { sandbox, elements, calls } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();

  const button = elements.get("homeNewScriptButton");
  button.dispatch("click");
  assert.deepEqual(calls.moduleSwitch, ["create"], "the create panel lives in the 创作 module");
  assert.equal(calls.openedCreatePanel, 1);
}

// The 全部任务 dialog keeps its own scope and page state.
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();

  sandbox.homeModule.actions.openTaskListModal();
  await settle();
  assert.equal(requests[requests.length - 1].url, "/api/accounts/acc-1/home/tasks?scope=pending&page=1&pageSize=6&today=2026-09-17");
  assert.equal(elements.get("homeTaskModalList").children.length, 2);
  assert.equal(elements.get("homeTaskPageLabel").textContent, "第 1 / 2 页");
  assert.equal(elements.get("homeTaskPrevButton").disabled, true);
  assert.equal(elements.get("homeTaskNextButton").disabled, false);

  elements.get("homeTaskNextButton").dispatch("click");
  await settle();
  assert.equal(requests[requests.length - 1].url.indexOf("page=2") > 0, true);
  assert.equal(elements.get("homeTaskPageLabel").textContent, "第 2 / 2 页");
  assert.equal(elements.get("homeTaskNextButton").disabled, true);
}

// Entering the module refreshes the overview; leaving it does not fetch anything.
{
  const { sandbox, requests } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();
  const before = requests.length;
  sandbox.dispatch("workspace-module-change", { detail: { module: "today" } });
  await settle();
  assert.equal(requests.length, before + 1);
  const after = requests.length;
  sandbox.dispatch("workspace-module-change", { detail: { module: "topics" } });
  await settle();
  assert.equal(requests.length, after, "leaving the home page does not fetch");
}

// A failed load reports the failure instead of showing zeros.
{
  const { sandbox, elements, toasts } = createSandbox({ failHome: true });
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();
  assert.equal(elements.get("homeStatsMessage").hidden, false);
  assert.equal(elements.get("homeStatsMessage").textContent, "首页读取失败");
  assert.deepEqual(elements.get("homeStatsList").children.map((node) => node.children[1].textContent), ["—", "—", "—", "—", "—"]);
  assert.equal(toasts[toasts.length - 1].type, "error");
}

// Switching accounts clears the previous account data before the next load resolves.
{
  const { sandbox, elements } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();
  assert.equal(elements.get("homeStatsList").children.length, 5);
  sandbox.homeModule.onAccountChange("acc-2");
  assert.equal(sandbox.homeModule.state.stats, null, "the previous account totals are dropped immediately");
  assert.deepEqual(elements.get("homeStatsList").children.map((node) => node.children[1].textContent), ["—", "—", "—", "—", "—"]);
}

console.log("frontend home dashboard: ok");

// The dashboard filters and pages due tasks without losing overdue items beyond page one.
{
  const { sandbox, elements } = createSandbox();
  sandbox.homeModule.onAccountChange("acc-1");
  await settle();
  sandbox.homeModule.state.tasks = Array.from({ length: 7 }, (_, i) => ({ ...manualTask(), id: "page-" + i, overdueDays: i >= 4 ? 2 : 0 }));
  sandbox.homeModule.state.taskCount = 7;
  sandbox.homeModule.render();
  assert.equal(elements.get("homeTaskList").children.length, 4);
  elements.get("homeDueNext").dispatch("click");
  assert.equal(elements.get("homeTaskList").children.length, 3);
  elements.get("homeDueOverdue").dispatch("click");
  assert.equal(elements.get("homeTaskList").children.length, 3);
  assert.equal(elements.get("homeDuePage").textContent, "共 3 项 · 1 / 1");
  sandbox.homeModule.onAccountChange("acc-2");
  assert.equal(elements.get("homeTaskList").children.length, 0);
  assert.equal(elements.get("homeFocusTitle").textContent, "正在整理今日工作…");
}
