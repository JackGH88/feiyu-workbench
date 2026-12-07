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
    this.tagName = name.startsWith("<") ? name.slice(1, -1).toLowerCase() : "";
    this.listeners = new Map();
    this.children = [];
    this.dataset = {};
    this.classList = new FakeClassList();
    this.attributes = new Map();
    this.style = {};
    this.value = "";
    this.textContent = "";
    this.hidden = false;
    this.disabled = false;
    this.parentElement = null;
    this.files = [];
    this.currentTime = 0;
    this.duration = Number.NaN;
    this.paused = true;
    this.scrollTop = 0;
  }

  set className(value) {
    this._className = String(value);
    this.classList.values = new Set(this._className.split(/\s+/).filter(Boolean));
  }
  get className() { return this._className || ""; }
  get childNodes() { return this.children; }
  addEventListener(type, listener) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(listener);
    this.listeners.set(type, listeners);
  }
  dispatchEvent(event) {
    return (this.listeners.get(event.type) || []).map((listener) => listener({ target: this, ...event }));
  }
  click() { this.dispatchEvent({ type: "click" }); }
  append(...children) {
    children.forEach((child) => { child.parentElement = this; });
    this.children.push(...children);
  }
  removeChild(child) {
    const index = this.children.indexOf(child);
    if (index < 0) throw new Error("NotFoundError");
    this.children.splice(index, 1);
    child.parentElement = null;
    return child;
  }
  insertBefore(child, reference) {
    if (child === reference) return child;
    if (child.parentElement) child.parentElement.removeChild(child);
    const index = reference === null ? this.children.length : this.children.indexOf(reference);
    if (index < 0) throw new Error("NotFoundError");
    this.children.splice(index, 0, child);
    child.parentElement = this;
    return child;
  }
  replaceChildren(...children) {
    this.children.forEach((child) => { child.parentElement = null; });
    this.children = [];
    this.append(...children);
  }
  remove() {
    if (!this.parentElement) return;
    this.parentElement.children = this.parentElement.children.filter((child) => child !== this);
    this.parentElement = null;
  }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) || null; }
  removeAttribute(name) { this.attributes.delete(name); }
  focus() { document.activeElement = this; }
  blur() { if (document.activeElement === this) document.activeElement = document.body; }
  pause() { this.paused = true; }
  play() { this.paused = false; return Promise.resolve(); }
  closest(selector) {
    if (selector === "button[data-stage]" && this.dataset.stage) return this;
    if (selector === "[data-cover-reference]" && this.dataset.coverReference) return this;
    if (selector === "[data-cover-template]" && this.dataset.coverTemplate) return this;
    if (selector === "[data-cover-result]" && this.dataset.coverResult) return this;
    if (selector === "[data-cover-modal-close]" && this.dataset.coverModalClose) return this;
    if (selector === "[data-cover-template-delete]" && this.dataset.coverTemplateDelete) return this;
    if (selector === "[data-cover-template-edit]" && this.dataset.coverTemplateEdit) return this;
    if (selector === "[data-cover-template-remove]" && this.dataset.coverTemplateRemove) return this;
    if (selector === "[data-cover-mention-id]" && this.dataset.coverMentionId) return this;
    if (selector === "[data-cover-upload-thumb]" && this.dataset.coverUploadThumb) return this;
    if (selector === "[data-cover-ratio]" && this.dataset.coverRatio) return this;
    return null;
  }
  querySelectorAll(selector) {
    const descendants = this.children.flatMap((child) => [child, ...child.querySelectorAll("*")]);
    if (selector === "*") return descendants;
    if (selector === "button, input, textarea, select, [tabindex]") {
      return descendants.filter((child) => ["button", "input", "textarea", "select"].includes(child.tagName) || child.getAttribute("tabindex") !== null);
    }
    if (selector.startsWith(".")) return descendants.filter((child) => child.classList.contains(selector.slice(1)));
    if (selector.startsWith("[data-")) {
      const key = selector.slice(6, -1).replace(/-([a-z])/g, (_match, char) => char.toUpperCase());
      return descendants.filter((child) => child.dataset[key] !== undefined);
    }
    return [];
  }
  getBoundingClientRect() {
    return this.rect || { left: 0, width: 100, right: 100, top: 0, bottom: 20, height: 20 };
  }
  contains(node) {
    return this === node || this.children.some((child) => child === node || child.contains?.(node));
  }
  setPointerCapture() {}
  releasePointerCapture() {}
}

class FakeTextNode {
  constructor(value) {
    this.nodeType = 3;
    this.nodeValue = value;
    this.textContent = value;
    this.parentElement = null;
  }
}

function nativeRangeTextBefore(root, endContainer, endOffset) {
  let value = "";
  let reachedEnd = false;
  function visit(node) {
    if (reachedEnd) return;
    if (node === endContainer) {
      value += (node.nodeValue ?? node.textContent ?? "").slice(0, endOffset);
      reachedEnd = true;
      return;
    }
    if (node.nodeType === 3) {
      value += node.nodeValue ?? node.textContent ?? "";
      return;
    }
    for (const child of node.childNodes || []) visit(child);
  }
  visit(root);
  return value;
}

class FakeRange {
  constructor(startContainer, startOffset) {
    this.startContainer = startContainer;
    this.startOffset = startOffset;
    this.collapsed = true;
  }
  cloneRange() {
    const copy = new FakeRange(this.startContainer, this.startOffset);
    copy.selectNodeContents = (root) => { copy.root = root; };
    copy.setEnd = (container, offset) => {
      copy.endContainer = container;
      copy.endOffset = offset;
    };
    copy.toString = () => nativeRangeTextBefore(copy.root, copy.endContainer, copy.endOffset);
    return copy;
  }
}

const elements = new Map();
function elementFor(selector) {
  if (!elements.has(selector)) elements.set(selector, new FakeElement(selector));
  return elements.get(selector);
}

const documentListeners = new Map();
const document = {
  body: new FakeElement("document.body"),
  activeElement: null,
  querySelector: elementFor,
  createElement: (tagName) => new FakeElement(`<${tagName}>`),
  addEventListener(type, listener) {
    const listeners = documentListeners.get(type) || [];
    listeners.push(listener);
    documentListeners.set(type, listeners);
  },
  removeEventListener(type, listener) {
    documentListeners.set(type, (documentListeners.get(type) || []).filter((item) => item !== listener));
  },
  dispatchEvent(event) { (documentListeners.get(event.type) || []).forEach((listener) => listener(event)); },
};

const fetchCalls = [];
const storageCalls = [];
const timers = new Map();
let nextTimer = 0;
let referenceUploadSequence = 0;
let lastCoverGenerateBody = null;
let serverCoverResults = [];
let serverCoverState = {};
let frameReference = null;
let frameError = null;
let frameDeferred = null;
const coverGenerateState = {
  ok: true,
  status: 200,
  postBody: null,
  networkError: false,
  jobResults: null,
  jobFailed: null,
};
const coverTitleGenerateState = {
  mainTitle: "通勤显瘦穿搭",
  subtitle: "三套不费力搭配思路",
  jobFailed: null,
};
const sandbox = {
  console,
  document,
  async fetch(url, options = {}) {
    fetchCalls.push({ url, options });
    if (url === "/api/accounts" && !options.method) return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
    if (url === "/api/cover/references" && options.method === "POST") {
      const body = JSON.parse(options.body);
      const items = (body.images || []).map((image) => {
        referenceUploadSequence += 1;
        return { name: image.name, url: `/api/files/covers-refs/ref-${referenceUploadSequence}.png` };
      });
      return Promise.resolve({ ok: true, json: async () => ({ items }) });
    }
    if (url === "/api/scripts/script-cover/cover-generate" && options.method === "POST") {
      if (coverGenerateState.networkError) throw new TypeError("fetch failed");
      const body = JSON.parse(options.body);
      if (coverGenerateState.postBody) {
        return Promise.resolve({ ok: coverGenerateState.ok, status: coverGenerateState.status, json: async () => coverGenerateState.postBody });
      }
      lastCoverGenerateBody = body;
      const aspects = body.ratio === "portrait" ? ["3:4"] : body.ratio === "landscape" ? ["4:3"] : ["3:4", "4:3"];
      return Promise.resolve({ ok: true, status: 202, json: async () => ({ generation: {
        jobId: "job-1", status: "running", aspects: aspects.map((aspect) => ({ aspect, status: "submitted", imageTaskId: `image-service-${aspect}`, imageUrl: "", message: "" })),
      } }) });
    }
    if (url === "/api/scripts/script-cover/cover-state" && !options.method) {
      const body = lastCoverGenerateBody || { ratio: "both" };
      const aspects = body.ratio === "portrait" ? ["3:4"] : body.ratio === "landscape" ? ["4:3"] : ["3:4", "4:3"];
      const completed = coverGenerateState.jobResults || aspects.map((aspect) => ({
        aspect, imageUrl: `https://img.example/${aspect.replace(":", "x")}.png`, status: "success", message: "",
      }));
      const nextResults = coverGenerateState.jobFailed
        ? aspects.map((aspect) => ({ aspect, imageUrl: "", status: "error", message: coverGenerateState.jobFailed }))
        : completed;
      const existingResults = serverCoverResults.length ? serverCoverResults : (serverCoverState.results || []);
      serverCoverResults = [
        ...existingResults.filter((result) => !nextResults.some((next) => next.aspect === result.aspect)),
        ...nextResults,
      ].sort((a, b) => a.aspect === "3:4" ? -1 : 1);
      const generationAspects = nextResults.map((result) => ({
        aspect: result.aspect,
        status: result.status === "success" ? "success" : "error",
        imageTaskId: `image-service-${result.aspect}`,
        imageUrl: result.imageUrl,
        message: result.message,
      }));
      return Promise.resolve({ ok: true, status: 200, json: async () => ({
        state: {
          prompt: body.prompt,
          ratio: body.ratio,
          uploadedImages: serverCoverState.uploadedImages || (body.imageUrls || []).map((url, index) => ({ id: `upload-${index + 1}`, name: `参考图 ${index + 1}.png`, url })),
          results: serverCoverResults,
          pendingJobs: [],
          generatedReference: body.imageUrls?.length ? "upload" : "",
          activeImageId: serverCoverState.activeImageId || (body.imageUrls?.length ? "upload-1" : ""),
        },
        generation: { jobId: "job-1", status: coverGenerateState.jobFailed ? "failed" : "completed", aspects: generationAspects },
      }) });
    }
    if (url === "/api/scripts/script-cover/cover-state" && options.method === "PUT") {
      serverCoverState = JSON.parse(options.body).state;
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ state: serverCoverState }) });
    }
    if (url.endsWith("/cover-reference-from-video")) {
      if (frameDeferred) await frameDeferred;
      return Promise.resolve({ ok: !frameError, status: frameError ? 422 : 200, json: async () => frameError ? { detail: { message: frameError } } : { reference: frameReference ? { ...frameReference } : null } });
    }
    if (url === "/api/scripts/script-cover/cover-title-generate" && options.method === "POST") {
      return Promise.resolve({ ok: true, status: 202, json: async () => ({ jobId: "cover-title-1", status: "running" }) });
    }
    if (url === "/api/cover-title-jobs/cover-title-1" && !options.method) {
      if (coverTitleGenerateState.jobFailed) {
        return Promise.resolve({ ok: true, status: 200, json: async () => ({
          jobId: "cover-title-1", status: "failed", result: null,
          error: { code: "cover_title_generation_failed", message: coverTitleGenerateState.jobFailed },
        }) });
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({
        jobId: "cover-title-1", status: "success",
        result: { mainTitle: coverTitleGenerateState.mainTitle, subtitle: coverTitleGenerateState.subtitle }, error: {},
      }) });
    }
    throw new Error(`Unexpected fetch: ${options.method || "GET"} ${url}`);
  },
  FileReader: class {
    readAsDataURL(file) {
      this.result = `data:image/png;base64,${file.name}`;
      if (this.onload) this.onload({ target: this });
    }
  },
  localStorage: {
    getItem(key) { storageCalls.push(`get:${key}`); return null; },
    setItem(key, value) { storageCalls.push(`set:${key}:${value}`); },
  },
  navigator: { clipboard: { readText: async () => "" } },
  setTimeout(callback, delay) { const id = ++nextTimer; callback.delay = delay; timers.set(id, callback); return id; },
  clearTimeout(id) { timers.delete(id); },
  requestAnimationFrame(callback) { callback(); return 1; },
  cancelAnimationFrame() {},
};
sandbox.window = sandbox;
const windowEvents = new EventTarget();
sandbox.addEventListener = windowEvents.addEventListener.bind(windowEvents);
sandbox.removeEventListener = windowEvents.removeEventListener.bind(windowEvents);
sandbox.dispatchEvent = windowEvents.dispatchEvent.bind(windowEvents);

const source = fs.readFileSync("static/app.js", "utf8");
elementFor("#coverTemplateModal").hidden = true;
elementFor("#coverTemplateNameModal").hidden = true;
elementFor("#coverResultsRegion").hidden = true;
elementFor("#coverMentionPopup").hidden = true;
elementFor("#coverTemplateMentionPopup").hidden = true;
elementFor("#coverRatioMenu").hidden = true;
elementFor("#coverUploadPreview").hidden = true;
elementFor("#coverUploadRemove").hidden = true;
elementFor("#coverPromptInput").setAttribute("contenteditable", "true");
elementFor("#coverRatioControl").append(
  elementFor("#coverRatioButton"),
  elementFor("#coverRatioMenu"),
);
vm.runInNewContext(`${source}\n;globalThis.__coverTitleBridge = { setScript(id) { activeScriptId = id; activeScript = { id }; }, mutateVideo() { publishAssetMutationVersion += 1; }, state() { return serializeCoverState(); }, setCoverState(state) { stopCoverGenerationPolling(); applyCoverGeneration(null); applyCoverState(state); } };`, sandbox, { filename: "static/app.js" });
await new Promise((resolve) => setImmediate(resolve));

function click(selector, event = {}) {
  const handler = elementFor(selector).listeners.get("click")?.[0];
  assert.equal(typeof handler, "function", `production cover click handler must be registered: ${selector}`);
  return handler({ target: elementFor(selector), ...event });
}

function input(selector, value) {
  const element = elementFor(selector);
  if (selector === "#coverPromptInput") {
    element.textContent = value;
    element.__coverPromptText = value;
  }
  element.value = value;
  const handler = element.listeners.get("input")?.[0];
  assert.equal(typeof handler, "function", `production cover input handler must be registered: ${selector}`);
  return handler({ target: element });
}

function coverChildren(selector) { return elementFor(selector).children; }
function findByDataset(selector, key, value) {
  return [elementFor(selector), ...elementFor(selector).querySelectorAll("*")]
    .find((element) => element.dataset[key] === value);
}
function resultCards() { return coverChildren("#coverResultList").filter((element) => element.dataset.coverResult); }
function findChild(card, tagName) {
  return [card, ...card.querySelectorAll("*")].find((element) => element.tagName === tagName);
}
async function runNextTimer() {
  // Advance through pending saves before the 1500 ms generation poll.
  const pending = [...timers.entries()].filter(([, callback]) => callback.delay <= 1500)
    .sort((a, b) => a[1].delay - b[1].delay);
  assert.ok(pending.some(([, callback]) => callback.delay === 1500), "a generation poll must be scheduled");
  for (const [id, callback] of pending) {
    if (!timers.delete(id)) continue;
    await callback();
    await flushMicrotasks();
  }
}
function lastGenerateBody() {
  const call = [...fetchCalls].reverse().find((item) => item.url === "/api/scripts/script-cover/cover-generate");
  return JSON.parse(call.options.body);
}
function flushMicrotasks() {
  return new Promise((resolve) => setImmediate(resolve));
}
let uploadFileSequence = 0;
async function uploadFiles(count, names = []) {
  elementFor("#coverFileInput").files = Array.from({ length: count }, (_item, index) => {
    uploadFileSequence += 1;
    return { name: names[index] || `参考图 ${uploadFileSequence}.png` };
  });
  const handler = elementFor("#coverFileInput").listeners.get("change")?.[0];
  assert.equal(typeof handler, "function", "production cover file input change handler must be registered");
  handler({ target: elementFor("#coverFileInput") });
  await flushMicrotasks();
}
async function generateCompletedCover() {
  click("#coverGenerateButton");
  await Promise.resolve();
  await flushMicrotasks();
  for (let attempt = 0; attempt < 3 && (resultCards().length !== 2 || !resultCards().every((card) => findChild(card, "img"))); attempt += 1) {
    await runNextTimer();
    await flushMicrotasks();
  }
  assert.equal(resultCards().length, 2, "the fixture generation must produce completed result cards");
  assert.ok(resultCards().every((card) => findChild(card, "img")), "the fixture generation must render completed images");
}
function assertCoverResultsPersisted(label) {
  assert.equal(resultCards().length, 2, `${label} keeps the completed result cards`);
  assert.equal(elementFor("#coverResultsRegion").hidden, false, `${label} keeps the results module visible`);
}

const coverFetchBaseline = fetchCalls.length;
const coverStorageBaseline = storageCalls.length;

assert.equal(elementFor("#coverResultsRegion").hidden, true, "the results module starts hidden");
assert.equal(typeof elementFor("#coverTitleGenerateButton").listeners.get("click")?.[0], "function", "the cover title action is wired to production behavior");
sandbox.__coverTitleBridge.setScript("script-cover");
input("#coverPromptInput", "用户原有提示词");
timers.clear();
click("#coverTitleGenerateButton");
await flushMicrotasks();
assert.equal(elementFor("#coverTitleGenerateButton").disabled, true, "cover title generation locks only its action while waiting");
assert.equal(elementFor("#coverTitleGenerateButton").textContent, "正在生成提示词…", "cover title generation exposes progress in its action");
await flushMicrotasks();
await runNextTimer();
await flushMicrotasks();
assert.equal(
  elementFor("#coverPromptInput").value,
  "主标题：“通勤显瘦穿搭”\n副标题：“三套不费力搭配思路”",
  "a completed title job replaces the cover prompt with the title-only prompt",
);
assert.equal(elementFor("#coverTitleGenerateButton").disabled, false, "a completed title job restores the action");
assert.equal(
  storageCalls.some((entry) => entry.includes("主标题：“通勤显瘦穿搭”")),
  true,
  "a completed title job persists the generated cover prompt",
);
input("#coverPromptInput", "用户手动修改的提示词");
timers.clear();
click("#coverTitleGenerateButton");
await flushMicrotasks();
const [titlePollTimerId, titlePollTimer] = timers.entries().next().value;
input("#coverPromptInput", "等待期间的手动修改");
timers.delete(titlePollTimerId);
timers.clear();
titlePollTimer();
await flushMicrotasks();
assert.equal(elementFor("#coverPromptInput").value, "等待期间的手动修改", "user edits made while title generation is pending are not overwritten");
assert.equal(elementFor("#toast").textContent, "提示词已修改，未覆盖当前内容，请重新生成。", "a prompt edit conflict is explained to the user");
// Video references are generated once, replace only automatic images, and preserve @ order.
const manualImage = { id: "manual", name: "手动图", url: "/manual.jpg" };
const resetTitleScenario = (images = []) => {
  timers.clear();
  sandbox.__coverTitleBridge.setScript("script-cover");
  sandbox.__coverTitleBridge.setCoverState({ prompt: "原稿", uploadedImages: images });
  serverCoverState = {};
  frameError = null;
  coverTitleGenerateState.jobFailed = null;
};
const finishTitles = async () => {
  click("#coverTitleGenerateButton");
  await flushMicrotasks();
  await runNextTimer();
  await flushMicrotasks();
};
frameReference = { id: "auto-1", name: "视频封面参考图", url: "/frame1.jpg", source: "publish-video", sourceVideoPath: "video.mp4", timestamp: 2 };
resetTitleScenario([manualImage]);
await finishTitles();
assert.equal(sandbox.__coverTitleBridge.state().uploadedImages.length, 2);
assert.match(elementFor("#coverPromptInput").value, /参考 @视频封面参考图（第2张参考图）/);
assert.equal(sandbox.__coverTitleBridge.state().activeImageId, "auto-1");
assert.equal(serverCoverState.uploadedImages[1].source, "publish-video");
frameReference = { ...frameReference, id: "auto-2", url: "/frame2.jpg" };
await finishTitles();
assert.equal(sandbox.__coverTitleBridge.state().uploadedImages.length, 2);
assert.equal(sandbox.__coverTitleBridge.state().uploadedImages[0].id, "manual");
assert.equal(sandbox.__coverTitleBridge.state().uploadedImages[1].id, "auto-2");
await generateCompletedCover();
assert.match(lastGenerateBody().prompt, /参考 第2张参考图 视频画面的色调风格生成用于发布抖音\/视频号平台的视频封面/);
assert.deepEqual(lastGenerateBody().imageUrls, ["/manual.jpg", "/frame2.jpg"]);
resetTitleScenario(Array.from({ length: 5 }, (_, i) => ({ ...manualImage, id: `manual-${i}` })));
await finishTitles();
assert.equal(sandbox.__coverTitleBridge.state().uploadedImages.length, 5);
assert.ok(!elementFor("#coverPromptInput").value.includes("参考"));
assert.match(elementFor("#toast").textContent, /先删除一张/);
resetTitleScenario([manualImage]);
frameError = "视频无法解码";
await finishTitles();
assert.equal(sandbox.__coverTitleBridge.state().uploadedImages.length, 1);
assert.ok(!elementFor("#coverPromptInput").value.includes("参考"));
assert.match(elementFor("#toast").textContent, /视频无法解码/);
resetTitleScenario([manualImage]);
coverTitleGenerateState.jobFailed = "标题服务失败";
await finishTitles();
assert.equal(sandbox.__coverTitleBridge.state().uploadedImages.length, 2);
assert.equal(elementFor("#coverPromptInput").value, "原稿");
for (const change of [() => input("#coverPromptInput", "抽帧期间编辑"),
                      () => sandbox.__coverTitleBridge.mutateVideo(),
                      () => sandbox.__coverTitleBridge.setScript("other"),
                      () => sandbox.__coverTitleBridge.setCoverState({ prompt: "原稿", uploadedImages: [manualImage] })]) {
  resetTitleScenario();
  let resolveFrame;
  frameDeferred = new Promise((resolve) => { resolveFrame = resolve; });
  const titleCalls = fetchCalls.filter((call) => call.url.endsWith("/cover-title-generate")).length;
  click("#coverTitleGenerateButton");
  await flushMicrotasks();
  assert.equal(elementFor("#coverTitleGenerateButton").textContent, "正在提取参考图…");
  click("#coverTitleGenerateButton");
  change();
  resolveFrame();
  await flushMicrotasks();
  assert.equal(fetchCalls.filter((call) => call.url.endsWith("/cover-title-generate")).length, titleCalls);
  frameDeferred = null;
  // The production navigation resets this flag; the fixture's lightweight bridge does not.
  vm.runInNewContext("coverTitleGenerationInFlight = false", sandbox);
}
frameReference = null;
resetTitleScenario();
serverCoverState = {};
serverCoverResults = [];
lastCoverGenerateBody = null;
fetchCalls.length = 0;
timers.clear();
sandbox.__coverTitleBridge.setScript(null);
input("#coverPromptInput", "");
timers.clear();
click("#coverGenerateButton");
await Promise.resolve();
assert.equal(elementFor("#toast").textContent, "请先填写封面提示词", "an empty prompt must keep the existing toast validation path");
assert.equal(resultCards().length, 0, "an empty prompt must not generate a result");
click("#coverSaveTemplateButton");
assert.equal(elementFor("#toast").textContent, "请先填写封面提示词", "an empty prompt cannot open template saving");
assert.equal(elementFor("#coverTemplateNameModal").hidden, true, "the naming modal stays closed without a prompt");
timers.clear();

const richPrompt = elementFor("#coverPromptInput");
const richPromptFirstLine = new FakeElement("<div>");
richPromptFirstLine.textContent = "主标题";
const richPromptSecondLine = new FakeElement("<div>");
const richPromptMention = new FakeElement("<span>");
richPromptMention.className = "cover-mention-token";
richPromptMention.setAttribute("contenteditable", "false");
richPromptMention.textContent = "@产品（正面）.png（第2张参考图） ";
richPromptSecondLine.append(richPromptMention);
richPrompt.textContent = "";
richPrompt.replaceChildren(richPromptFirstLine, richPromptSecondLine);
richPrompt.__coverPromptText = undefined;
richPrompt.listeners.get("input")[0]({ target: richPrompt });
assert.equal(
  richPrompt.value,
  "主标题\n@产品（正面）.png（第2张参考图） ",
  "the rich cover editor serializes visible block breaks while preserving a reference chip verbatim",
);

sandbox.__coverTitleBridge.setScript("script-cover");
input("#coverPromptInput", "自然光下的人物特写，标题写夏日穿搭");
timers.clear();
click("#coverGenerateButton");
await Promise.resolve();
assert.equal(elementFor("#coverGenerateButton").disabled, true, "generation locks its control while loading");
await flushMicrotasks();
assert.equal(elementFor("#coverResultsRegion").hidden, false, "the results region shows generating placeholders instead of going blank");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "both aspect slots render while generating");
assert.ok(resultCards().every((card) => card.classList.contains("is-generating")), "first-time generation shows a generating placeholder in each slot");
assert.deepEqual(
  resultCards().map((card) => card.children.map((child) => child.className)),
  [["cover-result-select", "cover-result-spinner", ""], ["cover-result-select", "cover-result-spinner", ""]],
  "generating placeholders retain only the spinner and size title",
);
assert.deepEqual(
  resultCards().map((card) => card.children.at(-1).textContent),
  ["人物竖版 · 3:4", "场景横版 · 4:3"],
  "generating placeholders retain their size titles without a status message",
);
await runNextTimer();
await flushMicrotasks();
assert.equal(elementFor("#coverGenerateButton").disabled, false, "generation releases its control after loading");
assert.equal(elementFor("#coverResultsRegion").hidden, false, "the results module appears after generation completes");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "generation creates exactly one 3:4 and one 4:3 result card");
assert.deepEqual(resultCards().map((card) => card.dataset.coverReference), ["", ""], "text-only generation records that no reference image was used");
assert.deepEqual(resultCards().map((card) => findChild(card, "strong").textContent), ["人物竖版 · 3:4", "场景横版 · 4:3"], "text-only generation retains only the aspect title");
assert.ok(resultCards().every((card) => findChild(card, "img")), "generated cards render the result image");
const textOnlyGenerate = fetchCalls.find((call) => call.url === "/api/scripts/script-cover/cover-generate");
assert.deepEqual(
  JSON.parse(textOnlyGenerate.options.body),
  { prompt: "自然光下的人物特写，标题写夏日穿搭", ratio: "both", imageUrls: [] },
  "text-only generation sends prompt, ratio and no images",
);

assert.ok(resultCards().every((card) => card.querySelectorAll(".cover-result-source").length === 0), "successful covers omit source text");
for (const card of resultCards()) {
  const download = findChild(card, "a");
  const select = findChild(card, "button");
  assert.equal(download.href, findChild(card, "img").src, "download uses the original image URL");
  assert.equal(download.download, `封面-${card.dataset.coverAspect.replace(":", "x")}.png`);
  assert.equal(download.parentElement, select.parentElement, "download and selection are siblings");
  const selectedBefore = resultCards().map((item) => item.classList.contains("is-selected"));
  const requestsBefore = fetchCalls.length;
  download.click();
  assert.deepEqual(resultCards().map((item) => item.classList.contains("is-selected")), selectedBefore);
  assert.equal(fetchCalls.length, requestsBefore, "download does not regenerate covers");
}

const portraitCard = findByDataset("#coverResultList", "coverResult", "portrait");
assert.ok(portraitCard, "the portrait result card is selectable");
findChild(portraitCard, "button").click();
const selectedPortraitCard = findByDataset("#coverResultList", "coverResult", "portrait");
assert.equal(selectedPortraitCard.classList.contains("is-selected"), true, "result selection is rendered visually");
assert.equal(findChild(selectedPortraitCard, "button").getAttribute("aria-pressed"), "true", "result selection is exposed accessibly");

input("#coverPromptInput", "更新后的提示词");
assertCoverResultsPersisted("editing the prompt");

click("#coverReferencePicker");
assert.equal(elementFor("#coverTemplateModal").hidden, false, "choosing a template opens the template modal");
assert.equal(coverChildren("#coverTemplateGrid").length, 1, "an empty template library renders one compact empty state");
assert.equal(coverChildren("#coverTemplateGrid")[0].classList.contains("cover-template-empty-state"), true, "the empty library uses the dedicated empty-state treatment");
const templateGridHandler = elementFor("#coverTemplateGrid").listeners.get("click")?.[0];
assert.equal(typeof templateGridHandler, "function", "production template card selection handler must be registered");
click("#coverTemplateCloseButton");

await uploadFiles(1);
assert.equal(coverChildren("#coverUploadThumbs").length, 1, "an uploaded image can be used before saving a template");
assert.equal(elementFor("#coverUploadLabel").textContent, "已上传 1 张参考图", "the preview label reflects the uploaded image without a default template");
assert.equal(coverChildren("#coverUploadThumbs")[0].dataset.coverUploadThumb, "upload-1", "uploaded references render switchable thumbnails");
assert.ok(findChild(coverChildren("#coverUploadThumbs")[0], "img"), "uploaded thumbnails render real image previews");
assert.equal(elementFor("#coverUploadPreviewImage").hidden, false, "the active reference fills the preview background");
assert.equal(elementFor("#coverUploadPreviewImage").src, "/api/files/covers-refs/ref-1.png", "the preview background shows the uploaded image");
timers.clear();

await generateCompletedCover();
assert.equal(resultCards().length, 2, "a selected reference can still generate the deterministic pair");
assert.deepEqual(resultCards().map((card) => card.dataset.coverReference), ["upload", "upload"], "reference generation records the uploaded image on each result");
assert.deepEqual(resultCards().map((card) => card.querySelectorAll(".cover-result-source").length), [0, 0], "reference generation omits the source marker");
assert.deepEqual(lastGenerateBody().imageUrls, ["/api/files/covers-refs/ref-1.png"], "generation sends the uploaded reference URLs");

timers.clear();
await generateCompletedCover();
click("#coverSaveTemplateButton");
assert.equal(elementFor("#coverTemplateNameModal").hidden, false, "saving a template opens the lightweight naming modal");
assert.equal(elementFor("#coverSaveTemplateButton").getAttribute("aria-expanded"), "true", "the save trigger exposes its open dialog state");
click("#confirmCoverTemplateSaveButton");
assert.equal(elementFor("#toast").textContent, "请填写模板名称和提示词", "an empty template name is rejected");
assert.equal(elementFor("#coverTemplateNameModal").hidden, false, "a rejected save keeps the naming modal open");
click("#cancelCoverTemplateSaveButton");
assert.equal(elementFor("#coverTemplateNameModal").hidden, true, "cancelling closes the naming modal without changing the cover editor");
click("#coverSaveTemplateButton");
elementFor("#coverTemplateNameInput").value = "夏日冰饮";
click("#confirmCoverTemplateSaveButton");
timers.clear();
assert.equal(elementFor("#coverTemplateNameModal").hidden, true, "a successful save closes the naming modal");
click("#coverReferencePicker");
assert.equal(coverChildren("#coverTemplateGrid").length, 1, "saving the current editor state replaces the empty template state with one card");
const customWrap = coverChildren("#coverTemplateGrid")[0];
const customTemplate = customWrap.querySelectorAll(".cover-template-card")[0];
assert.match(customTemplate.dataset.coverTemplate, /^custom-\d+$/, "local fallback templates receive an id");
assert.ok(
  customTemplate.children[0].children.some((child) => child.tagName === "img"),
  "the saved current reference renders as the template thumbnail",
);
templateGridHandler({ target: customTemplate });
assert.equal(elementFor("#coverPromptInput").value, "更新后的提示词", "selecting a saved template loads the current prompt that was saved");
assert.equal(coverChildren("#coverUploadThumbs").length, 1, "selecting a template with a reference loads it into the main upload area");
assert.equal(elementFor("#coverUploadLabel").textContent, "夏日冰饮 · 已上传 1 张参考图", "selecting a custom template names it and its reference in the preview area");
assert.equal(elementFor("#coverUploadPreviewImage").src, "/api/files/covers-refs/ref-1.png", "the main preview restores the reference that was saved");
assertCoverResultsPersisted("template selection");
click("#coverUploadRemove");

for (let i = 1; i <= 4; i += 1) await uploadFiles(1);
await uploadFiles(1, ["产品（正面）.png"]);
assert.equal(coverChildren("#coverUploadThumbs").length, 5, "up to five uploaded references render thumbnails");
click("#coverUploadArea");
assert.equal(elementFor("#toast").textContent, "最多上传 5 张参考图", "the sixth upload attempt via the area is rejected with a toast");
assert.equal(coverChildren("#coverUploadThumbs").length, 5, "the rejected upload is not added");
await uploadFiles(1);
assert.equal(elementFor("#toast").textContent, "最多上传 5 张参考图，已忽略 1 张", "an extra file selection is rejected with a toast");
assert.equal(coverChildren("#coverUploadThumbs").length, 5, "the extra file selection is not added");
timers.clear();
assert.equal(elementFor("#coverUploadLabel").textContent, "已上传 5 张参考图", "the upload preview reports the uploaded count");
assert.equal(elementFor("#coverUploadPreview").hidden, false, "the simulated upload fills the preview area");
assert.equal(elementFor("#coverUploadRemove").hidden, false, "the simulated upload reveals the remove action");
assertCoverResultsPersisted("uploading a reference");

const thumbHandler = elementFor("#coverUploadThumbs").listeners.get("click")?.[0];
assert.equal(typeof thumbHandler, "function", "production thumbnail switch handler must be registered");
const thumbOption = new FakeElement("thumb option");
thumbOption.dataset.coverUploadThumb = "upload-3";
thumbHandler({ target: thumbOption });
assert.equal(elementFor("#coverUploadPreviewImage").src, "/api/files/covers-refs/ref-4.png", "clicking a thumbnail switches the preview background to that image");
assert.equal(coverChildren("#coverUploadThumbs")[2].classList.contains("is-active"), true, "the selected thumbnail is highlighted");
assert.equal(coverChildren("#coverUploadThumbs")[0].classList.contains("is-active"), false, "the previously active thumbnail loses its highlight");

await generateCompletedCover();
assert.deepEqual(resultCards().map((card) => card.dataset.coverReference), ["upload", "upload"], "upload reference generation records the upload on each result");
assert.equal(lastGenerateBody().imageUrls.length, 5, "generation sends every uploaded reference");

const inlinePromptText = new FakeTextNode("abc@tail");
richPrompt.replaceChildren(inlinePromptText);
richPrompt.__coverPromptText = undefined;
let activeRichPromptRange = new FakeRange(inlinePromptText, 4);
sandbox.getSelection = () => ({ rangeCount: 1, getRangeAt: () => activeRichPromptRange });
richPrompt.listeners.get("input")[0]({ target: richPrompt });
assert.equal(
  elementFor("#coverMentionPopup").hidden,
  false,
  "the newline-aware caret mapping preserves one-line mention matching before trailing text",
);
const inlineMentionOption = new FakeElement("inline mention option");
inlineMentionOption.dataset.coverMentionId = "upload-1";
elementFor("#coverMentionList").listeners.get("click")[0]({ target: inlineMentionOption });
assert.equal(
  richPrompt.value,
  "abc@参考图 2.png（第1张参考图） tail",
  "one-line mention insertion still preserves text after the caret",
);

const multilineFirstBlock = new FakeElement("<div>");
const multilineFirstText = new FakeTextNode("abc");
multilineFirstBlock.append(multilineFirstText);
const multilineSecondBlock = new FakeElement("<div>");
const multilineAtText = new FakeTextNode("@");
multilineSecondBlock.append(multilineAtText);
richPrompt.replaceChildren(multilineFirstBlock, multilineSecondBlock);
richPrompt.__coverPromptText = undefined;
activeRichPromptRange = new FakeRange(multilineAtText, 1);
richPrompt.listeners.get("input")[0]({ target: richPrompt });
assert.equal(richPrompt.value, "abc\n@", "the rich editor serializes two visual blocks with one logical newline");
assert.equal(
  elementFor("#coverMentionPopup").hidden,
  false,
  "typing @ after a hard line break opens the rich-editor mention popup at the newline-aware caret",
);
const multilineMentionOption = new FakeElement("multiline mention option");
multilineMentionOption.dataset.coverMentionId = "upload-1";
elementFor("#coverMentionList").listeners.get("click")[0]({ target: multilineMentionOption });
assert.equal(
  richPrompt.value,
  "abc\n@参考图 2.png（第1张参考图） ",
  "mention insertion after a hard line break replaces the @ query without removing preceding text",
);
delete sandbox.getSelection;

sandbox.getComputedStyle = () => ({
  padding: "0px",
  border: "0px",
  boxSizing: "border-box",
  font: "16px sans-serif",
  letterSpacing: "normal",
  lineHeight: "20px",
});
elementFor("#coverMentionPopup").parentElement = new FakeElement("cover prompt shell");
elementFor("#coverPromptInput").scrollTop = 9;
input("#coverPromptInput", "试试 @");
assert.equal(elementFor("#coverMentionPopup").hidden, false, "typing @ with uploaded references opens the mention popup");
assert.equal(coverChildren("#coverMentionList").length, 5, "the mention popup lists every uploaded reference");
assert.equal(elementFor("#coverMentionPopup").style.top, "17px", "the rich-editor mention popup stays below a caret scrolled 9px upward");
assert.equal(coverChildren("#coverMentionList")[0].getAttribute("role"), "option", "mention choices expose listbox option semantics");
assert.equal(coverChildren("#coverMentionList")[0].getAttribute("aria-selected"), "true", "opening a mention popup selects the first reference by default");
assert.equal(coverChildren("#coverMentionList")[0].classList.contains("is-active"), true, "the default mention selection is visible");
elementFor("#coverPromptInput").dispatchEvent({ type: "keydown", key: "ArrowDown", preventDefault() {} });
assert.equal(coverChildren("#coverMentionList")[1].getAttribute("aria-selected"), "true", "ArrowDown advances the mention selection");
elementFor("#coverPromptInput").dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} });
assert.equal(elementFor("#coverPromptInput").value, "试试 @参考图 3.png（第2张参考图） ", "Enter inserts the keyboard-selected reference into the prompt");
assert.equal(elementFor("#coverMentionPopup").hidden, true, "inserting a keyboard-selected mention closes the popup");
const insertedMentionToken = coverChildren("#coverPromptInput").find((child) => child.classList.contains("cover-mention-token"));
assert.ok(insertedMentionToken, "inserting a mention renders its filename and reference position as one token");
assert.equal(insertedMentionToken.getAttribute("contenteditable"), "false", "inserted mention tokens cannot be edited character by character");

input("#coverPromptInput", "试试 @");
const mentionOption = new FakeElement("mention option");
mentionOption.dataset.coverMentionId = "upload-1";
const mentionHandler = elementFor("#coverMentionList").listeners.get("click")?.[0];
assert.equal(typeof mentionHandler, "function", "production mention option handler must be registered");
mentionHandler({ target: mentionOption });
assert.equal(elementFor("#coverPromptInput").value, "试试 @参考图 2.png（第1张参考图） ", "clicking a mention inserts @图片名 with its reference position");
assert.equal(elementFor("#coverMentionPopup").hidden, true, "inserting a mention closes the popup");

input("#coverPromptInput", "引用 @");
elementFor("#coverPromptInput").dispatchEvent({ type: "keydown", key: "ArrowUp", preventDefault() {} });
elementFor("#coverPromptInput").dispatchEvent({ type: "keydown", key: "Enter", preventDefault() {} });
assert.equal(
  elementFor("#coverPromptInput").value,
  "引用 @产品（正面）.png（第5张参考图） ",
  "mention insertion preserves full-width parentheses inside the filename",
);
const parenthesizedMentionToken = coverChildren("#coverPromptInput").find((child) => child.classList.contains("cover-mention-token"));
assert.ok(parenthesizedMentionToken, "a filename containing full-width parentheses reconstructs as one mention token");
assert.equal(parenthesizedMentionToken.getAttribute("contenteditable"), "false", "the reconstructed parenthesized filename token remains atomic");

click("#coverUploadRemove");
assertCoverResultsPersisted("removing the active reference");
assert.equal(coverChildren("#coverUploadThumbs").length, 4, "removing the active reference keeps the remaining uploads");
assert.equal(elementFor("#coverUploadLabel").textContent, "已上传 4 张参考图", "the preview label reports the remaining upload count");
assert.equal(elementFor("#coverUploadPreviewImage").src, "/api/files/covers-refs/ref-5.png", "removing the active reference selects the next image in the preview");
timers.clear();
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(
  elementFor("#coverPromptInput").value,
  "引用 @产品（正面）.png（第4张参考图）",
  "mention normalization recognizes the terminal suffix after full-width parentheses in a filename",
);
assert.equal(lastGenerateBody().prompt, "引用 第4张参考图", "submission strips a parenthesized filename while preserving its corrected reference position");
await runNextTimer();
await flushMicrotasks();
click("#coverUploadRemove");
click("#coverUploadRemove");
click("#coverUploadRemove");
click("#coverUploadRemove");
assert.equal(coverChildren("#coverUploadThumbs").length, 0, "removing every upload empties the thumbnails");
assert.equal(elementFor("#coverUploadPreview").hidden, true, "removing the reference empties the preview area");
assert.equal(elementFor("#coverUploadRemove").hidden, true, "removing the reference hides the remove action");

// the picker retains deletion, but no longer offers inline template editing
click("#coverReferencePicker");
assert.equal(elementFor("#coverTemplateModal").hidden, false, "the template modal opens for template management");
const templateGridActionHandler = elementFor("#coverTemplateGrid").listeners.get("click")?.[0];
assert.equal(typeof templateGridActionHandler, "function", "production template grid action handler must be registered");
assert.equal(coverChildren("#coverTemplateGrid").length, 1, "the saved custom template is the only card in the library");

const armedDelete = coverChildren("#coverTemplateGrid").at(-1).querySelectorAll("[data-cover-template-delete]")[0];
templateGridActionHandler({ target: armedDelete });
assert.equal(coverChildren("#coverTemplateGrid").length, 1, "the first delete click only arms the confirmation");
assert.equal(
  coverChildren("#coverTemplateGrid")[0].querySelectorAll("[data-cover-template-delete]")[0].textContent,
  "确认删除",
  "the armed delete button asks for confirmation",
);
timers.clear();
templateGridActionHandler({ target: coverChildren("#coverTemplateGrid")[0].querySelectorAll("[data-cover-template-delete]")[0] });
assert.equal(coverChildren("#coverTemplateGrid").length, 1, "deleting the last template restores the empty state");
assert.equal(coverChildren("#coverTemplateGrid")[0].classList.contains("cover-template-empty-state"), true, "the empty-state treatment returns after deletion");
assert.equal(elementFor("#toast").textContent, "模板「夏日冰饮」已删除", "deleting a template confirms with a toast");
click("#coverTemplateCloseButton");
assert.equal(elementFor("#coverTemplateModal").hidden, true, "closing the template modal after management restores the main view");

function coverDrag(type) {
  const event = {
    type,
    dataTransfer: { types: ["Files"], files: [] },
    preventDefault() { event.defaultPrevented = true; },
  };
  return event;
}
function coverDrop(files) {
  const event = {
    type: "drop",
    dataTransfer: { types: ["Files"], files },
    preventDefault() { event.defaultPrevented = true; },
  };
  return event;
}

const coverDropZone = elementFor("#coverUploadArea");
const coverDragEnter = coverDrag("dragenter");
await Promise.all(coverDropZone.dispatchEvent(coverDragEnter));
assert.equal(coverDragEnter.defaultPrevented, true, "dragging image files over the cover uploader accepts the drop");
assert.equal(coverDropZone.classList.contains("is-drag-over"), true, "dragging image files highlights the cover uploader");
const coverDragOver = coverDrag("dragover");
await Promise.all(coverDropZone.dispatchEvent(coverDragOver));
assert.equal(coverDragOver.defaultPrevented, true, "the cover uploader prevents the browser default while dragging files");
assert.equal(coverDragOver.dataTransfer.dropEffect, "copy", "the cover uploader advertises a copy operation");
await Promise.all(coverDropZone.dispatchEvent(coverDrag("dragleave")));
assert.equal(coverDropZone.classList.contains("is-drag-over"), false, "leaving the cover uploader removes the drag highlight");

const droppedReferences = coverDrop([
  { name: "拖入参考图 1.png" },
  { name: "拖入参考图 2.png" },
]);
await Promise.all(coverDropZone.dispatchEvent(droppedReferences));
await flushMicrotasks();
assert.equal(droppedReferences.defaultPrevented, true, "dropping references prevents the browser from opening the file");
assert.equal(coverChildren("#coverUploadThumbs").length, 2, "dropping multiple references uploads and previews every image");
assert.equal(coverDropZone.classList.contains("is-drag-over"), false, "dropping references clears the drag highlight");

const limitedReferences = coverDrop([
  { name: "拖入参考图 3.png" },
  { name: "拖入参考图 4.png" },
  { name: "拖入参考图 5.png" },
  { name: "拖入参考图 6.png" },
]);
await Promise.all(coverDropZone.dispatchEvent(limitedReferences));
await flushMicrotasks();
assert.equal(coverChildren("#coverUploadThumbs").length, 5, "a multi-image drop respects the five-reference limit");
assert.equal(elementFor("#toast").textContent, "最多上传 5 张参考图，已忽略 1 张", "a drop reports images excluded by the reference limit");
const fullCoverDrop = coverDrop([{ name: "不应替换的参考图.png" }]);
await Promise.all(coverDropZone.dispatchEvent(fullCoverDrop));
await flushMicrotasks();
assert.equal(coverChildren("#coverUploadThumbs").length, 5, "dropping onto a full uploader does not replace existing references");
assert.equal(elementFor("#toast").textContent, "最多上传 5 张参考图，已忽略 1 张", "a full uploader reports the existing upload-limit message");
for (let index = 0; index < 5; index += 1) click("#coverUploadRemove");
assert.equal(coverChildren("#coverUploadThumbs").length, 0, "the drag-and-drop fixture cleans up uploaded references");

click("#coverRatioButton");
assert.equal(elementFor("#coverRatioMenu").hidden, false, "clicking the ratio button opens the ratio dropdown");
assert.equal(elementFor("#coverRatioButton").getAttribute("aria-expanded"), "true", "opening the ratio dropdown updates the trigger state");
const outsideRatioPointerdownHandler = documentListeners.get("pointerdown")?.[0];
assert.equal(
  typeof outsideRatioPointerdownHandler,
  "function",
  "production ratio menu must register a document pointerdown handler for Safari outside clicks",
);
outsideRatioPointerdownHandler({ target: new FakeElement("outside ratio control") });
assert.equal(elementFor("#coverRatioMenu").hidden, true, "an outside pointerdown closes the ratio dropdown");
assert.equal(elementFor("#coverRatioButton").getAttribute("aria-expanded"), "false", "an outside pointerdown resets the ratio trigger ARIA state");
click("#coverRatioButton");
outsideRatioPointerdownHandler({ target: elementFor("#coverRatioButton") });
assert.equal(elementFor("#coverRatioMenu").hidden, false, "a pointerdown inside the ratio control keeps its menu open");
const ratioHandler = elementFor("#coverRatioMenu").listeners.get("click")?.[0];
assert.equal(typeof ratioHandler, "function", "production ratio option handler must be registered");
function chooseRatio(ratio, expectedLabel) {
  const option = new FakeElement(`${ratio} option`);
  option.dataset.coverRatio = ratio;
  ratioHandler({ target: option });
  assert.equal(elementFor("#coverRatioMenu").hidden, true, `${ratio} selection closes the dropdown`);
  assert.equal(elementFor("#coverRatioLabel").textContent, expectedLabel, "the ratio label reflects the selected mode without replacing the SVG trigger icon");
}

timers.clear();
sandbox.__coverTitleBridge.setCoverState({
  prompt: "已有封面",
  ratio: "both",
  uploadedImages: [],
  results: [
    { aspect: "3:4", imageUrl: "https://img.example/3x4.png", status: "success", message: "" },
    { aspect: "4:3", imageUrl: "https://img.example/4x3.png", status: "success", message: "" },
  ],
  pendingJobs: [],
  generatedReference: "",
  activeImageId: "",
});
input("#coverPromptInput", "竖版封面");
chooseRatio("portrait", "生成3:4");
assert.equal(elementFor("#coverGenerateButton").textContent, "生成封面", "single-ratio mode labels the generate action for one cover");
timers.clear();
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(resultCards()[0].classList.contains("is-generating"), true, "the re-generated 3:4 slot shows a generating state");
assert.ok(findChild(resultCards()[1], "img"), "the untouched 4:3 slot keeps its previous image while regenerating");
await runNextTimer();
await flushMicrotasks();
assert.equal(resultCards().length, 2, "a single-ratio regeneration keeps the other ratio's previous result");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "portrait mode regenerates 3:4 and preserves the 4:3 card");
assert.equal(findChild(resultCards()[0], "img").src, "https://img.example/3x4.png", "the re-generated 3:4 image replaces its slot");
assert.equal(findChild(resultCards()[1], "img").src, "https://img.example/4x3.png", "the preserved 4:3 image stays in its slot");

timers.clear();
input("#coverPromptInput", "横版封面");
chooseRatio("landscape", "生成4:3");
assert.equal(elementFor("#coverGenerateButton").textContent, "生成封面", "landscape mode labels the generate action for one cover");
timers.clear();
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(resultCards()[1].classList.contains("is-generating"), true, "the re-generated 4:3 slot shows a generating state");
assert.ok(findChild(resultCards()[0], "img"), "the untouched 3:4 slot keeps its previous image while regenerating");
await runNextTimer();
await flushMicrotasks();
assert.equal(resultCards().length, 2, "re-generating one ratio keeps the other ratio's previous result");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "a single-ratio regeneration merges with the preserved 3:4 result");
assert.equal(findChild(resultCards()[0], "img").src, "https://img.example/3x4.png", "the preserved 3:4 image stays in its slot");
assert.equal(findChild(resultCards()[1], "img").src, "https://img.example/4x3.png", "the re-generated 4:3 image replaces its slot");
assert.equal(lastGenerateBody().ratio, "landscape", "the regeneration sends only the landscape request");

timers.clear();
sandbox.__coverTitleBridge.setCoverState({ prompt: "", ratio: "both", uploadedImages: [], results: [], pendingJobs: [], generatedReference: "", activeImageId: "" });
input("#coverPromptInput", "双尺寸封面");
chooseRatio("both", "同时生成");
assert.equal(elementFor("#coverGenerateButton").textContent, "生成两张封面", "both mode labels the generate action for two covers");
timers.clear();
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.ok(resultCards().every((card) => card.classList.contains("is-generating")), "both mode regenerates both slots with a generating state");
await runNextTimer();
await flushMicrotasks();
assert.equal(resultCards().length, 2, "both mode generates two results");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "both mode generates 3:4 and 4:3 cards");
assert.deepEqual(
  lastGenerateBody(),
  { prompt: "双尺寸封面", ratio: "both", imageUrls: [] },
  "both mode sends a single request with ratio both",
);

timers.clear();
coverGenerateState.jobResults = [
    { aspect: "3:4", imageUrl: "https://img.example/first-3x4.png", status: "success", message: "" },
    { aspect: "4:3", imageUrl: "https://img.example/first-4x3.png", status: "success", message: "" },
];
input("#coverPromptInput", "首批双尺寸");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
await runNextTimer();
await flushMicrotasks();
assert.equal(resultCards().length, 2, "the first both-ratio generation renders two cards");

timers.clear();
coverGenerateState.jobResults = [
    { aspect: "4:3", imageUrl: "https://img.example/second-4x3.png", status: "success", message: "" },
];
chooseRatio("landscape", "生成4:3");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(resultCards()[1].classList.contains("is-generating"), true, "the 4:3 slot shows a generating state while its old image is being replaced");
assert.equal(findChild(resultCards()[0], "img").src, "https://img.example/first-3x4.png", "the untouched 3:4 image stays visible during regeneration");
await runNextTimer();
await flushMicrotasks();
assert.equal(resultCards().length, 2, "re-generating one ratio keeps both result cards");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "the merged result order stays portrait then landscape");
assert.equal(findChild(resultCards()[0], "img").src, "https://img.example/first-3x4.png", "the untouched 3:4 image is preserved across a 4:3 regeneration");
assert.equal(findChild(resultCards()[1], "img").src, "https://img.example/second-4x3.png", "the re-generated 4:3 image overwrites only its own slot");
coverGenerateState.jobResults = null;
chooseRatio("both", "同时生成");

coverGenerateState.ok = false;
coverGenerateState.postBody = { detail: { code: "image_generation_failed", message: "image-service 图片生成失败。" } };
timers.clear();
input("#coverPromptInput", "失败封面");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(elementFor("#toast").textContent, "image-service 图片生成失败。", "a failed generation shows the backend error message");
assertCoverResultsPersisted("a failed generation");
assert.equal(elementFor("#coverGenerateButton").disabled, false, "a failed generation releases the control");
coverGenerateState.postBody = null;

coverGenerateState.ok = false;
coverGenerateState.status = 404;
coverGenerateState.postBody = { detail: "Not Found" };
timers.clear();
input("#coverPromptInput", "接口缺失封面");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(elementFor("#toast").textContent, "封面生成接口不可用，请重启服务后再试。", "a 404 detail response explains that the backend needs a restart");
coverGenerateState.postBody = null;

coverGenerateState.networkError = true;
timers.clear();
input("#coverPromptInput", "网络失败封面");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(elementFor("#toast").textContent, "封面生成失败，请确认服务已启动后重试。", "a network failure explains that the service may be down");
coverGenerateState.networkError = false;

coverGenerateState.ok = true;
coverGenerateState.status = 200;
coverGenerateState.jobResults = [
    { aspect: "3:4", imageUrl: "https://img.example/3x4.png", status: "success", message: "" },
    { aspect: "4:3", imageUrl: "", status: "error", message: "平台内容审核未通过" },
];
timers.clear();
input("#coverPromptInput", "部分失败封面");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
await runNextTimer();
await flushMicrotasks();
assert.equal(elementFor("#toast").textContent, "平台内容审核未通过", "a partial failure toasts the failed aspect message");
assert.equal(resultCards().length, 2, "a partial failure keeps both result slots");
assert.ok(findChild(resultCards()[0], "img"), "the successful aspect renders an image");
assert.equal(resultCards()[1].classList.contains("is-error"), true, "the failed aspect renders an error card");

const beforeRetry = fetchCalls.filter((call) => call.url.endsWith("/cover-generate")).length;
findChild(resultCards()[1], "button").click();
await flushMicrotasks();
assert.equal(lastCoverGenerateBody.ratio, "landscape", "retry submits only the failed ratio");
assert.equal(fetchCalls.filter((call) => call.url.endsWith("/cover-generate")).length, beforeRetry + 1);
assert.ok(findChild(resultCards()[0], "img"), "retry preserves the successful portrait");
assert.equal(elementFor("#coverGenerationStatus").textContent, "正在生成 1 张封面，可离开页面，稍后查看结果");
await runNextTimer();
await flushMicrotasks();
ratioHandler({ target: { closest: () => ({ dataset: { coverRatio: "both" } }) } });

coverGenerateState.jobResults = null;

coverGenerateState.jobFailed = "平台内容审核未通过";
timers.clear();
input("#coverPromptInput", "任务失败封面");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
await runNextTimer();
await flushMicrotasks();
assert.equal(elementFor("#toast").textContent, "平台内容审核未通过", "a fully failed job surfaces the backend failure message");
assertCoverResultsPersisted("a fully failed job");
assert.equal(elementFor("#coverGenerateButton").disabled, false, "a fully failed job releases the control");
coverGenerateState.jobFailed = null;
timers.clear();
sandbox.__coverTitleBridge.setCoverState({ prompt: "", ratio: "both", uploadedImages: [], results: [], pendingJobs: [], generatedReference: "", activeImageId: "" });
await uploadFiles(1, ["参考图 8.png"]);
await uploadFiles(1, ["参考图 9.png"]);
await uploadFiles(1, ["参考图 10.png"]);
click("#coverUploadRemove");
input(
  "#coverPromptInput",
  "把@参考图 8.png（第1张参考图）和@参考图 10.png（第3张参考图）的风格套用到@参考图 9.png（第2张参考图）",
);
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
const submittedPrompt = lastGenerateBody().prompt;
assert.equal(
  submittedPrompt,
  "把@参考图 8.png（第1张参考图）和第2张参考图的风格套用到第1张参考图",
  "the submitted prompt strips mention file names and keeps corrected positions only",
);
assert.equal(
  elementFor("#coverPromptInput").value,
  "把@参考图 8.png（第1张参考图）和@参考图 10.png（第2张参考图）的风格套用到@参考图 9.png（第1张参考图）",
  "the prompt editor still shows the mention file names with corrected positions",
);
await runNextTimer();
await flushMicrotasks();

timers.clear();
coverGenerateState.jobResults = null;
coverGenerateState.jobFailed = null;
chooseRatio("portrait", "生成3:4");
input("#coverPromptInput", "按钮状态");
click("#coverGenerateButton");
await Promise.resolve();
await flushMicrotasks();
assert.equal(elementFor("#coverGenerateButton").disabled, true, "the generate button disables while its selected aspect is generating");
chooseRatio("landscape", "生成4:3");
assert.equal(elementFor("#coverGenerateButton").disabled, false, "switching to an aspect that is not generating re-enables the button");
chooseRatio("portrait", "生成3:4");
assert.equal(elementFor("#coverGenerateButton").disabled, true, "switching back to the generating aspect disables the button again");
await runNextTimer();
await flushMicrotasks();
assert.equal(elementFor("#coverGenerateButton").disabled, false, "the button re-enables once its aspect finishes generating");

const coverPersistWrites = storageCalls.filter((call) => call.startsWith("set:coverScriptState.script-cover.v1:"));
assert.ok(coverPersistWrites.length > 0, "cover generation persists its completed results");
const persisted = JSON.parse(coverPersistWrites.at(-1).slice("set:coverScriptState.script-cover.v1:".length));
assert.equal(persisted.results.length, 2, "the persisted payload keeps both result slots");
assert.equal(persisted.ratio, "portrait", "the persisted payload keeps the selected ratio");
assert.ok(
  fetchCalls.some((call) => call.url === "/api/scripts/script-cover/cover-generate" && call.options.method === "POST"),
  "cover generation calls the backend generate endpoint",
);
console.log("frontend cover demo interactions: ok");
