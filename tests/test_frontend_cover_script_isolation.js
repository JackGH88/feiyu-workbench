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
    if (selector === ".script-editor-panel") {
      if (!this._closestPanel) this._closestPanel = new FakeElement("script-editor-panel");
      return this._closestPanel;
    }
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

const scriptAState = {
  prompt: "脚本A的封面提示词",
  ratio: "portrait",
  uploadedImages: [{ id: "upload-1", name: "A.png", url: "/api/files/covers-refs/a.png" }],
  results: [{ aspect: "3:4", imageUrl: "/api/files/covers/a-3x4.png", status: "success", message: "" }],
  pendingJobs: [{ aspect: "3:4", jobId: "job-A" }],
  generatedReference: "upload",
  activeImageId: "upload-1",
};
const scriptBState = {
  prompt: "脚本B的封面提示词",
  ratio: "landscape",
  uploadedImages: [],
  results: [{ aspect: "4:3", imageUrl: "/api/files/covers/b-4x3.png", status: "success", message: "" }],
  generatedReference: "",
  activeImageId: "",
};
const scriptCState = {
  prompt: "脚本C的封面提示词",
  ratio: "both",
  uploadedImages: [],
  results: [],
  generatedReference: "",
  activeImageId: "",
};
// The panel payload carries the same cover state the script synced to the server,
// so a switch can restore the in-flight job without a second cover-state request.
const scriptAGeneration = { status: "running", jobId: "job-A", aspects: [{ aspect: "3:4", jobId: "job-A", status: "pending" }] };
const scriptBGeneration = null;
const scriptCGeneration = null;
const globalState = {
  prompt: "全局封面提示词（不应显示）",
  ratio: "both",
  uploadedImages: [],
  results: [],
  generatedReference: "",
  activeImageId: "",
};

const stored = new Map([
  ["workspaceActiveSelection.v1", JSON.stringify({ accountId: "acc-1", scriptId: "script-A" })],
  ["coverScriptState.script-A.v1", JSON.stringify(scriptAState)],
  ["coverScriptState.script-B.v1", JSON.stringify(scriptBState)],
  ["coverScriptState.script-C.v1", JSON.stringify(scriptCState)],
  ["coverScriptState.__global__.v1", JSON.stringify(globalState)],
]);

const account = { id: "acc-1", name: "账号一", platform: "douyin" };
const scriptA = { id: "script-A", title: "脚本A", source: "blank", processingStatus: "ready", stage: "cover", accountId: "acc-1" };
const scriptB = { id: "script-B", title: "脚本B", source: "blank", processingStatus: "ready", stage: "edit", accountId: "acc-1" };
const scriptC = { id: "script-C", title: "脚本C", source: "blank", processingStatus: "ready", stage: "cover", accountId: "acc-2" };
let resolveSecondAccountScripts;
let resolveSlowAccountScripts;

const sandbox = {
  console,
  document,
  fetch(url, options = {}) {
    if (url === "/api/accounts" && !options.method) {
      return Promise.resolve({ ok: true, json: async () => ({ items: [account] }) });
    }
    if (url === "/api/accounts/acc-1/scripts" && !options.method) {
      return Promise.resolve({ ok: true, json: async () => ({ items: [scriptA, scriptB] }) });
    }
    if (url === "/api/accounts/acc-2/scripts" && !options.method) {
      return new Promise((resolve) => { resolveSecondAccountScripts = resolve; });
    }
    if (url === "/api/accounts/acc-empty/scripts" && !options.method) {
      return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
    }
    if (url === "/api/accounts/acc-failed/scripts" && !options.method) {
      return Promise.reject(new Error("账号脚本读取失败"));
    }
    if (url === "/api/accounts/acc-slow/scripts" && !options.method) {
      return new Promise((resolve) => { resolveSlowAccountScripts = resolve; });
    }
    if (url === "/api/scripts/script-A/panel-state" && !options.method) {
      return Promise.resolve({
        ok: true,
        json: async () => ({
          script: { ...scriptA, content: "脚本A内容" },
          task: null,
          coverState: { state: scriptAState, generation: scriptAGeneration },
          titleState: { state: null, source: null, sourceReady: true },
        }),
      });
    }
    if (url === "/api/scripts/script-B/panel-state" && !options.method) {
      return Promise.resolve({
        ok: true,
        json: async () => ({
          script: { ...scriptB, content: "脚本B内容" },
          task: null,
          coverState: { state: scriptBState, generation: scriptBGeneration },
          titleState: { state: null, source: null, sourceReady: true },
        }),
      });
    }
    if (url === "/api/scripts/script-C/panel-state" && !options.method) {
      return Promise.resolve({
        ok: true,
        json: async () => ({
          script: { ...scriptC, content: "脚本C内容" },
          task: null,
          coverState: { state: scriptCState, generation: scriptCGeneration },
          titleState: { state: null, source: null, sourceReady: true },
        }),
      });
    }
    throw new Error(`Unexpected fetch: ${options.method || "GET"} ${url}`);
  },
  localStorage: {
    getItem(key) { return stored.get(key) ?? null; },
    setItem(key, value) { stored.set(key, value); },
  },
  navigator: { clipboard: { readText: async () => "" } },
  setTimeout() { return 1; },
  clearTimeout() {},
  requestAnimationFrame(callback) { callback(); return 1; },
  cancelAnimationFrame() {},
};
sandbox.window = sandbox;
const windowEvents = new EventTarget();
sandbox.addEventListener = windowEvents.addEventListener.bind(windowEvents);
sandbox.removeEventListener = windowEvents.removeEventListener.bind(windowEvents);
sandbox.dispatchEvent = windowEvents.dispatchEvent.bind(windowEvents);

const source = fs.readFileSync("static/app.js", "utf8");
const sidebarEyebrow = new FakeElement("sidebar-eyebrow");
sidebarEyebrow.classList.add("sidebar-eyebrow");
elementFor("#scriptSidebar").append(sidebarEyebrow);
elementFor("#coverTemplateModal").hidden = true;
elementFor("#coverResultsRegion").hidden = true;
elementFor("#coverMentionPopup").hidden = true;
elementFor("#coverRatioMenu").hidden = true;
elementFor("#coverUploadPreview").hidden = true;
elementFor("#coverUploadRemove").hidden = true;
elementFor("#workspaceLoading").hidden = true;
vm.runInNewContext(`${source}\nglobalThis.__accountSwitch = selectAccount;`, sandbox, { filename: "static/app.js" });
await new Promise((resolve) => setImmediate(resolve));

function resultCards() {
  return elementFor("#coverResultList").children.filter((element) => element.dataset.coverResult);
}
function coverChildren(selector) { return elementFor(selector).children; }

assert.equal(elementFor("#coverPromptInput").value, "脚本A的封面提示词", "the active script loads its own cover prompt");
assert.equal(elementFor("#coverRatioLabel").textContent, "生成3:4", "the active script loads its own cover ratio without replacing the SVG trigger icon");
assert.equal(resultCards().length, 1, "the active script loads its own cover results");
assert.equal(resultCards()[0].dataset.coverAspect, "3:4", "the active script shows its own generated aspect");
assert.equal(coverChildren("#coverUploadThumbs").length, 1, "the active script loads its own uploaded reference");
assert.equal(elementFor("#coverUploadPreviewImage").src, "/api/files/covers-refs/a.png", "the active script shows its own reference preview");
assert.equal(elementFor("#coverPromptInput").value.includes("脚本B"), false, "another script's cover prompt is not shown");
assert.equal(resultCards().some((card) => card.dataset.coverAspect === "4:3"), false, "another script's cover results are not shown");
assert.equal(elementFor("#coverGenerateButton").disabled, true, "script A's generate button is disabled while its own 3:4 job is in flight");

const scriptButtons = elementFor("#historyList").children.filter((button) => button.className.includes("history-record"));
const scriptBButton = scriptButtons.find((button) => (
  button.children.some((child) => child.tagName === "strong" && child.textContent === "脚本B")
));
assert.ok(scriptBButton, "the script list renders a selectable entry for script B");
scriptBButton.dispatchEvent({ type: "click" });
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));

assert.equal(elementFor("#coverPromptInput").value, "脚本B的封面提示词", "switching to script B loads its own cover prompt");
assert.equal(elementFor("#coverGenerateButton").disabled, false, "script B's generate button is not affected by script A's in-flight job");
assert.equal(resultCards().length, 1, "script B shows its own cover results");
assert.equal(resultCards()[0].dataset.coverAspect, "4:3", "script B shows its own generated aspect");

const secondAccountSwitch = sandbox.__accountSwitch("acc-2");
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#workspaceLoading").hidden, false, "switching accounts presents a loading layer before the next script arrives");
assert.equal(elementFor("#workspaceContent").classList.contains("is-switching"), true, "switching accounts hides the current workspace behind the loading layer");
assert.equal(elementFor("#coverPromptInput").value.includes("全局封面提示词"), false, "switching accounts never renders the global cover cache");
resolveSecondAccountScripts({ ok: true, json: async () => ({ items: [scriptC] }) });
await secondAccountSwitch;
await new Promise((resolve) => setImmediate(resolve));
assert.equal(elementFor("#workspaceLoading").hidden, true, "the loading layer clears after the selected script is ready");
assert.equal(elementFor("#coverPromptInput").value, "脚本C的封面提示词", "the destination account renders only its selected script cover state");

await sandbox.__accountSwitch("acc-empty");
assert.equal(elementFor("#workspaceLoading").hidden, true, "an account with no scripts leaves the loading layer after showing the empty card");
assert.equal(elementFor("#workspaceEmpty").hidden, false, "an account with no scripts shows the 脚本 empty card");
assert.equal(elementFor("#downloadForm").hidden, true, "the creation panel only belongs to the 创作 entry");

await assert.rejects(sandbox.__accountSwitch("acc-failed"), /账号脚本读取失败/);
assert.equal(elementFor("#workspaceLoading").hidden, true, "a failed account switch clears the loading layer");
assert.equal(elementFor("#workspaceEmpty").hidden, false, "a failed account switch shows the empty card instead of stale workspace content");
assert.equal(elementFor("#downloadForm").hidden, true, "a failed account switch never reveals the creation panel");

const slowSwitch = sandbox.__accountSwitch("acc-slow");
await new Promise((resolve) => setImmediate(resolve));
const latestSwitch = sandbox.__accountSwitch("acc-empty");
await latestSwitch;
resolveSlowAccountScripts({ ok: true, json: async () => ({ items: [scriptC] }) });
await slowSwitch;
assert.equal(elementFor("#workspaceLoading").hidden, true, "a stale account request cannot restore its loading layer over the latest selection");
assert.equal(elementFor("#workspaceEmpty").hidden, false, "a stale account response cannot replace the latest empty-account card");

console.log("frontend cover per-script isolation: ok");
