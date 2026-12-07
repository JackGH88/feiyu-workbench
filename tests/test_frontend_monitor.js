/* 监控模块：数据渲染、推荐依据、加入选题、忽略与账号隔离的前端契约。 */
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../static/monitor.js", import.meta.url), "utf8");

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
    this.style = {};
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this.value = "";
    this.textContent = "";
    this.hidden = false;
    this.disabled = false;
    this.type = "";
    this.href = "";
    this.src = "";
    this.alt = "";
    this.target = "";
    this.rel = "";
    this.loading = "";
    this.checked = false;
    this.parentElement = null;
  }

  get className() { return [...this.classList.values].join(" "); }
  set className(next) { this.classList.values = new Set(String(next).split(/\s+/).filter(Boolean)); }
  get firstChild() { return this.children[0] || null; }

  addEventListener(type, listener) {
    const list = this.listeners.get(type) || [];
    list.push(listener);
    this.listeners.set(type, list);
  }

  dispatch(type, event = {}) {
    for (const listener of this.listeners.get(type) || []) listener({ target: this, preventDefault() {}, stopPropagation() {}, ...event });
  }

  append(...nodes) {
    for (const node of nodes) {
      if (node && typeof node === "object") node.parentElement = this;
      this.children.push(node);
    }
  }

  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }

  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.has(name) ? this.attributes.get(name) : null; }
  remove() { this.removed = true; }
  /* 提供稳定的布局尺寸，供需要测量的前端控件使用。 */
  getBoundingClientRect() { return { width: 240, height: 52, top: 0, left: 0, right: 240, bottom: 52 }; }
  removeAttribute(name) { this.attributes.delete(name); }
  focus() { this.focused = true; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}

function createSandbox({ missingIds = [], failOverview = false, bloggersOverride = null, overviewOverride = null, workShareUrl = null, collectOverride = null } = {}) {
  const elements = new Map();
  const hosts = new Map();
  const pickerHost = (key) => {
    if (!hosts.has(key)) {
      const host = new FakeElement("div");
      host.className = "topics-select-control";
      hosts.set(key, host);
    }
    return hosts.get(key);
  };
  const document = {
    listeners: new Map(),
    addEventListener(type, listener) {
      const list = this.listeners.get(type) || [];
      list.push(listener);
      this.listeners.set(type, list);
    },
    dispatch(type, event = {}) {
      for (const listener of this.listeners.get(type) || []) listener({ preventDefault() {}, ...event });
    },
    getElementById(id) {
      if (missingIds.includes(id)) return null;
      if (!elements.has(id)) elements.set(id, new FakeElement("div", id));
      return elements.get(id);
    },
    createElement(tag) { return new FakeElement(tag); },
    createElementNS(_namespace, tag) { return new FakeElement(tag); },
    createTextNode(text) { return { textContent: String(text) }; },
    querySelector(selector) {
      const match = /^\[data-monitor-picker="([^"]+)"\] \.topics-select-control$/.exec(String(selector));
      return match ? pickerHost(match[1]) : null;
    },
    querySelectorAll() { return []; },
  };

  for (const key of ["workDate", "addInterval", "settingsInterval", "bloggerInterval", "topicWeek", "topicCategory", "topicFormat"]) {
    document.getElementById(`monitor${{ workDate: "Date", addInterval: "AddInterval", settingsInterval: "SettingsInterval", bloggerInterval: "BloggerInterval", topicWeek: "TopicWeek", topicCategory: "TopicCategory", topicFormat: "TopicFormat" }[key]}Select`);
  }
  for (const id of ["monitorAddBloggerModal", "monitorSettingsModal", "monitorBloggerModal", "monitorWorkModal", "monitorTopicModal"]) {
    document.getElementById(id).className = "prompt-modal";
    document.getElementById(id).hidden = true;
  }

  const requests = [];
  const toasts = [];
  const calls = { moduleSwitch: [], breakdown: [], topicInvalidations: 0 };

  const overview = () => ({
    accountId: "acc-1",
    bloggerCount: 4,
    todayCollected: 143,
    newToday: 2,
    savedCount: 1,
    health: { key: "ok", label: "监控正常", tone: "ok" },
    lastSuccessText: "今天 13:06",
    settings: { collectEnabled: true, intervalMinutes: 360, aiEnabled: true, aiDailyTime: "10:30" },
    usage: { requests: 12, todayRequests: 12, estimatedCostUsd: 0.012, todayBreakdown: { posts: 8 }, byDay: {} },
    recommendation: {
      status: "idle",
      error: "",
      generatedAt: "2026-09-20T05:06:00+00:00",
      generatedText: "今天 13:06",
      inputs: { monitorWorkCount: 143, reviewWorkCount: 0, bloggerCount: 4, hasPositioning: true, hasAudience: true },
      items: [
        {
          key: "k1", title: "小团队不养剪辑：用 Agent 把一条视频跑到成片", priority: "primary", priorityLabel: "优先推荐",
          reason: "监控里多个账号在实测 Agent 自主完成剪辑。", angle: "只给一张分工表。",
          hook: {id: "h9", name: "新增钩子", content: "先提问"}, hookReason: "匹配困惑", reviewEvidence: "历史样本有限", reviewReferences: [{id: "own1", title: "历史作品", metrics: {views: 12}}],
          audience: "小团队负责人", evidence: "事实：多条作品提到 Agent 自动剪辑。",
          dismissed: false, topicId: "",
          references: [{ id: "111", title: "这条视频里的人是我", bloggerName: "鱼亦乐", shareUrl: "https://www.douyin.com/video/111", publishedText: "今天 09:20" }],
        },
        { key: "k2", title: "小团队的 AI 账单", priority: "worth", priorityLabel: "值得尝试", reason: "成本敏感。", angle: "从团队账本切入。", audience: "负责人", evidence: "事实：…", dismissed: false, topicId: "", references: [] },
        { key: "k3", title: "把会做内容的人做成 Skill", priority: "backup", priorityLabel: "备选方向", reason: "沉淀经验。", angle: "讲标准。", audience: "负责人", evidence: "事实：…", dismissed: true, topicId: "", references: [] },
      ],
    },
  });

  /* 博主行的条数跟着作品动态的日期筛选走：这里按请求里的 date 返回不同数字，
     用来验证前端确实带上了筛选范围，并按同一口径显示。 */
  const follows = (date = "today") => ({
    items: [
      { id: "b1", name: "一页枝鸥", nickname: "一页枝鸥", avatarUrl: "", signature: "", uniqueId: "67790100407", followerCount: 5704, awemeCount: 19, note: "", priority: true, enabled: true, intervalMinutes: 60, todayWorkCount: 6, workCount: 19, workWindow: date, rangeWorkCount: date === "7d" ? 9 : 6, status: "success", lastError: "", lastSuccessAt: "", lastSuccessText: "", baselineAt: "2026-09-20T05:00:00+00:00" },
      { id: "b2", name: "陆知行AI", nickname: "陆知行AI", avatarUrl: "", signature: "", uniqueId: "x", followerCount: 4405, awemeCount: 15, note: "", priority: false, enabled: true, intervalMinutes: 360, todayWorkCount: 2, workCount: 15, workWindow: date, rangeWorkCount: date === "7d" ? 1 : 2, status: "failed", lastError: "上一轮采集未完成", lastSuccessAt: "", lastSuccessText: "", baselineAt: "" },
    ],
    total: 4, page: 1, pageCount: 2, priorityCount: 1, workWindow: date,
  });

  const works = () => ({
    items: [
      { id: "w1", bloggerId: "b1", bloggerName: "一页枝鸥", title: "这条视频里的人是我", kind: "video", coverUrl: "", shareUrl: "https://www.douyin.com/video/w1", publishedAt: "2026-09-20T01:20:00+00:00", publishedText: "今天 09:20", discoveredAt: "2026-09-20T01:25:00+00:00", pinned: false, durationSeconds: 124, imageCount: 0, metrics: { likes: 315, comments: 24, shares: 57, collects: 264 }, hasMetrics: true, snapshotCount: 3, statsUpdatedAt: "2026-09-20T05:00:00+00:00", monitored: true, likeTrend: [210, 268, 315], baseline: false, isNew: true, saved: false, hasMedia: true },
      { id: "w2", bloggerId: "b2", bloggerName: "陆知行AI", title: "图文：三个工作流", kind: "image", coverUrl: "", shareUrl: "https://www.douyin.com/note/w2", publishedAt: "2026-09-19T02:00:00+00:00", publishedText: "昨天 10:00", discoveredAt: "2026-09-20T02:00:00+00:00", pinned: false, durationSeconds: null, imageCount: 3, metrics: { likes: null, comments: null, shares: null, collects: null }, hasMetrics: false, snapshotCount: 0, statsUpdatedAt: "", monitored: false, likeTrend: [], baseline: false, isNew: true, saved: true, hasMedia: false },
    ],
    total: 12, page: 1, pageCount: 2, pageSize: 10,
  });

  const sandbox = {
    console,
    document,
    Date: class extends Date {
      constructor(...args) { super(...(args.length ? args : ["2026-09-20T05:00:00+00:00"])); }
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
    URLSearchParams,
    setTimeout: () => 0,
    clearTimeout: () => {},
  };
  sandbox.window = sandbox;
  sandbox.listeners = new Map();
  sandbox.addEventListener = (type, listener) => {
    const list = sandbox.listeners.get(type) || [];
    list.push(listener);
    sandbox.listeners.set(type, list);
  };
  sandbox.dispatch = (type, event = {}) => {
    for (const listener of sandbox.listeners.get(type) || []) listener({ preventDefault() {}, ...event });
  };
  sandbox.selectWorkspaceModule = (module) => { calls.moduleSwitch.push(module); };
  sandbox.breakdownModule = { start: async (shareText) => { calls.breakdown.push(shareText); } };
  /* 选题页自己管补读；监控写入选题后只登记一次。 */
  sandbox.topicsModule = { invalidate: () => { calls.topicInvalidations += 1; } };
  /* 与 static/app.js 的 showToast 一样落到 #toast 上，方便验证提示是否被收起。 */
  sandbox.showToast = (message, type = "info") => {
    toasts.push({ message, type });
    const toast = document.getElementById("toast");
    toast.textContent = message;
    toast.className = `am-toast is-visible is-${type}`;
  };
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
    const path = request.url.split("?")[0];
    if (method === "POST" && path === "/api/monitor/collect" && collectOverride) return collectOverride(request);
    if (method === "GET" && path.endsWith("/api/monitor/overview")) {
      if (failOverview) return { ok: false, status: 500, json: async () => ({ detail: { message: "监控读取失败" } }) };
      return { ok: true, status: 200, json: async () => (typeof overviewOverride === "function" ? overviewOverride(overview()) : overview()) };
    }
    if (method === "GET" && path.endsWith("/api/monitor/bloggers")) {
      const date = new URLSearchParams(request.url.split("?")[1] || "").get("date") || "today";
      return { ok: true, status: 200, json: async () => (bloggersOverride ? bloggersOverride(request.url) : follows(date)) };
    }
    if (method === "GET" && path.endsWith("/api/monitor/works")) return { ok: true, status: 200, json: async () => works() };
    if (method === "GET" && path.includes("/api/monitor/works/")) {
      const workId = decodeURIComponent(path.split("/api/monitor/works/")[1] || "");
      const item = works().items.find((entry) => entry.id === workId) || works().items[0];
      /* w1 有三轮第一页采集快照，w2 是图文、只有 0～1 个点，用来验证空状态。 */
      const snapshots = item.id === "w1"
        ? [
            { at: "2026-09-20T05:00:00+00:00", metrics: { likes: 210, comments: 10, shares: 20, collects: 30 } },
            { at: "2026-09-20T11:00:00+00:00", metrics: { likes: 268, comments: 12, shares: 24, collects: 40 } },
            { at: "2026-09-20T17:00:00+00:00", metrics: { likes: 315, comments: 24, shares: 57, collects: 264 } },
          ]
        : [{ at: "2026-09-20T05:00:00+00:00", metrics: { likes: null, comments: null, shares: null, collects: null } }];
      return { ok: true, status: 200, json: async () => ({ ...item, snapshots, ...(workShareUrl === null ? {} : { shareUrl: workShareUrl }) }) };
    }
    return { ok: true, status: 200, json: async () => ({ items: [], settings: {} }) };
  };

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "static/monitor.js" });
  return { sandbox, requests, toasts, calls, elements };
}

const settle = async () => {
  await new Promise(resolve => setImmediate(resolve));
};

// 旧页面缺少分析依据按钮时，不能中断博主和作品列表渲染。
{
  const { sandbox, elements } = createSandbox({ missingIds: ["monitorAiEvidenceButton"] });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  assert.equal(elements.get("monitorWorkMessage").textContent, "", "缺少可选按钮不应显示加载错误");
  assert.ok(elements.get("monitorBloggerList").children.length > 0, "博主列表仍应渲染");
  assert.equal(elements.get("monitorWorkList").children.length, 2, "作品列表仍应渲染");
  sandbox.dispatch("focus");
  await settle();
  assert.equal(elements.get("monitorWorkMessage").textContent, "", "刷新后也不应报错");
}

// 首屏渲染：概览、三条建议（含等级标签与参考作品）、博主与作品列表。
{
  const { sandbox, elements } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const stats = elements.get("monitorStats").children;
  assert.equal(stats.length, 4);
  assert.deepEqual(stats.slice(0, 3).map((node) => node.children[1].textContent), ["4", "143", "2"]);
  const cards = elements.get("monitorRecommendations").children;
  assert.equal(cards.length, 3);
  assert.equal(cards[0].children[0].children[1].textContent, "原标题");
  assert.ok(!cards[0].children[3].children.some(row => row.children[0].textContent === "匹配理由"));
  assert.ok(!cards[0].children[3].children.some(row => row.children[0].textContent === "开头钩子"));
  assert.equal(cards[0].children[0].children[0].textContent, "优先推荐");
  assert.equal(cards[1].children[0].children[0].textContent, "值得尝试");
  assert.equal(cards[2].children[0].children[0].textContent, "备选方向");
  elements.get("monitorAiEvidenceButton").dispatch("click");
  assert.equal(elements.get("monitorAnalysisModal").hidden, false);
  assert.ok(!elements.get("monitorAnalysisBody").children.some(node => node.textContent.includes("新增钩子")));
  elements.get("monitorAnalysisCloseButton").dispatch("click");
  assert.equal(elements.get("monitorAnalysisModal").hidden, true);
  cards[0].children.find(node => node.tagName === "FOOTER").children[3].dispatch("click");
  const body = elements.get("monitorAnalysisBody").children[0];
  assert.ok(body.children.some((node) => node.textContent === "事实：多条作品提到 Agent 自动剪辑。"));
  const reference = body.children.find((node) => node.tagName === "A");
  assert.equal(reference.textContent, "这条视频里的人是我");
  assert.equal(reference.href, "https://www.douyin.com/video/111");
  const bloggerNames = elements.get("monitorBloggerList").children.map((row) => row.children[0].children[1].children[0].textContent);
  assert.deepEqual(bloggerNames, ["一页枝鸥", "陆知行AI"]);
  // 默认按全部日期统计。
  const bloggerMeta = elements.get("monitorBloggerList").children.map((row) => row.children[0].children[1].children[1].textContent);
  assert.equal(bloggerMeta[0], "全部 6 条 · 每小时 · 重点关注");
  assert.equal(bloggerMeta[1], "全部 2 条 · 每 6 小时");
  const workTitles = elements.get("monitorWorkList").children.map((row) => row.children[1].children[0].children[0].textContent);
  assert.deepEqual(workTitles, ["这条视频里的人是我", "图文：三个工作流"]);
  assert.equal(elements.get("monitorWorkSummary").textContent, "共 12 条 · 每页 10 条 · 最近成功同步 今天 13:06");
}

// 推荐依据按需展开；暂不考虑会写回服务端。
{
  const { sandbox, elements, requests, toasts } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const cards = elements.get("monitorRecommendations").children;
  const foot = cards[0].children.find((node) => node.tagName === "FOOTER");
  foot.children[3].dispatch("click");
  const dismiss = elements.get("monitorAnalysisBody").children[0].children.find(node => node.textContent === "暂不考虑");
  dismiss.dispatch("click");
  await settle();
  const call = requests.find((item) => item.url.includes("/dismiss"));
  assert.ok(call, "暂不考虑会调用接口");
  assert.ok(call.url.includes("accountId=acc-1"));
  assert.equal(call.options.method, "POST");
  assert.ok(toasts.some((toast) => toast.message.includes("暂不考虑")));
}

// 已忽略的建议显示撤销入口；撤销后重新拉取。
{
  const { sandbox, elements, requests } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const cards = elements.get("monitorRecommendations").children;
  const foot = cards[2].children.find((node) => node.tagName === "FOOTER");
  foot.children[3].dispatch("click");
  elements.get("monitorAnalysisBody").children[0].children.find(node => node.textContent === "撤销暂不考虑").dispatch("click");
  await settle();
  assert.ok(requests.some((item) => item.url.includes("/restore")));
}

// 加入选题：标题可以改，提交的是改过的标题与分类。
{
  const { sandbox, elements, requests, toasts, calls } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const cards = elements.get("monitorRecommendations").children;
  const foot = cards[0].children.find((node) => node.tagName === "FOOTER");
  const adopt = foot.children.find((node) => node.textContent === "加入选题");
  adopt.dispatch("click");
  assert.equal(elements.get("monitorTopicModal").hidden, false, "打开加入选题弹窗");
  assert.equal(elements.get("monitorTopicTitleInput").value, "小团队不养剪辑：用 Agent 把一条视频跑到成片");
  elements.get("monitorTopicTitleInput").value = "我自己改过的标题";
  elements.get("monitorTopicWeekSelect").value = "next";
  elements.get("monitorTopicConfirmButton").dispatch("click");
  await settle();
  const call = requests.find((item) => item.url.includes("/topic") && item.options.method === "POST");
  assert.ok(call, "提交到建议转选题接口");
  assert.equal(call.body.title, "我自己改过的标题");
  assert.equal(call.body.weekPlan, "next");
  assert.equal(call.body.accountId, "acc-1");
  assert.equal(elements.get("monitorTopicModal").hidden, true);
  assert.equal(calls.topicInvalidations, 1, "writing a topic tells 选题 to catch up on its next visit");
  assert.ok(toasts.some((toast) => toast.message.includes("已加入选题")));
}

// 更新建议：生成期间顶部提示保持可见，这一轮跑完后自动消失。
{
  let recommendation = { status: "success", startedAt: "2026-09-23T01:00:00+00:00", generatedAt: "2026-09-23T01:00:00+00:00" };
  const { sandbox, elements, toasts } = createSandbox({
    overviewOverride: (base) => ({ ...base, recommendation: { ...base.recommendation, ...recommendation } }),
  });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  // 点「更新建议」：POST 已发出，但请求返回前概览还是旧的 success 状态。
  elements.get("monitorUpdateButton").dispatch("click");
  recommendation = { status: "running", startedAt: "2026-09-23T02:00:00+00:00", generatedAt: "2026-09-23T01:00:00+00:00" };
  await settle();
  const toast = elements.get("toast");
  assert.ok(toasts.some((item) => item.type === "loading" && item.message === "已开始生成选题建议"), "点击后提示已开始生成");
  assert.ok(toast.className.includes("is-visible"), "生成期间提示保持可见");
  // 新一轮跑完：状态离开 running，startedAt 与 generatedAt 都变了。
  recommendation = { status: "success", startedAt: "2026-09-23T02:05:00+00:00", generatedAt: "2026-09-23T02:07:00+00:00" };
  sandbox.dispatch("focus");
  await settle();
  assert.ok(!toast.className.includes("is-visible"), "生成成功后提示自动消失");
  assert.equal(toast.textContent, "");
}

// 图文作品的拆解入口会给出提示而不是直接进入拆解。
{
  const { sandbox, elements, calls, toasts } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const rows = elements.get("monitorWorkList").children;
  const actions = rows[1].children[2];
  const breakdown = actions.children.find((node) => node.textContent === "拆解视频");
  breakdown.dispatch("click");
  await settle();
  assert.equal(calls.breakdown.length, 0, "图文不进入视频拆解");
  assert.ok(toasts.some((toast) => toast.message.includes("图文")));
  const videoActions = rows[0].children[2];
  videoActions.children.find((node) => node.textContent === "拆解视频").dispatch("click");
  await settle();
  assert.deepEqual(calls.breakdown, ["https://www.douyin.com/video/w1"]);
  assert.deepEqual(calls.moduleSwitch, ["split"]);
}

// 切换账号会先清空上一个账号的数据，再按新账号加载。
{
  const { sandbox, elements, requests } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const before = requests.length;
  sandbox.monitorModule.onAccountChange("acc-2");
  const cards = elements.get("monitorRecommendations").children.filter((node) => node.tagName === "ARTICLE");
  assert.equal(cards.length, 0, "切换账号立即清空上一个账号的建议");
  assert.deepEqual(elements.get("monitorStats").children.slice(0, 3).map((node) => node.children[1].textContent), ["—", "—", "—"]);
  await settle();
  assert.ok(requests.length > before, "切换账号后重新加载");
  assert.ok(requests.slice(before).every((item) => item.url.includes("accountId=acc-2")));
}

// 概览失败时给出提示，而不是显示成 0。
{
  const { sandbox, elements } = createSandbox({ failOverview: true });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  assert.equal(elements.get("monitorWorkMessage").hidden, false);
  assert.equal(elements.get("monitorWorkMessage").textContent, "监控读取失败");
  assert.equal(elements.get("monitorWorkMessage").classList.contains("is-error"), true);
}

// 作品动态的日期选择器复用项目浮层：选中后按新范围重新请求。
{
  const { sandbox, requests, elements } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const host = sandbox.document.querySelector('[data-monitor-picker="workDate"] .topics-select-control');
  assert.ok(host, "日期选择器部署在选择器容器里");
  const menu = host.children[1];
  assert.equal(menu.hidden, true, "菜单默认收起");
  host.children[0].dispatch("click");
  assert.equal(menu.hidden, false);
  // 时间范围要和后端支持的取值一一对应，顺序从近到远。
  assert.deepEqual(menu.children.map((node) => node.textContent.replace("✓ ", "")), [
    "今天", "昨天", "最近 7 天", "最近 15 天", "最近 30 天", "全部日期",
  ]);
  const week = menu.children.find((node) => node.textContent.includes("最近 7 天"));
  week.dispatch("click");
  await settle();
  const weekCall = requests.filter((item) => item.url.includes("/api/monitor/works")).pop();
  assert.ok(weekCall.url.includes("date=7d"), "最近 7 天要按 7d 请求");
  assert.equal(host.children[0].children[0].textContent, "最近 7 天");
  // 左侧博主行的条数也要跟着这个筛选走，而不是固定显示今天的数字。
  const weekBloggers = requests.filter((item) => item.url.includes("/api/monitor/bloggers")).pop();
  assert.ok(weekBloggers.url.includes("date=7d"), "博主列表按同一个日期范围请求");
  assert.equal(elements.get("monitorBloggerList").children[0].children[0].children[1].children[1].textContent, "近 7 天 9 条 · 每小时 · 重点关注");
  host.children[0].dispatch("click");
  const option = menu.children.find((node) => node.textContent.includes("全部日期"));
  option.dispatch("click");
  await settle();
  const call = requests.filter((item) => item.url.includes("/api/monitor/works")).pop();
  assert.ok(call.url.includes("date=all"), "切换日期后按新范围请求");
  assert.equal(host.children[0].children[0].textContent, "全部日期", "按钮上显示当前选择");
  assert.equal(elements.get("monitorBloggerList").children[0].children[0].children[1].children[1].textContent, "全部 6 条 · 每小时 · 重点关注");
}

// 日期浮层失焦就收：点到选择器外面收起，点在控件内保持展开。
{
  const { sandbox } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const host = sandbox.document.querySelector('[data-monitor-picker="workDate"] .topics-select-control');
  const control = host.children[0];
  const menu = host.children[1];
  control.dispatch("click");
  assert.equal(menu.hidden, false, "点日期按钮先展开菜单");
  sandbox.document.dispatch("pointerdown", { target: { closest: () => host } });
  assert.equal(menu.hidden, false, "点在选择器自己身上不收起");
  sandbox.document.dispatch("pointerdown", { target: { closest: () => null } });
  assert.equal(menu.hidden, true, "鼠标点到别处（失焦）就收起菜单");
  assert.equal(control.getAttribute("aria-expanded"), "false", "收起后同步 aria 状态");
  control.dispatch("click");
  assert.equal(menu.hidden, false, "再次点击仍能展开");
}

// 固定批量、追加去重、结束条件，以及刷新后保留已加载范围。
function bloggerPage(url, total) {
  const params = new URLSearchParams(url.split("?")[1]);
  const page = Number(params.get("page"));
  const size = Number(params.get("pageSize"));
  assert.equal(size, 20);
  return {
    items: Array.from({ length: total }, (_, i) => ({ id: `b${i}`, name: `博主${i}`, enabled: true, intervalMinutes: 360 })).slice((page - 1) * size, page * size),
    total, page, pageCount: Math.max(1, Math.ceil(total / size)), priorityCount: 0,
  };
}
for (const total of [0, 9, 20, 21, 45]) {
  const { sandbox, elements, requests } = createSandbox({ bloggersOverride: url => bloggerPage(url, total) });
  const list = elements.get("monitorBloggerList");
  list.clientHeight = 400;
  list.scrollHeight = 1200;
  list.scrollTop = 0;
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  assert.equal(list.children.length, Math.min(20, total));
  assert.equal(elements.has("monitorBloggerPager"), false);
  const workCalls = () => requests.filter(r => r.url.includes("/api/monitor/works")).length;
  const initialWorks = workCalls();
  const beforeScroll = requests.length;
  list.scrollTop = 699;
  list.dispatch("scroll");
  await settle();
  assert.equal(requests.length, beforeScroll, "距离底部超过 100px 不加载");
  for (let size = 20; size < total; size += 20) {
    list.scrollTop = 750;
    list.dispatch("scroll");
    list.dispatch("scroll");
    await settle();
    assert.equal(list.children.length, Math.min(size + 20, total));
    assert.equal(list.scrollTop, 750);
  }
  assert.equal(workCalls(), initialWorks, "追加不刷新作品");
  const count = requests.length;
  list.dispatch("scroll");
  sandbox.dispatch("resize");
  await settle();
  assert.equal(requests.length, count, "全部加载完或调整高度不再请求");
  sandbox.dispatch("subscription-refreshed");
  await settle();
  assert.equal(list.children.length, total, "刷新保留已加载范围");
  if (total > 20) assert.equal(list.scrollTop, 750);
  elements.get("monitorBloggerTabs").children[1].dispatch("click");
  await settle();
  assert.equal(list.children.length, Math.min(20, total));
  assert.equal(list.scrollTop, 0, "筛选变化回到顶部");
}

// 页间排序变化带来重复记录时按 ID 合并。
{
  const { sandbox, elements } = createSandbox({ bloggersOverride: url => {
    const data = bloggerPage(url, 45);
    if (data.page === 2) data.items[0] = { ...data.items[0], id: "b19" };
    return data;
  } });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const list = elements.get("monitorBloggerList");
  list.clientHeight = 400; list.scrollHeight = 1000; list.scrollTop = 550;
  list.dispatch("scroll");
  await settle();
  assert.equal(list.children.length, 39);
}

// 追加失败可重试；旧账号的在途响应不能覆盖新账号。
{
  let fail = true;
  let release;
  let defer = false;
  const { sandbox, elements, requests } = createSandbox({ bloggersOverride: url => {
    const params = new URLSearchParams(url.split("?")[1]);
    if (params.get("page") === "2") {
      if (fail) throw new Error("加载失败");
      if (defer) return new Promise(resolve => { release = () => resolve(bloggerPage(url, 45)); });
    }
    return bloggerPage(url, params.get("accountId") === "acc-1" ? 45 : 9);
  } });
  const list = elements.get("monitorBloggerList");
  list.clientHeight = 400; list.scrollHeight = 1000;
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  list.scrollTop = 550; list.dispatch("scroll");
  await settle();
  assert.equal(list.children.length, 20);
  const status = elements.get("monitorBloggerLoadStatus");
  assert.equal(status.hidden, false);
  fail = false;
  status.children[1].dispatch("click");
  await settle();
  assert.equal(list.children.length, 40);
  assert.equal(status.hidden, true);
  elements.get("monitorBloggerTabs").children[1].dispatch("click");
  await settle();
  defer = true;
  list.scrollTop = 550; list.dispatch("scroll");
  await settle();
  sandbox.monitorModule.onAccountChange("acc-2");
  await settle();
  release();
  await settle();
  assert.equal(list.children.length, 9);
  assert.equal(list.scrollTop, 0);
}

// 第一页数据监控：标签跟着第一页走，行内与弹窗都要有点赞曲线。
{
  const { sandbox, elements, requests } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();

  const collectByClass = (node, className, matches = []) => {
    if (!node) return matches;
    if (node.classList && node.classList.contains(className)) matches.push(node);
    for (const child of node.children || []) collectByClass(child, className, matches);
    return matches;
  };

  const rows = elements.get("monitorWorkList").children;
  const tagsOf = (row) => collectByClass(row, "monitor-tag").map((node) => node.textContent);
  assert.ok(tagsOf(rows[0]).includes("数据监控"), "最新第一页里的作品带「数据监控」标签");
  assert.ok(!tagsOf(rows[1]).includes("数据监控"), "不在第一页的作品不带这个标签");
  assert.deepEqual(tagsOf(rows[0]), ["数据监控", "今天", "新发现"], "今天发布的作品在数据监控右侧显示今天");
  assert.ok(!tagsOf(rows[1]).includes("今天"), "今天采集但昨天发布的作品不显示今天");
  // 摆放位置对齐雷达的「最新发现」：标题下方那一行，贴在时间的右侧。
  const metaLine = collectByClass(rows[0], "monitor-work-meta")[0];
  const monitoredTag = collectByClass(metaLine, "monitor-tag")[0];
  assert.equal(monitoredTag.textContent, "数据监控", "「数据监控」在时间右侧的元信息行里");
  assert.equal(monitoredTag.classList.contains("is-monitored"), true, "带独立样式钩子，便于用颜色区分");
  assert.equal(metaLine.textContent, "一页枝鸥 · 今天 09:20", "元信息行本身仍是博主 · 时间");
  assert.equal(metaLine.children.includes(monitoredTag), true, "「数据监控」就挂在这一行里、紧跟在时间后面");
  const titleRowTags = collectByClass(collectByClass(rows[0], "monitor-work-title-row")[0], "monitor-tag").map((n) => n.textContent);
  assert.deepEqual(titleRowTags, [], "新发现与数据监控都不放在标题行");

  assert.equal(collectByClass(rows[0], "monitor-work-spark").length, 1, "有多个采集点时画行内曲线");
  assert.equal(collectByClass(rows[1], "monitor-work-spark").length, 0, "不足两个采集点不画曲线");
  const spark = collectByClass(rows[0], "monitor-work-spark")[0];
  assert.equal(spark.tagName, "SVG");
  assert.equal(spark.children[0].tagName, "POLYLINE");
  assert.equal(spark.getAttribute("aria-label"), "点赞增长曲线：210 到 315");
  assert.match(spark.children[0].getAttribute("points"), /^[\d.]+,[\d.]+ [\d.]+,[\d.]+ [\d.]+,[\d.]+$/);

  // 点标题打开详情：弹窗里用完整快照画更大的曲线。
  const title = collectByClass(rows[0], "monitor-work-title")[0];
  title.dispatch("click");
  await settle();
  assert.ok(requests.some((item) => item.url.includes("/api/monitor/works/w1")), "点标题读取作品详情");
  const body = elements.get("monitorWorkBody");
  assert.equal(collectByClass(body, "monitor-trend-chart").length, 1, "弹窗里画完整曲线");
  assert.ok(collectByClass(body, "monitor-work-detail-trend-axis")[0], "曲线下方标首末采集时间");
  const hints = collectByClass(body, "monitor-hint").map((node) => node.textContent);
  assert.ok(hints.some((text) => text.includes("区间增长 +105")), "给出区间增长量");
  assert.ok(hints.some((text) => text.includes("共 3 个采集点")));

  // 图文作品没有点赞数据，弹窗给出空状态而不是空图。
  const imageTitle = collectByClass(rows[1], "monitor-work-title")[0];
  imageTitle.dispatch("click");
  await settle();
  assert.equal(collectByClass(elements.get("monitorWorkBody"), "monitor-trend-chart").length, 0);
  assert.ok(
    collectByClass(elements.get("monitorWorkBody"), "monitor-hint")
      .some((node) => node.textContent === "第一页监控至少两轮采集后才能生成增长曲线。"),
    "不足两个采集点时给出说明",
  );
}

// 曲线上的快照节点：鼠标移到节点显示该点点赞数，移开消失（行内曲线与弹窗同一套交互）。
{
  const { sandbox, elements } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();

  const collectByClass = (node, className, matches = []) => {
    if (!node) return matches;
    if (node.classList && node.classList.contains(className)) matches.push(node);
    for (const child of node.children || []) collectByClass(child, className, matches);
    return matches;
  };

  const row = elements.get("monitorWorkList").children[0];
  const sparkSvg = collectByClass(row, "monitor-work-spark")[0];
  const sparkTip = collectByClass(row, "monitor-trend-tip")[0];
  const sparkHits = collectByClass(sparkSvg, "monitor-trend-hit");
  const sparkDots = collectByClass(sparkSvg, "monitor-trend-dot");
  assert.equal(sparkTip.hidden, true, "默认不显示点赞气泡");
  assert.equal(sparkHits.length, 3, "每个快照节点都有自己的命中区（likeTrend 三个点）");
  assert.equal(sparkDots.length, 3, "点距够宽时把节点画出来");

  sparkHits[1].dispatch("pointerenter");
  assert.equal(sparkTip.hidden, false, "悬停到节点就显示");
  assert.equal(sparkTip.textContent, "点赞 268 · 较上次 +58", "显示这个节点的点赞数，以及相对上一个节点的增长量");
  assert.equal(sparkDots[1].classList.contains("is-active"), true, "当前节点跟着放大");

  // 第一个节点没有上一个，标成起点而不是编一个增长量。
  sparkHits[0].dispatch("pointerenter");
  assert.equal(sparkTip.textContent, "点赞 210 · 起点");

  // 换到别的节点：气泡内容跟着换，上一个节点取消高亮。
  sparkHits[2].dispatch("pointerenter");
  assert.equal(sparkTip.textContent, "点赞 315 · 较上次 +47");
  assert.equal(sparkDots[1].classList.contains("is-active"), false);
  assert.equal(sparkDots[2].classList.contains("is-active"), true);

  // 曲线默认浅、悬停才加深：颜色声明在 shell 上，两种曲线共用。
  const sparkShell = collectByClass(row, "monitor-work-spark-shell")[0];
  assert.equal(sparkShell.classList.contains("monitor-trend-shell"), true, "行内曲线也带统一的悬停挂钩");

  sparkSvg.dispatch("pointerleave");
  assert.equal(sparkTip.hidden, true, "鼠标离开曲线就消失");
  assert.equal(sparkDots[2].classList.contains("is-active"), false);

  // 弹窗里的曲线是同一套：命中区、圆点、气泡都要在。
  const title = collectByClass(row, "monitor-work-title")[0];
  title.dispatch("click");
  await settle();
  const body = elements.get("monitorWorkBody");
  const chartSvg = collectByClass(body, "monitor-trend-chart")[0];
  const chartTip = collectByClass(body, "monitor-trend-tip")[0];
  const chartHits = collectByClass(chartSvg, "monitor-trend-hit");
  assert.equal(collectByClass(chartSvg, "monitor-trend-dot").length, 3, "弹窗里也画出快照节点");
  assert.equal(chartTip.hidden, true);
  chartHits[2].dispatch("pointerenter");
  assert.equal(chartTip.hidden, false);
  assert.match(chartTip.textContent, /^点赞 315 · 较上次 \+47 · .+/, "弹窗里带上增长量和这个节点的采集时间");
  chartSvg.dispatch("pointerleave");
  assert.equal(chartTip.hidden, true, "弹窗里鼠标离开同样消失");
}

// 未登录时不启动平台任务：点击先弹登录框，而不是提示「已开始」再在后台静默失败。
{
  const { sandbox, elements, requests, toasts } = createSandbox();
  let prompts = 0;
  sandbox.accountModule = { requireLogin: async () => { prompts += 1; return false; } };
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  requests.length = 0;
  toasts.length = 0;

  elements.get("monitorUpdateButton").dispatch("click");
  await settle();
  elements.get("monitorSyncButton").dispatch("click");
  await settle();

  assert.equal(prompts, 2, "更新建议与立即同步都要先问一次登录状态");
  assert.deepEqual(requests, [], "未登录时不该发起平台任务");
  assert.deepEqual(toasts, [], "未登录时不该先提示「已开始」");
  assert.notEqual(elements.get("monitorUpdateLabel").textContent, "生成中…", "未登录时按钮不该停在加载态");
  assert.notEqual(elements.get("monitorSyncLabel").textContent, "同步中…", "未登录时按钮不该停在加载态");
}

// 同步受理通知使用真实全局 toast：即使离开监控页停止轮询，也必须定时收起。
for (const started of [0, 1]) {
  for (const leavePage of [false, true]) {
    const { sandbox, elements } = createSandbox({
      collectOverride: async () => ({ ok: true, status: 200, json: async () => ({ started, running: 1 - started }) }),
    });
    sandbox.monitorModule.onAccountChange("acc-1");
    await settle();
    const timers = new Map();
    let timerId = 0;
    let now = 0;
    let layerOpen = false;
    sandbox.setTimeout = (callback, delay) => {
      timers.set(++timerId, { callback, at: now + delay });
      return timerId;
    };
    sandbox.clearTimeout = id => timers.delete(id);
    sandbox.requestAnimationFrame = callback => callback();
    sandbox.toast = elements.get("toast");
    sandbox.openToastLayer = () => { layerOpen = true; };
    sandbox.closeToastLayer = () => { layerOpen = false; };
    const appSource = fs.readFileSync(new URL("../static/app.js", import.meta.url), "utf8");
    vm.runInContext(appSource.slice(appSource.indexOf("function showToast("), appSource.indexOf("function renderCoverResults(")), sandbox);
    elements.get("monitorSyncButton").dispatch("click");
    await settle();
    assert.equal(sandbox.toast.textContent, started ? "已开始同步 1 位博主" : "已有同步任务在进行");
    assert.ok(layerOpen);
    if (leavePage) {
      elements.get("monitorContent").hidden = true;
      sandbox.dispatch("workspace-module-change", { detail: { module: "account" } });
    }
    // 仅推进通知时限，不运行下一轮监控请求。
    for (now = 0; now <= 2900; now += 20) {
      for (const [id, timer] of [...timers]) {
        if (timer.at <= now) { timers.delete(id); timer.callback(); }
      }
    }
    assert.ok(!sandbox.toast.classList.contains("is-visible"), "同步受理通知不依赖轮询，2.6 秒后自动消失");
    assert.equal(layerOpen, false, "通知退出动画后关闭顶层浮层");
  }
}

// 已登录时照常发起任务，登录检查不改变原有流程。
{
  const { sandbox, elements, requests } = createSandbox();
  sandbox.accountModule = { requireLogin: async () => true };
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  requests.length = 0;

  elements.get("monitorUpdateButton").dispatch("click");
  await settle();
  assert.ok(requests.some((item) => item.url.includes("/recommendations/generate")), "已登录时更新建议照常发起");
}

// 凭证被平台拒绝仍提示重新登录；普通失败显示本轮失败和重试入口。
{
  const reloginCalls = [];
  const bloggersOverride = () => ({
    items: [
      { id: "b1", name: "柱子哥TzFilm", nickname: "柱子哥TzFilm", avatarUrl: "", avatarSrc: "", signature: "", uniqueId: "", followerCount: null, awemeCount: null, note: "", priority: true, enabled: true, intervalMinutes: 360, todayWorkCount: 2, workCount: 2, status: "auth_required", lastError: "请先登录后再使用该功能。", lastErrorCode: "needs_relogin", lastSuccessAt: "", lastSuccessText: "", baselineAt: "" },
      { id: "b2", name: "只讲真话干货", nickname: "只讲真话干货", avatarUrl: "", avatarSrc: "", signature: "", uniqueId: "", followerCount: null, awemeCount: null, note: "", priority: false, enabled: true, intervalMinutes: 360, todayWorkCount: 2, workCount: 2, status: "failed", lastError: "请求失败 HTTP 500", lastErrorCode: "", lastSuccessAt: "", lastSuccessText: "", baselineAt: "" },
    ],
    total: 2, page: 1, pageCount: 1, priorityCount: 1,
  });
  const { sandbox, elements } = createSandbox({ bloggersOverride });
  sandbox.accountModule = { openLogin: () => { reloginCalls.push("open"); } };
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const rows = elements.get("monitorBloggerList").children;
  const relogin = rows[0].children.filter((node) => node.classList && node.classList.contains("monitor-relogin"));
  assert.equal(relogin.length, 1, "凭证失效的博主行给出可点击的重新登录");
  assert.equal(relogin[0].textContent, "登录已失效，请重新登录");
  relogin[0].dispatch("click");
  assert.deepEqual(reloginCalls, ["open"], "点击后直接打开登录框");
  const plain = rows[1].children.filter((node) => node.classList && node.classList.contains("monitor-blogger-error"));
  assert.equal(plain.length, 1);
  assert.equal(plain[0].children[0].textContent, "本次采集失败，");
  assert.equal(plain[0].children[1].textContent, "立即重试");
}

// AI 建议生成失败且属凭证问题：建议区给出可点击的重新登录，而不是后台错误原文。
{
  const reloginCalls = [];
  const { sandbox, elements } = createSandbox({
    overviewOverride: (base) => ({ ...base, recommendation: { ...base.recommendation, status: "failed", error: "请先登录后再使用该功能。", errorCode: "needs_relogin", items: [] } }),
  });
  sandbox.accountModule = { openLogin: () => { reloginCalls.push("open"); } };
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const message = elements.get("monitorAiMessage");
  assert.equal(message.hidden, false);
  const relogin = message.children.filter((node) => node.classList && node.classList.contains("monitor-relogin"));
  assert.equal(relogin.length, 1, "凭证失效时建议区给出重新登录入口");
  relogin[0].dispatch("click");
  assert.deepEqual(reloginCalls, ["open"]);
}



// 真实采集返回 iesdouyin 分享链接，备用入口必须保留完整长 ID。
for (const path of ["video", "slides"]) {
  const collectByClass = (node, name) => [
    ...(node.classList?.contains(name) ? [node] : []),
    ...(node.children || []).flatMap(child => collectByClass(child, name)),
  ];
  const id = "7690297713681796393";
  const original = `https://www.iesdouyin.com/share/${path}/${id}/?region=CN`;
  const { sandbox, elements } = createSandbox({ workShareUrl: original });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  collectByClass(elements.get("monitorWorkList").children[0], "monitor-work-title")[0].dispatch("click");
  await settle();
  const links = elements.get("monitorDetailVideoLinks").children;
  assert.equal(links.length, 2, "真实分享链接显示备用入口");
  assert.equal(links[0].href, original);
  assert.equal(links[1].href, `https://www.douyin.com/jingxuan?modal_id=${id}`);
  assert.equal(links[1].target, "_blank");
}



// 重试非选中博主：独立按钮、请求去重、完成后清除提示；提交失败可再试。
for (const reject of [false, true]) {
  let status = "failed";
  let resolvePost;
  const { sandbox, elements, requests } = createSandbox({
    bloggersOverride: () => ({ items: [
      { id: "b1", name: "一", enabled: true, status: "success", intervalMinutes: 60 },
      { id: "b2", name: "二", enabled: true, status, intervalMinutes: 60, lastError: "旧错误" },
    ], total: 2, page: 1, pageCount: 1 }),
    collectOverride: () => new Promise(resolve => { resolvePost = resolve; }),
  });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  elements.get("monitorBloggerList").children[0].children[0].dispatch("click");
  await settle();
  const row = elements.get("monitorBloggerList").children[1];
  const error = row.children.find(node => node.classList.contains("monitor-blogger-error"));
  const retry = error?.children.find(node => node.tagName === "BUTTON");
  assert.ok(retry, "失败行提供重试按钮");
  for (let parent = retry.parentElement; parent; parent = parent.parentElement) {
    assert.notEqual(parent.tagName, "BUTTON", "不能嵌套按钮");
  }
  retry.dispatch("click");
  retry.dispatch("click");
  await settle();
  const submits = requests.filter(item => item.url.includes("/api/monitor/collect"));
  assert.equal(submits.length, 1, "重复点击只提交一次");
  assert.ok(submits[0].url.includes("bloggerId=b2"));
  assert.ok(submits[0].url.includes("accountId=acc-1"));
  status = reject ? "failed" : "success";
  resolvePost({ ok: !reject, status: reject ? 503 : 200,
    json: async () => reject ? { message: "提交失败" } : { started: 1, running: 0 } });
  for (let i = 0; i < 5; i++) await settle();
  const rows = elements.get("monitorBloggerList").children;
  assert.ok(rows[0].classList.contains("is-active"), "重试不切换选中博主");
  const after = rows[1].children.find(node => node.classList.contains("monitor-blogger-error"));
  if (reject) assert.equal(after.children[1].disabled, false, "提交失败后可再次点击");
  else assert.equal(after, undefined, "成功后旧提示消失");
}

// 阻断状态保留具体原因，不暴露普通重试；运行中没有重试按钮。
{
  const records = [
    { id: "balance", status: "insufficient_balance", lastErrorCode: "insufficient_points", lastError: "积分不足" },
    { id: "legacy", status: "failed", lastErrorCode: "subscription_expired", lastError: "订阅已到期" },
    { id: "running", status: "running" },
    { id: "partial", status: "partial", lastError: "旧错误" },
  ];
  const { sandbox, elements } = createSandbox({ bloggersOverride: () => ({ items: records, total: 4, page: 1, pageCount: 1 }) });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const notices = elements.get("monitorBloggerList").children.map(row => row.children.find(n => n.classList.contains("monitor-blogger-error")));
  assert.equal(notices[0].textContent, "积分不足");
  assert.equal(notices[1].textContent, "订阅已到期");
  assert.equal(notices[2].textContent, "正在采集…");
  for (const notice of notices.slice(0, 3)) assert.equal(notice.children.length, 0);
  assert.equal(notices[3].children[0].textContent, "本次采集未完成，");
}

// Old focus refreshes must not overwrite B, or a new visit to A.
for (const returnToA of [false, true]) {
  const { sandbox, elements } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const originalFetch = sandbox.fetch;
  let release;
  sandbox.fetch = () => new Promise(resolve => { release = resolve; });
  for (const listener of sandbox.listeners.get("focus")) listener();
  sandbox.fetch = originalFetch;
  sandbox.monitorModule.onAccountChange("acc-2");
  await settle();
  if (returnToA) {
    sandbox.monitorModule.onAccountChange("acc-1");
    await settle();
  }
  release({ ok: true, status: 200, json: async () => ({ usage: { todayRequests: 999 }, health: {} }) });
  await settle();
  const health = elements.get("monitorStats").children.at(-1);
  assert.equal(health.children.at(-1).textContent, "今日调用 12 次", "迟到的旧账号响应不能覆盖当前统计");
}

// 订阅阻断时低频刷新；到账事件重新读取列表，隐藏页面不发请求。
{
  let blocked = true;
  const { sandbox, requests, elements } = createSandbox({
    overviewOverride: value => ({ ...value, health: { key: blocked ? "insufficient_balance" : "ok" } }),
    bloggersOverride: () => ({items: [{id: "b", nickname: "恢复测试", status: blocked ? "insufficient_balance" : "idle", lastErrorCode: blocked ? "insufficient_points" : ""}], total: 1}),
  });
  const timers = [];
  sandbox.setTimeout = (fn, delay) => { timers.push({fn, delay}); return timers.length; };
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  assert.ok(timers.some(timer => timer.delay === 60000));
  blocked = false;
  const before = requests.length;
  sandbox.dispatch("subscription-refreshed");
  await settle();
  assert.ok(requests.length > before);
  elements.get("monitorContent").hidden = true;
  const hiddenBefore = requests.length;
  sandbox.dispatch("subscription-refreshed");
  await settle();
  assert.equal(requests.length, hiddenBefore);
}

// 当前分页没有展示被阻断的博主时，概览状态仍保持低频轮询。
{
  const { sandbox } = createSandbox({overviewOverride: value => ({...value, health: {key: "insufficient_balance"}})});
  const delays = [];
  sandbox.setTimeout = (_fn, delay) => { delays.push(delay); return 0; };
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  assert.ok(delays.includes(60000));
}

console.log("frontend monitor: ok");

// 结果待确认使用中性提示，不能显示成任务失败或声称仍在运行。
for (const status of ["pending", "unconfirmed"]) {
  const { sandbox, elements } = createSandbox({
    overviewOverride: (base) => ({ ...base, recommendation: { ...base.recommendation,
      status, error: "上次生成结果未确认，旧建议已保留。", errorCode: "status_pending" } }),
  });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const message = elements.get("monitorAiMessage");
  assert.equal(message.hidden, false);
  assert.equal(message.classList.contains("is-error"), false);
  assert.ok(message.textContent.includes("结果未确认"));
}

// Original-source actions use the account-scoped detail endpoint and preserve zero metrics.
{
  const { sandbox, elements, requests, calls } = createSandbox({ overviewOverride: base => ({ ...base, recommendation: { ...base.recommendation, items: [{ key: "source", schemaVersion: 2, title: "原标题", sourceWorkId: "w1", sourceWork: { title: "原标题", bloggerName: "原作者", publishedText: "今天", kind: "video", shareUrl: "https://www.douyin.com/video/111", metrics: { likes: 0, comments: null } } }] } }) });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const card = elements.get("monitorRecommendations").children[0];
  assert.equal(card.children[1].textContent, "原标题");
  assert.equal(card.children[2].children[1].children[0].children[0].textContent, "0");
  assert.equal(card.children[2].children[1].children[1].children[0].textContent, "暂无数据");
  const actions = card.children.find(node => node.tagName === "FOOTER").children;
  assert.deepEqual(actions.map(node => node.textContent), ["加入选题", "拆解视频", "作品详情", "推荐依据"]);
  actions[1].dispatch("click");
  await settle();
  assert.ok(requests.some(item => item.url.includes("/works/w1?accountId=acc-1")));
  assert.equal(calls.breakdown.length, 1);
  actions[3].dispatch("click");
  sandbox.monitorModule.onAccountChange("acc-2");
  assert.equal(elements.get("monitorAnalysisModal").hidden, true);
}

// Stale detail, adoption and dismiss errors cannot reopen modals or report into another account.
for (const action of ["detail", "adopt", "dismiss"]) {
  const { sandbox, elements, toasts } = createSandbox({ overviewOverride: base => ({ ...base, recommendation: { items: [{ key: "source", sourceWorkId: "w1", title: "原".repeat(200), sourceWork: { title: "原".repeat(200), kind: "video", shareUrl: "https://www.douyin.com/video/1" } }] } }) });
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const originalFetch = sandbox.fetch;
  let rejectRequest;
  sandbox.fetch = (url, options) => {
    if ((action === "detail" && String(url).includes("/works/w1?")) ||
        (action === "adopt" && (String(url).includes("/topic") || String(url).includes("/adopt"))) ||
        (action === "dismiss" && String(url).includes("/dismiss"))) {
      return new Promise((resolve, reject) => { rejectRequest = reject; });
    }
    return originalFetch(url, options);
  };
  const card = elements.get("monitorRecommendations").children[0];
  const actions = card.children.find(node => node.tagName === "FOOTER").children;
  if (action === "detail") actions[2].dispatch("click");
  if (action === "adopt") {
    actions[0].dispatch("click");
    assert.equal(elements.get("monitorTopicTitleInput").value.length, 200);
    assert.equal(elements.get("monitorTopicTitleInput").getAttribute("maxlength"), null);
    elements.get("monitorTopicConfirmButton").dispatch("click");
  }
  if (action === "dismiss") {
    actions[3].dispatch("click");
    assert.equal(elements.get("monitorAnalysisCloseButton").focused, true);
    elements.get("monitorAnalysisBody").children[0].children.find(node => node.textContent === "暂不考虑").dispatch("click");
  }
  await settle();
  assert.ok(rejectRequest, `request started: ${action}`);
  sandbox.monitorModule.onAccountChange("acc-2");
  rejectRequest(new Error("stale-request-error"));
  await settle();
  assert.equal(elements.get("monitorWorkModal").hidden, true);
  assert.equal(elements.get("monitorAnalysisModal").hidden, true);
  assert.equal(elements.get("monitorTopicModal").hidden, true);
  assert.ok(!toasts.some(toast => String(toast.message).includes("stale-request-error")));
  assert.ok(!elements.get("monitorTopicError").textContent.includes("stale-request-error"));
}

// The most recent detail request wins, including within the same account.
{
  const { sandbox, elements } = createSandbox();

  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const pending = [];
  const originalFetch = sandbox.fetch;
  sandbox.fetch = (url, options) => String(url).includes("/works/w1?")
    ? new Promise(resolve => pending.push(resolve)) : originalFetch(url, options);
  const row = elements.get("monitorWorkList").children[0];
  const find = node => node.classList?.contains("monitor-work-title") ? node : (node.children || []).map(find).find(Boolean);
  const title = find(row);
  title.dispatch("click");
  title.dispatch("click");
  await settle();
  assert.equal(pending.length, 2);
  const response = title => ({ ok: true, status: 200, json: async () => ({ id: "w1", title, kind: "video", metrics: {}, snapshots: [] }) });
  pending[1](response("最新详情"));
  await settle();
  pending[0](response("过时详情"));
  await settle();
  assert.equal(elements.get("monitorWorkTitle").textContent, "最新详情");
}

// Ignored history remains discoverable after active recommendations are replaced.
{
  const { sandbox, elements, requests } = createSandbox({ overviewOverride: () => ({ keywords: [], groups: [], trends: [], recommendation: { generatedAt: "2026-10-12", items: [], dismissedItems: [{ key: "old", title: "历史原标题", dismissed: true }] } }) });

  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const trigger = elements.get("monitorDismissedRecommendationsButton");
  assert.equal(trigger.hidden, false);
  trigger.dispatch("click");
  const row = elements.get("monitorAnalysisBody").children[0];
  assert.equal(row.children[0].textContent, "历史原标题");
  row.children[1].dispatch("click");
  await settle();
  assert.ok(requests.some(request => request.url.includes("/old/restore")));
  await settle();
  assert.equal(trigger.focused, true);
}

// A same-account list refresh must not suppress a successful topic POST.
{
  const { sandbox, elements, calls, toasts } = createSandbox();
  sandbox.monitorModule.onAccountChange("acc-1");
  await settle();
  const originalFetch = sandbox.fetch;
  let resolvePost;
  sandbox.fetch = (url, options) => String(url).includes("/topic") && options?.method === "POST"
    ? new Promise(resolve => { resolvePost = resolve; }) : originalFetch(url, options);
  elements.get("monitorRecommendations").children[0].children.find(node => node.tagName === "FOOTER").children[0].dispatch("click");
  elements.get("monitorTopicConfirmButton").dispatch("click");
  elements.get("monitorBloggerTabs").children[1].dispatch("click");
  await settle();
  resolvePost({ ok: true, status: 200, json: async () => ({}) });
  await settle();
  assert.equal(elements.get("monitorTopicModal").hidden, true);
  assert.equal(calls.topicInvalidations, 1);
  assert.ok(toasts.some(toast => toast.message.includes("已加入选题")));
}

// 拆解页定位已有博主只读取本地视图，不触发采集。
{
  const {sandbox, requests, calls} = createSandbox();
  sandbox.monitorModule.onAccountChange('acc-1');
  await settle();
  requests.length = 0;
  sandbox.monitorModule.openBlogger('acc-2', 'b1', '作者');
  assert.equal(calls.moduleSwitch.length, 0);
  sandbox.monitorModule.openBlogger('acc-1', 'b1', '作者');
  assert.equal(calls.moduleSwitch.at(-1), 'monitor');
  sandbox.dispatch('workspace-module-change', {detail:{module:'monitor'}});
  await settle();
  assert.ok(requests.some(r=>r.url.includes('/api/monitor/works?') && r.url.includes('bloggerId=b1')));
  assert.ok(requests.every(r=>!r.options.method || r.options.method === 'GET'));
}
