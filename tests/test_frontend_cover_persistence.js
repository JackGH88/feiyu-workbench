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
    if (selector === "[data-cover-result]" && this.dataset.coverResult) return this;
    if (selector === "[data-cover-ratio]" && this.dataset.coverRatio) return this;
    return null;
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

const savedGeneration = {
  results: [
    { aspect: "3:4", imageUrl: "https://img.example/3x4.png", status: "success", message: "" },
    { aspect: "4:3", imageUrl: "https://img.example/4x3.png", status: "success", message: "" },
  ],
  generatedReference: "",
  prompt: "自然光下的人物特写，背景干净，居中构图。",
  ratio: "both",
  uploadedImages: [
    { id: "upload-1", name: "参考图 1.png", url: "/api/files/covers-refs/ref-1.png" },
    { id: "upload-2", name: "参考图 2.png", url: "/api/files/covers-refs/ref-2.png" },
  ],
  activeImageId: "upload-2",
};

const sandbox = {
  console,
  document,
  fetch(url, options = {}) {
    if (url === "/api/accounts" && !options.method) return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
    throw new Error(`Unexpected fetch: ${options.method || "GET"} ${url}`);
  },
  localStorage: {
    getItem(key) {
      if (key === "coverScriptState.__global__.v1") return JSON.stringify(savedGeneration);
      return null;
    },
    setItem() {},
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
elementFor("#coverMentionPopup").hidden = true;
elementFor("#coverRatioMenu").hidden = true;
elementFor("#coverUploadPreview").hidden = true;
elementFor("#coverUploadRemove").hidden = true;
vm.runInNewContext(source, sandbox, { filename: "static/app.js" });
await new Promise((resolve) => setImmediate(resolve));

function resultCards() {
  return elementFor("#coverResultList").children.filter((element) => element.dataset.coverResult);
}
function coverChildren(selector) { return elementFor(selector).children; }
function findChild(card, tagName) {
  return [card, ...card.querySelectorAll("*")].find((element) => element.tagName === tagName);
}

assert.equal(elementFor("#coverResultsRegion").hidden, false, "a reload restores the results region visibility");
assert.equal(resultCards().length, 2, "a reload restores both completed result cards");
assert.deepEqual(resultCards().map((card) => card.dataset.coverAspect), ["3:4", "4:3"], "a reload restores both generated aspects");
assert.ok(resultCards().every((card) => findChild(card, "img")), "a reload restores the generated images");
assert.equal(elementFor("#coverPromptInput").value, "自然光下的人物特写，背景干净，居中构图。", "a reload restores the last prompt");
assert.equal(elementFor("#coverRatioLabel").textContent, "同时生成", "a reload restores the selected ratio label without replacing the SVG trigger icon");
assert.equal(elementFor("#coverGenerateButton").textContent, "生成两张封面", "a reload restores the matching generate action label");
assert.equal(elementFor("#coverGenerateButton").disabled, false, "a reload leaves the generate control enabled");
assert.equal(coverChildren("#coverUploadThumbs").length, 2, "a reload restores the uploaded reference thumbnails");
assert.equal(elementFor("#coverUploadPreviewImage").hidden, false, "a reload restores the reference preview background");
assert.equal(elementFor("#coverUploadPreviewImage").src, "/api/files/covers-refs/ref-2.png", "a reload restores the active reference in the large preview");
assert.equal(coverChildren("#coverUploadThumbs")[1].classList.contains("is-active"), true, "a reload restores the active thumbnail highlight");

console.log("frontend cover persistence restore: ok");
