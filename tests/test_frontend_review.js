import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../static/review.js", import.meta.url), "utf8");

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
    this.checked = false;
    this.maxLength = 0;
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
  remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter((child) => child !== this); }
  scrollIntoView() {}

  closest(selector) {
    let node = this;
    while (node) {
      if (matches(node, selector)) return node;
      node = node.parentElement;
    }
    return null;
  }

  contains(node) { return node === this || this.children.some((child) => child.contains?.(node)); }

  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }

  append(...nodes) {
    for (const node of nodes) {
      if (node === undefined || node === null) continue;
      if (typeof node === "string") {
        this.textContent += node;
        continue;
      }
      node.parentElement = this;
      this.children.push(node);
      if (node.textContent) this.textContent += node.textContent;
    }
  }

  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  querySelectorAll(selector) {
    const found = [];
    const walk = (node) => {
      for (const child of node.children) {
        if (matches(child, selector)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
}

function matches(element, selector) {
  const trimmed = String(selector || "").trim();
  if (!trimmed) return false;
  if (trimmed.startsWith(".")) return element.classList.contains(trimmed.slice(1));
  if (trimmed.startsWith("#")) return element.id === trimmed.slice(1);
  // 无值属性（[data-x]）和有值属性（[data-x="v"]）都要支持，和浏览器一致。
  const dataMatch = /^\[data-([a-z-]+)(?:="?([^\]"]*)"?)?\]$/.exec(trimmed);
  if (dataMatch) {
    const key = dataMatch[1].replace(/-([a-z])/g, (_, letter) => letter.toUpperCase());
    if (!(key in element.dataset)) return false;
    return dataMatch[2] === undefined || dataMatch[2] === "" || String(element.dataset[key]) === dataMatch[2];
  }
  return element.tagName === trimmed.toUpperCase();
}

function allText(node) {
  return [node.textContent, ...node.children.map(allText)].join(" ");
}

function findAll(node, predicate) {
  const found = [];
  const walk = (current) => {
    for (const child of current.children) {
      if (predicate(child)) found.push(child);
      walk(child);
    }
  };
  walk(node);
  return found;
}

const IDS = [
  "reviewContent", "reviewSubtitle", "reviewSyncState", "reviewSyncButton", "reviewConfigButton", "reviewNotice",
  "reviewSummaryList", "reviewSummaryHint", "reviewFilters", "reviewSearchInput",
  "reviewWorkList", "reviewEmptyState", "reviewListMessage", "reviewDetail", "reviewConfigModal",
  "reviewEnabledInput", "reviewModeInput", "reviewIntervalInput", "reviewDailyTimeInput", "reviewScopeInput",
  "reviewConfigHint", "reviewConfigMessage", "reviewConfigCancelButton", "reviewConfigSaveButton",
  "reviewTrendPanel", "reviewTrendSubtitle", "reviewTrendScope", "reviewTrendRange", "reviewTrendSummary",
  "reviewTrendChart", "reviewTrendFootNote", "reviewTrendHint", "reviewTrendDetail", "reviewTrendMessage",
  "reviewFactorPanel", "reviewFactorSubtitle", "reviewFactorPendingButton", "reviewFactorMetric",
  "reviewFactorTabs", "reviewFactorRange", "reviewFactorMetricCaption", "reviewFactorBars",
  "reviewFactorCoverage", "reviewFactorExclusions", "reviewFactorHead", "reviewFactorInsightText", "reviewFactorInsightNote",
  "reviewFactorWorks", "reviewFactorMessage", "reviewFactorModal",
  "reviewFactorMetricInput", "reviewFactorWorkInput", "reviewFactorTopicInput", "reviewFactorHookInput",
  "reviewFactorStructureInput",
  "reviewFactorSource",
  "reviewFactorAttributes", "reviewFactorModalHint", "reviewFactorModalMessage", "reviewFactorAiButton",
  "reviewFactorCancelButton", "reviewFactorSaveButton",
];

function work(overrides) {
  return {
    id: "work-1",
    accountId: "acc-1",
    platform: "douyin",
    title: "装完这 4 个 Skill",
    coverUrl: "",
    coverSrc: "",
    publishedText: "2026年09月17日 18:30",
    publishedAtIso: "2026-09-17T10:30:00+00:00",
    durationText: "00:26",
    durationSeconds: 26,
    visibility: "public",
    kind: "video",
    pinned: false,
    scriptId: "",
    note: "",
    reviewedAt: "",
    metrics: { views: 518, likes: 2, comments: 0, shares: 0, saves: 7, completionRate: 24.8, bounceRate2s: null, fansGained: 5 },
    hasData: true,
    collectedAt: "2026-09-18T02:00:00+00:00",
    snapshotCount: 2,
    updatedAt: "2026-09-18T02:00:00+00:00",
    ...overrides,
  };
}

function trendPayload() {
  return {
    days: 7,
    scope: "account",
    rangeOptions: [7, 30, 90],
    scopeOptions: [
      { key: "account", label: "账号整体" },
      { key: "tracked", label: "已跟踪作品" },
    ],
    points: [
      { date: "2026-09-12", views: null, fans: null, status: "missing", trackedWorks: 0 },
      { date: "2026-09-13", views: 120, fans: 4, status: "ok", trackedWorks: 1 },
      { date: "2026-09-14", views: 80, fans: 2, status: "ok", trackedWorks: 1 },
      { date: "2026-09-15", views: null, fans: null, status: "missing", trackedWorks: 0 },
      { date: "2026-09-16", views: 189, fans: 2, status: "ok", trackedWorks: 2 },
      { date: "2026-09-17", views: 50, fans: 1, status: "ok", trackedWorks: 2 },
      { date: "2026-09-18", views: 12, fans: 0, status: "pending", trackedWorks: 2 },
    ],
    summary: { views: 439, fans: 9, avgFansPerDay: 2.3, coveredDays: 4, windowDays: 7, latestDate: "2026-09-17" },
    coverage: { accountFirstDay: "2026-08-19", accountLastDay: "2026-09-17", trackedWorks: 2 },
    timezone: "Asia/Shanghai",
    updatedAt: "2026-09-18T04:00:00+00:00",
  };
}

function dayContributionPayload() {
  return {
    date: "2026-09-16",
    account: { views: 189, fans: 2, sources: ["account-works", "account-fans"] },
    works: [
      { workId: "work-1", title: "装完这 4 个 Skill", kind: "video", publishedText: "09.17 18:30", views: 150, fans: 2 },
      { workId: "work-2", title: "老作品", kind: "video", publishedText: "09.10 09:00", views: 20, fans: 0 },
      { workId: "zero", title: "全零作品", views: 0, fans: 0 },
      { workId: "missing", title: "无数据作品", views: null, fans: null },
      { workId: "fans-only", title: "仅有吸粉作品", views: 0, fans: 1 },
    ],
    workCount: 2,
    trackedViews: 170,
    trackedFans: 2,
    note: "账号当天播放 189，已采集作品合计 170；差额来自未采集逐日明细的作品。",
  };
}

function factorDetailPayload() {
  return {
    workId: "work-1",
    accountId: "acc-1",
    confirmed: false,
    factors: {},
    daily: { ok: true, startDate: "2026-09-17", endDate: "2026-09-23", views: 518, fans: 5, days: 3 },
    catalog: {
      topic: [{ id: "highlight", name: "重点" }, { id: "test", name: "测试" }],
      hook: [{ id: "hook-result-first", name: "先给答案" }, { id: "hook-quantified", name: "量化冲击" }],
      structure: [{ id: "structure-video-problem", name: "痛点解决型" }],
    },
    candidates: { source: "script", origin: "direct", topic: "测试", hook: "结果前置", structure: "痛点解决型", scriptTitle: "来源脚本" },
    hasScriptContent: false,
    work: { id: "work-1", title: "装完这 4 个 Skill", publishedText: "2026年09月17日 18:30", kind: "video", platform: "douyin", scriptId: "" },
  };
}

function factorsPayload(overrides) {
  return {
    dimension: "hook",
    dimensions: [
      { key: "topic", label: "选题分类" },
      { key: "hook", label: "钩子" },
      { key: "structure", label: "结构" },
      { key: "time", label: "时段" },
      { key: "format", label: "形态" },
      { key: "platform", label: "平台" },
      { key: "origin", label: "创作来源" },
    ],
    metric: "median",
    metricLabel: "播放量中位数",
    metricOptions: [
      { key: "median", label: "播放量中位数" },
      { key: "mean", label: "平均播放量" },
      { key: "fans", label: "平均吸粉量" },
      { key: "conversion", label: "每千次播放吸粉数" },
    ],
    rangeDays: 30,
    rangeOptions: [30, 90],
    windowDays: 7,
    groups: [
      {
        name: "结果前置",
        sampleCount: 6,
        smallSample: false,
        value: 28640,
        works: [
          { workId: "work-1", title: "装完这 4 个 Skill", views: 28640, fans: 186, confirmed: true, origin: "direct", publishedText: "09.17 18:30" },
        ],
      },
      { name: "具体数字", sampleCount: 3, smallSample: true, value: 12900, works: [] },
    ],
    coverage: { total: 12, eligible: 9, outOfRange: 2, pendingFactors: 3, smallSampleLimit: 5, excluded: [{ reason: "缺 7 天窗口", count: 1 }] },
    automatic: false,
    ...overrides,
  };
}

function overviewPayload() {
  return {
    accountId: "acc-1",
    platform: "douyin",
    config: {
      enabled: false, mode: "interval", intervalMinutes: 60, dailyTime: "12:30", scope: "recent30",
      status: "idle", running: false, nextRunAt: "", lastAttemptAt: "", lastSuccessAt: "", message: "",
      workCount: 2, pendingReviewCount: 1,
    },
    options: {
      intervalMinutes: [30, 60], scopes: [{ key: "recent30" }, { key: "recent90" }, { key: "all" }],
      defaultIntervalMinutes: 60, defaultDailyTime: "12:30", defaultScope: "recent30", noteLimit: 4000,
      platformUpdateNote: "抖音作品数据每日 10 点更新前一日数据。",
      collectionNote: "采集使用该账号在「脚本 → 发布」里的专用浏览器。",
      trendScopeNote: "账号口径来自数据中心日报表。",
      factorNote: "内容因子以最终发布内容为准。",
      factorCatalogNote: "分类沿用账号现有的选题分类与写作素材库。",
    },
    works: [
      work({ id: "work-1" }),
      work({
        id: "work-2",
        title: "老作品",
        reviewedAt: "",
        metrics: { views: null, likes: null, comments: null, shares: null, saves: null, completionRate: null, bounceRate2s: null, fansGained: null },
        hasData: false,
      }),
    ],
    summary: {
      workCount: 2, worksWithData: 1, worksPendingReview: 2, countedWorks: 1,
      metricTotals: { views: 518, saves: 7, fansGained: 5 },
    },
    trend: trendPayload(),
    factors: factorsPayload(),
    factorCatalog: {
      topic: [{ id: "highlight", name: "重点" }, { id: "test", name: "测试" }],
      hook: [{ id: "hook-result-first", name: "先给答案" }, { id: "hook-quantified", name: "量化冲击" }],
      structure: [{ id: "structure-video-problem", name: "痛点解决型" }],
    },
    pendingFactorWorks: [
      { workId: "work-1", title: "装完这 4 个 Skill", scriptId: "", publishedText: "09.17 18:30", kind: "video" },
    ],
    daily: { accountDays: ["2026-09-16", "2026-09-17"], accountFirstDay: "2026-09-16", accountLastDay: "2026-09-17", workCount: 1, works: {}, reports: [], updatedAt: "2026-09-18T04:00:00+00:00" },
    linkOptions: { scripts: [{ id: "script-1", title: "来源脚本" }] },
  };
}

function createHarness({ payload, detail, suggest, login = { status: "logged_in" } }) {
  const elements = new Map(IDS.map((id) => [id, new FakeElement("div", id)]));
  const rows = new Map();
  const pickerKeys = { reviewModeInput: "mode", reviewIntervalInput: "interval", reviewScopeInput: "scope" };
  for (const id of ["reviewEnabledInput", "reviewModeInput", "reviewIntervalInput", "reviewDailyTimeInput", "reviewScopeInput"]) {
    const row = new FakeElement("label");
    row.className = "review-config-row";
    if (pickerKeys[id]) row.dataset.reviewPicker = pickerKeys[id];
    const host = new FakeElement("div");
    host.className = "topics-select-control";
    row.append(host, elements.get(id));
    rows.set(id, row);
    elements.get("reviewConfigModal").append(row);
  }
  // 复盘 V2 的自定义下拉：指标、作品、选题分类、钩子、结构。
  const factorPickers = {
    reviewFactorMetricInput: ["factorMetric", "reviewFactorPanel", "review-factor-metric-picker"],
    reviewFactorWorkInput: ["factorWork", "reviewFactorModal", "review-config-row"],
    reviewFactorTopicInput: ["factorTopic", "reviewFactorModal", "review-factor-field"],
    reviewFactorHookInput: ["factorHook", "reviewFactorModal", "review-factor-field"],
    reviewFactorStructureInput: ["factorStructure", "reviewFactorModal", "review-factor-field"],
  };
  for (const [id, [key, parentId, className]] of Object.entries(factorPickers)) {
    const row = new FakeElement("div");
    row.className = className;
    row.dataset.reviewPicker = key;
    const host = new FakeElement("div");
    host.className = "topics-select-control";
    row.append(host, elements.get(id));
    rows.set(id, row);
    elements.get(parentId).append(row);
  }
  elements.get("reviewConfigModal").hidden = true;
  elements.get("reviewFactorModal").hidden = true;

  const document = {
    body: new FakeElement("body"),
    listeners: new Map(),
    addEventListener(type, listener) {
      const listeners = this.listeners.get(type) || [];
      listeners.push(listener);
      this.listeners.set(type, listeners);
    },
    getElementById(id) { return elements.get(id) || null; },
    createElement(tag) { return new FakeElement(tag); },
    createElementNS(_ns, tag) { return new FakeElement(tag); },
    createDocumentFragment() { return new FakeElement("fragment"); },
    querySelector(selector) {
      const parts = String(selector || "").split(" ").filter(Boolean);
      const pool = [...elements.values(), ...rows.values()];
      if (parts.length > 1) {
        for (const container of pool.filter((node) => matches(node, parts[0]))) {
          const found = container.querySelector(parts.slice(1).join(" "));
          if (found) return found;
        }
        return null;
      }
      return pool.find((node) => matches(node, selector)) || null;
    },
    querySelectorAll() { return []; },
  };

  const requests = [];
  const toasts = [];
  const fetchStub = (url, options = {}) => {
    requests.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    let body = null;
    if (url.includes("/publish-status?")) return Promise.resolve(typeof login === "function" ? login() : login).then(body => ({ status: 200, ok: true, json: async () => body }));
    if (/\/review\/trend\/day/.test(url)) body = dayContributionPayload();
    else if (/\/review\/trend/.test(url)) body = { ...trendPayload(), days: Number(/days=(\d+)/.exec(url)?.[1] || 7), scope: /scope=([a-z]+)/.exec(url)?.[1] || "account" };
    else if (/\/review\/factors\?/.test(url)) body = { ...factorsPayload(), dimension: /dimension=([a-z]+)/.exec(url)?.[1] || "hook", metric: /metric=([a-z]+)/.exec(url)?.[1] || "median" };
    else if (/\/review\/works\/[^/]+\/factors$/.test(url)) body = factorDetailPayload();
    else if (/\/review\/works\/[^/]+\/factors\/suggest$/.test(url)) body = suggest || { workId: "work-1", mode: "script", suggestions: { hook: "先给答案" }, origin: "direct", candidateSource: "script" };
    else if (/\/review\/works\/[^/]+\/note$/.test(url)) body = { ...work({ id: "work-1" }), note: "已保存的复盘", reviewedAt: "2026-09-18T03:00:00+00:00" };
    else if (/\/review\/works\/[^/]+$/.test(url)) body = detail;
    else if (url.endsWith("/review")) body = payload;
    else body = { ok: true };
    return Promise.resolve({ status: 200, ok: true, json: () => Promise.resolve(body) });
  };

  const sandbox = {
    console, Map, Set, Object, Number, String, Array, JSON, Math, Date, Promise,
    document,
    // 轮询用的定时器在这里只记录，不真的排队，测试结束进程才能退出。
    setTimeout: () => 0,
    clearTimeout: () => {},
    fetch: fetchStub,
    confirm: () => true,
    readJson: async (response) => response.json(),
    responseMessage: (error, fallback) => (error && error.detail && error.detail.message) || fallback,
    showToast: (message, type) => toasts.push({ message, type }),
    CustomEvent: class { constructor(type, options = {}) { this.type = type; this.detail = options.detail; } },
    localStorage: { getItem: () => null, setItem: () => {} },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  const listeners = new Map();
  sandbox.addEventListener = (name, fn) => { listeners.set(name, [...(listeners.get(name) || []), fn]); };
  sandbox.emit = (name, event) => (listeners.get(name) || []).forEach(fn => fn(event));
  sandbox.dispatchEvent = () => {};
  sandbox.selectWorkspaceModule = () => {};

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "static/review.js" });
  return { sandbox, elements, requests, toasts };
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

// 首屏：作品列表、汇总口径与采集状态，缺失指标显示「—」而不是 0。
{
  const { sandbox, elements } = createHarness({ payload: overviewPayload() });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  const workRows = findAll(elements.get("reviewWorkList"), (node) => node.classList.contains("review-work"));
  assert.equal(workRows.length, 2, "每条作品渲染一行");
  const secondRow = workRows[1];
  const secondMetrics = findAll(secondRow, (node) => node.classList.contains("review-work-metric"));
  assert.deepEqual(secondMetrics.map((node) => node.textContent), ["—", "—", "—"], "平台没有数值时显示 —");
  assert.equal(secondMetrics[0].classList.contains("is-empty"), true);

  const firstRow = workRows[0];
  const firstMetrics = findAll(firstRow, (node) => node.classList.contains("review-work-metric"));
  assert.deepEqual(firstMetrics.map((node) => node.textContent), ["518", "24.8%", "5"]);

  const summary = allText(elements.get("reviewSummaryList"));
  assert.ok(summary.includes("518"), "累计播放量来自真实快照");
  assert.ok(summary.includes("2"), "作品数按采集结果统计");
  assert.ok(allText(elements.get("reviewSummaryHint")).includes("不是这段时间的新增量"));
  assert.ok(allText(elements.get("reviewSyncState")).includes("自动采集关闭"));
  assert.equal(elements.get("reviewSyncButton").disabled, false);
}

// 列表行标题最多 40 个字，超出补省略号；完整标题仍留在右侧详情。
{
  const longTitle = "播放破万脚本不是磨出来的，是AI工作流改出来的 之前我写脚本总是一句一句死磕费时费力还不一定爆";
  assert.ok([...longTitle].length > 40, "fixture 标题要长于上限");
  const { sandbox, elements } = createHarness({
    payload: { ...overviewPayload(), works: [work({ id: "work-1", title: longTitle })] },
  });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  const titleNode = findAll(elements.get("reviewWorkList"), (node) => node.classList.contains("review-work-title"))[0];
  const shown = [...titleNode.textContent];
  assert.equal(shown.length, 41, "40 个字再加一个省略号");
  assert.equal(shown.slice(0, 40).join(""), [...longTitle].slice(0, 40).join(""), "保留标题前 40 个字");
  assert.equal(shown[40], "…", "超出部分用省略号收尾");

  // 正好 40 个字不截断，也不补省略号。
  const exact = "标".repeat(40);
  const exactHarness = createHarness({
    payload: { ...overviewPayload(), works: [work({ id: "work-1", title: exact })] },
  });
  exactHarness.sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  const exactNode = findAll(exactHarness.elements.get("reviewWorkList"), (node) => node.classList.contains("review-work-title"))[0];
  assert.equal(exactNode.textContent, exact, "正好 40 个字原样显示");

  // 标题缺省时的兜底文案不受影响。
  const blankHarness = createHarness({
    payload: { ...overviewPayload(), works: [work({ id: "work-1", title: "" })] },
  });
  blankHarness.sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  const blankNode = findAll(blankHarness.elements.get("reviewWorkList"), (node) => node.classList.contains("review-work-title"))[0];
  assert.equal(blankNode.textContent, "未命名作品");
}

// 选中的作品会拉取详情；笔记保存走 PUT，并带上「已复盘」标记。
{
  const detail = {
    ...work({ id: "work-1", note: "上一条的复盘" }),
    snapshots: [
      { collectedAt: "2026-09-18T00:00:00+00:00", metrics: { views: 100 } },
      { collectedAt: "2026-09-18T02:00:00+00:00", metrics: { views: 518 } },
    ],
  };
  const { sandbox, elements, requests, toasts } = createHarness({ payload: overviewPayload(), detail });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  await sandbox.reviewModule.actions.loadDetail("work-1");

  assert.ok(allText(elements.get("reviewDetail")).includes("装完这 4 个 Skill"));
  assert.ok(allText(elements.get("reviewDetail")).includes("播放量"));

  sandbox.reviewModule.state.tab = "note";
  sandbox.reviewModule.actions.loadDetail("work-1");
  await settle();
  const textarea = findAll(elements.get("reviewDetail"), (node) => node.dataset.reviewField === "note")[0];
  assert.equal(textarea.value, "上一条的复盘", "笔记回填已保存的内容");
  textarea.value = "下一条先展示成片";
  // 假 DOM 不做事件冒泡，直接在容器上派发并带上真实目标。
  elements.get("reviewDetail").dispatch("input", { target: textarea });
  assert.equal(sandbox.reviewModule.state.noteDirty, true);

  await sandbox.reviewModule.actions.saveNote();
  const saveCall = requests.find((item) => item.url.endsWith("/work-1/note"));
  assert.equal(saveCall.method, "PUT");
  assert.deepEqual(saveCall.body, { note: "下一条先展示成片", reviewed: true });
  assert.equal(sandbox.reviewModule.state.noteDirty, false);
  assert.ok(toasts.some((toast) => toast.message.includes("复盘笔记已保存")));
}

// 筛选与搜索只影响列表，不改动数据。
{
  const { sandbox, elements } = createHarness({ payload: overviewPayload() });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  const pendingTab = findAll(elements.get("reviewFilters"), (node) => node.dataset.reviewFilter === "pending")[0];
  elements.get("reviewContent").dispatch("click", { target: pendingTab });
  let rows = findAll(elements.get("reviewWorkList"), (node) => node.classList.contains("review-work"));
  assert.equal(rows.length, 2, "两条作品都还没有复盘");

  elements.get("reviewSearchInput").value = "老作品";
  elements.get("reviewSearchInput").dispatch("input", { target: elements.get("reviewSearchInput") });
  rows = findAll(elements.get("reviewWorkList"), (node) => node.classList.contains("review-work"));
  assert.equal(rows.length, 1);
  assert.ok(allText(rows[0]).includes("老作品"));
}

// 采集中时按钮禁用，避免重复排队。
{
  const payload = overviewPayload();
  payload.config = { ...payload.config, enabled: true, status: "running", running: true };
  const { sandbox, elements } = createHarness({ payload });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  assert.equal(elements.get("reviewSyncButton").disabled, true);
  assert.equal(elements.get("reviewSyncButton").textContent, "采集中…");
  assert.equal(elements.get("reviewSyncState").hidden, true);
  assert.equal(elements.get("reviewNotice").hidden, true);
}

// 采集设置弹窗：复用选题的下拉菜单，不引入原生 select。
{
  const { sandbox, elements } = createHarness({ payload: overviewPayload() });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  sandbox.reviewModule.actions.setModalOpen(true);

  const modal = elements.get("reviewConfigModal");
  assert.equal(modal.hidden, false);
  const modeRow = findAll(modal, (node) => node.dataset.reviewPicker === "mode")[0];
  assert.ok(modeRow, "采集方式使用自定义菜单控件");
  const trigger = findAll(modeRow, (node) => node.classList.contains("topics-select-button"))[0];
  assert.ok(trigger, "控件渲染成按钮，而不是原生 select");
  const options = findAll(modeRow, (node) => node.classList.contains("topics-select-option"));
  assert.deepEqual(options.map((node) => node.textContent), ["按间隔采集", "每天定时采集"]);
  assert.equal(elements.get("reviewModeInput").value, "interval");
  assert.equal(elements.get("reviewIntervalInput").value, "60");
  assert.equal(elements.get("reviewScopeInput").value, "recent30");
  assert.ok(allText(elements.get("reviewConfigHint")).includes("每日 10 点更新"));
  assert.equal(sandbox.document.body.classList.contains("is-modal-open"), true, "弹窗打开时锁住页面滚动");

  sandbox.reviewModule.actions.setModalOpen(false);
  assert.equal(modal.hidden, true);
  assert.equal(sandbox.document.body.classList.contains("is-modal-open"), false);
}

// 登录失效时给出重新登录入口。
{
  const payload = overviewPayload();
  payload.config = { ...payload.config, status: "login_required", message: "抖音登录已失效，请重新登录该账号。" };
  const { sandbox, elements } = createHarness({ payload });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  assert.equal(elements.get("reviewNotice").hidden, true);
  const notice = elements.get("reviewSyncState");
  assert.equal(notice.hidden, false);
  assert.ok(allText(notice).includes("抖音登录已失效"));
  const loginAction = findAll(notice, (node) => node.dataset.reviewNoticeAction === "login")[0];
  assert.ok(loginAction, "提示里带重新登录入口");
}

// 首次进入和切换账号都默认近 30 天，按钮与请求保持一致。
{
  const { sandbox, elements, requests } = createHarness({ payload: overviewPayload() });
  assert.equal(sandbox.reviewModule.state.trendDays, 30);
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  assert.equal(sandbox.reviewModule.state.trendDays, 30);
  const selected = findAll(elements.get("reviewTrendRange"), node => node.getAttribute("aria-selected") === "true");
  assert.equal(selected[0].textContent, "近 30 天");
  sandbox.reviewModule.state.trendDays = 7;
  sandbox.reviewModule.onAccountChange("acc-2");
  await settle();
  assert.equal(sandbox.reviewModule.state.trendDays, 30);
  await sandbox.reviewModule.actions.loadTrend();
  assert.ok(requests.some(item => item.url.includes("/acc-2/review/trend?days=30")));
}

console.log("frontend review module: ok");
// 复盘 V2：趋势图的日期与数值是真实文本，缺失日期断开，口径与范围可切换。
{
  const { sandbox, elements, requests } = createHarness({ payload: overviewPayload() });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  const cards = elements.get("reviewTrendSummary").children;
  assert.equal(cards.length, 4);
  assert.ok(allText(cards[0]).includes("期间播放量") && allText(cards[0]).includes("439"));
  assert.ok(allText(cards[1]).includes("期间吸粉量") && allText(cards[1]).includes("9"));
  assert.ok(allText(cards[2]).includes("日均吸粉速度") && allText(cards[2]).includes("2.3"));
  assert.ok(allText(cards[3]).includes("有效数据覆盖") && allText(cards[3]).includes("4 / 7"));

  const svg = elements.get("reviewTrendChart").children[0];
  assert.ok(svg, "渲染出趋势图");
  assert.equal(svg.tagName, "SVG");
  assert.equal(svg.getAttribute("preserveAspectRatio"), null, "不用非等比缩放拉伸文字");
  const texts = findAll(svg, (node) => node.tagName === "TEXT").map((node) => node.textContent);
  assert.ok(texts.includes("09.16"), "横轴出现真实日期文本");
  assert.ok(texts.includes("189") === false, "纵轴刻度是整十整百，不直接复用原始数值");

  const dayNodes = findAll(svg, (node) => node.dataset.reviewTrendDay);
  assert.equal(dayNodes.length, 7, "每一天都有可聚焦的点位");
  const missing = dayNodes.find((node) => node.dataset.reviewTrendDay === "2026-09-15");
  assert.ok(missing.getAttribute("aria-label").includes("后台还没给出这一天的数据"));
  const pending = dayNodes.find((node) => node.dataset.reviewTrendDay === "2026-09-18");
  assert.ok(pending.getAttribute("aria-label").includes("今天还没结束"), "当天的点标注还没结束");

  // 切换范围只改趋势，不动作品列表。
  const rangeButtons = findAll(elements.get("reviewTrendRange"), (node) => node.dataset.reviewTrendDays);
  assert.deepEqual(rangeButtons.map((node) => node.textContent), ["近 7 天", "近 30 天", "近 90 天"]);
  elements.get("reviewContent").dispatch("click", { target: rangeButtons[1] });
  await settle();
  const trendRequest = requests.find((item) => item.url.includes("/review/trend?") && item.url.includes("days=30"));
  assert.ok(trendRequest, "切换范围会按新范围重新请求");
  assert.equal(elements.get("reviewTrendSummary").children.length, 4);

  // 点击某一天展示作品贡献。
  const day = findAll(svg, (node) => node.dataset.reviewTrendDay === "2026-09-16")[0];
  elements.get("reviewContent").dispatch("click", { target: day });
  await settle();
  const detail = elements.get("reviewTrendDetail");
  assert.equal(detail.hidden, false);
  assert.ok(allText(detail).includes("装完这 4 个 Skill"));
  assert.ok(!allText(detail).includes("全零作品"));
  assert.ok(!allText(detail).includes("无数据作品"));
  assert.ok(allText(detail).includes("仅有吸粉作品"));
  const close = findAll(detail, node => node.dataset.reviewTrendClose)[0];
  assert.ok(close.classList.contains("home-link-button"), "复用关闭引导的文字按钮样式");
  elements.get("reviewContent").dispatch("click", { target: close });
  assert.equal(detail.hidden, true);
}

// 复盘 V2：因子分组、样本提示与补全入口。
{
  const { sandbox, elements } = createHarness({ payload: overviewPayload() });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  const tabs = findAll(elements.get("reviewFactorTabs"), (node) => node.dataset.reviewFactorDimension);
  assert.equal(tabs.length, 6, "移除平台后保留六个维度");
  assert.ok(tabs.every((node) => node.dataset.reviewFactorDimension !== "platform"), "不显示平台选项");
  const bars = findAll(elements.get("reviewFactorBars"), (node) => node.classList.contains("review-factor-bar"));
  assert.equal(bars.length, 2);
  assert.ok(allText(bars[0]).includes("结果前置"));
  assert.ok(allText(bars[0]).includes("28,640"));
  assert.ok(allText(bars[1]).includes("样本较少"));
  assert.equal(allText(elements.get("reviewFactorCoverage")).trim(), "参与比较 9 条");
  assert.ok(allText(elements.get("reviewFactorExclusions")).includes("超出发布日期范围 2 条"));
  assert.ok(allText(elements.get("reviewFactorInsightNote")).includes("样本较少"));

  const pending = findAll(elements.get("reviewFactorPendingButton"), (node) => node.classList.contains("review-factor-count"))[0];
  assert.equal(pending.textContent, "1", "待确认数量显示在按钮上");

  // 点击分组展开参与计算的作品。
  elements.get("reviewContent").dispatch("click", { target: bars[0] });
  const works = elements.get("reviewFactorWorks");
  assert.equal(works.hidden, false);
  assert.ok(allText(works).includes("内容因子已确认"));
}

// 复盘 V2：补全作品因子弹窗按现有分类填充，保存后重新拉取统计。
{
  const { sandbox, elements, requests, toasts } = createHarness({ payload: overviewPayload() });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  await sandbox.reviewModule.actions.openFactorModal();
  await settle();
  assert.equal(elements.get("reviewFactorModal").hidden, false);
  assert.equal(elements.get("reviewFactorWorkInput").value, "work-1");
  const hookControl = findAll(elements.get("reviewFactorHookInput").parentElement, (node) => node.classList.contains("topics-select-button"))[0];
  assert.ok(hookControl, "钩子用自定义下拉而不是原生 select");
  assert.deepEqual(
    findAll(elements.get("reviewFactorHookInput").parentElement, (node) => node.classList.contains("topics-select-option")).map((node) => node.textContent),
    ["未分类", "先给答案", "量化冲击"],
  );
  assert.ok(allText(elements.get("reviewFactorSource")).includes("直接创建"));
  assert.ok(allText(elements.get("reviewFactorAttributes")).includes("形态：视频"));

  elements.get("reviewFactorHookInput").value = "量化冲击";
  elements.get("reviewFactorTopicInput").value = "测试";
  await sandbox.reviewModule.actions.saveFactorWork();
  await settle();

  const saved = requests.find((item) => item.method === "PUT" && /\/review\/works\/work-1\/factors$/.test(item.url));
  assert.ok(saved, "保存因子会调用确认接口");
  assert.equal(saved.body.confirmed, true);
  assert.equal(saved.body.hook.name, "量化冲击");
  assert.equal(saved.body.origin, "direct");
  assert.equal(elements.get("reviewFactorModal").hidden, true);
  assert.ok(toasts.some((item) => item.message.includes("已确认作品因子")));
}

// 复盘 V2：点「AI 按最终稿建议」后，三个下拉要停在被建议的分类上。
{
  const aiSuggest = {
    workId: "work-1",
    mode: "ai",
    suggestions: { topic: "重点", hook: "先给答案", structure: "痛点解决型" },
    origin: "direct",
    candidateSource: "script",
  };
  const { sandbox, elements, requests } = createHarness({ payload: overviewPayload(), suggest: aiSuggest });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();

  await sandbox.reviewModule.actions.openFactorModal();
  await settle();
  assert.equal(elements.get("reviewFactorTopicInput").value, "", "打开时还是未确认状态");

  await sandbox.reviewModule.actions.suggestFactorWork();
  await settle();

  const called = requests.find((item) => item.method === "POST" && /\/review\/works\/work-1\/factors\/suggest$/.test(item.url));
  assert.ok(called, "AI 建议会调用 factors/suggest 接口");
  assert.equal(called.body.mode, "ai");

  const selected = (id) => elements.get(id).value;
  assert.equal(selected("reviewFactorTopicInput"), "重点", "选题分类停在被建议的分类");
  assert.equal(selected("reviewFactorHookInput"), "先给答案", "钩子停在被建议的分类");
  assert.equal(selected("reviewFactorStructureInput"), "痛点解决型", "结构停在被建议的分类");

  const shownValue = (id) => {
    const host = elements.get(id).parentElement;
    return findAll(host, (node) => node.classList.contains("topics-select-value"))[0];
  };
  assert.equal(shownValue("reviewFactorTopicInput").textContent, "重点", "下拉显示的文字跟着建议走");
  assert.equal(shownValue("reviewFactorHookInput").textContent, "先给答案");

  // 建议值能被直接保存，不需要用户再手点一遍下拉。
  await sandbox.reviewModule.actions.saveFactorWork();
  await settle();
  const saved = requests.find((item) => item.method === "PUT" && /\/review\/works\/work-1\/factors$/.test(item.url));
  assert.ok(saved, "确认时沿用 AI 建议值");
  assert.equal(saved.body.topic.name, "重点");
  assert.equal(saved.body.hook.name, "先给答案");
  assert.equal(saved.body.structure.name, "痛点解决型");
}

console.log("frontend review module: ok");

// 同步结束后，当前非默认范围也必须重新取数，并保留未保存笔记。
{
  const payload = overviewPayload();
  const { sandbox, requests } = createHarness({ payload });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  const state = sandbox.reviewModule.state;
  state.config = { ...state.config, running: true };
  state.trendDays = 30;
  state.trendScope = "tracked";
  state.factorDimension = "topic";
  state.noteDirty = true;
  state.noteDraft = "未保存的笔记";
  const start = requests.length;
  await sandbox.reviewModule.actions.loadReview({ silent: true });
  assert.ok(requests.slice(start).some(r => r.url.includes("/review/trend?days=30&scope=tracked")));
  assert.ok(requests.slice(start).some(r => r.url.includes("/review/factors?dimension=topic")));
  assert.equal(state.noteDirty, true);
  assert.equal(state.noteDraft, "未保存的笔记");
  const refreshed = requests.length;
  await sandbox.reviewModule.actions.loadReview({ silent: true });
  assert.equal(requests.slice(refreshed).filter(r => r.url.includes("/review/trend?")).length, 0,
    "同一次同步的完成刷新只执行一次");
}

// Manual collection must wait for a current login check and never collect when unauthorized.
for (const status of ["login_required", "unbound", "unknown", "logged_in"]) {
  let resolveLogin;
  const login = new Promise(resolve => { resolveLogin = resolve; });
  const { sandbox, elements, requests } = createHarness({ payload: overviewPayload(), login });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  const pending = sandbox.reviewModule.actions.syncNow();
  assert.equal(elements.get("reviewSyncButton").textContent, "检查登录中…");
  assert.equal(elements.get("reviewSyncButton").disabled, true);
  assert.equal(requests.some(r => r.url.endsWith("/review/collect")), false);
  await sandbox.reviewModule.actions.syncNow();
  assert.equal(requests.filter(r => r.url.includes("/publish-status?")).length, 1);
  resolveLogin({ status });
  await pending;
  assert.equal(requests.some(r => r.url.endsWith("/review/collect")), status === "logged_in");
  assert.equal(elements.get("reviewNotice").hidden, true);
  if (status !== "logged_in") {
    assert.equal(elements.get("reviewSyncButton").textContent, "立即同步");
    const inline = elements.get("reviewSyncState");
    assert.ok(allText(inline).includes(status === "unknown" ? "暂时无法确认" : "请打开抖音"));
    assert.equal(findAll(inline, n => n.dataset.reviewNoticeAction === "login").length, status === "unknown" ? 0 : 1);
    await sandbox.reviewModule.actions.loadReview({ silent: true });
    assert.ok(allText(inline).includes(status === "unknown" ? "暂时无法确认" : "请打开抖音"));
  }
}

// A late login response cannot start collection for the account switched away from.
{
  let resolveLogin;
  const login = new Promise(resolve => { resolveLogin = resolve; });
  const { sandbox, requests } = createHarness({ payload: overviewPayload(), login });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  const pending = sandbox.reviewModule.actions.syncNow();
  sandbox.reviewModule.onAccountChange("acc-2");
  resolveLogin({ status: "logged_in" });
  await pending;
  assert.equal(requests.some(r => r.url.endsWith("/review/collect")), false);
}

// Failures use the header status, never an independent banner.
{
  const payload = overviewPayload();
  payload.config = { ...payload.config, status: "failed", message: "没有读到作品列表" };
  const { sandbox, elements } = createHarness({ payload });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  assert.equal(elements.get("reviewNotice").hidden, true);
  assert.ok(allText(elements.get("reviewSyncState")).includes("没有读到作品列表"));
}

// Login recovery continues once, and never consumes another account's late result.
for (const cancellation of [null, "account", "module", "roundtrip"]) {
  let resolveLogin;
  const login = new Promise(resolve => { resolveLogin = resolve; });
  const { sandbox, requests } = createHarness({ payload: overviewPayload(), login });
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  const pending = sandbox.reviewModule.actions.openLogin();
  await settle();
  await sandbox.reviewModule.actions.openLogin();
  await sandbox.reviewModule.actions.syncNow();
  assert.equal(requests.filter(r => r.url.endsWith("/publish-login")).length, 1);
  if (cancellation === "account" || cancellation === "roundtrip") sandbox.reviewModule.onAccountChange("acc-2");
  if (cancellation === "roundtrip") sandbox.reviewModule.onAccountChange("acc-1");
  if (cancellation === "module") sandbox.emit("workspace-module-change", { detail: { module: "scripts" } });
  resolveLogin({ status: "logged_in" });
  await pending;
  assert.equal(requests.filter(r => r.url.endsWith("/review/collect")).length, cancellation ? 0 : 1);
}

// Poll after QR login, bounded timeout, and retry without opening another window.
{
  let status = "login_required";
  const { sandbox, requests, elements } = createHarness({ payload: overviewPayload(), login: () => ({ status }) });
  let now = 1000;
  sandbox.Date = class extends Date { static now() { return now; } };
  const timers = new Map();
  let nextId = 1;
  sandbox.setTimeout = (fn, delay) => { const id = nextId++; timers.set(id, { fn, delay }); return id; };
  sandbox.clearTimeout = id => timers.delete(id);
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  await sandbox.reviewModule.actions.openLogin();
  const timer = timers.get(sandbox.reviewModule.state.loginTimer);
  assert.equal(timer.delay, 2000);
  assert.ok(allText(elements.get("reviewSyncState")).includes("自动继续同步"));
  now += 120000;
  await timer.fn();
  assert.equal(requests.filter(r => r.url.endsWith("/review/collect")).length, 0);
  assert.ok(allText(elements.get("reviewSyncState")).includes("重新检测"));
  status = "logged_in";
  await sandbox.reviewModule.actions.openLogin({ reopen: false });
  assert.equal(requests.filter(r => r.url.endsWith("/publish-login")).length, 1);
  assert.equal(requests.filter(r => r.url.endsWith("/review/collect")).length, 1);
}
{
  let status = "login_required";
  const { sandbox, requests } = createHarness({ payload: overviewPayload(), login: () => ({ status }) });
  let poll;
  sandbox.setTimeout = fn => { poll = fn; return 1; };
  sandbox.reviewModule.onAccountChange("acc-1");
  await settle();
  await sandbox.reviewModule.actions.openLogin();
  status = "logged_in";
  await poll();
  assert.equal(requests.filter(r => r.url.endsWith("/review/collect")).length, 1);
}
