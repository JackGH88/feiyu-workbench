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
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  getAttribute(name) { return this.attributes.get(name) || null; }
  removeAttribute(name) { this.attributes.delete(name); }
  focus() { document.activeElement = this; }
  blur() { if (document.activeElement === this) document.activeElement = document.body; }
  pause() { this.paused = true; }
  play() { this.paused = false; return Promise.resolve(); }
  closest(selector) {
    if (selector === "button[data-stage]" && this.dataset.stage) return this;
    if (selector === "[data-cover-result]" && this.dataset.coverResult) return this;
    if (selector === "[data-cover-ratio]" && this.dataset.coverRatio) return this;
    return null;
  }
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }
  querySelectorAll(selector) {
    const descendants = this.children.flatMap((child) => [child, ...child.querySelectorAll("*")]);
    if (selector === "*") return descendants;
    if (selector.startsWith(".")) return descendants.filter((child) => child.classList.contains(selector.slice(1)));
    if (selector.startsWith("[data-")) {
      const key = selector.slice(6, -1).replace(/-([a-z])/g, (_match, char) => char.toUpperCase());
      return descendants.filter((child) => child.dataset[key] !== undefined);
    }
    return [];
  }
  getBoundingClientRect() { return { left: 0, width: 100, right: 100, top: 0, bottom: 20, height: 20 }; }
  setPointerCapture() {}
  releasePointerCapture() {}
}

const source = fs.readFileSync("static/app.js", "utf8");
const account = { id: "acct-1", name: "测试账号", platform: "both" };
const script = {
  id: "script-1",
  accountId: "acct-1",
  title: "封面脚本",
  source: "blank",
  content: "",
  stage: "cover",
  processingStatus: "ready",
  createdAt: "2026-08-09T00:00:00Z",
  updatedAt: "2026-08-09T00:00:00Z",
};

function boot({ serverState, localState, generation = null, deferredCoverResponses = [], cancelFails = false }) {
  const elements = new Map();
  const documentListeners = new Map();
  const fetchCalls = [];
  const coverStatePutCalls = [];
  const coverGenerateCalls = [];
  const coverCancelCalls = [];
  const pendingCoverResponses = [];
  const timers = new Map();
  const timerLog = [];
  let nextTimer = 0;
  let nextCoverJob = 0;

  function elementFor(selector) {
    if (!elements.has(selector)) elements.set(selector, new FakeElement(selector));
    return elements.get(selector);
  }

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

  const sandbox = {
    console,
    document,
    fetch(url, options = {}) {
      fetchCalls.push({ url, method: options.method || "GET", body: options.body });
      if (url === "/api/accounts" && !options.method) {
        return Promise.resolve({ ok: true, json: async () => ({ items: [account] }) });
      }
      if (url === "/api/accounts/acct-1/scripts" && !options.method) {
        return Promise.resolve({ ok: true, json: async () => ({ items: [script] }) });
      }
      if (url === "/api/scripts/script-1/panel-state" && !options.method) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            script,
            task: null,
            coverState: { state: serverState, generation },
            titleState: { state: null, source: null, sourceReady: true },
          }),
        });
      }
      // A switch carries its cover snapshot; explicit refreshes and the
      // in-flight-job poll still read the dedicated endpoint.
      if (url === "/api/scripts/script-1/cover-state" && !options.method) {
        return Promise.resolve({ ok: true, json: async () => ({ state: serverState, generation }) });
      }
      if (url === "/api/scripts/script-1/title-state" && !options.method) {
        return Promise.resolve({ ok: true, json: async () => ({ state: null, source: null }) });
      }
      if (url === "/api/scripts/script-1/cover-generate" && options.method === "POST") {
        const body = JSON.parse(options.body);
        const aspects = body.ratio === "portrait" ? ["3:4"] : body.ratio === "landscape" ? ["4:3"] : ["3:4", "4:3"];
        const jobId = `job-${++nextCoverJob}`;
        const started = {
          jobId,
          status: "running",
          aspects: aspects.map((aspect) => ({
            aspect,
            jobId,
            status: "submitted",
            imageTaskId: `image-service-${jobId}-${aspect}`,
            imageUrl: "",
            message: "",
          })),
        };
        const existing = Array.isArray(generation?.aspects) ? generation.aspects : [];
        generation = {
          jobId,
          status: "running",
          aspects: [
            ...existing.filter((item) => !aspects.includes(item.aspect)),
            ...started.aspects,
          ],
        };
        const response = { ok: true, status: 202, json: async () => ({ generation: started }) };
        const shouldDefer = deferredCoverResponses[coverGenerateCalls.length] === true;
        coverGenerateCalls.push(body);
        if (shouldDefer) {
          return new Promise((resolve) => pendingCoverResponses.push({ resolve, response }));
        }
        return Promise.resolve(response);
      }
      if (url === "/api/scripts/script-1/cover-generation" && options.method === "DELETE") {
        coverCancelCalls.push({ url, method: options.method });
        if (cancelFails) {
          return Promise.resolve({
            ok: false,
            status: 500,
            json: async () => ({ detail: { message: "取消服务暂不可用" } }),
          });
        }
        const cancelledAspects = (generation?.aspects || []).map((item) => (
          item.status === "pending" || item.status === "submitted"
            ? { ...item, status: "cancelled", message: "已取消，可重新生成" }
            : item
        ));
        generation = generation ? { ...generation, status: "cancelled", aspects: cancelledAspects } : null;
        serverState = {
          ...serverState,
          results: cancelledAspects
            .filter((item) => item.status === "cancelled")
            .map((item) => ({ aspect: item.aspect, imageUrl: "", status: "cancelled", message: "已取消，可重新生成" })),
        };
        return Promise.resolve({ ok: true, status: 200, json: async () => ({ state: serverState, generation }) });
      }
      if (url === "/api/scripts/script-1/cover-state" && options.method === "PUT") {
        const body = JSON.parse(options.body);
        coverStatePutCalls.push(body);
        serverState = body.state;
        return Promise.resolve({ ok: true, json: async () => ({ state: serverState }) });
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
      getItem(key) {
        if (key === "coverScriptState.script-1.v1") return localState;
        return null;
      },
      setItem() {},
    },
    navigator: { clipboard: { readText: async () => "" } },
    setTimeout(callback, delay) { const id = ++nextTimer; timerLog.push({ id, delay }); timers.set(id, callback); return id; },
    clearTimeout(id) { timers.delete(id); },
    requestAnimationFrame(callback) { callback(); return 1; },
    cancelAnimationFrame() {},
  };
  sandbox.window = sandbox;
  const windowEvents = new EventTarget();
  sandbox.addEventListener = windowEvents.addEventListener.bind(windowEvents);
  sandbox.removeEventListener = windowEvents.removeEventListener.bind(windowEvents);
  sandbox.dispatchEvent = windowEvents.dispatchEvent.bind(windowEvents);

  elementFor("#coverTemplateModal").hidden = true;
  elementFor("#coverMentionPopup").hidden = true;
  elementFor("#coverRatioMenu").hidden = true;
  elementFor("#coverUploadPreview").hidden = true;
  elementFor("#coverUploadRemove").hidden = true;
  const sidebarEyebrow = new FakeElement("span");
  sidebarEyebrow.className = "sidebar-eyebrow";
  elementFor("#scriptSidebar").append(sidebarEyebrow);
  const sourceTranscript = elementFor("#sourceTranscript");
  sourceTranscript.closest = () => new FakeElement(".script-editor-panel");

  vm.runInNewContext(`${source}\n;globalThis.__coverTestBridge = { generation: () => coverGeneration, fetchCoverState: fetchCoverStateFromServer };`, sandbox, { filename: "static/app.js" });

  return {
    elementFor,
    fetchCalls,
    coverStatePutCalls,
    coverGenerateCalls,
    coverCancelCalls,
    coverGeneration: () => sandbox.__coverTestBridge.generation(),
    fetchCoverState: () => sandbox.__coverTestBridge.fetchCoverState("script-1"),
    setServerState(nextState) { serverState = nextState; },
    setGeneration(next) { generation = next; },
    resolveCoverResponse(index, response = null) {
      const pending = pendingCoverResponses[index];
      if (pending) pending.resolve(response || pending.response);
    },
    timers,
    timerLog,
    flush: () => new Promise((resolve) => setImmediate(resolve)),
    runNextTimer() {
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      callback();
    },
    async runAllTimers() {
      while (timers.size) {
        this.runNextTimer();
        await this.flush();
      }
    },
    clearTimers() { timers.clear(); },
    resultCards() {
      return elementFor("#coverResultList").children.filter((child) => child.dataset.coverResult);
    },
    coverChildren(selector) { return elementFor(selector).children; },
    findChild(card, tagName) {
      return [card, ...card.querySelectorAll("*")].find((child) => child.tagName === tagName);
    },
  };
}

// ---- Scenario 1: server-side cover state restores generated results ----
{
  const app = boot({
    serverState: {
      prompt: "海边日落，人物剪影",
      ratio: "both",
      uploadedImages: [{ id: "upload-1", name: "参考图 1.png", url: "/api/files/covers-refs/ref-1.png" }],
      results: [
        { aspect: "3:4", imageUrl: "/api/files/covers/3x4.png", status: "success", message: "" },
        { aspect: "4:3", imageUrl: "/api/files/covers/4x3.png", status: "success", message: "" },
      ],
      pendingJobs: [],
      generatedReference: "",
      activeImageId: "upload-1",
    },
    localState: null,
  });
  await app.flush();
  await app.flush();
  assert.equal(app.elementFor("#coverResultsRegion").hidden, false, "server cover state reveals the results region");
  assert.equal(app.resultCards().length, 2, "server cover state restores both generated result cards");
  assert.ok(app.resultCards().every((card) => app.findChild(card, "img")), "server cover state restores the generated images");
  assert.equal(app.elementFor("#coverPromptInput").value, "海边日落，人物剪影", "server cover state restores the prompt");
  assert.equal(app.elementFor("#coverRatioLabel").textContent, "同时生成", "server cover state restores the ratio label without replacing the SVG trigger icon");
  assert.equal(app.coverChildren("#coverUploadThumbs").length, 1, "server cover state restores the uploaded reference");
  await app.runAllTimers();
  assert.equal(app.coverStatePutCalls.length, 0, "reading server cover state must not write the snapshot back to the server");

  app.setServerState({
    prompt: "海边日落，人物剪影",
    ratio: "both",
    uploadedImages: [{ id: "upload-1", name: "参考图 1.png", url: "/api/files/covers-refs/ref-1.png" }],
    results: [
      { aspect: "3:4", imageUrl: "/api/files/covers/3x4.png", status: "success", message: "" },
      { aspect: "4:3", imageUrl: "/api/files/covers/new-4x3.png", status: "success", message: "" },
    ],
    pendingJobs: [],
    generatedReference: "",
    activeImageId: "upload-1",
  });
  await app.fetchCoverState();
  await app.flush();
  assert.equal(
    app.findChild(app.resultCards().find((card) => card.dataset.coverAspect === "4:3"), "img").src,
    "/api/files/covers/new-4x3.png",
    "a refreshed 4:3 result replaces the previous card image",
  );
  await app.runAllTimers();
  assert.equal(app.coverStatePutCalls.length, 0, "refreshing a 4:3 result does not write a stale snapshot back");

  // ---- Scenario 2: local cover changes are pushed to the server (debounced) ----
  app.clearTimers();
  app.elementFor("#coverPromptInput").value = "更新后的提示词";
  const promptHandler = app.elementFor("#coverPromptInput").listeners.get("input")?.[0];
  assert.equal(typeof promptHandler, "function", "production cover prompt input handler must be registered");
  promptHandler({ target: app.elementFor("#coverPromptInput") });
  assert.equal(app.coverStatePutCalls.length, 0, "cover state sync waits for the debounce window");
  app.runNextTimer();
  await app.flush();
  assert.equal(app.coverStatePutCalls.length, 1, "a cover state change uploads after the debounce window");
  assert.equal(app.coverStatePutCalls[0].state.prompt, "更新后的提示词", "the uploaded state carries the latest prompt");
  assert.deepEqual(
    app.coverStatePutCalls[0].state.results.map((result) => result.aspect),
    ["3:4", "4:3"],
    "the uploaded state carries the generated results",
  );
}

// ---- Scenario 3: reads never upload cached content to an empty server ----
{
  const app = boot({
    serverState: {},
    localState: JSON.stringify({
      prompt: "本地缓存提示词",
      ratio: "landscape",
      uploadedImages: [],
      results: [{ aspect: "4:3", imageUrl: "/api/files/covers/local-4x3.png", status: "success", message: "" }],
      pendingJobs: [],
      generatedReference: "",
      activeImageId: "",
    }),
  });
  await app.flush();
  await app.flush();
  assert.equal(app.resultCards().length, 1, "the local cache restores results when the server has none");
  assert.equal(app.elementFor("#coverPromptInput").value, "本地缓存提示词", "the local cache restores the prompt");
  assert.equal(app.coverStatePutCalls.length, 0, "restoring cached results must not write to the server");

}

// ---- Scenario 4: each cover ratio is submitted and locked independently ----
{
  const app = boot({
    serverState: {
      prompt: "独立比例任务",
      ratio: "both",
      uploadedImages: [],
      results: [],
      pendingJobs: [],
      generatedReference: "",
      activeImageId: "",
    },
    localState: null,
  });
  await app.flush();
  await app.flush();

  const inputHandler = app.elementFor("#coverPromptInput").listeners.get("input")?.[0];
  const ratioHandler = app.elementFor("#coverRatioMenu").listeners.get("click")?.[0];
  const generateHandler = app.elementFor("#coverGenerateButton").listeners.get("click")?.[0];
  assert.equal(typeof inputHandler, "function", "production cover prompt input handler must be registered");
  assert.equal(typeof ratioHandler, "function", "production ratio option handler must be registered");
  assert.equal(typeof generateHandler, "function", "production cover generate handler must be registered");
  const chooseRatio = (ratio) => {
    const option = new FakeElement(`${ratio} ratio`);
    option.dataset.coverRatio = ratio;
    ratioHandler({ target: option });
  };

  app.elementFor("#coverPromptInput").value = "独立比例任务";
  inputHandler({ target: app.elementFor("#coverPromptInput") });
  chooseRatio("portrait");
  await generateHandler();
  await app.flush();
  assert.deepEqual(app.coverGenerateCalls.map((body) => body.ratio), ["portrait"], "3:4 starts its own request");
  assert.equal(app.elementFor("#coverGenerateButton").disabled, true, "the selected active aspect disables its own action");

  chooseRatio("both");
  assert.equal(app.elementFor("#coverGenerateButton").disabled, false, "both mode stays available while 4:3 is idle");
  await generateHandler();
  await app.flush();
  assert.deepEqual(
    app.coverGenerateCalls.map((body) => body.ratio),
    ["portrait", "landscape"],
    "both mode submits only its idle 4:3 aspect",
  );
  assert.ok(app.resultCards().every((card) => card.classList.contains("is-generating")), "both ratio cards display independent progress");

  chooseRatio("portrait");
  await generateHandler();
  await app.flush();
  assert.equal(app.coverGenerateCalls.length, 2, "a duplicate 3:4 request is not sent");
  assert.equal(app.elementFor("#toast").textContent, "该尺寸正在生成中，请稍候。", "duplicate aspect conflict is explained");
}

// ---- Scenario 5: a delayed failed response cannot erase a server-confirmed aspect ----
{
  const app = boot({
    serverState: {
      prompt: "乱序响应",
      ratio: "both",
      uploadedImages: [],
      results: [],
      pendingJobs: [],
      generatedReference: "",
      activeImageId: "",
    },
    localState: null,
    deferredCoverResponses: [true, false],
  });
  await app.flush();
  await app.flush();
  app.clearTimers();

  const inputHandler = app.elementFor("#coverPromptInput").listeners.get("input")?.[0];
  const ratioHandler = app.elementFor("#coverRatioMenu").listeners.get("click")?.[0];
  const generateHandler = app.elementFor("#coverGenerateButton").listeners.get("click")?.[0];
  const chooseRatio = (ratio) => {
    const option = new FakeElement(`${ratio} ratio`);
    option.dataset.coverRatio = ratio;
    ratioHandler({ target: option });
  };
  app.elementFor("#coverPromptInput").value = "乱序响应";
  inputHandler({ target: app.elementFor("#coverPromptInput") });
  app.clearTimers();

  chooseRatio("portrait");
  const delayedPortrait = generateHandler();
  await app.flush();
  chooseRatio("landscape");
  await generateHandler();
  await app.flush();
  assert.equal(app.coverGenerateCalls.length, 2, "the second aspect starts while the first response is pending");
  for (let attempt = 0; attempt < 3 && app.fetchCalls.filter((call) => call.url === "/api/scripts/script-1/cover-state" && call.method === "GET").length < 2; attempt += 1) {
    app.runNextTimer();
    await app.flush();
  }
  assert.equal(app.fetchCalls.filter((call) => call.url === "/api/scripts/script-1/cover-state" && call.method === "GET").length, 2, "the running second request polls the server state");
  assert.deepEqual(app.resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "the polling response confirms both jobs before the delayed response settles");
  assert.equal(app.coverGeneration().aspects.find((item) => item.aspect === "3:4").requestToken, undefined, "the polling response replaces the portrait placeholder with its server job");

  app.resolveCoverResponse(0, {
    ok: false,
    status: 500,
    json: async () => ({ detail: { code: "network_after_submit", message: "请求响应丢失" } }),
  });
  await delayedPortrait;
  await app.flush();

  assert.deepEqual(app.coverGenerateCalls.map((body) => body.ratio), ["portrait", "landscape"], "both independent requests reached the server");
  assert.deepEqual(app.resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "a stale response leaves both server-confirmed aspect slots intact");
  assert.ok(app.resultCards().every((card) => card.classList.contains("is-generating")), "both server-confirmed jobs remain generating after the stale failure");
}

// ---- Scenario 6: one result-header control cancels every unfinished aspect ----
{
  const app = boot({
    serverState: {
      prompt: "取消中的封面",
      ratio: "both",
      uploadedImages: [],
      results: [],
      pendingJobs: [],
      generatedReference: "",
      activeImageId: "",
    },
    localState: null,
    generation: {
      jobId: "job-both",
      status: "running",
      aspects: [
        { aspect: "3:4", jobId: "job-both", status: "submitted", imageTaskId: "image-service-3x4", imageUrl: "", message: "" },
        { aspect: "4:3", jobId: "job-both", status: "submitted", imageTaskId: "image-service-4x3", imageUrl: "", message: "" },
      ],
    },
  });
  await app.flush();
  await app.flush();

  assert.equal(app.elementFor("#coverCancelGenerateButton").listeners.get("click"), undefined);
  assert.equal(app.coverCancelCalls.length, 0);
  assert.ok(app.resultCards().every((card) => card.classList.contains("is-generating")));
  assert.equal(app.elementFor("#coverGenerateButton").disabled, true);
}
console.log("frontend cover server sync: ok");

// Polling and completion of the other ratio must not restart a live spinner.
{
  const generation = {jobId: "smooth", status: "running", aspects: ["3:4", "4:3"].map(aspect => ({aspect, jobId: "smooth", status: "submitted", imageTaskId: `task-${aspect}`}))};
  const state = {prompt: "封面", ratio: "both", results: [], uploadedImages: [], pendingJobs: []};
  const app = boot({serverState: state, localState: null, generation});
  await app.flush(); await app.flush();
  const cards = app.resultCards();
  const spinners = cards.map(card => card.querySelector(".cover-result-spinner"));
  for (let n = 0; n < 3; n++) {
    await app.fetchCoverState();
    app.resultCards().forEach((card, i) => {
      assert.equal(card, cards[i], "polling must preserve each generating card");
      assert.equal(card.querySelector(".cover-result-spinner"), spinners[i]);
    });
  }
  app.setGeneration({...generation, aspects: [{...generation.aspects[0], status: "success", imageUrl: "/portrait.png"}, generation.aspects[1]]});
  app.setServerState({...state, results: [{aspect: "3:4", status: "success", imageUrl: "/portrait.png"}]});
  await app.fetchCoverState();
  assert.ok(app.findChild(app.resultCards()[0], "img"));
  assert.equal(app.resultCards()[1], cards[1], "portrait completion must leave landscape attached");
  assert.equal(cards[1].querySelector(".cover-result-spinner"), spinners[1]);
}
