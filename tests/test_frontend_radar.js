/* 雷达模块：订阅区渲染、三行作品行、低粉爆款标签位置、分段切换与 AI 建议的前端契约。 */
import assert from "node:assert/strict";
import fs from "node:fs";
import vm from "node:vm";

const source = fs.readFileSync(new URL("../static/radar.js", import.meta.url), "utf8");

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
    this.checked = false;
    this.parentElement = null;
  }

  get className() { return [...this.classList.values].join(" "); }
  set className(next) { this.classList.values = new Set(String(next).split(/\s+/).filter(Boolean)); }
  get childElementCount() { return this.children.length; }

  addEventListener(type, listener) {
    const list = this.listeners.get(type) || [];
    list.push(listener);
    this.listeners.set(type, list);
  }

  dispatch(type, event = {}) {
    for (const listener of this.listeners.get(type) || []) listener({ target: this, preventDefault() {}, stopPropagation() {}, ...event });
  }

  click() { this.dispatch("click"); }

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
  removeAttribute(name) { this.attributes.delete(name); }
  focus() { this.focused = true; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  /** 递归找出所有带指定 class 的后代，便于断言「标签在第几行」。 */
  findAll(className) {
    const found = [];
    const walk = (node) => {
      for (const child of node.children || []) {
        if (child.classList && child.classList.contains(className)) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
}

function createSandbox({ worksOverride = null, overviewOverride = null, failPath = null } = {}) {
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
    hidden: false,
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
      if (!elements.has(id)) elements.set(id, new FakeElement("div", id));
      return elements.get(id);
    },
    createElement(tag) { return new FakeElement(tag); },
    createElementNS(namespace, tag) { return new FakeElement(tag); },
    createTextNode(text) { return { textContent: String(text) }; },
    querySelector(selector) {
      const match = /^\[data-radar-picker="([^"]+)"\] \.topics-select-control$/.exec(String(selector));
      return match ? pickerHost(match[1]) : null;
    },
    querySelectorAll() { return []; },
  };

  for (const id of ["radarTrendSubscribeModal", "radarKeywordModal", "radarSettingsModal", "radarDetailModal", "radarTopicModal", "radarAnalysisModal"]) {
    document.getElementById(id).className = "prompt-modal";
    document.getElementById(id).hidden = true;
  }
  document.getElementById("radarContent").hidden = true;
  const pickerInputs = {
    day: "radarDaySelect",
    filter: "radarFilterSelect",
    keywordKind: "radarKeywordKindSelect",
    topicWeek: "radarTopicWeekSelect",
    topicCategory: "radarTopicCategorySelect",
    topicFormat: "radarTopicFormatSelect",
  };
  for (const id of Object.values(pickerInputs)) document.getElementById(id);
  // 表单控件在真实页面里是静态节点；测试里预建同样的节点，断言才能直接读值。
  for (const id of [
    "radarCollectEnabled", "radarCollectTimeInput", "radarAiEnabled", "radarAiTimeInput", "radarKeywordTimeInput",
    "radarKeywordInput", "radarKeywordGroupInput", "radarKeywordModalError",
    "radarTopicTitleInput", "radarTopicOutlineInput", "radarTopicError",
    "radarSettingsError", "radarSettingsUsage",
  ]) {
    document.getElementById(id);
  }
  document.getElementById("radarDaySelect").value = "all";
  document.getElementById("radarFilterSelect").value = "all";
  document.getElementById("radarKeywordKindSelect").value = "normal";
  document.getElementById("radarTopicCategorySelect").value = "daily";
  document.getElementById("radarTopicFormatSelect").value = "video";
  document.getElementById("radarKeywordTimeInput").value = "09:00";
  document.getElementById("radarAiTimeInput").value = "10:30";

  const requests = [];
  const toasts = [];
  const calls = { moduleSwitch: [], breakdown: [] };
  const alerts = [];
  let confirmAnswer = true;

  const baseOverview = () => ({
    accountId: "acc-1",
    keywordCount: 2,
    enabledKeywordCount: 2,
    todayNewCount: 5,
    lowFansCount: 1,
    savedCount: 1,
    lastSuccessText: "今天 09:05",
    health: { key: "ok", label: "雷达正常", tone: "ok" },
    settings: { collectEnabled: true, aiEnabled: true, aiDailyTime: "10:30" },
    usage: { requests: 9, todayRequests: 9, chargedTotalPoints: '0.810', chargedTodayPoints: '0.810', todayBreakdown: { search: 6, lowfans: 2, trend: 1 }, costs: {} },
    groups: [{ name: "AI 编程", count: 1 }, { name: "视频制作", count: 1 }],
    keywords: [
      {
        id: "k1", text: "Codex", kind: "key", kindLabel: "重点", group: "AI 编程", enabled: true, dailyTime: "09:00",
        workCount: 3, lowFansCount: 0, todayNewCount: 2, suggestions: ["Codex 更新", "Codex 教程"],
        trend: { items: [{ keyword: "Codex 更新", score: 92, trends: ["上升"] }], updatedAt: "", updatedText: "今天 09:05", status: "success", error: "" },
        collection: { status: "success", lastAttemptAt: "", lastSuccessAt: "", lastSuccessText: "今天 09:05", lastError: "", nextCheckAt: "", nextCheckText: "", window: "day", windowLabel: "最近一天", pages: 1, requests: 1, imported: 0, added: 2, lowFansAdded: 0, gapNote: "", truncated: false, planWindow: "day", planWindowLabel: "最近一天", planPages: 1, planMode: "daily" },
      },
      {
        id: "k2", text: "自动剪辑", kind: "normal", kindLabel: "普通", group: "视频制作", enabled: true, dailyTime: "09:00",
        workCount: 1, lowFansCount: 1, todayNewCount: 1, suggestions: [],
        trend: { items: [], updatedAt: "", updatedText: "", status: "idle", error: "" },
        collection: { status: "success", lastAttemptAt: "", lastSuccessAt: "", lastSuccessText: "", lastError: "", nextCheckAt: "", nextCheckText: "", window: "week", windowLabel: "最近七天", pages: 3, requests: 3, imported: 6, added: 6, lowFansAdded: 1, gapNote: "", truncated: false, planWindow: "day", planWindowLabel: "最近一天", planPages: 1, planMode: "daily" },
      },
    ],
    trends: [
      { keywordId: "k1", keyword: "Codex", group: "AI 编程", updatedAt: "", updatedText: "今天 09:05", items: [{ keyword: "Codex 更新", score: 92, trends: ["上升"] }] },
    ],
    recommendation: {
      items: [
        { key: "r1", title: "Codex 更新，新手先试哪一步", reason: "适合用具体任务解释新功能。", angle: "用一个真实需求演示。", audience: "新手创作者", evidence: "事实：4 条相关内容。", priority: "primary", references: [{ id: "w1", title: "作品 w1", authorName: "作者甲", publishedText: "今天 09:20", lowFans: false }], topicId: "" },
        { key: "r2", title: "粉丝少也能讲清自动剪辑", reason: "案例结构可复用。", angle: "拆开头和结果。", audience: "新手", evidence: "事实：3 条。", priority: "worth", references: [], topicId: "" },
        { key: "r3", title: "视频生成工具怎么选", reason: "按任务选择。", angle: "三种场景。", audience: "新手", evidence: "事实：5 条。", priority: "backup", references: [], topicId: "" },
        { key: "r4", title: "第四条建议", reason: "补充方向。", angle: "补充角度。", audience: "新手", evidence: "事实：1 条。", priority: "backup", references: [], topicId: "" },
      ],
      generatedAt: "2026-09-21T01:05:00+00:00",
      generatedText: "今天 09:05",
      message: "最近 7 天采集到的雷达作品",
      scope: "最近 7 天采集到的雷达作品",
      job: { status: "success", error: "", lastRunAt: "", lastRunText: "", lastRunDay: "" },
    },
  });

  const works = () => ({
    items: [
      {
        id: "w1", title: "普通人也能搭建的自动剪辑工作流", kind: "video", coverSrc: "/api/radar/covers/w1", coverUrl: "https://c",
        shareUrl: "https://www.douyin.com/video/w1", publishedAt: "2026-09-21T01:00:00+00:00", publishedText: "今天 09:00",
        discoveredAt: "2026-09-21T01:01:00+00:00", durationSeconds: 564, imageCount: 0, authorName: "剪辑实验室", authorFollowers: 2180,
        metrics: { likes: 16000, comments: 286, shares: null }, hasMetrics: true, keywords: ["自动剪辑"], sources: ["lowfans"],
        lowFans: true, baseline: false, imported: false, isNew: true, saved: false, read: false, topicId: "", snapshotCount: 2, statsUpdatedAt: "",
      },
      {
        id: "w2", title: "用 Codex 做一个效率小工具", kind: "video", coverSrc: "/api/radar/covers/w2", coverUrl: "https://c",
        shareUrl: "https://www.douyin.com/video/w2", publishedAt: "2026-09-20T01:00:00+00:00", publishedText: "昨天 09:00",
        discoveredAt: "2026-09-20T01:01:00+00:00", durationSeconds: 663, imageCount: 0, authorName: "小白开发日记", authorFollowers: 3620,
        metrics: { likes: 21000, comments: 412, shares: 30 }, hasMetrics: true, keywords: ["Codex"], sources: ["search"],
        lowFans: false, baseline: false, imported: false, isNew: false, saved: true, read: true, topicId: "", snapshotCount: 1, statsUpdatedAt: "",
      },
    ],
    total: 18, page: 1, pageCount: 2, pageSize: 10, tab: "lowfans", filter: "all", day: "7d",
  });

  const sandbox = {
    console,
    document,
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
    clearInterval: () => {},
    setInterval: () => 0,
    confirm: () => confirmAnswer,
    alert: (message) => alerts.push(message),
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
  sandbox.showToast = (message, type = "info") => toasts.push({ message, type });
  sandbox.selectWorkspaceModule = (module) => { calls.moduleSwitch.push(module); };
  sandbox.breakdownModule = { start: async (shareText) => { calls.breakdown.push(shareText); } };

  sandbox.fetch = async (url, options = {}) => {
    const request = { url: String(url), method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null };
    requests.push(request);
    const path = request.url.split("?")[0];
    const query = new URLSearchParams(request.url.split("?")[1] || "");
    if (failPath && path.endsWith(failPath.path)) {
      return { ok: false, status: failPath.status, json: async () => ({ detail: failPath.detail }) };
    }
    if (path.endsWith("/api/radar/overview")) {
      return { ok: true, status: 200, json: async () => (overviewOverride ? overviewOverride(query) : { ...baseOverview(), accountId: query.get("accountId") }) };
    }
    if (path.endsWith("/api/radar/works") && request.method === "GET") {
      const data = worksOverride ? worksOverride(query) : works();
      return { ok: true, status: 200, json: async () => ({ ...data, tab: query.get("tab") || "latest", day: query.get("day") || "7d", filter: query.get("filter") || "all" }) };
    }
    if (path.includes("/api/radar/works/") && request.method === "GET") {
      const workId = path.split("/").pop();
      const found = works().items.find((item) => item.id === workId) || works().items[0];
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ...found,
          snapshots: [
            { at: "2026-09-20T09:00:00+00:00", metrics: { likes: 9000, comments: 180, shares: null } },
            { at: "2026-09-21T01:05:00+00:00", metrics: { likes: 12000, comments: 260, shares: null } },
          ],
        }),
      };
    }
    if (path.endsWith("/read")) return { ok: true, status: 200, json: async () => ({ changed: 1 }) };
    if (path.endsWith("/saved")) return { ok: true, status: 200, json: async () => ({ saved: true }) };
    if (path.endsWith("/api/radar/collect")) return { ok: true, status: 200, json: async () => ({ started: 2, running: 0 }) };
    if (path.endsWith("/suggest")) return { ok: true, status: 200, json: async () => ({ words: ["Codex 教程"] }) };
    return { ok: true, status: 200, json: async () => ({ started: "started" }) };
  };

  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "static/radar.js" });
  return { sandbox, requests, toasts, alerts, calls, elements, document, pickerHosts: hosts, setConfirm: (value) => { confirmAnswer = value; } };
}

const settle = async () => {
  // 一次渲染要跨过 fetch → json() → 渲染几层 await，ticks 给足再断言。
  for (let index = 0; index < 60; index += 1) await Promise.resolve();
};

// A delayed account A response must not overwrite B, including A -> B -> A.
{
  const pending = [];
  const { sandbox, elements } = createSandbox({ overviewOverride: (query) => new Promise((resolve) => {
    pending.push({ account: query.get("accountId"), resolve });
  }) });
  elements.get("radarContent").hidden = false;
  const cost = () => elements.get("radarStatusText").findAll("radar-stat-value").at(-1)?.textContent;
  sandbox.radarModule.onAccountChange("a");
  await settle();
  pending[0].resolve({ accountId: "a", usage: { chargedTotalPoints: "12.300", syncStatus: "ready" } });
  await settle();
  assert.equal(cost(), "12.3");
  sandbox.radarModule.onAccountChange("b");
  assert.equal(cost(), "核对中", "switch clears old account amount immediately");
  await settle();
  sandbox.radarModule.onAccountChange("a");
  await settle();
  pending[2].resolve({ accountId: "a", usage: { chargedTotalPoints: "4.001", syncStatus: "ready" } });
  await settle();
  pending[1].resolve({ accountId: "b", usage: { chargedTotalPoints: "99.000", syncStatus: "ready" } });
  await settle();
  assert.equal(cost(), "4.001");
}

// A failed read retains only the active account's verified amount; logout clears it.
{
  const pending = [];
  const { sandbox, elements } = createSandbox({ overviewOverride: () => new Promise(resolve => pending.push(resolve)) });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("a");
  await settle();
  sandbox.radarModule.onAccountChange("b");
  await settle();
  sandbox.radarModule.onAccountChange("a");
  await settle();
  pending[2]({ accountId: "a", usage: { chargedTotalPoints: "4.001" } });
  await settle();
  pending[0]({ accountId: "a", usage: { chargedTotalPoints: "99.000" } });
  pending[1]({ accountId: "b", usage: { chargedTotalPoints: "88.000" } });
  await settle();
  assert.equal(elements.get("radarStatusText").findAll("radar-stat-value").at(-1).textContent, "4.001");
}

// A failed read retains only the active account's verified amount; logout clears it.
{
  const { sandbox, elements } = createSandbox({ overviewOverride: () => ({
    usage: { chargedTotalPoints: "3.201", syncStatus: "ready" },
  }) });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("a");
  await settle();
  sandbox.fetch = async () => { throw new Error("offline"); };
  sandbox.dispatch("focus");
  await settle();
  const stats = elements.get("radarStatusText");
  assert.equal(stats.findAll("radar-stat-value").at(-1).textContent, "3.201");
  assert.ok(stats.findAll("radar-stat-note").some(node => node.textContent.includes("更新失败")));
  sandbox.radarModule.clearSession();
  assert.equal(stats.findAll("radar-stat-value").at(-1).textContent, "核对中");
}

for (const [usage, expected] of [
  [{ chargedTotalPoints: null, syncStatus: "syncing" }, "核对中"],
  [{ chargedTotalPoints: null, syncStatus: "error" }, "—"],
  [{ chargedTotalPoints: "0.000", syncStatus: "ready" }, "0"],
  [{ chargedTotalPoints: "3.201", syncStatus: "error" }, "3.201"],
]) {
  const { sandbox, elements } = createSandbox({ overviewOverride: () => ({ usage }) });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("a");
  await settle();
  assert.equal(elements.get("radarStatusText").findAll("radar-stat-value").at(-1).textContent, expected);
}

// Incremental loading: four rows per request, append in place, no page controls.
{
  const records=Array.from({length:45},(_,i)=>({id:'batch-'+i,title:'作品 '+i,metrics:{},sources:['search']}));
  const {sandbox,elements,requests}=createSandbox({worksOverride:query=>{
    const offset=Number(query.get('offset')||0),size=Number(query.get('pageSize'));
    return {items:records.slice(offset,offset+size),total:records.length,nextOffset:Math.min(records.length,offset+size),hasMore:offset+size<records.length};
  }});
  elements.get('radarWorkList').clientWidth=1100;
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  const lastQuery=()=>new URL(requests.filter(r=>r.url.includes('/api/radar/works?')).at(-1).url,'http://test').searchParams;
  assert.equal(lastQuery().get('pageSize'),'20');
  assert.equal(elements.get('radarWorkList').children.length,20);
  const first=elements.get('radarWorkList').children[0];
  elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(lastQuery().get('offset'),'20');
  assert.equal(elements.get('radarWorkList').children.length,40);
  assert.equal(elements.get('radarWorkList').children[0],first);
  // A narrower viewport changes the next batch without skipping records.
  elements.get('radarWorkList').clientWidth=330;
  elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(lastQuery().get('pageSize'),'4');
  assert.equal(lastQuery().get('offset'),'40');
  assert.equal(elements.get('radarWorkList').children.length,44);
  elements.get('radarViewTabs').children[1].click();
  elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(elements.get('radarWorkList').children.length,45);
  assert.equal(elements.get('radarLoadMoreButton').disabled,true);
  assert.equal(elements.get('radarLoadMoreButton').textContent,'已全部加载');
  assert.equal(elements.get('radarFeedTotal').textContent,'已加载 45 条 · 共 45 条');
  // Background refresh must keep the entire loaded prefix and existing card nodes.
  sandbox.radarModule.onSessionChange();await settle();
  assert.equal(elements.get('radarWorkList').children.length,45);
  assert.equal(elements.get('radarWorkList').children[0],first);
  elements.get('radarKeywordFilters').children[1].click();await settle();
  assert.equal(lastQuery().get('offset'),'0');
  assert.equal(elements.get('radarWorkList').children.length,4);
}

// 模块注册：进入雷达后按当前账号拉取概览与作品列表。
{
  const { sandbox, requests, elements } = createSandbox();
  assert.equal(typeof sandbox.radarModule?.onAccountChange, "function", "radar.js 必须注册 window.radarModule");
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const overviewRequest = requests.find((request) => request.url.includes("/api/radar/overview"));
  assert.ok(overviewRequest, "应请求雷达概览");
  assert.ok(overviewRequest.url.includes("accountId=acc-1"), "概览请求必须带当前账号");
  assert.ok(requests.some((request) => request.url.includes("/api/radar/works")), "应请求作品列表");
  const stats = elements.get("radarStatusText");
  assert.deepEqual(stats.findAll("radar-stat-label").map((node) => node.textContent), ["订阅数", "今日新发现条数", "最近同步时间", "累计消耗积分"]);
  assert.deepEqual(stats.findAll("radar-stat-value").map((node) => node.textContent), ["2", "5", "09:05", "0.81"]);
  assert.equal(stats.children[3].hidden, true);
  assert.equal(stats.children[3].style.display, "none");
  assert.equal(stats.findAll("radar-stat-note")[0].textContent, "今天");
}

// 上游失败：只显示后端给的中性文案，不回落到可能带上游名字的错误码。
{
  const { sandbox, elements } = createSandbox({
    failPath: { path: "/api/radar/works", status: 502, detail: { code: "data_service_request_failed" } },
  });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const message = elements.get("radarFeedMessage").textContent;
  assert.equal(message, "请求失败", "只展示后端中性文案");
  assert.equal(message.includes("data_service"), false, "页面不能出现上游品牌");
}

// 作品行：缩略图与操作区沿用监控页，信息固定三行；低粉爆款与关键词并排在第二行。
{
  const { sandbox, elements, requests } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const rows = elements.get("radarWorkList").children;
  assert.equal(rows.length, 2);
  const [first] = rows;
  const thumb = first.children[0];
  assert.ok(thumb.classList.contains("radar-thumb"), "缩略图必须使用与监控页一致的行内缩略图结构");
  assert.equal(thumb.classList.contains("is-placeholder"), false, "有封面时不应显示占位");
  const copy = first.children[1];
  assert.equal(copy.classList.contains("radar-work-copy"), true);
  // 三行：标题 / 作者+时间+标签 / 指标。
  assert.equal(copy.children.length, 3, "视频信息固定三行");
  assert.equal(copy.children[0].className, "radar-work-title");
  assert.ok(copy.children[1].classList.contains("radar-work-meta"), "第二行放作者、时间和标签");
  assert.ok(copy.children[2].classList.contains("radar-work-metrics"), "第三行放指标");
  const meta = copy.children[1];
  const metaText = meta.children.map((node) => node.textContent).join("|");
  assert.ok(metaText.includes("剪辑实验室"), "第二行要有作者");
  assert.ok(metaText.includes("今天 09:00"), "第二行要有发布时间");
  const metaTags = meta.children.filter((node) => node.classList.contains("radar-tag") || node.classList.contains("radar-chip"));
  assert.deepEqual(
    metaTags.map((node) => node.textContent),
    ["低粉爆款", "自动剪辑", "新发现"],
    "低粉爆款、关键词与新发现标记必须并排在第二行，不单独占一行"
  );
  // 整行里不存在第四个信息行：标签不会跑到独立行去。
  const outsideMeta = first.findAll("radar-tag").filter((node) => node.parentElement !== meta);
  assert.deepEqual(outsideMeta, [], "标签不能在第二行之外再出现一次");
  const metricsText = copy.children[2].children.map((node) => node.textContent).join("|");
  assert.ok(metricsText.includes("粉丝 2,180"), "指标行显示粉丝数");
  assert.ok(metricsText.includes("点赞 1.6 万"), "指标行显示点赞数");
  assert.ok(!metricsText.includes("分享"), "接口没返回的指标不要补零显示");
  const actions = first.children[2];
  assert.deepEqual(
    actions.children.map((node) => node.textContent),
    ["加入选题", "拆解视频", "收藏"]
  );
  assert.deepEqual(actions.children.map((node) => node.classList.contains("radar-compact-action")), [true, true, true]);
}

// 低粉爆款作品带平台标签；普通作品不显示该标签。
{
  const { sandbox, elements } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const rows = elements.get("radarWorkList").children;
  const secondMeta = rows[1].children[1].children[1];
  assert.equal(secondMeta.findAll("radar-tag-lowfans").length, 0, "非低粉爆款作品不应显示该标签");
  assert.ok(secondMeta.classList.contains("radar-work-meta"));
}

// 分段控件：切到低粉爆款会按新类型重新取列表。
{
  const { sandbox, elements, requests } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const tabs = elements.get("radarTabs").children;
  assert.deepEqual(tabs.map((node) => node.textContent), ["全部", "最新视频", "低粉爆款"]);
  assert.equal(tabs[0].classList.contains("is-active"), true, "默认选中全部");
  tabs[2].click();
  await settle();
  const last = requests.filter((request) => request.url.includes("/api/radar/works")).pop();
  assert.ok(last.url.includes("tab=lowfans"), "切换后按低粉爆款取数");
  assert.equal(elements.get("radarTabs").children[2].classList.contains("is-active"), true);
}

// 关注方向筛选与状态筛选都只查本地数据。
{
  const { sandbox, elements, requests, pickerHosts } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const keywords = elements.get("radarKeywordFilters").children;
  assert.deepEqual(keywords.map((node) => node.textContent), ["全部", "Codex", "自动剪辑"]);
  keywords[1].click();
  await settle();
  assert.ok(requests.some(request => request.url.includes("keywordIds=k1")), "按关键词筛选真实作品");
  assert.equal(elements.get("radarKeywordList").children.length, 2, "管理列表保留全部关键词");
  // 状态筛选走项目自有的浮层控件（不是原生 select），选项点击后才触发查询。
  const filterMenu = elements.get("radarFilterTabs");
  const savedOption = filterMenu.children.find((node) => node.dataset.value === "saved");
  assert.ok(savedOption, "状态筛选使用项目自有的浮层控件");
  savedOption.click();
  await settle();
  assert.ok(requests.some((request) => request.url.includes("filter=saved")), "状态筛选会带上 filter");
}

// AI 建议：首屏三条，标签与依据可展开，更多建议切换展开。
{
  const { sandbox, elements } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const cards = elements.get("radarRecommendations").children;
  assert.equal(cards.length, 3, "首屏显示三条建议");
  assert.equal(elements.get("radarAiMeta").textContent.includes("生成于 今天 09:05"), true);
  assert.equal(elements.get("radarAiMoreButton").hidden, false, "多于三条时提供更多建议入口");
  elements.get("radarAiMoreButton").click();
  assert.equal(elements.get("radarRecommendations").children.length, 4, "展开后显示全部建议");
}

// 建议卡三项核心信息直接展示。
{
  const { sandbox, elements } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const card = elements.get("radarRecommendations").children[0];
  const head = card.children[0];
  assert.equal(head.classList.contains("radar-recommendation-head"), true);
  assert.equal(head.children[0].textContent, "优先推荐");
  assert.equal(head.children[2].textContent, "01", "第二张卡要显示序号");
  assert.equal(card.children[1].className, "radar-recommendation-title");
  const info = card.children[3];
  assert.equal(info.className, "radar-recommendation-info");
  assert.deepEqual(info.children.map((row) => row.children[0].textContent), ["推荐理由", "我的切入角度"]);
  assert.equal(info.children[1].children[1].textContent, "用一个真实需求演示。");


}

// 推荐依据默认折叠，包含补充依据与参考作品。
{
  const { sandbox, elements } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const card = elements.get("radarRecommendations").children[0];
  card.children.find(node => node.tagName === "FOOTER").children[3].click();
  assert.equal(elements.get("radarAnalysisModal").hidden, false);
  const details = elements.get("radarAnalysisBody").children[0];
  const links = details.findAll("radar-evidence-link");
  assert.equal(links.length, 1);
  assert.equal(links[0].textContent, "作品 w1");
  links[0].click();
  await settle();
  assert.equal(elements.get("radarDetailModal").hidden, false, "点参考作品打开详情");
  assert.equal(elements.get("radarAnalysisModal").hidden, true, "详情打开时隐藏底层依据弹窗");
  assert.equal(elements.get("radarDetailCloseButton").focused, true);
  elements.get("radarDetailCloseButton").click();
  assert.equal(card.children.find(node => node.tagName === "FOOTER").children[3].focused, true);
}

// 一键更新与单关键词更新都走后端任务，并给出提示。
{
  const box = createSandbox();
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  box.elements.get("radarSyncButton").click();
  await settle();
  assert.ok(box.requests.some((request) => request.url.endsWith("/api/radar/collect")), "立即更新应调用整账号更新接口");
  assert.ok(box.toasts.some((entry) => entry.message.includes("已开始更新")), "更新要有反馈");
  const update = box.elements.get("radarKeywordList").children[0].findAll("radar-text-button").find((node) => node.textContent === "立即更新");
  update.click();
  await settle();
  assert.ok(box.requests.some((request) => request.url.includes("/api/radar/keywords/k1/collect")), "单关键词也要能单独更新");
}

// 收藏与取消订阅：写接口带账号，收藏态即时回显。
{
  const { sandbox, elements, requests, toasts } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const saveButton = elements.get("radarWorkList").children[0].children[2].children[2];
  assert.equal(saveButton.textContent, "收藏");
  saveButton.click();
  await settle();
  const saved = requests.find((request) => request.url.includes("/saved"));
  assert.ok(saved && saved.body.accountId === "acc-1", "收藏请求必须带账号");
  assert.equal(saved.body.saved, true);
  const list = elements.get("radarKeywordList").children;
  const removeButton = list[0].findAll("radar-text-button").find((node) => node.textContent === "取消订阅");
  removeButton.click();
  await settle();
  assert.ok(requests.some((request) => request.method === "DELETE" && request.url.includes("/api/radar/keywords/k1")));
}

// 关闭采集设置与暂停订阅都要反映到后端。
{
  const { sandbox, elements, requests } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  elements.get("radarSettingsButton").click();
  assert.equal(elements.get("radarSettingsModal").hidden, false, "打开采集设置");
  // 打开弹窗会按服务端值回填，这里再改成本次要保存的内容。
  elements.get("radarCollectEnabled").checked = false;
  elements.get("radarAiEnabled").checked = true;
  elements.get("radarAiTimeInput").value = "11:00";
  elements.get("radarSettingsConfirmButton").click();
  await settle();
  const saved = requests.find((request) => request.url.endsWith("/api/radar/settings") && request.method === "PUT");
  assert.ok(saved, "保存采集设置");
  assert.equal(saved.body.collectEnabled, false);
  assert.equal(saved.body.collectDailyTime, "09:00");
  assert.equal(Object.hasOwn(saved.body, "aiDailyTime"), false, "采集设置不再覆盖统一选题的生成时间");
  assert.equal(Object.hasOwn(saved.body, "aiEnabled"), false, "采集设置不再覆盖统一选题的生成开关");
}

// 联想的收费调用只在用户点「联想」时触发。
{
  const { sandbox, elements, requests } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  assert.equal(requests.filter((request) => request.url.includes("/suggest")).length, 0, "进入页面不自动调用联想");
  const suggest = elements.get("radarKeywordList").children[1].findAll("radar-text-button").find((node) => node.textContent === "联想");
  suggest.click();
  await settle();
  assert.ok(requests.some((request) => request.url.includes("/api/radar/keywords/k2/suggest")));
}

// 详情弹窗展示指标快照，并提供加入选题入口。
{
  const { sandbox, elements, requests } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const title = elements.get("radarWorkList").children[0].children[1].children[0];
  title.click();
  await settle();
  assert.equal(elements.get("radarDetailModal").hidden, false, "点标题打开详情");
  assert.ok(requests.some((request) => request.url.includes("/api/radar/works/w1?")), "详情按账号取作品");
  assert.ok(requests.some((request) => request.url.includes("/read")), "打开详情标记已读");
  assert.equal(elements.get("radarDetailTitle").textContent, "视频详情");
  assert.equal(elements.get("radarDetailBody").findAll("radar-detail-work-title")[0].textContent, "普通人也能搭建的自动剪辑工作流");
  const snapshots = elements.get("radarDetailBody").findAll("radar-detail-snapshot");
  assert.equal(snapshots.length, 2, "详情展示指标快照");
  assert.ok(snapshots[0].children[1].textContent.includes("点赞 1.2 万"), "快照按真实返回值展示");
  assert.equal(snapshots[0].children[1].textContent.includes("分享"), false, "缺失指标不补零");
}

// 拆解与监控页走同一条路径：切到拆解模块，由它创建任务。
{
  const { sandbox, elements, calls, toasts } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const breakdown = elements.get("radarWorkList").children[0].children[2].children[1];
  assert.equal(breakdown.textContent, "拆解视频");
  breakdown.click();
  await settle();
  assert.deepEqual(calls.moduleSwitch, ["split"], "拆解要切到拆解模块");
  assert.equal(calls.breakdown.length, 1, "把作品链接交给拆解模块");
  assert.ok(calls.breakdown[0].startsWith("https://www.douyin.com/video/"));
  assert.equal(toasts.length, 0, "正常拆解不需要额外错误提示");
}

// 热度话题订阅先确认费用，取消不发请求，确认才提交。
{
  const { sandbox, elements, requests } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const button = elements.get("radarTrendList").findAll("radar-text-button")[0];
  assert.equal(button.textContent, "订阅话题");
  sandbox.confirm = () => { throw new Error("不得使用浏览器原生确认框"); };
  const before = requests.length;
  button.click();
  await settle();
  assert.equal(elements.get("radarTrendSubscribeModal").hidden, false);
  assert.ok(elements.get("radarTrendSubscribeDescription").textContent.includes("Codex 更新"));
  assert.equal(requests.length, before, "打开确认框不能提交");
  elements.get("radarTrendSubscribeCancel").click();
  await settle();
  assert.equal(elements.get("radarTrendSubscribeModal").hidden, true);
  assert.equal(requests.length, before, "取消不得发起任何请求");
  button.click();
  elements.get("radarTrendSubscribeConfirm").click();
  elements.get("radarTrendSubscribeConfirm").click();
  await settle();
  const added = requests.filter((r) => r.url.endsWith("/api/radar/keywords") && r.method === "POST");
  assert.equal(added.length, 1);
  assert.equal(added[0].body.text, "Codex 更新");
}

// 已订阅话题显示明确状态，不再提交。
{
  const { sandbox, elements, requests } = createSandbox({ overviewOverride: () => ({
    keywords: [{ id: "k1", text: "Codex", collection: {}, trend: {} }],
    trends: [{ keyword: "Codex", items: [{ keyword: "Codex", score: 1 }] }],
    groups: [], recommendation: { items: [], job: {} },
  }) });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const button = elements.get("radarTrendList").findAll("radar-text-button")[0];
  assert.equal(button.textContent, "已订阅");
  assert.equal(button.disabled, true);
  sandbox.confirm = () => { throw new Error("已订阅无需确认"); };
  button.click();
  await settle();
  assert.equal(requests.filter((r) => r.method === "POST").length, 0);
}

// 关注方向只展示五张，展开收起均为本地操作，分组后重置。
{
  const overview = {
    keywords: Array.from({ length: 8 }, (_, i) => ({ id: `k${i}`, text: `关键词${i}`, group: i < 3 ? "甲" : "乙", collection: {}, trend: {} })),
    groups: [{ name: "甲", count: 3 }, { name: "乙", count: 5 }],
    trends: [], recommendation: { items: [], job: {} },
  };
  const { sandbox, elements, requests } = createSandbox({ overviewOverride: () => overview });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const list = elements.get("radarKeywordList");
  const more = elements.get("radarKeywordMoreButton");
  assert.equal(list.children.length, 5);
  assert.equal(more.textContent, "展开更多（3）↓");
  const before = requests.length;
  more.click();
  assert.equal(list.children.length, 8);
  assert.equal(more.attributes.get("aria-expanded"), "true");
  more.click();
  assert.equal(list.children.length, 5);
  more.click();
  assert.equal(elements.get("radarKeywordFilters").children.length, 9, "主区全部关键词平铺，不分组或截断");
  assert.equal(requests.length, before, "管理区展开和收起不调用采集接口");
}



// 新建议展示当次钩子与复盘快照；旧建议仍沿用原有结构。
{
  const { sandbox, elements, alerts } = createSandbox({ overviewOverride: () => ({
    keywords: [], groups: [], trends: [], settings: {},
    recommendation: { generatedAt: "2026-09-21T00:00:00Z", job: {},
      analysis: { hookCount: 9, review: { from: "2026-08-22T00:00:00Z", to: "2026-09-21T00:00:00Z", total: 2, submitted: 2 }, gaps: ["脚本开头缺失"] },
      items: [{ title: "为什么总剪不好？", reason: "有需求", angle: "排查", audience: "新人", hook: { id: "h9", name: "新增类型" }, hookReason: "匹配困惑", reviewEvidence: "样本有限", reviewReferences: [{ id: "own1", title: "自己的历史视频", metrics: { views: 22, completionRate: null } }] }]
    }
  }) });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const card = elements.get("radarRecommendations").children[0];
  const rows = card.children[3].children;
  assert.equal(card.children[0].findAll("radar-hook-tag").length, 0);
  assert.equal(rows.some(row => row.children[0].textContent === "开头钩子"), false);
  assert.ok(!rows.some(row => row.children[0].textContent === "匹配理由"));
  card.children.find(node => node.tagName === "FOOTER").children[3].click();
  assert.equal(elements.get("radarAnalysisBody").findAll("radar-review-reference").length, 1);
  elements.get("radarAiEvidenceButton").click();
  assert.equal(elements.get("radarAnalysisModal").hidden, false);
  const analysisText = elements.get("radarAnalysisBody").children.map(node => node.textContent).join("\n");
  assert.ok(!analysisText.includes("9 种"));
  assert.ok(analysisText.includes("实际提交 2 条"));
  assert.ok(analysisText.includes("脚本开头缺失"));
  elements.get("radarAnalysisCloseButton").click();
  assert.equal(elements.get("radarAnalysisModal").hidden, true);
}

// Adding a topic must invalidate the planner before refreshing Radar data.
for (const kind of ["work", "recommendation"]) {
  const { sandbox, elements, requests } = createSandbox();
  let invalidations = 0;
  sandbox.topicsModule = { invalidate() { invalidations += 1; } };
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  if (kind === "work") {
    elements.get("radarWorkList").children[0].children[2].children[0].click();
  } else {
    elements.get("radarRecommendations").findAll("am-primary-action")[0].click();
  }
  // Hold the follow-up overview request: the planner must already be stale.
  const fetch = sandbox.fetch;
  sandbox.fetch = (url, options) => String(url).includes("/api/radar/overview")
    ? new Promise(() => {}) : fetch(url, options);
  elements.get("radarTopicConfirmButton").click();
  await settle();
  assert.ok(requests.some((request) => request.method === "POST" && request.url.includes("/topic")));
  assert.equal(invalidations, 1, `${kind}: saved topics invalidate the planner immediately`);
}

// 未登录时不启动平台任务：点击先弹登录框，而不是提示「已开始」再在后台静默失败。
{
  const box = createSandbox();
  let prompts = 0;
  box.sandbox.accountModule = { requireLogin: async () => { prompts += 1; return false; } };
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  box.requests.length = 0;
  box.toasts.length = 0;

  box.elements.get("radarSyncButton").click();
  await settle();
  box.elements.get("radarAiUpdateButton").click();
  await settle();

  assert.equal(prompts, 2, "立即更新与更新建议都要先问一次登录状态");
  assert.deepEqual(box.requests, [], "未登录时不该发起平台任务");
  assert.deepEqual(box.toasts, [], "未登录时不该先提示「已开始」");
}

// 已登录时照常发起任务，登录检查不改变原有流程。
{
  const box = createSandbox();
  box.sandbox.accountModule = { requireLogin: async () => true };
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  box.requests.length = 0;

  box.elements.get("radarSyncButton").click();
  await settle();
  assert.ok(box.requests.some((request) => request.url.endsWith("/api/radar/collect")), "已登录时立即更新照常发起");
}

// 凭证被平台拒绝：关键词卡给出可点击的「登录已失效，请重新登录」，点击直接打开登录框。
{
  const box = createSandbox({ overviewOverride: () => ({
    keywords: [{
      id: "k1", text: "Codex", kind: "normal", kindLabel: "普通", group: "AI 编程", enabled: true, dailyTime: "09:00",
      workCount: 0, lowFansCount: 0, todayNewCount: 0, suggestions: [], trend: { items: [], status: "idle", error: "" },
      collection: { status: "auth_required", lastError: "请先登录后再使用该功能。", lastErrorCode: "needs_relogin", lastAttemptAt: "", lastSuccessAt: "",
        nextCheckAt: "", window: "", pages: 0, requests: 0, imported: 0, added: 0, lowFansAdded: 0, gapNote: "", truncated: false,
        planWindow: "day", planWindowLabel: "最近一天", planPages: 1, planMode: "daily" },
    }],
    groups: [], trends: [], recommendation: { items: [], job: {} },
  }) });
  const reloginCalls = [];
  box.sandbox.accountModule = { openLogin: () => { reloginCalls.push("open"); } };
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const card = box.elements.get("radarKeywordList").children[0];
  const relogin = card.findAll("radar-relogin");
  assert.equal(relogin.length, 1, "凭证失效的关键词卡给出重新登录入口");
  assert.equal(relogin[0].textContent, "登录已失效，请重新登录");
  assert.ok(card.children[1].textContent.includes("登录已失效"), "状态标签不再提「数据接口配置」");
  relogin[0].click();
  assert.deepEqual(reloginCalls, ["open"], "点击后直接打开登录框");
}

// AI 建议生成失败且属凭证问题：建议区给出可点击的重新登录，而不是后台错误原文。
{
  const box = createSandbox({ overviewOverride: () => ({
    keywords: [], groups: [], trends: [],
    recommendation: { items: [], job: { status: "failed", error: "请先登录后再使用该功能。", errorCode: "needs_relogin", lastRunAt: "", lastRunText: "", lastRunDay: "" } },
  }) });
  const reloginCalls = [];
  box.sandbox.accountModule = { openLogin: () => { reloginCalls.push("open"); } };
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const meta = box.elements.get("radarAiMeta");
  const relogin = meta.findAll("radar-relogin");
  assert.equal(relogin.length, 1, "凭证失效时建议区给出重新登录入口");
  assert.ok(!meta.textContent.includes("请先登录"), "不再显示后台错误原文");
  relogin[0].click();
  assert.deepEqual(reloginCalls, ["open"]);
}

// 关键词卡不再常驻失败原文：部分成功与整体失败都只留 meta 里的中性状态文字。
{
  const collection = (extra) => ({
    lastAttemptAt: "", lastSuccessAt: "", lastSuccessText: "", lastErrorCode: "", nextCheckAt: "",
    window: "day", windowLabel: "最近一天", pages: 1, requests: 1, imported: 0, added: 7, lowFansAdded: 0,
    gapNote: "", truncated: false, planWindow: "day", planWindowLabel: "最近一天", planPages: 1, planMode: "daily",
    ...extra,
  });
  const keyword = (id, text, status, lastError) => ({
    id, text, kind: "normal", kindLabel: "普通", group: "视频制作", enabled: true, dailyTime: "09:00",
    workCount: 7, lowFansCount: 0, todayNewCount: 0, suggestions: [], trend: { items: [], status: "idle", error: "" },
    collection: collection({ status, lastError }),
  });
  const box = createSandbox({ overviewOverride: () => ({
    keywords: [keyword("k1", "自动剪辑", "partial", "热度飙升榜未获取"), keyword("k2", "语音服务自动剪辑成品效果", "failed", "请求失败 HTTP 500")],
    groups: [], trends: [], recommendation: { items: [], job: {} },
  }) });
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const cards = box.elements.get("radarKeywordList").children;
  assert.equal(cards.length, 2);
  assert.equal(cards[0].findAll("radar-keyword-error").length, 0, "部分成功的卡片不再常驻失败红字");
  assert.equal(cards[1].findAll("radar-keyword-error").length, 0, "整体失败的卡片同样不常驻红字");
  const texts = (node) => [node, ...(node.children || []).flatMap(texts)].map((item) => item.textContent || "").join(" | ");
  assert.ok(!texts(cards[0]).includes("热度飙升榜未获取"), "失败原文不再出现在卡片上");
  assert.ok(cards[0].children[1].textContent.includes("部分成功"), "留下的是中性的状态文字");
  assert.ok(cards[1].children[1].textContent.includes("采集失败"), "整体失败也只留中性状态文字");
}

// 本轮跑完只在提示里说明一次，不落卡片、不常驻。
{
  const collection = (extra) => ({
    lastAttemptAt: "", lastSuccessAt: "", lastSuccessText: "", lastErrorCode: "", nextCheckAt: "",
    window: "day", windowLabel: "最近一天", pages: 1, requests: 1, imported: 0, added: 7, lowFansAdded: 0,
    gapNote: "", truncated: false, planWindow: "day", planWindowLabel: "最近一天", planPages: 1, planMode: "daily",
    ...extra,
  });
  const keyword = (status, lastError) => ({
    id: "k1", text: "自动剪辑", kind: "normal", kindLabel: "普通", group: "视频制作", enabled: true, dailyTime: "09:00",
    workCount: 7, lowFansCount: 0, todayNewCount: 0, suggestions: [], trend: { items: [], status: "idle", error: "" },
    collection: collection({ status, lastError }),
  });
  let overview = { keywords: [keyword("running", "")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  const box = createSandbox({ overviewOverride: () => overview });
  const intervals = [];
  box.sandbox.setInterval = (fn) => { intervals.push(fn); return intervals.length; };
  box.sandbox.clearInterval = () => {};
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  assert.equal(intervals.length, 1, "采集中会启动轮询");
  box.toasts.length = 0;
  overview = { keywords: [keyword("partial", "热度飙升榜未获取")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  await intervals[0]();
  assert.equal(box.toasts.length, 1, "本轮结束只弹一次提示");
  assert.equal(box.toasts[0].type, "info", "部分成功用 info 而不是报错语气");
  assert.ok(box.toasts[0].message.includes("1 个关键词未完全获取"), "说明有几个关键词没拿全");
  assert.ok(box.toasts[0].message.includes("热度飙升榜未获取"), "说明缺的是哪个数据源");
  assert.ok(!box.toasts[0].message.includes("任务记录"), "不能指向不存在的任务详情入口");

  // 旧版长句（上一轮采集留下的原文）不再被回放，只弹一次说明。
  overview = { keywords: [keyword("running", "")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  await intervals[0]();
  box.toasts.length = 0;
  overview = { keywords: [keyword("partial", "关键词搜索成功，返回 7 条，符合最近一天的 0 条。低粉爆款获取成功。热度飙升榜获取失败。积分结算及退还情况请查看任务记录。")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  await intervals[0]();
  assert.equal(box.toasts.length, 1, "旧版文案也只在结束时提示一次");
  assert.ok(box.toasts[0].message.includes("1 个关键词未完全获取"));
  assert.ok(!box.toasts[0].message.includes("关键词搜索成功"), "旧版长文案不再回放");
}

// 采集在第一次轮询前就结束时，顶部加载提示也必须被收掉，不能一直悬停。
{
  const makeKeyword = (attemptAt, status) => ({
    id: "k1", text: "自动剪辑", kind: "normal", kindLabel: "普通", group: "视频制作", enabled: true, dailyTime: "09:00",
    workCount: 7, lowFansCount: 0, todayNewCount: 0, suggestions: [], trend: { items: [], status: "idle", error: "" },
    collection: {
      status, lastAttemptAt: attemptAt, lastSuccessAt: "", lastSuccessText: "", lastError: "", lastErrorCode: "",
      nextCheckAt: "", window: "day", windowLabel: "最近一天", pages: 1, requests: 1, imported: 0, added: 7,
      lowFansAdded: 0, gapNote: "", truncated: false, planWindow: "day", planWindowLabel: "最近一天",
      planPages: 1, planMode: "daily",
    },
  });
  let overview = { keywords: [makeKeyword("T0", "success")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  const box = createSandbox({ overviewOverride: () => overview });
  const intervals = [];
  box.sandbox.setInterval = (fn) => { intervals.push(fn); return intervals.length; };
  box.sandbox.clearInterval = () => {};
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const update = box.elements.get("radarKeywordList").children[0].findAll("radar-text-button").find((node) => node.textContent === "立即更新");
  update.click();
  await settle();
  assert.equal(box.toasts[box.toasts.length - 1].type, "loading", "点击后先给出加载提示");
  // 从没出现过 running，但 lastAttemptAt 从 T0 推进到 T1：说明这一轮已经跑完了。
  overview = { keywords: [makeKeyword("T1", "success")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  await intervals[0]();
  const settled = box.toasts[box.toasts.length - 1];
  assert.notEqual(settled.type, "loading", "加载提示必须被收掉，不能一直悬停");
  assert.ok(settled.message.includes("内容采集已完成本轮更新"), "收掉时给出本轮结论");
  const count = box.toasts.length;
  await intervals[0]();
  assert.equal(box.toasts.length, count, "收掉之后不再重复提示");
}

// 仍在进行中时不提前收掉提示，避免竞态误判为完成。
{
  const makeKeyword = (attemptAt, status) => ({
    id: "k1", text: "自动剪辑", kind: "normal", kindLabel: "普通", group: "视频制作", enabled: true, dailyTime: "09:00",
    workCount: 7, lowFansCount: 0, todayNewCount: 0, suggestions: [], trend: { items: [], status: "idle", error: "" },
    collection: {
      status, lastAttemptAt: attemptAt, lastSuccessAt: "", lastSuccessText: "", lastError: "", lastErrorCode: "",
      nextCheckAt: "", window: "day", windowLabel: "最近一天", pages: 1, requests: 1, imported: 0, added: 7,
      lowFansAdded: 0, gapNote: "", truncated: false, planWindow: "day", planWindowLabel: "最近一天",
      planPages: 1, planMode: "daily",
    },
  });
  let overview = { keywords: [makeKeyword("T0", "success")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  const box = createSandbox({ overviewOverride: () => overview });
  const intervals = [];
  box.sandbox.setInterval = (fn) => { intervals.push(fn); return intervals.length; };
  box.sandbox.clearInterval = () => {};
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const update = box.elements.get("radarKeywordList").children[0].findAll("radar-text-button").find((node) => node.textContent === "立即更新");
  update.click();
  await settle();
  overview = { keywords: [makeKeyword("T0", "running")], groups: [], trends: [], recommendation: { items: [], job: {} } };
  await intervals[0]();
  assert.equal(box.toasts[box.toasts.length - 1].type, "loading", "仍在进行时提示继续保留");
}



// 完成状态必须解释返回、过滤与上限，不能把没有入库写成没有新视频。
{
  const box = createSandbox({ overviewOverride: () => ({
    keywords: [{id:'repair',text:'自动剪辑',enabled:true,dailyTime:'09:00',trend:{items:[]},collection:{status:'success',sources:{search:{received:21,added:0,updated:0,skipped:21,pages:3,stopReason:'page_limit'},lowfans:{received:5,added:2,updated:3,skipped:0,invalidTag:0}}}}],
    recommendation:{items:[],job:{}},groups:[],trends:[]
  })});
  box.elements.get('radarContent').hidden = false;
  box.sandbox.radarModule.onAccountChange('acc-1');
  await settle();
  const text = box.elements.get('radarKeywordList').children[0].findAll('radar-keyword-note').map(n=>n.textContent).join(' ');
  assert.match(text,/返回 21/);
  assert.match(text,/达到采集上限/);
  assert.match(text,/低粉.*新增 2/);
}

// AI 结束只反馈本次生成结果，不回放关键词历史采集失败；手动和后台生成都覆盖。
for (const manual of [true, false]) {
  for (const [status, error, expected, type] of [
    ["success", "", "选题建议已更新", "success"],
    ["failed", "服务暂时不可用", "选题建议更新失败：服务暂时不可用", "error"],
    ["skipped", "没有可用作品，已有建议保留。", "本次未生成选题建议：没有可用作品，已有建议保留。", "info"],
  ]) {
    let job = { status: manual ? "success" : "running", lastRunAt: "T0" };
    const box = createSandbox({ overviewOverride: () => ({
      keywords: ["partial", "failed", "failed"].map((status, i) => ({
        id: `k${i}`, text: `关键词${i}`, enabled: true, trend: { items: [] },
        collection: { status, lastError: "搜索未获取、低粉爆款未获取", lastAttemptAt: "OLD" },
      })),
      groups: [], trends: [], recommendation: { items: [], job },
    }) });
    const intervals = [];
    box.sandbox.setInterval = fn => { intervals.push(fn); return intervals.length; };
    box.sandbox.clearInterval = () => {};
    box.elements.get("radarContent").hidden = false;
    box.sandbox.radarModule.onAccountChange("acc-1");
    await settle();
    if (manual) {
      box.elements.get("radarAiUpdateButton").click();
      await settle();
      job = { status: "running", lastRunAt: "T0" };
      await intervals[0]();
      assert.equal(box.toasts.at(-1).type, "loading");
    }
    box.toasts.length = 0;
    job = { status, error, lastRunAt: "T1" };
    await intervals[0]();
    assert.deepEqual(box.toasts, [{ message: expected, type }]);
    await intervals[0]();
    assert.equal(box.toasts.length, 1, "完成提示不重复");
    assert.ok(!box.requests.some(r => r.method === "POST" && r.url.includes("collect")), "更新建议不触发采集");
  }
}

// 部分成功和整体失败分别计数。
{
  let running = true;
  const box = createSandbox({ overviewOverride: () => ({
    keywords: ["partial", "failed", "failed"].map((status, i) => ({
      id: `k${i}`, text: `关键词${i}`, enabled: true, trend: { items: [] },
      collection: { status: running ? "running" : status, lastError: "低粉爆款未获取" },
    })), groups: [], trends: [], recommendation: { items: [], job: {} },
  }) });
  const intervals = [];
  box.sandbox.setInterval = fn => { intervals.push(fn); return intervals.length; };
  box.sandbox.clearInterval = () => {};
  box.elements.get("radarContent").hidden = false;
  box.sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  running = false;
  await intervals[0]();
  assert.equal(box.toasts.at(-1).message, "本轮采集结束，2 个关键词采集失败，1 个关键词未完全获取（低粉爆款未获取）");
}

// Recommendation detail resolves its own source even when the work list is empty.
{
  const { sandbox, elements, requests, calls } = createSandbox({
    worksOverride: () => ({ items: [], total: 0 }),
    overviewOverride: () => ({ keywords: [], groups: [], trends: [], recommendation: { items: [{ key: "original", schemaVersion: 2, sourceWorkId: "w1", title: "原标题", sourceWork: { title: "原标题", authorName: "原作者", kind: "video", shareUrl: "https://www.douyin.com/video/w1", metrics: { likes: 0 } } }] } })
  });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const card = elements.get("radarRecommendations").children[0];
  const actions = card.children.find(node => node.tagName === "FOOTER").children;
  assert.deepEqual(actions.map(node => node.textContent), ["加入选题", "拆解视频", "作品详情", "推荐依据"]);
  actions[2].click();
  await settle();
  assert.equal(elements.get("radarDetailModal").hidden, false);
  actions[1].click();
  await settle();
  assert.equal(calls.breakdown.length, 1);
  assert.ok(requests.some(item => item.url.includes("/works/w1?accountId=acc-1")));
  actions[3].click();
  sandbox.radarModule.onAccountChange("acc-2");
  assert.equal(elements.get("radarAnalysisModal").hidden, true);
}

// Stale detail, adoption and dismiss errors cannot reopen modals or report into another account.
for (const action of ["detail", "adopt", "dismiss"]) {
  const { sandbox, elements, toasts } = createSandbox({ overviewOverride: () => ({ keywords: [], groups: [], trends: [], recommendation: { items: [{ key: "source", sourceWorkId: "w1", title: "原".repeat(200), sourceWork: { title: "原".repeat(200), kind: "video", shareUrl: "https://www.douyin.com/video/1" } }] } }) });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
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
  const card = elements.get("radarRecommendations").children[0];
  const actions = card.children.find(node => node.tagName === "FOOTER").children;
  if (action === "detail") actions[2].click();
  if (action === "adopt") {
    actions[0].click();
    assert.equal(elements.get("radarTopicTitleInput").value.length, 200);
    assert.equal(elements.get("radarTopicTitleInput").getAttribute("maxlength"), null);
    elements.get("radarTopicConfirmButton").click();
  }
  if (action === "dismiss") {
    actions[3].click();
    assert.equal(elements.get("radarAnalysisCloseButton").focused, true);
    elements.get("radarAnalysisBody").children[0].children.find(node => node.textContent === "暂不考虑").click();
  }
  await settle();
  assert.ok(rejectRequest, `request started: ${action}`);
  sandbox.radarModule.onAccountChange("acc-2");
  rejectRequest(new Error("stale-request-error"));
  await settle();
  assert.equal(elements.get("radarDetailModal").hidden, true);
  assert.equal(elements.get("radarAnalysisModal").hidden, true);
  assert.equal(elements.get("radarTopicModal").hidden, true);
  assert.ok(!toasts.some(toast => String(toast.message).includes("stale-request-error")));
  assert.ok(!elements.get("radarTopicError").textContent.includes("stale-request-error"));
}

// The most recent detail request wins, including within the same account.
{
  const { sandbox, elements } = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const pending = [];
  const originalFetch = sandbox.fetch;
  sandbox.fetch = (url, options) => String(url).includes("/works/w1?")
    ? new Promise(resolve => pending.push(resolve)) : originalFetch(url, options);
  const row = elements.get("radarWorkList").children[0];
  const find = node => node.classList?.contains("radar-work-title") ? node : (node.children || []).map(find).find(Boolean);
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
  assert.equal(elements.get("radarDetailBody").findAll("radar-detail-work-title")[0].textContent, "最新详情");
}

// Ignored history remains discoverable after active recommendations are replaced.
{
  const { sandbox, elements, requests } = createSandbox({ overviewOverride: () => ({ keywords: [], groups: [], trends: [], recommendation: { generatedAt: "2026-10-12", items: [], dismissedItems: [{ key: "old", title: "历史原标题", dismissed: true }] } }) });
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const trigger = elements.get("radarDismissedRecommendationsButton");
  assert.equal(trigger.hidden, false);
  trigger.dispatch("click");
  const row = elements.get("radarAnalysisBody").children[0];
  assert.equal(row.children[0].textContent, "历史原标题");
  row.children[1].dispatch("click");
  await settle();
  assert.ok(requests.some(request => request.url.includes("/old/restore")));
  assert.equal(trigger.focused, true);
}

// Confirmed collection layout: all types, flat keyword filtering, view changes do not refetch.
{
  const { sandbox, elements, requests } = createSandbox();
  elements.get('radarContent').hidden = false;
  sandbox.radarModule.onAccountChange('acc-1');
  await settle();
  const lastWorks = () => requests.filter(r => r.url.includes('/api/radar/works?')).at(-1);
  assert.ok(lastWorks().url.includes('tab=all'));
  assert.ok(lastWorks().url.includes('day=all'));
  assert.equal(elements.get('radarDayTabs').children[0].getAttribute('aria-pressed'),'true');
  elements.get('radarKeywordFilters').children[1].click();
  await settle();
  assert.ok(lastWorks().url.includes('keywordIds=k1'));
  const count = requests.length;
  elements.get('radarViewTabs').children[1].click();
  assert.equal(requests.length, count, 'switching views reuses the same paginated business data');
  assert.equal(elements.get('radarWorkList').classList.contains('is-list-view'), true);
  elements.get('radarViewTabs').children[0].click();
  assert.equal(elements.get('radarWorkList').classList.contains('is-cover-view'), true);
  elements.get('radarResetFiltersButton').click();
  await settle();
  assert.ok(!lastWorks().url.includes('keywordIds='));
  elements.get('radarManageKeywordsButton').click();
  assert.equal(elements.get('radarManageKeywordsModal').hidden, false);
  elements.get('radarTrendsButton').click();
  assert.equal(elements.get('radarManageKeywordsModal').hidden, true);
  assert.equal(elements.get('radarTrendsModal').hidden, false);
  sandbox.radarModule.onAccountChange('other-account');
  await settle();
  assert.equal(elements.get('radarTrendsModal').hidden, true);
  assert.ok(lastWorks().url.includes('accountId=other-account'));
  assert.ok(!lastWorks().url.includes('keywordIds='));
  sandbox.radarModule.clearSession();
  assert.equal(elements.get('radarWorkList').children.length, 0);
}

// Labels follow source membership, and visually clamped titles keep the full source text.
{
  const title = '长视频标题'.repeat(50);
  const { sandbox, elements } = createSandbox({ worksOverride: () => ({
    items: [{ id:'both', title, coverSrc:'', sources:['search','lowfans'], lowFans:true, keywords:['AI'], metrics:{} }],
    total:1, page:1, pageCount:1,
  }) });
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');
  await settle();
  const row=elements.get('radarWorkList').children[0];
  assert.equal(row.findAll('radar-work-title')[0].textContent,title);
  assert.equal(row.findAll('radar-work-title')[0].title,title);
  assert.equal(row.findAll('radar-tag-latest').length,1);
  assert.equal(row.findAll('radar-tag-lowfans').length,1);
  assert.equal(row.findAll('radar-thumb')[0].classList.contains('is-placeholder'),true);
  assert.equal(elements.get('radarLoadMoreButton').textContent,'已全部加载');
}

// Background removal of the selected keyword must refetch, not only relabel the filter.
{
  let keywords=[{id:'k1',text:'AI',collection:{},trend:{}}];
  const {sandbox,elements,requests}=createSandbox({overviewOverride:()=>({accountId:'acc-1',keywords,settings:{},trends:[]})});
  let refreshOverview; sandbox.setTimeout=fn=>{refreshOverview=fn;return 0};
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  elements.get('radarKeywordFilters').children[1].click();await settle();
  const before=requests.filter(r=>r.url.includes('/api/radar/works?')).length;
  keywords=[];refreshOverview();await settle();
  const works=requests.filter(r=>r.url.includes('/api/radar/works?'));
  assert.ok(works.length>before,'background deletion must reload works');
  assert.ok(!works.at(-1).url.includes('keywordIds='));
}



// Repeated account notifications during startup share one initial read pair.
{
  let resolveOverview;
  const {sandbox,elements,requests}=createSandbox({overviewOverride:()=>new Promise(resolve=>{resolveOverview=resolve})});
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');
  sandbox.radarModule.onAccountChange('acc-1');
  await settle();
  assert.equal(requests.filter(r=>r.url.includes('/api/radar/overview?')).length,1);
  assert.equal(requests.filter(r=>r.url.includes('/api/radar/works?')).length,1);
  assert.equal(elements.get('radarContent').getAttribute('aria-busy'),'true');
  resolveOverview({accountId:'acc-1',keywords:[],settings:{},trends:[]});await settle();
  assert.equal(elements.get('radarContent').getAttribute('aria-busy'),'false');
}


// Session discovery after startup revalidates local data without clearing visible cards.
{
  const {sandbox,elements}=createSandbox();
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  const card=elements.get('radarWorkList').children[0];
  sandbox.radarModule.onSessionChange();
  assert.equal(elements.get('radarContent').getAttribute('aria-busy'),'false');
  assert.equal(elements.get('radarWorkList').children[0],card);
  await settle();
  assert.equal(elements.get('radarWorkList').children[0],card);
}
// Likes ranges participate in every query, resets pagination, and survives view changes.
{
  const {sandbox,elements,requests}=createSandbox();
  const lastQuery=()=>new URL(requests.filter(r=>r.url.includes('/api/radar/works?')).at(-1).url,'http://test').searchParams;
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  const options=()=>elements.get('radarLikesTabs').children;
  assert.deepEqual(options().map(b=>b.textContent),['不限','0–49','50–99','100–299','300–499','500–999','1千及以上']);
  assert.equal(lastQuery().get('minLikes'),'0');
  assert.equal(lastQuery().get('maxLikes'),null);
  assert.equal(options()[0].getAttribute('aria-pressed'),'true');
  elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(lastQuery().get('offset'),'2');
  for(const [index,[minimum,maximum]] of [[0,null],[0,49],[50,99],[100,299],[300,499],[500,999],[1000,null]].entries()){
    options()[index].click();await settle();
    assert.equal(lastQuery().get('minLikes'),String(minimum));
    assert.equal(lastQuery().get('maxLikes'),maximum===null?null:String(maximum));
    assert.equal(lastQuery().get('page'),'1');
    assert.equal(options()[index].getAttribute('aria-pressed'),'true');
  }
  options()[3].click();await settle();
  elements.get('radarKeywordFilters').children[1].click();await settle();
  elements.get('radarDayTabs').children[1].click();await settle();
  elements.get('radarFilterTabs').children[2].click();await settle();
  elements.get('radarTabs').children[2].click();await settle();
  assert.equal(lastQuery().get('minLikes'),'100');
  assert.equal(lastQuery().get('maxLikes'),'299');
  assert.equal(lastQuery().get('keywordIds'),'k1');
  assert.equal(lastQuery().get('day'),'today');
  assert.equal(lastQuery().get('filter'),'saved');
  assert.equal(lastQuery().get('tab'),'lowfans');
  const count=requests.length;
  elements.get('radarViewTabs').children[1].click();
  assert.equal(requests.length,count);
  assert.equal(options()[3].getAttribute('aria-pressed'),'true');
  elements.get('radarResetFiltersButton').click();await settle();
  assert.equal(lastQuery().get('minLikes'),'0');
  assert.equal(lastQuery().get('maxLikes'),null);
  assert.equal(lastQuery().get('day'),'all');
  options()[3].click();await settle();
  sandbox.radarModule.onAccountChange('acc-2');await settle();
  assert.equal(lastQuery().get('minLikes'),'0');
  assert.equal(lastQuery().get('maxLikes'),null);
  assert.equal(options()[0].getAttribute('aria-pressed'),'true');
}

// Delayed responses from an earlier likes choice cannot overwrite the latest result.
{
  const {sandbox,elements}=createSandbox();
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  const original=sandbox.fetch,pending=[];
  sandbox.fetch=(url,options)=>url.includes('/api/radar/works?')?new Promise(resolve=>pending.push({url,resolve})):original(url,options);
  elements.get('radarLikesTabs').children[1].click();
  elements.get('radarLikesTabs').children[6].click();
  await settle();
  assert.equal(pending.length,2);
  const response=(title)=>({ok:true,status:200,json:async()=>({items:[{id:title,title,kind:'video',metrics:{likes:1000},sources:['search']}],total:1,page:1,pageCount:1})});
  pending[1].resolve(response('最新门槛结果'));await settle();
  pending[0].resolve(response('过时结果'));await settle();
  assert.equal(elements.get('radarWorkList').children[0].findAll('radar-work-title')[0].textContent,'最新门槛结果');
  assert.equal(elements.get('radarLikesTabs').children[6].getAttribute('aria-pressed'),'true');
}
// Late failures also belong to the obsolete selection and must not change its successor's UI.
{
  const {sandbox,elements}=createSandbox();
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  const original=sandbox.fetch,pending=[];
  sandbox.fetch=(url,options)=>url.includes('/api/radar/works?')?new Promise((resolve,reject)=>pending.push({resolve,reject})):original(url,options);
  elements.get('radarLikesTabs').children[1].click();
  elements.get('radarLikesTabs').children[6].click();await settle();
  pending[1].resolve({ok:true,status:200,json:async()=>({items:[],total:0,page:1,pageCount:1})});await settle();
  const message=elements.get('radarFeedMessage').textContent;
  pending[0].reject(new Error('旧50+请求失败'));await settle();
  assert.equal(elements.get('radarFeedMessage').textContent,message);
  // A failure for the active selection must remain visible so users can retry.
  elements.get('radarLikesTabs').children[3].click();await settle();
  pending[2].reject(new Error('当前请求失败'));await settle();
  assert.equal(elements.get('radarFeedMessage').textContent,'当前请求失败');
}
// Keyword chips independently toggle; empty selection means all, view changes preserve it.
{
  const {sandbox,elements,requests}=createSandbox();
  const query=()=>new URL(requests.filter(r=>r.url.includes('/api/radar/works?')).at(-1).url,'http://test').searchParams;
  const buttons=()=>elements.get('radarKeywordFilters').children;
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  assert.equal(buttons()[0].getAttribute('aria-pressed'),'true');
  buttons()[1].click();await settle();
  buttons()[2].click();await settle();
  assert.equal(query().get('keywordIds'),'k1,k2');
  assert.equal(query().get('page'),'1');
  assert.equal(buttons()[0].getAttribute('aria-pressed'),'false');
  assert.equal(buttons()[1].getAttribute('aria-pressed'),'true');
  assert.equal(buttons()[2].getAttribute('aria-pressed'),'true');
  elements.get('radarViewTabs').children[1].click();
  elements.get('radarLikesTabs').children[3].click();await settle();
  assert.equal(query().get('keywordIds'),'k1,k2');
  assert.equal(query().get('maxLikes'),'299');
  buttons()[1].click();await settle();
  assert.equal(query().get('keywordIds'),'k2');
  buttons()[2].click();await settle();
  assert.equal(query().get('keywordIds'),null);
  assert.equal(buttons()[0].getAttribute('aria-pressed'),'true');
  buttons()[1].click();buttons()[2].click();await settle();
  buttons()[0].click();await settle();
  assert.equal(query().get('keywordIds'),null);
  buttons()[1].click();buttons()[2].click();await settle();
  elements.get('radarResetFiltersButton').click();await settle();
  assert.equal(query().get('keywordIds'),null);
  buttons()[1].click();buttons()[2].click();await settle();
  sandbox.radarModule.onAccountChange('other-account');await settle();
  assert.equal(query().get('keywordIds'),null);
}

// Removing one selected keyword in the background retains other selections and refetches.
{
  let keywords=[{id:'k1',text:'AI',collection:{},trend:{}},{id:'k2',text:'剪辑',collection:{},trend:{}}];
  const {sandbox,elements,requests}=createSandbox({overviewOverride:()=>({accountId:'acc-1',keywords,settings:{},trends:[]})});
  let refreshOverview;sandbox.setTimeout=fn=>{refreshOverview=fn;return 0};
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  elements.get('radarKeywordFilters').children[1].click();
  elements.get('radarKeywordFilters').children[2].click();await settle();
  keywords=keywords.slice(1);refreshOverview();await settle();
  const query=new URL(requests.filter(r=>r.url.includes('/api/radar/works?')).at(-1).url,'http://test').searchParams;
  assert.equal(query.get('keywordIds'),'k2');
  assert.equal(elements.get('radarKeywordFilters').children[1].getAttribute('aria-pressed'),'true');
}
// Append failures keep existing cards and retry the same offset; stale batches never leak.
{
  const records=Array.from({length:40},(_,i)=>({id:'append-'+i,title:'追加 '+i,metrics:{}}));
  const {sandbox,elements,requests}=createSandbox({worksOverride:query=>{
    const offset=Number(query.get('offset')||0),size=Number(query.get('pageSize'));
    return {items:records.slice(offset,offset+size),total:40,nextOffset:offset+size,hasMore:offset+size<40};
  }});
  elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  const original=sandbox.fetch,pending=[];
  sandbox.fetch=(url,options)=>url.includes('/api/radar/works?')&&new URL(url,'http://test').searchParams.get('offset')!=='0'?new Promise((resolve,reject)=>pending.push({resolve,reject})):original(url,options);
  const first=elements.get('radarWorkList').children[0];
  elements.get('radarLoadMoreButton').click();elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(pending.length,1,'coalesce duplicate append attempts');
  pending[0].reject(new Error('暂时无法加载'));await settle();
  assert.equal(elements.get('radarWorkList').children.length,16);
  assert.equal(elements.get('radarWorkList').children[0],first);
  assert.equal(elements.get('radarLoadMoreButton').textContent,'加载失败，点击重试');
  elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(pending.length,2);
  elements.get('radarKeywordFilters').children[1].click();await settle();
  pending[1].resolve({ok:true,json:async()=>({items:[{id:'stale',title:'旧筛选追加'}],total:41,nextOffset:32,hasMore:true})});await settle();
  assert.equal(elements.get('radarWorkList').children.some(row=>row.dataset.workId==='stale'),false);
  assert.equal(elements.get('radarLoadMoreButton').textContent,'加载更多');
}
// Revalidating more than 50 loaded works is atomic and retryable across multiple chunks.
{
  const records=Array.from({length:85},(_,i)=>({id:'prefix-'+i,title:'已加载 '+i,metrics:{}}));
  const {sandbox,elements}=createSandbox({worksOverride:query=>{
    const offset=Number(query.get('offset')||0),size=Number(query.get('pageSize'));
    return {items:records.slice(offset,offset+size),total:85,nextOffset:Math.min(85,offset+size),hasMore:offset+size<85};
  }});
  elements.get('radarWorkList').clientWidth=1100;elements.get('radarContent').hidden=false;
  sandbox.radarModule.onAccountChange('acc-1');await settle();
  for(let i=0;i<3;i++){elements.get('radarLoadMoreButton').click();await settle()}
  assert.equal(elements.get('radarWorkList').children.length,80);
  const first=elements.get('radarWorkList').children[0],original=sandbox.fetch,queries=[];
  let fail=true;
  sandbox.fetch=async(url,options)=>{
    if(url.includes('/api/radar/works?')){
      const query=new URL(url,'http://test').searchParams;queries.push([query.get('offset'),query.get('pageSize')]);
      if(query.get('offset')==='50'&&fail){fail=false;throw new Error('第二段刷新失败')}
    }
    return original(url,options);
  };
  sandbox.radarModule.onSessionChange();await settle();
  assert.deepEqual(queries,[['0','50'],['50','30']]);
  assert.equal(elements.get('radarWorkList').children.length,80);
  assert.equal(elements.get('radarWorkList').children[0],first);
  assert.equal(elements.get('radarLoadMoreButton').textContent,'加载失败，点击重试');
  elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(elements.get('radarWorkList').children.length,80);
  assert.equal(elements.get('radarWorkList').children[0],first);
  assert.deepEqual(queries.slice(-2),[['0','50'],['50','30']]);
  assert.equal(elements.get('radarLoadMoreButton').textContent,'加载更多');
}

// Session discovery invalidates an in-flight append even if the new overview read fails.
{
  const records=Array.from({length:40},(_,i)=>({id:'session-'+i,title:'会话 '+i,metrics:{}}));
  const {sandbox,elements}=createSandbox({worksOverride:query=>{
    const offset=Number(query.get('offset')||0),size=Number(query.get('pageSize'));
    return {items:records.slice(offset,offset+size),total:40,nextOffset:offset+size,hasMore:offset+size<40};
  }});
  elements.get('radarContent').hidden=false;sandbox.radarModule.onAccountChange('acc-1');await settle();
  const original=sandbox.fetch;let release;
  sandbox.fetch=async(url,options)=>{
    if(url.includes('/overview?'))throw new Error('会话概览失败');
    if(url.includes('/works?'))return new Promise(resolve=>{release=resolve});
    return original(url,options);
  };
  elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(elements.get('radarLoadMoreButton').disabled,true);
  sandbox.radarModule.onSessionChange();await settle();
  assert.equal(elements.get('radarLoadMoreButton').disabled,false);
  release({ok:true,json:async()=>({items:records.slice(16,32),total:40,nextOffset:32,hasMore:true})});await settle();
  assert.equal(elements.get('radarWorkList').children.length,16);
  sandbox.fetch=original;elements.get('radarLoadMoreButton').click();await settle();
  assert.equal(elements.get('radarWorkList').children.length,32);
}
console.log('radar frontend wiring: ok');

// Monitoring is explicit, single-flight, and late responses cannot affect another detail/account.
for (const outcome of ['success', 'failure', 'close', 'account']) {
  const { sandbox, elements, toasts } = createSandbox();
  elements.get('radarContent').hidden = false;
  sandbox.radarModule.onAccountChange('acc-1');
  await settle();
  elements.get('radarWorkList').children[0].children[1].children[0].click();
  await settle();
  const button = elements.get('radarDetailMonitorButton');
  assert.equal(button.textContent, '监控博主');
  assert.equal(elements.get('radarDetailMonitorHint').hidden, false);
  let finish, count = 0;
  const originalFetch = sandbox.fetch;
  sandbox.fetch = (url, options) => {
    if (String(url).includes('/monitor?')) {
      count++;
      assert.ok(String(url).includes('accountId=acc-1'));
      return new Promise(resolve => { finish = resolve; });
    }
    return originalFetch(url, options);
  };
  button.click(); button.click();
  await settle();
  assert.equal(count, 1);
  assert.equal(button.textContent, '添加中…');
  assert.equal(button.disabled, true);
  if (outcome === 'close') elements.get('radarDetailCloseButton').click();
  if (outcome === 'account') sandbox.radarModule.onAccountChange('acc-2');
  finish({ok:outcome !== 'failure', status:outcome === 'failure' ? 402 : 200, json:async()=>outcome === 'failure' ? {detail:{message:'积分不足'}} : {authorId:'MS4wTest',authorProfileUrl:'https://www.douyin.com/user/MS4wTest',authorFollowing:true}});
  await settle();
  if (outcome === 'success') {
    assert.equal(button.textContent, '已监控');
    assert.equal(button.disabled, true);
    button.click(); await settle(); assert.equal(count, 1);
  } else if (outcome === 'failure') {
    assert.equal(button.textContent, '监控博主');
    assert.equal(button.disabled, false);
    assert.ok(toasts.some(t=>t.message.includes('积分不足')));
  } else {
    assert.equal(elements.get('radarDetailModal').hidden, true);
    assert.ok(!toasts.some(t=>t.message.includes('已添加监控')));
  }
}

// 统一采集时间：回填、禁用保值、取消和输入校验。
{
  const {sandbox, elements, requests} = createSandbox();
  elements.get("radarContent").hidden = false;
  sandbox.radarModule.onAccountChange("acc-1");
  await settle();
  const open = () => elements.get("radarSettingsButton").click();
  const time = elements.get("radarCollectTimeInput");
  const enabled = elements.get("radarCollectEnabled");
  open();
  assert.equal(time.value, "09:00");
  time.value = "22:47";
  enabled.checked = false; enabled.dispatch("change");
  assert.equal(time.disabled, true);
  assert.equal(time.value, "22:47");
  enabled.checked = true; enabled.dispatch("change");
  assert.equal(time.disabled, false);
  elements.get("radarSettingsCancelButton").click();
  assert.equal(requests.filter(r => r.method === "PUT").length, 0);
  open(); assert.equal(time.value, "09:00");
  for (const invalid of ["", "24:00", "12:60", "9:00"]) {
    time.value = invalid;
    elements.get("radarSettingsConfirmButton").click();
    await settle();
    assert.equal(requests.filter(r => r.method === "PUT").length, 0);
    assert.equal(elements.get("radarSettingsError").hidden, false);
  }
  time.value = "22:47";
  elements.get("radarSettingsConfirmButton").click();
  await settle();
  assert.equal(requests.find(r => r.method === "PUT").body.collectDailyTime, "22:47");
}
