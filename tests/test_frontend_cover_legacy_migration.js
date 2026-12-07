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
  closest() { return null; }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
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

const legacyState = {
  results: [
    { aspect: "3:4", imageUrl: "/api/files/covers/legacy-3x4.png", status: "success", message: "" },
    { aspect: "4:3", imageUrl: "/api/files/covers/legacy-4x3.png", status: "success", message: "" },
  ],
  generatedReference: "",
  prompt: "旧版生成的封面提示词",
  ratio: "both",
};
const stored = new Map([["coverGeneration.v1", JSON.stringify(legacyState)]]);
const storageWrites = [];

const sandbox = {
  console,
  document,
  fetch(url, options = {}) {
    if (url === "/api/accounts" && !options.method) return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
    throw new Error(`Unexpected fetch: ${options.method || "GET"} ${url}`);
  },
  localStorage: {
    getItem(key) { return stored.get(key) ?? null; },
    setItem(key, value) {
      storageWrites.push(`set:${key}:${value}`);
      stored.set(key, value);
    },
    removeItem(key) {
      storageWrites.push(`remove:${key}`);
      stored.delete(key);
    },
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
elementFor("#coverTemplateModal").hidden = true;
elementFor("#coverResultsRegion").hidden = true;
elementFor("#coverMentionPopup").hidden = true;
elementFor("#coverRatioMenu").hidden = true;
elementFor("#coverUploadPreview").hidden = true;
elementFor("#coverUploadRemove").hidden = true;
vm.runInNewContext(source, sandbox, { filename: "static/app.js" });
await new Promise((resolve) => setImmediate(resolve));

function resultCards() {
  return elementFor("#coverResultList").children.filter((element) => element.dataset.coverResult);
}

assert.equal(elementFor("#coverPromptInput").value, "旧版生成的封面提示词", "legacy cover state restores its prompt");
assert.equal(resultCards().length, 2, "legacy cover state restores its completed results");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "legacy cover state restores both aspects");
assert.equal(elementFor("#coverResultsRegion").hidden, false, "legacy cover state restores the results region");
assert.equal(elementFor("#coverRatioLabel").textContent, "同时生成", "legacy cover state restores the ratio label without replacing the SVG trigger icon");
const migrationWrite = storageWrites.find((call) => call.startsWith("set:coverScriptState.__global__.v1:"));
assert.ok(migrationWrite, "legacy cover state is migrated to the per-script storage key");
assert.equal(JSON.parse(migrationWrite.slice("set:coverScriptState.__global__.v1:".length)).results.length, 2, "the migrated state keeps the results");
assert.ok(storageWrites.includes("remove:coverGeneration.v1"), "legacy cover state is consumed after migration");
assert.equal(stored.has("coverGeneration.v1"), false, "the legacy storage key no longer exists after migration");

console.log("frontend cover legacy migration: ok");
