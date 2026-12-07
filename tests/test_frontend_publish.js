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
    this.value = "";
    this.textContent = "";
    this.className = "";
    this.hidden = false;
    this.disabled = false;
    this.files = [];
    this.style = { setProperty(name, value) { this[name] = String(value); } };
  }
  get textContent() { return (this._text || "") + this.children.map(child => child.textContent || "").join(""); }
  set textContent(value) { this._text = String(value); this.children = []; }
  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }
  dispatchEvent(event) {
    event.target ||= this;
    event.currentTarget = this;
    return (this.listeners.get(event.type) || []).map((listener) => listener(event));
  }
  click() { return Promise.all(this.dispatchEvent({ type: "click", target: this })); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text = ""; this.children = [...children]; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  getAttribute(name) { return this.attributes.get(name) || null; }
  focus() {}
  blur() {}
  pause() { this.paused = true; }
  play() { this.paused = false; return Promise.resolve(); }
  getBoundingClientRect() { return { left: 0, right: 200, top: 0, bottom: 24, width: 200, height: 24 }; }
  setPointerCapture() {}
  releasePointerCapture() {}
  closest(selector) {
    if (selector === "button[data-stage]" && this.dataset.stage) return this;
    if (selector === ".script-editor-panel") return elementFor(selector);
    return null;
  }
  querySelector() { return new FakeElement(`${this.name} child`); }
  querySelectorAll() { return []; }
}

const elements = new Map();
function elementFor(selector) {
  if (!elements.has(selector)) elements.set(selector, new FakeElement(selector));
  return elements.get(selector);
}

const document = {
  body: new FakeElement("body"),
  activeElement: null,
  querySelector: elementFor,
  createElement: (tag) => new FakeElement(`<${tag}>`),
  addEventListener() {},
  removeEventListener() {},
};

const fetchCalls = [];
let fetchOverride = null;
function response(payload, ok = true) { return { ok, json: async () => payload }; }
function fetch(url, options = {}) {
  fetchCalls.push({ url, options });
  if (fetchOverride) return fetchOverride(url, options);
  if (url === "/api/accounts") return Promise.resolve(response({ items: [] }));
  throw new Error(`Unexpected fetch: ${options.method || "GET"} ${url}`);
}

const timers = new Map();
let timerId = 0;
class FakeFileReader {
  readAsDataURL(file) {
    if (file.deferRead) {
      file.completeRead = () => {
        this.result = file.data;
        this.onload?.();
      };
      file.failRead = () => this.onerror?.();
      return;
    }
    if (file.failRead) {
      this.onerror?.();
      return;
    }
    this.result = file.data;
    this.onload?.();
  }
}

class FakeFormData {
  constructor() { this.parts = []; }
  append(name, value, filename) { this.parts.push({ name, value, filename }); }
  get(name) { return this.parts.find((part) => part.name === name)?.value ?? null; }
  has(name) { return this.parts.some((part) => part.name === name); }
}

const windowEvents = new Map();
const sandbox = {
  console,
  addEventListener(type, fn) { const handlers = windowEvents.get(type) || []; handlers.push(fn); windowEvents.set(type, handlers); },
  document,
  fetch,
  FileReader: FakeFileReader,
  FormData: FakeFormData,
  localStorage: { getItem: () => null, setItem() {} },
  navigator: { clipboard: { readText: async () => "" } },
  ResizeObserver: class { observe() {} },
  setTimeout(callback, delay) { const id = ++timerId; timers.set(id, { callback, delay }); return id; },
  clearTimeout(id) { timers.delete(id); },
  requestAnimationFrame(callback) { callback(); return 1; },
  cancelAnimationFrame() {},
  matchMedia: () => ({ matches: false }),
};
sandbox.window = sandbox;

const source = fs.readFileSync("static/app.js", "utf8");
const bridge = `
globalThis.__publishBridge = {
  seed({ accountItems, accountId, scriptId, script, assets = null, coverResults = [], titleValue = null }) {
    accounts = accountItems;
    activeAccountId = accountId;
    activeScriptId = scriptId;
    pendingScriptId = null;
    activeScript = script;
    resetPublishContext();
    publishAssets = assets;
    coverDemo.results = coverResults;
    titleStateLoading = false;
    titleMutationKind = "";
    applyTitleState(titleValue);
    renderPublishAssets();
    renderTitleState();
  },
  titleTopicsText,
  splitPublishDescription,
  publishDescriptionWithTopics,
  renderTitleCandidateGroup,
  savePublishDraft,
  handlePublishDraftInput,
  handlePublishAction,
  publishReadiness,
  setPublishAssetsStatus,
  flushPublishDrafts,
  loadPublishAssets,
  savePublishAssets,
  checkPublishStatus,
  ensurePublishLogin,
  expireLogin(platform) { publishLoginCache.get(publishLoginKey(platform)).checkedAt = Date.now() - PUBLISH_LOGIN_FRESH_MS - 1; },
  openPublishLogin,
  startPublishFill,
  pollPublishTask,
  renderPublishAutomation,
  renderPublishAssets,
  legacyGeneratedCoverSync: typeof syncGeneratedCoversToPublish === "function" ? syncGeneratedCoversToPublish : null,
  clearActivePublishScript() {
    activeScriptId = null;
    renderPublishAssets();
  },
  selectScript,
  applyPublishTask,
  state: () => ({ publishAssets, publishStatuses, publishTasks, publishTaskVersions, pendingScriptId }),
};
`;
vm.runInNewContext(`${source}\n${bridge}`, sandbox, { filename: "static/app.js" });
await new Promise((resolve) => setImmediate(resolve));

const html = fs.readFileSync("static/index.html", "utf8");
for (const id of [
  "publishAssetsStatus", "publishVideoInput", "publishVideoStatus", "publishPortraitCoverInput", "publishPortraitCoverStatus",
  "publishLandscapeCoverInput", "publishLandscapeCoverStatus",
  "startDouyinPublishFillButton", "douyinPublishTaskStatus",

  "startChannelsPublishFillButton", "channelsPublishTaskStatus",
]) assert.match(html, new RegExp(`id=["']${id}["']`), `${id} is rendered`);
assert.match(
  html,
  /<header class="section-head">(?:(?!<\/header>)[\s\S])*?<p id="publishAssetsStatus" class="publish-assets-sync-status"[^>]*>/,
  "asset sync status is rendered beside the publish description instead of inside the asset panel",
);
assert.doesNotMatch(
  html,
  /<section class="publish-assets-panel">[\s\S]*?id="publishAssetsStatus"/,
  "asset panel has no standalone sync-status row",
);
assert.doesNotMatch(html, /<button[^>]*>\s*(?:立即发布|确认发布|最终发布)\s*<\/button>/, "the page never offers final platform publishing");
assert.doesNotMatch(html, /id=["']publishStageHint["']/, "the removed publish hint is not rendered");
assert.doesNotMatch(html, /最终发布请在平台页面确认/, "the permanent publish confirmation hint is not rendered");
assert.doesNotMatch(html, /GPT Image 2 已接入/, "the cover integration hint is not rendered");

const completeCovers = { "3:4": { name: "portrait.png", path: "portrait.png" }, "4:3": { name: "landscape.png", path: "landscape.png" } };
const bothAccount = { id: "account-a", name: "双平台", platform: "both" };
const script = { id: "script-a", accountId: "account-a", source: "blank", stage: "publish" };
sandbox.__publishBridge.seed({
  accountItems: [bothAccount], accountId: "account-a", scriptId: "script-a", script,
  assets: { video: { name: "previous.mp4", path: "scripts/script-a/publish-assets/previous.mp4" }, covers: {} },
  coverResults: [
    { aspect: "3:4", status: "success", imageUrl: "/api/files/generated-portrait.png" },
    { aspect: "4:3", status: "success", imageUrl: "/api/files/generated-landscape.png" },
  ],
});

let resolveInitialAssets;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-a/publish-assets/reconcile-generated-covers" && options.method === "POST") {
    return new Promise((resolve) => { resolveInitialAssets = resolve; });
  }
  throw new Error(`Unexpected asset-load fetch: ${options.method || "GET"} ${url}`);
};
const firstAssetLoad = sandbox.__publishBridge.loadPublishAssets();
assert.equal(elementFor("#publishAssetsStatus").textContent, "正在同步素材…", "asset sync status is shown beside the publish description");
assert.equal(elementFor("#publishAssetsStatus").hidden, false, "asset sync status is visible while loading");
assert.equal(elementFor("#publishVideoStatus").textContent, "已选择 previous.mp4", "same-script refresh retains existing media while verifying");
assert.equal(elementFor("#publishVideoInput").disabled, true, "asset replacement stays disabled while verifying");
resolveInitialAssets(response({ video: null, covers: {} }));
await firstAssetLoad;
assert.equal(elementFor("#publishAssetsStatus").hidden, true, "asset sync status disappears after a successful load");
assert.match(elementFor("#publishPortraitCoverStatus").textContent, /已生成.*待关联/, "generated portrait waits for persisted association");
assert.match(elementFor("#publishLandscapeCoverStatus").textContent, /已生成.*待关联/, "generated landscape waits for persisted association");

const savedPayloads = [];
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-a/publish-assets" && options.method === "PUT") {
    assert.ok(options.body instanceof FakeFormData, "media is sent as multipart FormData");
    assert.equal(options.headers, undefined, "the browser sets the multipart boundary");
    savedPayloads.push(options.body);
    const covers = {};
    const portrait = options.body.get("portrait");
    const landscape = options.body.get("landscape");
    if (portrait || options.body.get("portraitPath")) covers["3:4"] = { name: portrait?.name || options.body.get("portraitName"), path: "scripts/script-a/publish-assets/cover-3x4.png" };
    if (landscape || options.body.get("landscapePath")) covers["4:3"] = { name: landscape?.name || options.body.get("landscapeName"), path: "scripts/script-a/publish-assets/cover-4x3.png" };
    if (!covers["3:4"]) covers["3:4"] = { name: "generated-portrait.png", path: "scripts/script-a/publish-assets/cover-3x4.png" };
    if (!covers["4:3"]) covers["4:3"] = { name: "generated-landscape.png", path: "scripts/script-a/publish-assets/cover-4x3.png" };
    const video = options.body.get("video");
    return Promise.resolve(response({ video: { name: video?.name || options.body.get("videoName"), path: "scripts/script-a/publish-assets/video.mp4" }, covers }));
  }
  throw new Error(`Unexpected asset-save fetch: ${options.method || "GET"} ${url}`);
};
elementFor("#publishVideoInput").files = [{ name: "manual.mp4", type: "video/mp4" }];
await Promise.all(elementFor("#publishVideoInput").dispatchEvent({ type: "change" }));
assert.equal(savedPayloads[0].get("video").name, "manual.mp4", "manual video selection is uploaded as a file part");
assert.equal(savedPayloads[0].has("portrait"), false, "omitting cover uploads lets the backend use generated defaults");
assert.equal(savedPayloads[0].has("landscape"), false, "omitting cover uploads lets the backend use generated defaults");
assert.match(elementFor("#publishVideoStatus").textContent, /manual\.mp4/, "selected video filename is visible");

elementFor("#publishPortraitCoverInput").files = [{ name: "portrait-new.png", type: "image/png" }];
await Promise.all(elementFor("#publishPortraitCoverInput").dispatchEvent({ type: "change" }));
assert.equal(savedPayloads.at(-1).get("portrait").name, "portrait-new.png", "3:4 cover can be replaced independently");
assert.equal(savedPayloads.at(-1).get("landscapeName"), "generated-landscape.png", "3:4 replacement preserves the 4:3 cover");
elementFor("#publishLandscapeCoverInput").files = [{ name: "landscape-new.jpg", type: "image/jpeg" }];
await Promise.all(elementFor("#publishLandscapeCoverInput").dispatchEvent({ type: "change" }));
assert.equal(savedPayloads.at(-1).get("portraitName"), "portrait-new.png", "4:3 replacement preserves the 3:4 cover");
assert.equal(savedPayloads.at(-1).get("landscape").name, "landscape-new.jpg", "4:3 cover can be replaced independently");

for (const id of ["publishVideoDropZone", "publishPortraitCoverDropZone", "publishLandscapeCoverDropZone"]) {
  assert.match(html, new RegExp(`id=["']${id}["']`), `${id} is rendered as a publish asset drop zone`);
}
function publishDrop(files) {
  return {
    type: "drop",
    dataTransfer: { files },
    preventDefault() { this.defaultPrevented = true; },
  };
}
function publishDrag(type) {
  return {
    type,
    dataTransfer: { types: ["Files"], files: [] },
    preventDefault() { this.defaultPrevented = true; },
  };
}
const videoDropZone = elementFor("#publishVideoDropZone");
const portraitDropZone = elementFor("#publishPortraitCoverDropZone");
const landscapeDropZone = elementFor("#publishLandscapeCoverDropZone");
const dragEnter = publishDrag("dragenter");
await Promise.all(videoDropZone.dispatchEvent(dragEnter));
assert.equal(dragEnter.defaultPrevented, true, "a valid publish asset drag is accepted by the video card");
assert.equal(videoDropZone.classList.contains("is-drag-over"), true, "a valid drag highlights its target card");
const dragOver = publishDrag("dragover");
await Promise.all(videoDropZone.dispatchEvent(dragOver));
assert.equal(dragOver.defaultPrevented, true, "dragging a protected-mode file over the card permits dropping it");
assert.equal(dragOver.dataTransfer.dropEffect, "copy", "a valid file drag advertises a copy operation");
assert.equal(videoDropZone.classList.contains("is-drag-over"), true, "dragover retains the target card highlight");
await Promise.all(videoDropZone.dispatchEvent(publishDrag("dragleave")));
assert.equal(videoDropZone.classList.contains("is-drag-over"), false, "leaving the card clears its drag highlight");

const videoDrop = publishDrop([{ name: "dropped.webm", type: "video/webm" }]);
await Promise.all(videoDropZone.dispatchEvent(videoDrop));
assert.equal(videoDrop.defaultPrevented, true, "dropping a valid video prevents the browser from navigating to it");
assert.equal(savedPayloads.at(-1).get("video").name, "dropped.webm", "a dropped video replaces the publish video");
assert.match(elementFor("#publishVideoStatus").textContent, /dropped\.webm/, "the dropped video filename is rendered");

const portraitDrop = publishDrop([{ name: "dropped-portrait.webp", type: "image/webp" }]);
await Promise.all(portraitDropZone.dispatchEvent(portraitDrop));
assert.equal(savedPayloads.at(-1).get("portrait").name, "dropped-portrait.webp", "a dropped 3:4 image replaces only the portrait cover");
assert.equal(savedPayloads.at(-1).get("landscapeName"), "landscape-new.jpg", "a dropped 3:4 image retains the landscape cover");
const landscapeDrop = publishDrop([{ name: "dropped-landscape.jpg", type: "image/jpeg" }]);
await Promise.all(landscapeDropZone.dispatchEvent(landscapeDrop));
assert.equal(savedPayloads.at(-1).get("landscape").name, "dropped-landscape.jpg", "a dropped 4:3 image replaces only the landscape cover");

const savesBeforeRejectedDrops = savedPayloads.length;
await Promise.all(videoDropZone.dispatchEvent(publishDrop([{ name: "not-a-video.png", type: "image/png" }])));
await Promise.all(portraitDropZone.dispatchEvent(publishDrop([
  { name: "one.png", type: "image/png" },
  { name: "two.png", type: "image/png" },
])));
assert.equal(savedPayloads.length, savesBeforeRejectedDrops, "wrong-type and multi-file drops never save publish assets");

elementFor("#publishAssetsStatus").dataset.state = "saving";
sandbox.__publishBridge.renderPublishAssets();
await Promise.all(videoDropZone.dispatchEvent(publishDrop([{ name: "busy.mp4", type: "video/mp4" }])));
assert.equal(savedPayloads.length, savesBeforeRejectedDrops, "drop zones ignore files while another publish asset save is active");
elementFor("#publishAssetsStatus").dataset.state = "";
sandbox.__publishBridge.renderPublishAssets();

fetchOverride = (url) => {
  if (url.endsWith("publish-status?platform=douyin")) return Promise.resolve(response({ platform: "douyin", status: "login_required", message: "请登录抖音", loginUrl: "https://creator.example/douyin" }));
  if (url.endsWith("publish-status?platform=channels")) return Promise.resolve(response({ platform: "channels", status: "logged_in", message: "视频号已登录", loginUrl: "" }));
  throw new Error(`Unexpected status fetch: ${url}`);
};
await Promise.all([sandbox.__publishBridge.checkPublishStatus("douyin"), sandbox.__publishBridge.checkPublishStatus("channels")]);
assert.match(elementFor("#douyinPublishStatus").textContent, /抖音未登录/);
assert.equal(elementFor("#startDouyinPublishFillButton").disabled, false, "login action is available before login");
assert.match(elementFor("#channelsPublishStatus").textContent, /视频号已登录/);
assert.equal(elementFor("#startChannelsPublishFillButton").disabled, true, "empty required fields block uploading");

const savedTitleState = { platforms: {
  douyin: { candidates: [], selectedId: null, publishDraft: { title: "抖音标题", description: "抖音描述", topics: [], isCustomized: false } },
  channels: { candidates: [], selectedId: null, publishDraft: { shortTitle: "视频号标题", description: "视频号描述", topics: [], isCustomized: false } },
} };
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-a", script, assets: sandbox.__publishBridge.state().publishAssets, titleValue: savedTitleState });
await sandbox.__publishBridge.checkPublishStatus("channels", { status: "logged_in", message: "视频号已登录" });
assert.equal(elementFor("#channelsPublishStatus").classList.contains("is-logged-in"), true, "logged-in channels status is marked green bold");
assert.equal(elementFor("#startChannelsPublishFillButton").disabled, false, "logged-in platform with assets and a saved draft can start automatic fill");
elementFor("#publishChannelsShortTitleInput").value = "未保存的新标题";
elementFor("#publishChannelsShortTitleInput").dispatchEvent({ type: "input" });
assert.equal(elementFor("#startChannelsPublishFillButton").disabled, false, "upload action saves dirty draft before filling");

sandbox.__publishBridge.seed({ accountItems: [{ id: "account-a", platform: "douyin" }], accountId: "account-a", scriptId: "script-a", script, assets: sandbox.__publishBridge.state().publishAssets, titleValue: savedTitleState });
await sandbox.__publishBridge.checkPublishStatus("channels", { status: "logged_in", message: "视频号已登录" });
assert.equal(elementFor("#startChannelsPublishFillButton").disabled, false, "dirty draft can be submitted through save-then-fill");

fetchOverride = (url, options = {}) => {
  if (url === "/api/accounts/account-a/publish-login" && options.method === "POST") {
    assert.deepEqual(JSON.parse(options.body), { platform: "douyin" });
    return Promise.resolve(response({ platform: "douyin", status: "login_opened", message: "已打开登录页", loginUrl: "https://creator.example/douyin" }));
  }
  throw new Error(`Unexpected login fetch: ${options.method || "GET"} ${url}`);
};
await sandbox.__publishBridge.openPublishLogin("douyin");
assert.match(elementFor("#douyinPublishStatus").textContent, /请在浏览器中完成登录/, "login action renders returned state");

sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-a", script, assets: sandbox.__publishBridge.state().publishAssets, titleValue: savedTitleState });
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", message: "已登录。" });
assert.equal(elementFor("#douyinPublishStatus").textContent, "抖音已登录 · 文案已保存", "readiness is merged into the login status");
assert.equal(elementFor("#douyinPublishStatus").classList.contains("is-logged-in"), true, "logged-in douyin status is marked green bold");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", nickname: "账号<&>" });
assert.equal(elementFor("#douyinPublishStatus").textContent, "抖音已登录（账号<&>） · 文案已保存");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in" });
assert.match(elementFor("#douyinPublishStatus").textContent, /（账号<&>）/, "upload status preserves confirmed nickname");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", nickname: "" });
assert.equal(elementFor("#douyinPublishStatus").textContent, "抖音已登录 · 文案已保存", "failed profile read clears old nickname");
await sandbox.__publishBridge.checkPublishStatus("channels", { status: "logged_in", nickname: "视频号昵称" });
assert.match(elementFor("#channelsPublishStatus").textContent, /视频号已登录（视频号昵称）/);
assert.doesNotMatch(elementFor("#douyinPublishStatus").textContent, /视频号昵称/);
await sandbox.__publishBridge.checkPublishStatus("channels", { status: "login_required", nickname: "旧账号" });
assert.doesNotMatch(elementFor("#channelsPublishStatus").textContent, /旧账号/);
await sandbox.__publishBridge.checkPublishStatus("channels", { status: "logged_in", nickname: "" });

assert.equal(elementFor("#douyinPublishTaskStatus").hidden, true, "idle guidance is not duplicated below the buttons");
let fillStarts = 0;
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-a/publish-fill" && options.method === "POST") {
    fillStarts += 1;
    return Promise.resolve(response({ taskId: `fill-${fillStarts}`, accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "queued", message: "正在排队", manualReviewUrl: "", createdAt: "", updatedAt: "" }));
  }
  if (url === "/api/publish-tasks/fill-1") return Promise.resolve(response({ taskId: "fill-1", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "failed", message: "自动填充失败", manualReviewUrl: "", createdAt: "", updatedAt: "" }));
  if (url.includes("publish-status?")) return response({ status: "logged_in" });
  throw new Error(`Unexpected fill fetch: ${options.method || "GET"} ${url}`);
};
await sandbox.__publishBridge.startPublishFill("douyin");
assert.match(elementFor("#douyinPublishTaskStatus").textContent, /正在排队/, "queued fill progress is visible");
assert.equal(elementFor("#douyinPublishTaskStatus").hidden, false, "running task feedback stays visible");
await sandbox.__publishBridge.pollPublishTask("fill-1", "douyin", "account-a", "script-a");
assert.match(elementFor("#douyinPublishTaskStatus").textContent, /自动填充失败/, "terminal failure is visible");
assert.equal(elementFor("#startDouyinPublishFillButton").textContent, "重试上传并填写", "terminal failure offers retry");
await elementFor("#startDouyinPublishFillButton").click();
assert.equal(fillStarts, 2, "retry starts a new automatic-fill task");

let resolveDuplicateFill;
fillStarts = 0;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-a", script, assets: sandbox.__publishBridge.state().publishAssets, titleValue: savedTitleState });
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", message: "已登录" });
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-a/publish-fill" && options.method === "POST") {
    fillStarts += 1;
    return new Promise((resolve) => { resolveDuplicateFill = resolve; });
  }
  if (url.includes("publish-status?")) return response({ status: "logged_in" });
  throw new Error(`Unexpected duplicate-fill fetch: ${options.method || "GET"} ${url}`);
};
const firstFill = sandbox.__publishBridge.startPublishFill("douyin");
const duplicateFill = sandbox.__publishBridge.startPublishFill("douyin");
await new Promise(resolve => setImmediate(resolve));
assert.equal(fillStarts, 1, "a second click cannot launch another fill while the first POST is pending");
resolveDuplicateFill(response({ taskId: "fill-only", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "queued", message: "已排队", manualReviewUrl: "", createdAt: "", updatedAt: "" }));
await Promise.all([firstFill, duplicateFill]);

timers.clear();
let pollAttempts = 0;
let duplicateStartsAfterPollError = 0;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-a", script, assets: sandbox.__publishBridge.state().publishAssets, titleValue: savedTitleState });
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", message: "已登录" });
sandbox.__publishBridge.applyPublishTask({ taskId: "transient-task", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "running", message: "正在填充" });
fetchOverride = (url, options = {}) => {
  if (url === "/api/publish-tasks/transient-task") {
    pollAttempts += 1;
    if (pollAttempts === 1) return Promise.reject({ detail: { message: "网关暂时不可用" } });
    return Promise.resolve(response({ taskId: "transient-task", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "waiting_for_review", message: "请手动复核", manualReviewUrl: "https://creator.example/review", createdAt: "", updatedAt: "" }));
  }
  if (url === "/api/scripts/script-a/publish-fill" && options.method === "POST") {
    duplicateStartsAfterPollError += 1;
    return Promise.resolve(response({ taskId: "duplicate", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "queued", message: "duplicate", manualReviewUrl: "", createdAt: "", updatedAt: "" }));
  }
  throw new Error(`Unexpected transient-poll fetch: ${options.method || "GET"} ${url}`);
};
await sandbox.__publishBridge.pollPublishTask("transient-task", "douyin", "account-a", "script-a");
assert.equal(sandbox.__publishBridge.state().publishTasks.douyin.status, "running", "a transient GET failure preserves the non-terminal server task");
assert.equal(sandbox.__publishBridge.state().publishTasks.douyin.taskId, "transient-task");
assert.equal(elementFor("#startDouyinPublishFillButton").disabled, true, "a polling outage does not expose task retry");
await elementFor("#startDouyinPublishFillButton").click();
assert.equal(duplicateStartsAfterPollError, 0, "retry cannot create another fill while server task state is unknown");
assert.equal(timers.size, 1, "status polling is retried after a transient failure");
const transientRetry = [...timers.values()][0];
assert.ok(transientRetry.delay >= 1200 && transientRetry.delay <= 8000, "poll retry uses bounded backoff");
timers.clear();
await transientRetry.callback();
assert.equal(sandbox.__publishBridge.state().publishTasks.douyin.status, "waiting_for_review");

timers.clear();
fetchOverride = (url) => {
  if (url === "/api/publish-tasks/transient-task") return Promise.reject(new Error("still unavailable"));
  throw new Error(`Unexpected bounded-poll fetch: ${url}`);
};
sandbox.__publishBridge.applyPublishTask({ taskId: "transient-task", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "running", message: "正在填充" });
const currentTaskVersion = sandbox.__publishBridge.state().publishTaskVersions.douyin;
await sandbox.__publishBridge.pollPublishTask("transient-task", "douyin", "account-a", "script-a", currentTaskVersion, 20);
assert.equal([...timers.values()][0].delay, 8000, "poll retry delay is capped");
timers.clear();

let resolveSupersededPoll;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-a", script, assets: sandbox.__publishBridge.state().publishAssets, titleValue: savedTitleState });
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", message: "已登录" });
fetchOverride = (url, options = {}) => {
  if (url === "/api/publish-tasks/old-task") return new Promise((resolve) => { resolveSupersededPoll = resolve; });
  if (url === "/api/scripts/script-a/publish-fill" && options.method === "POST") return Promise.resolve(response({ taskId: "new-task", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "queued", message: "新任务已排队", manualReviewUrl: "", createdAt: "", updatedAt: "" }));
  if (url.includes("publish-status?")) return response({ status: "logged_in" });
  throw new Error(`Unexpected superseded-task fetch: ${options.method || "GET"} ${url}`);
};
const oldPoll = sandbox.__publishBridge.pollPublishTask("old-task", "douyin", "account-a", "script-a");
await sandbox.__publishBridge.startPublishFill("douyin");
resolveSupersededPoll(response({ taskId: "old-task", accountId: "account-a", scriptId: "script-a", platform: "douyin", status: "failed", message: "旧任务失败", manualReviewUrl: "", createdAt: "", updatedAt: "" }));
await oldPoll;
assert.equal(sandbox.__publishBridge.state().publishTasks.douyin.taskId, "new-task", "a superseded poll cannot overwrite the current task");

let resolveOldAssets;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-old", script: { ...script, id: "script-old" } });
fetchOverride = (url) => new Promise((resolve) => { resolveOldAssets = resolve; });
const oldLoad = sandbox.__publishBridge.loadPublishAssets();
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-new", script: { ...script, id: "script-new" } });
resolveOldAssets(response({ video: { name: "stale.mp4", path: "scripts/script-old/publish-assets/video.mp4" }, covers: {} }));
await oldLoad;
assert.doesNotMatch(elementFor("#publishVideoStatus").textContent, /stale\.mp4/, "a stale script response cannot overwrite the active publish context");

let resolveInitialAssetLoad;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-race", script: { ...script, id: "script-race" }, titleValue: savedTitleState });
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-race/publish-assets/reconcile-generated-covers" && options.method === "POST") return new Promise((resolve) => { resolveInitialAssetLoad = resolve; });
  if (url === "/api/scripts/script-race/publish-assets" && options.method === "PUT") {
    return Promise.resolve(response({ video: { name: options.body.get("video").name, path: "scripts/script-race/publish-assets/video.mp4" }, covers: {} }));
  }
  throw new Error(`Unexpected asset-race fetch: ${options.method || "GET"} ${url}`);
};
const initialAssetLoad = sandbox.__publishBridge.loadPublishAssets();
elementFor("#publishVideoInput").files = [{ name: "newest.mp4", type: "video/mp4" }];
await Promise.all(elementFor("#publishVideoInput").dispatchEvent({ type: "change" }));
resolveInitialAssetLoad(response({ video: null, covers: {} }));
await initialAssetLoad;
assert.match(elementFor("#publishVideoStatus").textContent, /newest\.mp4/, "a stale initial GET cannot overwrite a newer successful upload");

let rejectStaleAssetLoad;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-error-race", script: { ...script, id: "script-error-race" }, titleValue: savedTitleState });
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-error-race/publish-assets/reconcile-generated-covers" && options.method === "POST") return new Promise((_resolve, reject) => { rejectStaleAssetLoad = reject; });
  if (url === "/api/scripts/script-error-race/publish-assets" && options.method === "PUT") {
    return Promise.resolve(response({ video: { name: options.body.get("video").name, path: "scripts/script-error-race/publish-assets/video.mp4" }, covers: {} }));
  }
  throw new Error(`Unexpected asset-error-race fetch: ${options.method || "GET"} ${url}`);
};
const staleFailingLoad = sandbox.__publishBridge.loadPublishAssets();
elementFor("#publishVideoInput").files = [{ name: "kept.mp4", type: "video/mp4" }];
await Promise.all(elementFor("#publishVideoInput").dispatchEvent({ type: "change" }));
rejectStaleAssetLoad({ detail: { message: "旧素材读取失败" } });
await staleFailingLoad;
assert.doesNotMatch(elementFor("#publishAssetsStatus").textContent, /旧素材读取失败/, "a stale failed GET cannot replace the successful upload status");
assert.match(elementFor("#publishVideoStatus").textContent, /kept\.mp4/);

const publishPutsDuringSwitch = [];
let resolveScriptSwitch;
const delayedVideo = { name: "delayed.mp4", type: "video/mp4" };
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-old-read", script: { ...script, id: "script-old-read" }, assets: { video: { name: "old.mp4", path: "scripts/script-old-read/publish-assets/video.mp4" }, covers: {} }, titleValue: savedTitleState });
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-new-read/panel-state") return new Promise((resolve) => { resolveScriptSwitch = resolve; });
  if (url.includes("/publish-assets") && options.method === "PUT") {
    publishPutsDuringSwitch.push(url);
    return Promise.resolve(response({ video: { name: "delayed.mp4", path: "unexpected" }, covers: {} }));
  }
  throw new Error(`Unexpected delayed-selection fetch: ${options.method || "GET"} ${url}`);
};
elementFor("#publishVideoInput").value = "delayed.mp4";
elementFor("#publishVideoInput").files = [delayedVideo];
const delayedSelection = Promise.all(elementFor("#publishVideoInput").dispatchEvent({ type: "change" }));
const switchingScript = sandbox.__publishBridge.selectScript("script-new-read", "account-a");
assert.equal(sandbox.__publishBridge.state().pendingScriptId, "script-new-read");
assert.equal(elementFor("#publishVideoInput").disabled, true, "video selection is disabled while a script switch is pending");
assert.equal(elementFor("#publishDouyinTitleInput").disabled, true, "draft editing is disabled while switching scripts");
assert.equal(elementFor("#publishPortraitCoverInput").disabled, true, "portrait replacement is disabled while a script switch is pending");
assert.equal(elementFor("#publishLandscapeCoverInput").disabled, true, "landscape replacement is disabled while a script switch is pending");
resolveScriptSwitch(response({
  script: { ...script, id: "script-new-read", stage: "edit" },
  task: null,
  coverState: { state: {} },
  titleState: { state: null, source: null, sourceReady: true },
}));
await switchingScript;
await delayedSelection;
assert.deepEqual(publishPutsDuringSwitch, [], "a selection started for an old script cannot upload to either the old or newly selected script");

sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-switch-stays", script: { ...script, id: "script-switch-stays" }, assets: { video: { name: "stays.mp4", path: "scripts/script-switch-stays/publish-assets/video.mp4" }, covers: { "3:4": { name: "portrait.png", path: "scripts/script-switch-stays/publish-assets/cover-3x4.png" } } }, titleValue: savedTitleState });
fetchOverride = (url) => {
  if (url === "/api/scripts/script-switch-fails/panel-state") return Promise.reject({ detail: { message: "脚本切换失败" } });
  throw new Error(`Unexpected failed-switch fetch: ${url}`);
};
const failedSwitch = sandbox.__publishBridge.selectScript("script-switch-fails", "account-a");
assert.equal(elementFor("#publishVideoInput").disabled, true, "video picker disables during the failed switch request");
await assert.rejects(failedSwitch);
for (const id of ["#publishVideoInput", "#publishDouyinTitleInput", "#publishPortraitCoverInput", "#publishLandscapeCoverInput"]) {
  assert.equal(elementFor(id).disabled, true, "failed navigation keeps the target locked for retry");
}
assert.doesNotMatch(elementFor("#publishVideoStatus").textContent, /stays\.mp4/, "failed navigation must not expose old assets as the requested target");

let resolveOlderSwitch;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-overlap-origin", script: { ...script, id: "script-overlap-origin" }, assets: { video: { name: "overlap-origin.mp4", path: "scripts/script-overlap-origin/publish-assets/video.mp4" }, covers: { "4:3": { name: "landscape.jpg", path: "scripts/script-overlap-origin/publish-assets/cover-4x3.jpg" } } }, titleValue: savedTitleState });
fetchOverride = (url) => {
  if (url === "/api/scripts/script-overlap-a/panel-state") return new Promise((resolve) => { resolveOlderSwitch = resolve; });
  if (url === "/api/scripts/script-overlap-b/panel-state") return Promise.reject({ detail: { message: "最新切换失败" } });
  throw new Error(`Unexpected overlapping-switch fetch: ${url}`);
};
const olderSwitch = sandbox.__publishBridge.selectScript("script-overlap-a", "account-a");
const newestFailedSwitch = sandbox.__publishBridge.selectScript("script-overlap-b", "account-a");
await assert.rejects(newestFailedSwitch);
resolveOlderSwitch(response({
  script: { ...script, id: "script-overlap-a", stage: "edit" },
  task: null,
  coverState: { state: {} },
  titleState: { state: null, source: null, sourceReady: true },
}));
await olderSwitch;
assert.doesNotMatch(elementFor("#publishVideoStatus").textContent, /overlap-origin\.mp4/, "late responses cannot restore another script after the newest target failed");
for (const id of ["#publishVideoInput", "#publishPortraitCoverInput", "#publishLandscapeCoverInput"]) assert.equal(elementFor(id).disabled, true);

sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-read-error", script: { ...script, id: "script-read-error" }, assets: null, titleValue: savedTitleState });
const unreadableVideo = { name: "broken.mp4", type: "video/mp4" };
fetchOverride = (url, options = {}) => {
  if (url === "/api/scripts/script-read-error/publish-assets" && options.method === "PUT") {
    return Promise.reject({ detail: { message: "无法读取所选文件" } });
  }
  throw new Error(`Unexpected failed-upload fetch: ${options.method || "GET"} ${url}`);
};
elementFor("#publishVideoInput").value = "broken.mp4";
elementFor("#publishVideoInput").files = [unreadableVideo];
const failedReadResults = await Promise.allSettled(elementFor("#publishVideoInput").dispatchEvent({ type: "change" }));
assert.ok(failedReadResults.every((result) => result.status === "fulfilled"), "multipart upload failure is handled by the UI event handler");
assert.match(elementFor("#toast").textContent, /无法读取所选文件/, "multipart upload failure is shown to the user");
assert.equal(elementFor("#publishVideoInput").value, "", "failed video upload is cleared so the same file can be retried");

let resolveOlderLogin;
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-status-race", script: { ...script, id: "script-status-race" }, assets: { video: { name: "video.mp4", path: "scripts/script-status-race/publish-assets/video.mp4" }, covers: completeCovers }, titleValue: savedTitleState });
fetchOverride = (url, options = {}) => {
  if (url === "/api/accounts/account-a/publish-login" && options.method === "POST") return new Promise((resolve) => { resolveOlderLogin = resolve; });
  if (url.endsWith("publish-status?platform=douyin")) return Promise.resolve(response({ platform: "douyin", status: "logged_in", message: "最新状态：已登录", loginUrl: "" }));
  throw new Error(`Unexpected status-race fetch: ${options.method || "GET"} ${url}`);
};
const olderLogin = sandbox.__publishBridge.openPublishLogin("douyin");
await sandbox.__publishBridge.checkPublishStatus("douyin");
resolveOlderLogin(response({ platform: "douyin", status: "login_opened", message: "旧响应：已打开登录页", loginUrl: "https://creator.example/douyin" }));
await olderLogin;
assert.equal(sandbox.__publishBridge.state().publishStatuses.douyin.status, "logged_in", "an older login response cannot overwrite a newer status check");
assert.match(elementFor("#douyinPublishStatus").textContent, /抖音已登录/);

sandbox.__publishBridge.applyPublishTask({ taskId: "failed-prerequisites", platform: "douyin", status: "failed", message: "填充失败" });
assert.equal(elementFor("#startDouyinPublishFillButton").disabled, false, "retry is enabled when all fill prerequisites are satisfied");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "login_required", message: "请登录" });
assert.equal(elementFor("#startDouyinPublishFillButton").textContent, "登录抖音", "retry routes to login when needed");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", message: "已登录" });
elementFor("#publishDouyinTitleInput").value = "未保存的重试标题";
elementFor("#publishDouyinTitleInput").dispatchEvent({ type: "input" });
assert.equal(elementFor("#startDouyinPublishFillButton").disabled, false, "retry saves the dirty draft");
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-retry-no-assets", script: { ...script, id: "script-retry-no-assets" }, assets: null, titleValue: savedTitleState });
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in", message: "已登录" });
sandbox.__publishBridge.applyPublishTask({ taskId: "failed-no-assets", platform: "douyin", status: "failed", message: "填充失败" });
assert.equal(elementFor("#startDouyinPublishFillButton").disabled, true, "retry requires the same saved video as fill");

sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-contextless", script: { ...script, id: "script-contextless" }, assets: { video: { name: "orphaned.mp4", path: "scripts/orphaned/publish-assets/video.mp4" }, covers: {} }, titleValue: savedTitleState });
sandbox.__publishBridge.clearActivePublishScript();
const requestsBeforeContextlessDrop = fetchCalls.length;
await Promise.all(videoDropZone.dispatchEvent(publishDrop([{ name: "no-context.mp4", type: "video/mp4" }])));
assert.equal(fetchCalls.length, requestsBeforeContextlessDrop, "a drop without an active script never starts an asset save");

assert.equal(
  sandbox.__publishBridge.legacyGeneratedCoverSync,
  null,
  "generated-cover completion does not write publish assets from a browser snapshot",
);

// Generated title cards and hashtag-only descriptions share the same round-trip rules.
assert.equal(sandbox.__publishBridge.titleTopicsText(["AI", "#剪辑", "##工具", "###"]), "#AI #剪辑 #工具");
for (const text of ["#AI #剪辑", "介绍 #AI #剪辑", ""]) {
  const split = sandbox.__publishBridge.splitPublishDescription(text);
  assert.equal(sandbox.__publishBridge.publishDescriptionWithTopics(split.description, split.topics), text);
}

const rulesState = { platforms: {
  douyin: { candidates: [{ id: "candidate-1", title: "抖音标题", description: "旧长描述", topics: ["AI", "##剪辑"] }], selectedId: "candidate-1", publishDraft: { title: "抖音标题", description: "", topics: ["AI", "##剪辑"], isCustomized: false } },
  channels: { candidates: [{ id: "candidate-1", shortTitle: "视频号短标题", description: "约三十字介绍", topics: ["#AI"] }], selectedId: "candidate-1", publishDraft: { shortTitle: "视频号短标题", description: "约三十字介绍", topics: ["#AI"], isCustomized: false } },
} };
sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: "script-rules", script: { ...script, id: "script-rules" }, titleValue: rulesState });
assert.equal(elementFor("#douyinTitleCandidateList").children[0].children.some(child => child.className === "title-candidate-description"), false);
assert.equal(elementFor("#channelsTitleCandidateList").children[0].children.find(child => child.className === "title-candidate-description").textContent, "约三十字介绍");
assert.equal(elementFor("#publishDouyinDescriptionInput").value, "#AI #剪辑");
assert.equal(elementFor("#publishChannelsDescriptionInput").value, "约三十字介绍 #AI");
fetchOverride = (url, options = {}) => {
  assert.equal(url, "/api/scripts/script-rules/publish-draft");
  const payload = JSON.parse(options.body);
  assert.equal(payload.description, "");
  assert.deepEqual(payload.topics, ["#AI", "#剪辑"]);
  return Promise.resolve(response({ state: rulesState }));
};
await sandbox.__publishBridge.savePublishDraft("douyin");
assert.equal(elementFor("#publishDouyinDescriptionInput").value, "#AI #剪辑");


// A script with no generated titles must support real input events and saving.
const manualSeed = { accountItems: [bothAccount], accountId: "account-a", scriptId: "manual-script", script: { ...script, id: "manual-script" } };
sandbox.__publishBridge.seed(manualSeed);
for (const [platform, label, mainField] of [["douyin", "Douyin", "title"], ["channels", "Channels", "shortTitle"]]) {
  const input = elementFor(`#publish${label}${platform === "channels" ? "ShortTitle" : "Title"}Input`);
  const description = elementFor(`#publish${label}DescriptionInput`);
  assert.equal(input.disabled, false, "manual title is editable without generated candidates");
  assert.equal(description.disabled, false);
  input.value = "手填标题";
  input.dispatchEvent({ type: "input" });
  description.value = "手填描述 #AI";
  description.dispatchEvent({ type: "input" });
  assert.equal(input.value, "手填标题", "rerender preserves unsaved input");
  assert.equal(elementFor(`#save${label}PublishDraftButton`).disabled, false);
  assert.equal(elementFor(`#restore${label}SelectedTitleButton`).hidden, true);
  sandbox.__publishBridge.seed({ ...manualSeed, accountId: "account-b" });
  assert.equal(input.value, "", "another workspace cannot read the manual buffer");
  sandbox.__publishBridge.seed({ ...manualSeed, scriptId: "other-script", script: { ...script, id: "other-script" } });
  assert.equal(input.value, "", "another script cannot read the manual buffer");
  sandbox.__publishBridge.seed(manualSeed);
  assert.equal(input.value, "手填标题", "returning restores unsaved manual input");
  let saved = false;
  fetchOverride = async (url, options) => {
    assert.equal(url, "/api/scripts/manual-script/publish-draft");
    const body = JSON.parse(options.body);
    assert.equal(body[mainField], "手填标题");
    assert.equal(body.description, "手填描述");
    assert.deepEqual(body.topics, ["#AI"]);
    saved = true;
    return response({ state: { platforms: { [platform]: { candidates: [], selectedId: null, publishDraft: { ...body, isCustomized: true } } } } });
  };
  await sandbox.__publishBridge.savePublishDraft(platform);
  assert.equal(saved, true, "saving without a title state reaches the API");
  assert.equal(input.value, "手填标题");
  assert.equal(elementFor(`#save${label}PublishDraftButton`).disabled, true);
  assert.equal(elementFor(`#restore${label}SelectedTitleButton`).hidden, true);
}

// Cover uploads are independent of both generated covers and a selected video.
sandbox.__publishBridge.seed({ ...manualSeed, scriptId: "cover-only", script: { ...script, id: "cover-only" } });
assert.equal(elementFor("#publishPortraitCoverInput").disabled, false);
assert.equal(elementFor("#publishLandscapeCoverInput").disabled, false);
assert.equal(elementFor("#publishPortraitCoverStatus").textContent, "请选择封面图片");
assert.equal(elementFor("#publishPortraitCoverActionText").textContent, "上传");
const coverOnlyRequests = [];
fetchOverride = async (url, options) => {
  coverOnlyRequests.push(options.body);
  return response({ video: null, covers: { "3:4": { name: "manual.png", path: "scripts/cover-only/publish-assets/cover-3x4.png" } } });
};
elementFor("#publishPortraitCoverInput").files = [{ name: "manual.png", type: "image/png" }];
await Promise.all(elementFor("#publishPortraitCoverInput").dispatchEvent({ type: "change" }));
assert.equal(coverOnlyRequests.length, 1);
assert.equal(coverOnlyRequests[0].has("video"), false);
assert.equal(coverOnlyRequests[0].get("portrait").name, "manual.png");
assert.equal(elementFor("#publishPortraitCoverActionText").textContent, "替换");
assert.equal(elementFor("#startDouyinPublishFillButton").textContent, "上传并填写发布信息");
await Promise.all(elementFor("#publishLandscapeCoverDropZone").dispatchEvent(
  publishDrop([{ name: "wide.png", type: "image/png" }]),
));
assert.equal(coverOnlyRequests[1].get("portraitPath"), "scripts/cover-only/publish-assets/cover-3x4.png");
assert.equal(coverOnlyRequests[1].get("landscape").name, "wide.png");

console.log("frontend publish tests passed");

// Debounced saves preserve input typed while a previous request is in flight.
const turn = () => new Promise(resolve => setImmediate(resolve));
const seedAuto = id => sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: id, script: { ...script, id }, assets: { video: { path: "video.mp4", name: "video.mp4" }, covers: completeCovers }, titleValue: savedTitleState });
const inputAuto = value => { elementFor("#publishDouyinTitleInput").value = value; sandbox.__publishBridge.handlePublishDraftInput("douyin"); };
const savedResponse = body => response({ state: { platforms: { ...savedTitleState.platforms, douyin: { ...savedTitleState.platforms.douyin, publishDraft: { ...body, isCustomized: true } } } } });
seedAuto("auto-race"); timers.clear();
let resolveSave;
const bodies = [];
fetchOverride = (url, options) => {
  assert.ok(url.endsWith("/publish-draft"));
  const body = JSON.parse(options.body); bodies.push(body);
  if (bodies.length === 1) return new Promise(resolve => { resolveSave = () => resolve(savedResponse(body)); });
  return savedResponse(body);
};
inputAuto("第一版"); inputAuto("第二版");
assert.equal([...timers.values()].filter(t => t.delay === 800).length, 1, "typing resets the 800ms debounce");
const debounce = [...timers.values()].find(t => t.delay === 800);
debounce.callback(); await turn();
assert.equal(bodies[0].title, "第二版");
assert.equal(elementFor("#publishDouyinTitleInput").disabled, false, "typing remains possible during autosave");
inputAuto("第三版");
resolveSave(); await turn();
assert.equal(bodies.length, 2, "newer edits are saved after the earlier request");
assert.equal(bodies[1].title, "第三版");
assert.equal(elementFor("#publishDouyinTitleInput").value, "第三版");
assert.match(elementFor("#douyinPublishStatus").textContent, /文案已保存/);

// An upload waits for successful saving and session validation; failures keep input.
seedAuto("auto-submit");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in" });
inputAuto("上传最新版本");
const submitOrder = [];
fetchOverride = (url, options) => {
  submitOrder.push(url);
  if (url.endsWith("/publish-draft")) return Promise.reject(new Error("offline"));
  throw new Error("must not upload after save failure");
};
await sandbox.__publishBridge.handlePublishAction("douyin");
assert.equal(submitOrder.length, 1);
assert.equal(elementFor("#saveDouyinPublishDraftButton").hidden, false);
assert.equal(elementFor("#publishDouyinTitleInput").value, "上传最新版本");
assert.equal(await sandbox.__publishBridge.flushPublishDrafts(), false, "navigation is blocked when saving fails");
submitOrder.length = 0;
fetchOverride = (url, options) => {
  submitOrder.push(url);
  if (url.endsWith("/publish-draft")) return savedResponse(JSON.parse(options.body));
  if (url.includes("publish-status?")) return response({ status: "logged_in" });
  if (url.endsWith("/publish-fill")) return response({ taskId: "saved-first", platform: "douyin", status: "queued", message: "排队中" });
  throw new Error(url);
};
await sandbox.__publishBridge.handlePublishAction("douyin");
assert.ok(submitOrder[0].endsWith("/publish-draft"));
assert.ok(submitOrder[1].endsWith("/publish-fill"));
assert.equal(submitOrder.length, 2, "backend is the only login check before uploading");
assert.equal(elementFor("#publishVideoInput").disabled, true);
assert.equal(elementFor("#publishDouyinTitleInput").disabled, true);
const checkCount = submitOrder.length;
await sandbox.__publishBridge.checkPublishStatus("douyin");
assert.equal(submitOrder.length, checkCount, "no session checks while uploading");

seedAuto("auto-expired");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in" });
fetchOverride = url => { assert.ok(url.endsWith("/publish-fill")); return response({ detail: { code: "publish_login_required", message: "请登录" } }, false); };
await sandbox.__publishBridge.handlePublishAction("douyin");
assert.equal(elementFor("#startDouyinPublishFillButton").textContent, "登录抖音");
inputAuto("字".repeat(31));
assert.match(elementFor("#douyinPublishStatus").textContent, /标题不能超过 30 字/);
assert.doesNotMatch(html, /id="(?:douyin|channels)Publish(?:Title|Description)Error"/);
assert.equal(await sandbox.__publishBridge.savePublishDraft("douyin"), false);

// Concurrent login checks share one request, and old saves cannot repaint a new script.
seedAuto("auto-check");
let resolveCheck, checks = 0;
fetchOverride = () => { checks++; return new Promise(resolve => { resolveCheck = resolve; }); };
const checkA = sandbox.__publishBridge.checkPublishStatus("douyin");
const checkB = sandbox.__publishBridge.checkPublishStatus("douyin");
assert.equal(checks, 1);
resolveCheck(response({ status: "logged_in" })); await Promise.all([checkA, checkB]);
inputAuto("旧脚本输入");
let resolveOldSave;
fetchOverride = (_url, options) => new Promise(resolve => { resolveOldSave = () => resolve(savedResponse(JSON.parse(options.body))); });
const oldSave = sandbox.__publishBridge.savePublishDraft("douyin"); await turn();
seedAuto("auto-new-script");
resolveOldSave(); await oldSave;
assert.equal(elementFor("#publishDouyinTitleInput").value, "抖音标题");
assert.match(elementFor("#douyinPublishStatus").textContent, /文案已保存/);
console.log("publish autosave, save-before-upload, validation and session deduplication: passed");

// Both platforms require persisted covers, not generated previews.
for (const [platform, cap] of [["douyin", "Douyin"], ["channels", "Channels"]]) {
  for (const missing of [["3:4", "4:3"], ["3:4"], ["4:3"], []]) {
    const id = `gate-${platform}-${missing.join("-")}`;
    sandbox.__publishBridge.seed({ accountItems: [bothAccount], accountId: "account-a", scriptId: id, script: { ...script, id },
      titleValue: savedTitleState,
      assets: { video: { name: "video.mp4", path: "video.mp4" }, covers: Object.fromEntries(Object.entries(completeCovers).filter(([aspect]) => !missing.includes(aspect))) },
      coverResults: [{ aspect: "3:4", status: "success", imageUrl: "generated.png" }, { aspect: "4:3", status: "success", imageUrl: "generated-wide.png" }],
    });
    await sandbox.__publishBridge.checkPublishStatus(platform, { status: "logged_in" });
    assert.equal(elementFor(`#start${cap}PublishFillButton`).disabled, missing.length > 0);
    assert.equal(elementFor(`#${platform}PublishStatus`).classList.contains("is-logged-in"), true, "login stays green even when covers are missing");
    assert.equal(elementFor(`#${platform}PublishStatus`).children[0].className, "publish-status-detail");
    for (const aspect of missing) assert.match(elementFor(`#${platform}PublishStatus`).textContent, new RegExp(aspect));
    sandbox.__publishBridge.applyPublishTask({ platform, status: "failed", message: "重试任务" });
    assert.equal(elementFor(`#start${cap}PublishFillButton`).disabled, missing.length > 0, "retry uses the same prerequisites");
    if (missing.length) {
      const before = fetchCalls.length;
      await sandbox.__publishBridge.startPublishFill(platform);
      assert.equal(fetchCalls.length, before);
      await sandbox.__publishBridge.checkPublishStatus(platform, { status: "login_required" });
      assert.equal(elementFor(`#start${cap}PublishFillButton`).disabled, false, "missing covers do not block login");
    }
  }
  for (const state of ["loading", "saving", "error"]) {
    sandbox.__publishBridge.setPublishAssetsStatus("素材同步状态", state);
    sandbox.__publishBridge.renderPublishAutomation();
    assert.equal(elementFor(`#start${cap}PublishFillButton`).disabled, true);
    assert.match(elementFor(`#${platform}PublishStatus`).textContent, /素材同步状态/);
  }
  sandbox.__publishBridge.setPublishAssetsStatus();
  sandbox.__publishBridge.renderPublishAutomation();
  assert.equal(elementFor(`#start${cap}PublishFillButton`).disabled, false);
}
seedAuto("status-only-validation");
elementFor("#publishChannelsShortTitleInput").value = "";
elementFor("#publishChannelsDescriptionInput").value = "";
sandbox.__publishBridge.handlePublishDraftInput("channels");
assert.match(elementFor("#channelsPublishStatus").textContent, /请填写短标题和视频描述/);
assert.equal(elementFor("#publishChannelsShortTitleInput").getAttribute("aria-describedby"), "channelsPublishStatus");
assert.equal(elementFor("#publishChannelsDescriptionInput").getAttribute("aria-invalid"), "true");
await sandbox.__publishBridge.savePublishDraft("channels");
assert.match(elementFor("#channelsPublishStatus").textContent, /请填写短标题和视频描述/);
assert.doesNotMatch(elementFor("#channelsPublishStatus").textContent, /请修改文案|待填写文案/);
assert.equal(elementFor("#saveChannelsPublishDraftButton").hidden, true, "invalid input does not show a misleading save retry");
console.log("required covers and unified footer validation: passed");

// Navigation reuses per-workspace/platform session state, including stale/failure results.
seedAuto("cache-first");
await sandbox.__publishBridge.checkPublishStatus("douyin", { status: "logged_in" });
let navigationChecks = 0;
fetchOverride = () => { navigationChecks++; throw new Error("navigation must not visit platform"); };
await sandbox.__publishBridge.ensurePublishLogin("douyin");
seedAuto("cache-other-script");
await sandbox.__publishBridge.ensurePublishLogin("douyin");
assert.equal(navigationChecks, 0);
sandbox.__publishBridge.expireLogin("douyin");
await sandbox.__publishBridge.ensurePublishLogin("douyin");
assert.match(elementFor("#douyinPublishStatus").textContent, /登录状态待确认/);
assert.equal(elementFor("#douyinPublishStatus").classList.contains("is-logged-in"), false);
assert.equal(elementFor("#startDouyinPublishFillButton").disabled, false, "stale login may proceed to authoritative server validation");
assert.equal(navigationChecks, 0);
fetchOverride = url => { assert.ok(url.endsWith("/publish-fill")); return response({ platform: "douyin", taskId: "cache-upload", status: "queued" }); };
await sandbox.__publishBridge.handlePublishAction("douyin");
assert.equal(sandbox.__publishBridge.state().publishStatuses.douyin.status, "logged_in");
seedAuto("cache-error");
await sandbox.__publishBridge.checkPublishStatus("channels", { status: "unknown", message: "请在平台完成验证" });
fetchOverride = () => { navigationChecks++; throw new Error("must not auto retry"); };
await sandbox.__publishBridge.ensurePublishLogin("channels");
assert.equal(navigationChecks, 0);
assert.match(elementFor("#channelsPublishStatus").textContent, /请在平台完成验证/);

// A request remains shared when the user switches scripts; other workspaces stay isolated.
let resolveSharedCheck;
fetchOverride = () => { navigationChecks++; return new Promise(resolve => { resolveSharedCheck = resolve; }); };
const sharedCheck = sandbox.__publishBridge.checkPublishStatus("douyin");
seedAuto("cache-pending-other-script");
const sharedNavigation = sandbox.__publishBridge.ensurePublishLogin("douyin");
assert.equal(navigationChecks, 1);
resolveSharedCheck(response({ status: "logged_in" }));
await Promise.all([sharedCheck, sharedNavigation]);
assert.match(elementFor("#douyinPublishStatus").textContent, /抖音已登录/);
const previousRequest = sandbox.__publishBridge.checkPublishStatus("douyin");
sandbox.__publishBridge.seed({ accountItems: [{id: "cache-account-b", platform: "both"}], accountId: "cache-account-b", scriptId: "cache-b", script: {...script, id: "cache-b"}, titleValue: savedTitleState });
resolveSharedCheck(response({ status: "login_required" })); await previousRequest;
assert.equal(sandbox.__publishBridge.state().publishStatuses.douyin, null, "another workspace's late result must not paint this workspace");
let firstAccountCheck = 0;
fetchOverride = () => { firstAccountCheck++; return response({status:"logged_in"}); };
await sandbox.__publishBridge.ensurePublishLogin("douyin");
await sandbox.__publishBridge.ensurePublishLogin("douyin");
assert.equal(firstAccountCheck, 1);
console.log("login cache freshness, navigation reuse, single upload check and workspace isolation: passed");

// A login return triggers at most one automatic check, shared with a manual confirmation.
seedAuto("cache-login-return");
elementFor("#publishStage").hidden = false;
let returnedChecks = 0, finishReturnCheck;
fetchOverride = url => {
  if (url.endsWith("/publish-login")) return response({ status: "login_opened" });
  returnedChecks++;
  return new Promise(resolve => { finishReturnCheck = resolve; });
};
await sandbox.__publishBridge.openPublishLogin("douyin");
for (const fn of windowEvents.get("focus") || []) fn();
const manualReturn = sandbox.__publishBridge.checkPublishStatus("douyin");
for (const fn of windowEvents.get("focus") || []) fn();
assert.equal(returnedChecks, 1);
finishReturnCheck(response({ status: "login_required" }));
await manualReturn;
for (const fn of windowEvents.get("focus") || []) fn();
assert.equal(returnedChecks, 1, "unsuccessful login does not cause a focus-triggered retry loop");
console.log("login return one-shot and manual-check coalescing: passed");
