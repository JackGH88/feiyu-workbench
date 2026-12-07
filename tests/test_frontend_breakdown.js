/* 拆解视频模块：拆解记录列表、结果页渲染、分析与加入选题的完整前端契约。 */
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
    this.style = new FakeStyle();
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this._childrenBySelector = new Map();
    this._value = "";
    this._textContent = "";
    this._hidden = false;
    this._disabled = false;
    this.paused = true;
    this.currentTime = 0;
    this.duration = 0;
    this.src = "";
    this.poster = "";
  }

  get value() { return this._value; }
  set value(next) { this._value = String(next); }
  get textContent() { return this._textContent; }
  set textContent(next) { this._textContent = String(next); }
  get hidden() { return this._hidden; }
  set hidden(next) { this._hidden = Boolean(next); }
  get disabled() { return this._disabled; }
  set disabled(next) { this._disabled = Boolean(next); }
  get className() {
    return [...this.classList.values].join(" ");
  }
  set className(next) {
    this.classList.values = new Set(String(next).split(/\s+/).filter(Boolean));
  }
  get parentElement() { return this.parent; }

  addEventListener(type, listener) {
    const list = this.listeners.get(type) || [];
    list.push(listener);
    this.listeners.set(type, list);
  }
  append(...nodes) {
    for (const node of nodes) {
      node.parent = this;
      this.children.push(node);
    }
  }
  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }
  focus() {}
  blur() {}
  play() { this.paused = false; return Promise.resolve(); }
  pause() { this.paused = true; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  removeAttribute(name) { this.attributes.delete(name); }
  closest() { return this; }
  contains(node) { return this === node || this.children.includes(node); }
  scrollIntoView() {}
  getBoundingClientRect() { return {left: 0, top: 0, width: 200, height: 40}; }
  querySelector(selector) {
    if (!this._childrenBySelector.has(selector)) {
      const child = new FakeElement(`${this.name} ${selector}`);
      child.parent = this;
      this._childrenBySelector.set(selector, child);
    }
    return this._childrenBySelector.get(selector);
  }
  querySelectorAll(selector) {
    if (selector === ".split-caption") return this.children.flatMap((item) => item.children.filter((child) => child.classList.contains("split-caption")));
    return [];
  }
  dispatch(type, event = {}) {
    for (const listener of this.listeners.get(type) || []) {
      listener({ stopPropagation() {}, preventDefault() {}, target: this, ...event });
    }
  }
  click() { this.dispatch("click"); }
}

/* The workbench publishes its measured video column through CSS custom
   properties, so the fake style has to record setProperty writes. */
class FakeStyle {
  constructor() { this.properties = new Map(); }
  setProperty(name, value) { this.properties.set(name, String(value)); }
  getPropertyValue(name) { return this.properties.get(name) || ""; }
}

let copiedTitle = "";
const elements = new Map();
const pageHtml = fs.readFileSync(new URL("../static/index.html", import.meta.url), "utf8");
assert.ok(pageHtml.indexOf('src="/static/breakdown.js?') < pageHtml.indexOf('src="/static/app.js?'),
  "拆解模块必须先于账号初始化注册，避免新脚本首次加载时错过账号通知");
const pageIds = new Set([...pageHtml.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]));
function elementFor(id) {
  if (!elements.has(id)) elements.set(id, new FakeElement("#" + id));
  return elements.get(id);
}

const documentListeners = new Map();
const document = {
  body: new FakeElement("body"),
  querySelector: (selector) => {
    const match = /\[data-breakdown-picker="([a-z]+)"\] \.topics-select-control/.exec(selector);
    if (match) return elementFor(`picker-host-${match[1]}`);
    return elementFor(selector);
  },
  querySelectorAll: () => [],
  // 与真实页面保持一致：被移除的节点必须返回 null，不能被测试自动补造。
  getElementById: (id) => pageIds.has(id) ? elementFor(id) : null,
  createElement: (tag) => new FakeElement(`<${tag}>`),
  createElementNS: (_ns, tag) => new FakeElement(`<${tag}>`),
  addEventListener(type, listener) {
    const list = documentListeners.get(type) || [];
    list.push(listener);
    documentListeners.set(type, list);
  },
  removeEventListener(type, listener) {
    const list = documentListeners.get(type) || [];
    documentListeners.set(type, list.filter((item) => item !== listener));
  },
  dispatch(type, event = {}) {
    for (const listener of [...(documentListeners.get(type) || [])]) {
      listener({ stopPropagation() {}, preventDefault() {}, ...event });
    }
  },
};

const ROOT = elementFor("breakdownContent");
ROOT.querySelectorAll = () => [];
// Both dialogs carry the `hidden` attribute in index.html, so the fake DOM has to
// start them hidden as well or the keyboard guards would look already-open.
elementFor("breakdownTopicModal").hidden = true;
elementFor("breakdownDeleteModal").hidden = true;

const RECORD = {
  id: "breakdown-1",
  accountId: "account-a",
  title: "参考视频标题",
  shareText: "https://v.douyin.com/x",
  taskId: "task-1",
  analysis: null,
  analysisStatus: "idle",
  analysisError: "",
  topicId: "",
  createdAt: "2026-09-19T02:00:00+00:00",
  updatedAt: "2026-09-19T02:00:00+00:00",
};
/* 结果页标题栏只显示前 40 个字，多出来的部分用省略号收尾；列表保留完整标题。 */
const LONG_TITLE = "这条视频是AI帮我做的。我只准备了脚本，后面从生成声音，到做数字人，再到自动剪辑和包装，基本都交给 Agent 自己跑完了，这次用的是 Avatar5 数字人模型";
const ANALYSIS = {
  topic: "用 AI 整理一周资料",
  audience: "职场人",
  hook: "先抛反常识",
  sections: [{ name: "开场钩子", purpose: "制造悬念", keyPoint: "整理不是勤快" }],
};
/* 服务端按拆解分析算出的选题初稿，弹窗的标题与大纲都预填它。 */
const TOPIC_DRAFT = { title: "用 AI 整理一周资料", outline: "受众：职场人\n开头钩子：先抛反常识" };
function completedTask() {
  return {
    taskId: "task-1",
    phase: "complete",
    message: "视频与文案已就绪。",
    duration: 12,
    videoFile: "task-1/video.mp4",
    posterFile: "",
    author: "未知作者",
    metrics: { likes: 0, comments: 503, shares: 46 },
    publishedAt: "9月18日",
    transcript: "开场先讲反常识",
    transcriptSegments: [
      { start: 0, end: 5, text: "开场先讲反常识" },
      { start: 5, end: 12, text: "然后给方法" },
    ],
    waveformPeaks: [0.2, 0.9, 0.4, 0.7, 0.3, 0.8, 0.5, 0.6],
  };
}

const fetchCalls = [];
let dispatchedDelete = false;
let topicLinked = false;
const retriedRecords = [];
let taskTwoOverride = null;
let holdRecordReads = false;
const heldRecordReads = [];
let authorResponse = {bloggerId: "b1", profileUrl: "https://www.douyin.com/user/MS4wExample", following: true, nickname: "作者", uniqueId: "abc"};
let openedMonitor = null;
function fetch(url, options = {}) {
  fetchCalls.push({ url, options });
  if (holdRecordReads && /^\/api\/breakdowns\/breakdown-[12]$/.test(url) && !options.method) {
    return new Promise(resolve => heldRecordReads.push({ url, resolve }));
  }
  const respond = (payload) => Promise.resolve({ ok: true, status: 200, json: async () => payload });
  if (url.endsWith("/author")) return respond(authorResponse);
  if (url.endsWith("/author/monitor")) return respond({...authorResponse, following: true});
  if (url.endsWith("/writing-assets/hook") && options.method === "POST") return respond({ id: "asset-hook-1", kind: "hook" });
  if (url === "/api/creation/transcription-quote") return respond({ estimatedPoints: "30", source: "link", durationSeconds: 900 });
  if (url === "/api/accounts/account-a/breakdowns" && options.method === "POST") {
    return respond({ ...RECORD, id: "breakdown-2", taskId: "task-2", title: "" });
  }
  if (url === "/api/accounts/account-a/breakdowns") return respond({ items: [{ ...RECORD, task: { phase: "complete", message: "" } }] });
  if (url === "/api/breakdowns/breakdown-1/analyze" && options.method === "POST") {
    return respond({ ...RECORD, analysis: ANALYSIS, topicDraft: TOPIC_DRAFT, analysisStatus: "complete", task: completedTask() });
  }
  if (url === "/api/breakdowns/breakdown-2/retry" && options.method === "POST") {
    retriedRecords.push(url);
    return respond({ ...RECORD, id: "breakdown-2", title: "参考视频标题", analysisStatus: "pending",
      task: { ...completedTask(), phase: "queued", message: "已重新开始拆解。", creationService: { parse: { taskId: "P-1", status: "succeeded" } } } });
  }
  if (url === "/api/breakdowns/breakdown-1/topic" && options.method === "POST") {
    topicLinked = true;
    return respond({ topic: { id: "topic-1", category: "daily" }, breakdown: { ...RECORD, topicId: "topic-1" } });
  }
  if (url === "/api/breakdowns/breakdown-1" && options.method === "DELETE") {
    dispatchedDelete = true;
    return respond({ id: "breakdown-1" });
  }
  if (url === "/api/breakdowns/breakdown-2") {
    return respond(taskTwoOverride || { ...RECORD, id: "breakdown-2", taskId: "task-2", title: LONG_TITLE, task: { ...completedTask(), taskId: "task-2" } });
  }
  if (url === "/api/breakdowns/breakdown-1") {
    return respond({ ...RECORD, topicId: topicLinked ? "topic-1" : "", task: completedTask() });
  }
  throw new Error("Unexpected fetch: " + url);
}

const timers = [];
const windowListeners = new Map();
/* Frames are queued instead of run inline: the playback sync re-schedules itself,
   so the test drives the clock one frame at a time. */
const animationFrames = new Map();
let frameSeq = 0;
const sandbox = {
  CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options.detail; } },
  dispatchEvent(event) { for (const listener of windowListeners.get(event.type) || []) listener(event); },
  console,
  document,
  fetch,
  setTimeout: (callback, delay) => { timers.push({ callback, delay }); return timers.length; },
  clearTimeout: () => {},
  requestAnimationFrame: (callback) => { frameSeq += 1; animationFrames.set(frameSeq, callback); return frameSeq; },
  cancelAnimationFrame: (handle) => { animationFrames.delete(handle); },
  navigator: { clipboard: { readText: async () => "https://v.douyin.com/x", writeText: async text => { copiedTitle = text; } } },
  addEventListener(type, listener) {
    const list = windowListeners.get(type) || [];
    list.push(listener);
    windowListeners.set(type, list);
  },
};
sandbox.window = sandbox;
sandbox.monitorModule = {openBlogger: (...args) => { openedMonitor = args; }};
sandbox.setTimeout = sandbox.setTimeout;
/* 选题页自己管补读，拆解只负责在写入后登记一次。 */
const topicInvalidations = { count: 0 };
sandbox.topicsModule = { invalidate: () => { topicInvalidations.count += 1; } };

function flushFrames() {
  const pending = [...animationFrames.values()];
  animationFrames.clear();
  for (const callback of pending) callback();
}

const toasts = [];
globalThis.window = sandbox;
sandbox.showToast = (...args) => toasts.push(args);

const source = fs.readFileSync("static/breakdown.js", "utf8");
vm.runInNewContext(source, sandbox, { filename: "static/breakdown.js" });

const module = sandbox.window.breakdownModule;
assert.equal(typeof module?.onAccountChange, "function", "拆解视频 exposes an account hook to the workspace");

/* ---- 列表与新建 ---- */
const settle = async () => {
  for (let index = 0; index < 25; index += 1) await Promise.resolve();
  flushFrames();
};
module.onAccountChange("account-a");
await settle();
assert.equal(elementFor("breakdownList").children.length, 1, "the account's records render in the list");
// Row shape mirrors a 脚本 row: status dot, title, then date · state.
assert.equal(elementFor("breakdownList").children[0].children[0].children[0].className, "breakdown-item-dot", "a record leads with its status dot");
assert.equal(elementFor("breakdownList").children[0].children[0].children[1].textContent, "参考视频标题", "a record shows its title");
assert.match(elementFor("breakdownList").children[0].children[0].children[2].textContent, /· 可拆解$/, "the meta line carries the date and the state");
assert.equal(elementFor("breakdownEmpty").hidden, true, "the empty hint hides once a record exists");

const detail = elementFor("breakdownList").children[0].children[0];
holdRecordReads = true;
detail.click();
assert.equal(elementFor("breakdownForm").hidden, true, "读取历史记录时不显示新建表单");
assert.equal(elementFor("breakdownTaskState").hidden, true, "详情尚未返回时不显示虚假的任务进度");
assert.equal(elementFor("breakdownRecordLoading").hidden, false, "记录读取使用独立加载提示");
detail.click();
assert.equal(heldRecordReads.length, 1, "快速重复点击加载中的记录只读取一次");
heldRecordReads.shift().resolve({ ok: true, json: async () => ({ ...RECORD, task: completedTask() }) });
holdRecordReads = false;
await settle();
const readsAfterOpen = fetchCalls.length;
elementFor("breakdownVideo").currentTime = 4;
detail.click();
assert.equal(fetchCalls.length, readsAfterOpen, "点击当前记录不重新请求或重置播放器");
assert.equal(elementFor("breakdownVideo").currentTime, 4);
assert.equal(elementFor("breakdownRecordLoading").hidden, true);

assert.equal(elementFor("breakdownResult").hidden, false, "opening a completed record shows the result page");
assert.equal(elementFor("breakdownResultTitle").textContent, "参考视频标题", "结果页标题沿用记录标题");
assert.equal(elementFor("breakdownTranscript").children.length, 2, "every transcript segment renders");
assert.ok(elementFor("breakdownVideo").src.endsWith("task-1/video.mp4"), "the reference video is served from the task directory");
assert.match(elementFor("breakdownVideo").src, /^\/api\/files\//, "media goes through the file route");
assert.equal(elementFor("breakdownWaveform").children.length, 8, "the timeline draws one bar per peak");
assert.equal(elementFor("breakdownPlayhead").style.left.endsWith("px"), true, "the playhead is positioned on the lane");
assert.equal(elementFor("breakdownAnalysisEmpty").hidden, false, "an unanalysed record shows the empty state");
assert.equal(elementFor("breakdownAnalysisBody").children.length, 0, "no placeholder analysis is rendered");
assert.equal(elementFor("breakdownTaskState").hidden, true, "a finished record hides the progress card so the result stands alone");

/* 已移除提示与显隐入口，视频和内容两列保持显示。 */
for (const id of ["breakdownTranscriptMeta", "toggleBreakdownVideo", "toggleBreakdownContent", "breakdownPanelControls", "breakdownPanelControlsFallback"]) {
  assert.equal(pageIds.has(id), false, `${id} 不再出现在页面中`);
}
assert.equal(elementFor("breakdownVideoPanel").hidden, false);
assert.equal(elementFor("breakdownContentPanel").hidden, false);
assert.equal(elementFor("breakdownWorkbench").dataset.visiblePanels, "video content");

/* Full transcript stays visible beside the four results. */
assert.equal(elementFor("breakdownTranscript").hidden, false);
assert.equal(elementFor("breakdownAnalysisState").hidden, false);
assert.equal(elementFor("breakdownAnalyzeButton").hidden, false);
assert.equal(elementFor("breakdownTimeline").hidden, true);
assert.equal(elementFor("breakdownHint").hidden, true);

/* 文案是按钮，点击定位后空格应切换播放，并取消按钮的默认再次定位。 */
const focusedCaption = elementFor("breakdownTranscript").children[1].children[1];
focusedCaption.matches = (selector) => selector.split(", ").includes("button");
focusedCaption.click();
let captionSpacePrevented = false;
document.dispatch("keydown", { code: "Space", key: " ", target: focusedCaption,
  preventDefault() { captionSpacePrevented = true; } });
assert.equal(elementFor("breakdownVideo").paused, false, "文案获得焦点时空格开始播放");
assert.equal(captionSpacePrevented, true, "空格取消文案按钮的默认点击，避免跳回段首");
elementFor("breakdownVideo").currentTime = 8;
document.dispatch("keydown", { code: "Space", key: " ", target: focusedCaption, repeat: true });
assert.equal(elementFor("breakdownVideo").paused, false, "长按空格不会反复切换");
document.dispatch("keydown", { code: "Space", key: " ", target: focusedCaption });
assert.equal(elementFor("breakdownVideo").paused, true, "再次按空格暂停");
assert.equal(elementFor("breakdownVideo").currentTime, 8, "空格暂停保留当前播放位置");

document.dispatch("keydown", { code: "Space", key: " ", target: elementFor("breakdownContent") });
assert.equal(elementFor("breakdownVideo").paused, false, "空格开始播放视频");
elementFor("breakdownVideo").dispatch("play");
elementFor("breakdownVideo").currentTime = 3;
flushFrames();
assert.equal(elementFor("breakdownTrack").querySelector(".clock").textContent, "00:03", "音轨时钟跟随视频播放时间");
assert.equal(elementFor("breakdownPlayhead").style.left, "50px", "定位线按视频时间停在音轨 25% 处");

elementFor("breakdownPlaybackToggle").click();
assert.equal(elementFor("breakdownVideo").paused, true, "播放按钮同样可以暂停");
elementFor("breakdownPlaybackToggle").click();
assert.equal(elementFor("breakdownVideo").paused, false, "播放按钮可以继续播放");
document.dispatch("keydown", { code: "Space", key: " ", target: { matches: (selector) => selector.includes("textarea") } });
assert.equal(elementFor("breakdownVideo").paused, false, "输入框内按空格留给文本，不控制视频");
elementFor("breakdownDeleteModal").hidden = false;
document.dispatch("keydown", { code: "Space", key: " ", target: elementFor("breakdownContent") });
assert.equal(elementFor("breakdownVideo").paused, false, "弹窗打开时空格不会误触播放");
elementFor("breakdownDeleteModal").hidden = true;

elementFor("breakdownVideo").dispatch("pause");
elementFor("breakdownTrack").dispatch("pointerdown", { pointerId: 7, clientX: 100 });
assert.equal(elementFor("breakdownVideo").currentTime, 6, "按下音轨即把视频跳到落点时间");
document.dispatch("pointermove", { pointerId: 7, clientX: 200 });
assert.equal(elementFor("breakdownVideo").currentTime, 12, "拖动过程中视频持续跟随");
document.dispatch("pointerup", { pointerId: 7, clientX: 50 });
assert.equal(elementFor("breakdownVideo").currentTime, 3, "松手后停在落点时间");
assert.equal(elementFor("breakdownPlayhead").style.left, "50px", "定位线停在落点");
// Seeking is asynchronous, so a stale timeupdate must not drag the playhead back.
elementFor("breakdownVideo").currentTime = 0;
elementFor("breakdownVideo").dispatch("timeupdate");
assert.equal(elementFor("breakdownPlayhead").style.left, "50px", "视频尚未跳到位时定位线保持在落点");
elementFor("breakdownVideo").currentTime = 3;
elementFor("breakdownVideo").dispatch("seeked");
elementFor("breakdownVideo").currentTime = 9;
elementFor("breakdownVideo").dispatch("timeupdate");
assert.equal(elementFor("breakdownPlayhead").style.left, "150px", "seek 到位后定位线重新跟随视频");

/* ---- 分析 ---- */
elementFor("breakdownAnalyzeButton").click();
await settle();
assert.equal(elementFor("breakdownAnalysisBody").children.length, 4, "the analysis renders three takeaways plus the structure");
assert.equal(elementFor("breakdownAnalysisState").hidden, false, "历史结果保留补充分析入口");
assert.equal(elementFor("breakdownAnalyzeButton").textContent, "补充分析");
assert.equal(elementFor("breakdownAnalysisBody").hidden, false, "分析完成后 Tab 里直接展示结果");
assert.equal(elementFor("breakdownAddTopicButton").disabled, false, "an analysed record can be added to 选题");
assert.equal(fetchCalls.filter((call) => call.url.endsWith("/analyze")).length, 1, "analyzing posts exactly once");
// 已有历史分析的记录再次补充时，请求返回前也必须立即显示执行状态。
elementFor("breakdownAnalyzeButton").click();
assert.equal(elementFor("breakdownAnalyzeButton").hidden, false, "执行中按钮保持可见");
assert.equal(elementFor("breakdownAnalyzeButton").disabled, true, "执行中禁止重复提交");
assert.equal(elementFor("breakdownAnalyzeButton").textContent, "正在补充分析…");
assert.match(elementFor("breakdownAnalysisEmpty").textContent, /正在补充分析/);
assert.equal(elementFor("breakdownResult").hidden, false, "补充期间保留已有结果");
elementFor("breakdownAnalyzeButton").click();
assert.equal(fetchCalls.filter(call => call.url.endsWith("/analyze")).length, 2, "重复点击不再发送请求");
ANALYSIS.hookQuote = "开场先讲反常识";
ANALYSIS.templates = {
  hook: { name: "反常识开场", content: "先提出反常识观点", note: "先提出反常识观点", example: ANALYSIS.hookQuote },
  structure: { name: "反常识引入，方法解答", content: "反常识钩子 → 方法解答", note: "先吸引注意，再解决问题", example: "" },
  ending: null,
};
await settle();
assert.equal(elementFor("breakdownAnalyzeButton").hidden, true, "模板草稿完整后隐藏补充入口");
assert.equal(elementFor("breakdownAnalyzeButton").textContent, "补充分析");


/* 添加先预填共享编辑器，确认时才提交编辑内容。 */
let draftContext;
sandbox.openWritingAssetDraft = context => { draftContext = context; return true; };
const hookSave = elementFor("breakdownAnalysisBody").children[1].children[0].children[1];
hookSave.click();
assert.equal(fetchCalls.filter(call => call.url.endsWith("/writing-assets/hook")).length, 0);
assert.equal(draftContext.draft.name, "反常识开场");
assert.equal(draftContext.draft.example, ANALYSIS.hookQuote);
assert.equal(elementFor("breakdownAnalysisBody").children[1].children[0].children[0].textContent, "开头钩子：反常识开场");
assert.equal(elementFor("breakdownAnalysisBody").children[2].children[1].children[1].textContent, "方法解答");
assert.equal(elementFor("breakdownAnalysisBody").children[2].children.length, 3, "结构只展示名称、流程和说明，不重复渲染原视频步骤");
const edited = { ...draftContext.draft, name: "我的反差开头" };
const savedAsset = await draftContext.save(edited);
draftContext.onSaved(savedAsset);
assert.equal(JSON.parse(fetchCalls.find(call => call.url.endsWith("/writing-assets/hook")).options.body).name, "我的反差开头");
assert.equal(elementFor("breakdownAnalysisBody").children[1].children[0].children[1].textContent, "已添加");
assert.equal(elementFor("breakdownAnalysisBody").children[3].children[0].children[1].hidden, true, "未分析CTA不提供入库按钮");

/* ---- 加入到选题 ---- */
elementFor("breakdownAddTopicButton").click();
assert.equal(elementFor("breakdownTopicModal").hidden, false, "加入到选题 opens the topic dialog");
// 标题与大纲预填服务端算好的初稿，和最终写入的内容是同一份来源。
assert.equal(elementFor("breakdownTopicTitleInput").value, TOPIC_DRAFT.title, "标题预填拆解分析给出的选题");
assert.equal(elementFor("breakdownTopicOutlineInput").value, TOPIC_DRAFT.outline, "大纲预填拆解分析给出的初稿");
assert.equal(elementFor("breakdownTopicFormatSelect").value, "video", "内容形式默认视频");
assert.equal(elementFor("breakdownTopicWeekSelect").value.length, 10, "the week picker defaults to a real Monday");
        const weekOptions = elementFor("picker-host-week").children[1].children;
assert.equal(weekOptions.length, 8, "the picker offers two past weeks and five future weeks");
assert.ok(weekOptions.some((option) => option.textContent.includes("（本周）")), "the current week is labelled");
        elementFor("picker-host-category").children[0].click();
        const categoryOptions = elementFor("picker-host-category").children[1].children;
assert.equal(categoryOptions.length, 4, "the category picker mirrors the 选题 categories");
categoryOptions[1].click();
assert.equal(elementFor("breakdownTopicCategorySelect").value, "daily", "picking a category stores its value");
        elementFor("picker-host-format").children[0].click();
        const formatOptions = elementFor("picker-host-format").children[1].children;
assert.equal(formatOptions.length, 2, "the format picker offers 视频与图文");
formatOptions[1].click();
assert.equal(elementFor("breakdownTopicFormatSelect").value, "article", "picking a format stores its value");

/* 空标题不该写入：标题是选题库里的主键信息，不能存一条没有名字的选题。 */
elementFor("breakdownTopicTitleInput").value = "   ";
elementFor("confirmBreakdownTopicButton").click();
await settle();
assert.equal(fetchCalls.filter((call) => call.url.endsWith("/topic")).length, 0, "空标题不写请求");
assert.equal(elementFor("breakdownTopicModal").hidden, false, "空标题时弹窗保持打开");
assert.match(elementFor("breakdownTopicModalMessage").textContent, /标题/, "空标题给出提示");

elementFor("breakdownTopicTitleInput").value = "改名后的选题";
elementFor("breakdownTopicOutlineInput").value = "受众：职场人";
elementFor("confirmBreakdownTopicButton").click();
await settle();
const topicCall = fetchCalls.find((call) => call.url.endsWith("/topic"));
assert.ok(topicCall, "confirming writes the topic");
const topicBody = JSON.parse(topicCall.options.body);
assert.deepEqual(
  Object.keys(topicBody).sort(),
  ["category", "format", "outline", "publishDate", "title", "weekStart"],
  "标题、大纲、分类、形式、周与计划发布一起提交",
);
assert.equal(topicBody.title, "改名后的选题", "提交改过的标题");
assert.equal(topicBody.outline, "受众：职场人", "提交改过的大纲");
assert.equal(topicBody.format, "article", "提交选中的内容形式");
assert.equal(elementFor("breakdownTopicModal").hidden, true, "the dialog closes after a successful write");
assert.equal(elementFor("breakdownAddTopicButton").disabled, true, "a record that already fed a topic cannot add a duplicate");
assert.match(elementFor("breakdownAddTopicButton").textContent, /已加入选题/, "the button reports the linked state");
assert.equal(topicInvalidations.count, 1, "writing a topic tells 选题 to catch up on its next visit");

/* ---- 面板切换数据 ---- */
assert.ok(elementFor("breakdownList").children.length >= 1, "the list stays populated after the write");

/* ---- 删除 ---- */
assert.equal(elementFor("breakdownList").children[0].children.length, 1, "记录卡片不再自带删除按钮");
elementFor("breakdownActionsButton").click();
elementFor("breakdownDeleteButton").click();
assert.equal(elementFor("breakdownDeleteModal").hidden, true, "右上角删除不弹出模态框");
assert.equal(elementFor("breakdownActionsPanel").hidden, false, "第一次点击保持菜单打开");
assert.equal(elementFor("breakdownDeleteButton").textContent, "确认删除");
assert.equal(dispatchedDelete, false, "第一次点击不发送删除请求");
elementFor("breakdownActionsButton").click();
assert.equal(elementFor("breakdownDeleteButton").textContent, "删除", "关闭菜单重置确认状态");
elementFor("breakdownActionsButton").click();
elementFor("breakdownDeleteButton").click();
assert.equal(dispatchedDelete, false, "重新打开菜单仍需两次点击");
elementFor("breakdownDeleteButton").click();
assert.equal(elementFor("breakdownDeleteButton").disabled, true, "删除请求期间禁用按钮");
await settle();
assert.equal(dispatchedDelete, true, "confirming sends the delete request");
assert.equal(elementFor("breakdownList").children.length, 0, "the deleted record leaves the list");
assert.equal(elementFor("breakdownForm").hidden, false, "删除后回到空白输入界面");
assert.equal(elementFor("breakdownShareInput").value, "", "删除后不保留已删除的链接");
assert.equal(elementFor("breakdownFeeCap").hidden, true, "报价返回后空白界面也不显示消耗提示");
assert.equal(elementFor("breakdownFeeCap").textContent, "");

/* ---- 新建拆解 ---- */
// 看过记录之后，输入框里往往还留着上一条的分享文案；新建拆解必须从空白开始。
elementFor("breakdownShareInput").value = "https://v.douyin.com/seen";
elementFor("breakdownNewButton").click();
assert.equal(elementFor("breakdownForm").hidden, false, "新建拆解 reveals the share-link form");
assert.equal(elementFor("breakdownShareInput").value, "", "新建拆解 starts from an empty link box");
assert.equal(elementFor("breakdownDeleteButton").disabled, true, "没有选中记录时右上角的删除不可用");
assert.equal(elementFor("breakdownAddTopicButton").disabled, true, "没有选中记录时加入选题也不可用");
elementFor("breakdownPasteButton").click();
await settle();
assert.equal(elementFor("breakdownShareInput").value, "https://v.douyin.com/x", "粘贴 reads the clipboard");
elementFor("breakdownForm").dispatch("submit");
await settle();
const createCall = fetchCalls.find((call) => call.method === "POST" || (call.url === "/api/accounts/account-a/breakdowns" && call.options.method === "POST"));
assert.ok(createCall, "submitting creates a breakdown record");
assert.equal(JSON.parse(createCall.options.body).shareText, "https://v.douyin.com/x", "the share link is sent as-is");
assert.equal(elementFor("breakdownShareInput").value, "https://v.douyin.com/x", "submitted link remains available in the processing card");
// 作品标题常常是一整段发布文案：结果页只显示前 40 个字，列表保留完整标题。
assert.equal(elementFor("breakdownResultTitle").textContent, LONG_TITLE.slice(0, 40) + "...", "结果页标题显示前 40 个字并省略");
assert.equal(elementFor("breakdownList").children[0].children[0].children[1].textContent, LONG_TITLE, "列表保留完整标题");
const titleMeta = elementFor("breakdownResultMeta").children;
assert.match(titleMeta[0].textContent, /^点赞 .*评论 .*分享 /, "互动数据排在副标题左侧");
assert.equal(titleMeta[0].textContent, "点赞 0　评论 503　分享 46", "缺失字段整体隐藏，真实的零值仍显示");
const sourceMeta = titleMeta[1].children;
assert.equal(sourceMeta[1].children[0].textContent, "查看主页");
assert.equal(sourceMeta[1].children[1].textContent, "查看监控");
sourceMeta[1].children[1].click();
assert.deepEqual(openedMonitor, ["account-a", "b1", "作者"]);
assert.equal(sourceMeta[0].textContent, "00:12", "未知作者不显示占位符和分隔符");
assert.equal(sourceMeta[2].textContent, "复制标题");
assert.equal(sourceMeta[3].textContent, "查看原视频 ↗");
sourceMeta[2].click();
await settle();
assert.equal(copiedTitle, LONG_TITLE, "复制完整原始标题，不复制截断的显示标题");

/* 切换等待期间保留右侧内容；只提交最后一次选择，失败恢复原记录。 */
const openRow = id => elementFor("breakdownList").children.find(row => row.dataset.breakdownId === id).children[0].click();
// 重新读取列表，保留已打开的第二条记录，并补回第一条。
for (const listener of windowListeners.get("workspace-module-change") || []) listener({ detail: { module: "split" } });
await settle();
// 第一条虽已从列表删除，旧按钮仍代表同样的用户打开动作。
holdRecordReads = true;
const beforeSwitchTitle = elementFor("breakdownResultTitle").textContent;
const beforeSwitchCaption = elementFor("breakdownTranscript").children[0];
detail.click();
assert.equal(elementFor("breakdownResult").hidden, false, "等待下一条记录时结果区不能闪成空白");
assert.equal(elementFor("breakdownResultTitle").textContent, beforeSwitchTitle);
assert.equal(elementFor("breakdownTranscript").children[0], beforeSwitchCaption, "请求期间不重建旧内容");
assert.equal(elementFor("breakdownRecordLoading").hidden, true, "已有结果时不插入加载占位");
assert.equal(elementFor("breakdownDeleteButton").disabled, true, "切换等待时禁止操作旧记录");
const staleSwitch = heldRecordReads.shift();
openRow("breakdown-2"); // 回到当前记录，取消待完成的切换。
staleSwitch.resolve({ ok: true, json: async () => ({ ...RECORD, title: "过期切换", task: completedTask() }) });
await settle();
assert.equal(elementFor("breakdownResultTitle").textContent, beforeSwitchTitle);
assert.equal(elementFor("breakdownTranscript").children[0], beforeSwitchCaption);
detail.click();
heldRecordReads.shift().resolve({ ok: false, json: async () => ({ message: "读取失败" }) });
await settle();
assert.equal(elementFor("breakdownResult").hidden, false);
assert.equal(elementFor("breakdownResultTitle").textContent, beforeSwitchTitle);
assert.equal(elementFor("breakdownDeleteButton").disabled, false, "失败后恢复当前记录操作");
detail.click();
heldRecordReads.shift().resolve({ ok: true, json: async () => ({ ...RECORD, task: completedTask() }) });
await settle();
assert.equal(elementFor("breakdownResultTitle").textContent, RECORD.title);
openRow("breakdown-2");
heldRecordReads.shift().resolve({ ok: true, json: async () => ({ ...RECORD, id: "breakdown-2", title: LONG_TITLE, task: completedTask() }) });
await settle();
holdRecordReads = false;

/* 离开再返回同一记录时，较早的响应不得覆盖最新详情。 */
holdRecordReads = true;
elementFor("breakdownNewButton").click();
openRow("breakdown-2");
elementFor("breakdownNewButton").click();
openRow("breakdown-2");
assert.equal(elementFor("breakdownForm").hidden, true);
assert.equal(elementFor("breakdownTaskState").hidden, true);
const oldRead = heldRecordReads.shift();
const currentRead = heldRecordReads.shift();
currentRead.resolve({ ok: true, json: async () => ({ ...RECORD, id: "breakdown-2", title: "最新记录", task: completedTask() }) });
await settle();
oldRead.resolve({ ok: true, json: async () => ({ ...RECORD, id: "breakdown-2", title: "过期记录", task: { phase: "failed" } }) });
await settle();
assert.equal(elementFor("breakdownResultTitle").textContent, "最新记录", "过期响应不能覆盖当前记录");
assert.equal(elementFor("breakdownTaskState").hidden, true);
holdRecordReads = false;

/* Result metadata uses media attribution; billing stays off the result page. */
assert.equal(elementFor("breakdownResultFees").hidden, true);
assert.equal(elementFor("breakdownResultMeta").hidden, false);
assert.equal(elementFor("breakdownResultMeta").children[1].children[0].textContent, "00:12");

for (const [phase, analysisStatus, step] of [
  ["parsing", "pending", 0],
  ["downloading", "pending", 1],
  ["extracting", "pending", 2],
  ["uploading", "pending", 3],
  ["transcribing", "pending", 3],
  ["fetching", "pending", 3],
  ["rewriting", "pending", 3],
  ["complete", "pending", 4],
  ["complete", "running", 4],
]) {
  const timersBefore = timers.length;
  taskTwoOverride = { ...RECORD, id: "breakdown-2", analysisStatus, task: { ...completedTask(), phase } };
  for (const listener of windowListeners.get("workspace-module-change") || []) listener({ detail: { module: "split" } });
  await settle();
  assert.equal(elementFor("breakdownForm").hidden, true, phase + ": hide locked input card");
  assert.equal(elementFor("breakdownShareInput").readOnly, true);
  assert.equal(elementFor("breakdownSubmitButton").disabled, true);
  // 记录还没就绪时保留标题栏（右上角动作挂在那里），但不渲染工作台。
  assert.equal(elementFor("breakdownResult").hidden, true, phase + ": status card replaces record header");
  assert.equal(elementFor("breakdownResult").classList.contains("is-pending"), true);
  assert.equal(elementFor("breakdownWorkbench").hidden, true);
  assert.equal(elementFor("breakdownTimeline").hidden, true);
  assert.equal(elementFor("breakdownHint").hidden, true);
  assert.equal(elementFor("breakdownDeleteButton").disabled, false, "进行中的记录也能从右上角删除");
  assert.equal(elementFor("breakdownProgress").children[step].className, "is-current");
  const expectedSubtitle = { parsing: "正在解析视频地址…", downloading: "正在下载视频…", extracting: "正在提取音频…", uploading: "正在上传音频…", transcribing: "正在转写视频文案…", fetching: "正在获取转写结果…", rewriting: "正在整理转写文案…", complete: analysisStatus === "pending" ? "等待开始内容分析…" : "正在分析内容结构…" }[phase];
  assert.equal(elementFor("breakdownProgress").children[step].children[1].children[1].textContent, expectedSubtitle);
  if (step > 0) assert.equal(elementFor("breakdownProgress").children[0].children[1].children[1].textContent, "已获取视频地址");
  if (step < 4) assert.equal(elementFor("breakdownProgress").children[4].children[1].children[1].textContent, "等待内容分析");
  assert.ok(timers.length > timersBefore, "polling continues through analysis");
  const currentStep = elementFor("breakdownProgress").children[step];
  const currentMarker = currentStep.children[0];
  for (let refresh = 0; refresh < 3; refresh += 1) {
    timers.at(-1).callback();
    await settle();
    assert.equal(elementFor("breakdownProgress").children[step], currentStep,
      phase + ": polling must retain the step node to keep the animation running");
    assert.equal(currentStep.children[0], currentMarker, "keep the animated marker mounted");
  }
  elementFor("breakdownProgress").children.forEach((item, index) => {
    assert.equal(item.getAttribute("aria-current"), index === step ? "step" : null);
  });
}
taskTwoOverride = { ...taskTwoOverride, analysisStatus: "failed", analysisError: "服务暂时不可用" };
for (const listener of windowListeners.get("workspace-module-change") || []) listener({ detail: { module: "split" } });
await settle();
assert.equal(elementFor("breakdownResult").hidden, false, "analysis failure keeps video and transcript accessible");
assert.equal(elementFor("breakdownAnalyzeButton").textContent, "重试分析");
assert.match(elementFor("breakdownAnalysisEmpty").textContent, /服务暂时不可用/);
assert.equal(fetchCalls.filter(call => call.url.endsWith("/analyze")).length, 2, "opening records never automatically calls analysis from the browser");
taskTwoOverride = { ...taskTwoOverride, analysisStatus: "idle", task: { ...completedTask(), phase: "failed", message: "转写失败", creationService: { parse: { status: "succeeded", statusLabel: "成功", chargedPoints: "1.000", quantity: "1" }, transcription: { status: "failed", statusLabel: "失败", errorCode: "upstream_error" } } } };
for (const listener of windowListeners.get("workspace-module-change") || []) listener({ detail: { module: "split" } });
await settle();
assert.equal(elementFor("breakdownProgress").children[0].className, "is-complete");
assert.equal(elementFor("breakdownProgress").children[3].className, "is-failed");
assert.equal(elementFor("breakdownProgress").children[3].children[1].children[1].textContent, "转写失败");
const stageRows = elementFor("breakdownStageSummary").children;
assert.equal(stageRows.length, 3, "解析与转写各一行，外加解析费不退提示");
assert.match(stageRows[0].children[0].textContent, /视频解析/);
assert.match(stageRows[0].children[1].textContent, /成功/);
assert.match(stageRows[1].children[1].textContent, /失败/);
assert.match(stageRows[2].textContent, /不退回解析费/, "解析已计费而转写失败时要告知解析费不退");
assert.equal(elementFor("breakdownRetryButton").hidden, false);
assert.equal(elementFor("breakdownResult").hidden, true, "失败只显示状态卡");
assert.equal(elementFor("breakdownResult").classList.contains("is-pending"), true);
assert.equal(elementFor("breakdownWorkbench").hidden, true, "没有结果时不渲染工作台");
assert.equal(elementFor("breakdownForm").hidden, true);
assert.ok(!pageHtml.includes('id="breakdownChangeLink"'), "拆解失败不显示更换链接按钮");
assert.equal(elementFor("breakdownFailedDelete").hidden, false);
taskTwoOverride.task.creationService = {};
for (const listener of windowListeners.get("workspace-module-change") || []) listener({ detail: { module: "split" } });
await settle();
assert.ok(elementFor("breakdownProgress").children.every(item => item.className === "is-pending"));
assert.match(elementFor("breakdownTaskDiagnostic").textContent, /阶段未知/);
/* 未登录时不启动拆解：先弹登录框，而不是先建一条记录再把「请先登录」写成它的失败原因。 */
{
  elementFor("breakdownForm").hidden = false;
  elementFor("breakdownNewButton").click();
  elementFor("breakdownShareInput").value = "https://v.douyin.com/needs-login";
  let prompts = 0;
  sandbox.accountModule = { requireLogin: async () => { prompts += 1; return false; } };
  fetchCalls.length = 0;

  elementFor("breakdownForm").dispatch("submit");
  await settle();

  assert.equal(prompts, 1, "点击「开始拆解」先判断登录状态");
  assert.deepEqual(fetchCalls, [], "未登录时不创建拆解记录");
  assert.equal(elementFor("breakdownSubmitButton").textContent, "开始拆解", "未登录时按钮不停在提交态");
  assert.equal(elementFor("breakdownFormMessage").textContent, "", "未登录时不该在表单里留下错误信息");
}

/* 已登录时登录检查放行，原有校验照常生效。 */
{
  elementFor("breakdownShareInput").value = "";
  sandbox.accountModule = { requireLogin: async () => true };
  fetchCalls.length = 0;
  elementFor("breakdownForm").dispatch("submit");
  await settle();
  assert.match(elementFor("breakdownFormMessage").textContent, /链接|音视频/, "已登录且没填来源时照常提示");
  assert.deepEqual(fetchCalls, [], "校验没过时依然不发请求");
}

/* 重新拆解就地重跑同一条任务：调用 retry 接口而不是新建记录，避免重复解析与重复计费。 */
{
  sandbox.accountModule = { requireLogin: async () => true };
  taskTwoOverride = { ...RECORD, id: "breakdown-2", analysisStatus: "idle",
    task: { ...completedTask(), phase: "failed", message: "转写失败",
      creationService: { parse: { taskId: "P-1", status: "succeeded", chargedPoints: "2.000", quantity: "1" },
        transcription: { taskId: "T-1", status: "failed", errorCode: "upstream_error" } } } };
  openRow("breakdown-2");
  await settle();
  assert.equal(elementFor("breakdownRetryButton").hidden, false);
  fetchCalls.length = 0;
  elementFor("breakdownRetryButton").click();
  await settle();
  assert.deepEqual(fetchCalls.filter(call => call.options.method === "POST").map((call) => call.url), ["/api/breakdowns/breakdown-2/retry"],
    "重新拆解只调用 retry 接口，不新建拆解记录");
  assert.deepEqual(retriedRecords, ["/api/breakdowns/breakdown-2/retry"]);
  assert.equal(elementFor("breakdownTaskState").hidden, false, "重试后回到进行中状态卡");
}

// 独立版纯文案没有逐词片段，仍应显示正文并允许分析重试。
{
  taskTwoOverride = { ...RECORD, id: "breakdown-2", analysisStatus: "failed", analysis: null,
    task: { ...completedTask(), transcript: "只有文案，不伪造时间码。", transcriptSegments: [], timestampsAvailable: false } };
  for (const listener of windowListeners.get("workspace-module-change") || []) listener({ detail: { module: "split" } });
  await settle();
  assert.equal(elementFor("breakdownTranscript").hidden, false);
  assert.equal(elementFor("breakdownTranscript").children[0].textContent, "只有文案，不伪造时间码。");
  assert.equal(elementFor("breakdownAnalyzeButton").disabled, false);
  assert.equal(elementFor("breakdownDownloadSrt").disabled, true);
  assert.match(elementFor("breakdownDownloadSrt").title, /不提供精准字幕/);
}

// 作者状态仅用本地接口；新增、未匹配、缺失均不发起资料查询。
taskTwoOverride = null;
const authorActions = () => elementFor("breakdownResultMeta").children[1].children[1];
async function reloadAuthor(response) {
  authorResponse = response;
  for (const listener of windowListeners.get("workspace-module-change") || []) listener({detail:{module:"split"}});
  await settle();
}
await reloadAuthor({bloggerId:"b1",profileUrl:"https://www.douyin.com/user/MS4wExample",following:false,nickname:"作者"});
assert.equal(authorActions().children[1].textContent, "添加监控");
authorActions().children[1].click();
await settle();
assert.equal(authorActions().children[1].textContent, "查看监控");
await reloadAuthor({bloggerId:"",profileUrl:"",following:false,uniqueId:"abc"});
assert.equal(authorActions().children[0].textContent, "复制抖音号");
authorActions().children[0].click();
await settle();
assert.equal(copiedTitle,"abc");
sandbox.navigator.clipboard.writeText = async () => { throw new Error("clipboard denied"); };
authorActions().children[0].click();
await settle();
assert.ok(toasts.some(args=>args[0] === "复制失败，请重试"));
await reloadAuthor({bloggerId:"",profileUrl:"",following:false,uniqueId:""});
assert.equal(authorActions().children.length,0);
module.onAccountChange("account-b");
assert.equal(elementFor("breakdownResult").hidden,true);

assert.ok(!pageHtml.includes('id="breakdownTaskDetails"'));
assert.ok(!pageHtml.includes('id="breakdownTaskStep"'));
assert.ok(!pageHtml.includes('id="breakdownTaskBilling"'));
console.log("frontend 拆解视频 module: ok");

/* Download-only entry never invokes the breakdown endpoint or changes records. */
await settle();
const respondDownload = payload => ({ ok: true, json: async () => payload });
const downloadRequests = [];
let finishDownload;
sandbox.fetch = async (url, options = {}) => {
  if (url.endsWith('/video-downloads')) {
    downloadRequests.push(JSON.parse(options.body));
    return new Promise(resolve => { finishDownload = resolve; });
  }
  return fetch(url, options);
};
FakeElement.prototype.remove = function () {
  if (this.parent) this.parent.children = this.parent.children.filter(child => child !== this);
};
let attachmentClicks = 0;
const originalClick = FakeElement.prototype.click;
FakeElement.prototype.click = function () {
  if (this.download && this.href?.endsWith('/file')) attachmentClicks += 1;
  return originalClick.call(this);
};
const beforeDownloadCount = elementFor('breakdownCount').textContent;
elementFor('breakdownShareInput').value = '';
elementFor('breakdownDownloadButton').click();
await settle();
assert.match(elementFor('breakdownFormMessage').textContent, /请先粘贴/);
assert.equal(downloadRequests.length, 0);
elementFor('breakdownShareInput').value = 'https://v.douyin.com/download/';
elementFor('breakdownDownloadButton').click();
elementFor('breakdownDownloadButton').click();
await settle();
assert.equal(downloadRequests.length, 1, 'double click creates one download job');
assert.equal(elementFor('breakdownSubmitButton').disabled, true);
finishDownload(respondDownload({id:'download-1',phase:'failed',retryable:true,message:'下载失败'}));
await settle();
assert.equal(elementFor('breakdownDownloadButton').disabled, false);
elementFor('breakdownDownloadButton').click();
await settle();
assert.equal(downloadRequests[0].requestId, downloadRequests[1].requestId, 'retry reuses idempotency key');
finishDownload(respondDownload({id:'download-1',phase:'complete',filename:'视频.mp4'}));
await settle();
assert.equal(attachmentClicks, 1);
assert.equal(elementFor('breakdownCount').textContent, beforeDownloadCount);
assert.equal(elementFor('breakdownResult').hidden, true);
assert.equal(elementFor('breakdownShareInput').value, 'https://v.douyin.com/download/');
assert.match(elementFor('breakdownFormMessage').textContent, /已发起浏览器下载/);
console.log('frontend download-only entry: ok');
