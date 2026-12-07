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

const timers = new Map();
let nextTimer = 0;
let coverStateReads = 0;
const resumedState = {
  prompt: "恢复中的封面提示词",
  ratio: "both",
  uploadedImages: [],
  results: [{ aspect: "3:4", imageUrl: "/api/files/covers/old-3x4.png", status: "success", message: "" }],
  pendingJobs: [{ aspect: "4:3", jobId: "job-resume-1" }],
  generatedReference: "",
  activeImageId: "",
};
const stored = new Map([
  [
    "coverScriptState.script-resume.v1",
    JSON.stringify(resumedState),
  ],
]);

const sandbox = {
  console,
  document,
  fetch(url, options = {}) {
    if (url === "/api/accounts" && !options.method) return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
    if (url === "/api/scripts/script-resume/cover-state" && !options.method) {
      coverStateReads += 1;
      const completed = coverStateReads > 1;
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({
          state: completed ? {
            ...resumedState,
            pendingJobs: [],
            results: [
              ...resumedState.results,
              { aspect: "4:3", imageUrl: "/api/files/covers/new-4x3.png", status: "success", message: "" },
            ],
          } : resumedState,
          generation: {
            jobId: "job-resume-1",
            status: completed ? "completed" : "running",
            aspects: [{
              aspect: "4:3",
              jobId: "job-resume-1",
              status: completed ? "success" : "submitted",
              imageTaskId: "image-service-resume-1",
              imageUrl: completed ? "/api/files/covers/new-4x3.png" : "",
              message: "",
            }],
          },
        }),
      });
    }
    if (url === "/api/scripts/script-resume/cover-state" && options.method === "PUT") {
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ state: JSON.parse(options.body).state }) });
    }
    throw new Error(`Unexpected fetch: ${options.method || "GET"} ${url}`);
  },
  localStorage: {
    getItem(key) { return stored.get(key) ?? null; },
    setItem(key, value) { stored.set(key, value); },
  },
  navigator: { clipboard: { readText: async () => "" } },
  setTimeout(callback) { const id = ++nextTimer; timers.set(id, callback); return id; },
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
elementFor("#coverResultsRegion").hidden = true;
elementFor("#coverMentionPopup").hidden = true;
elementFor("#coverRatioMenu").hidden = true;
elementFor("#coverUploadPreview").hidden = true;
elementFor("#coverUploadRemove").hidden = true;
vm.runInNewContext(`${source}\n;globalThis.__coverResumeBridge = { load(scriptId) { activeScriptId = scriptId; activeScript = { id: scriptId }; loadCoverStateForScript(); } };`, sandbox, { filename: "static/app.js" });
sandbox.__coverResumeBridge.load("script-resume");
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));
await new Promise((resolve) => setImmediate(resolve));

function resultCards() {
  return elementFor("#coverResultList").children.filter((element) => element.dataset.coverResult);
}
function findChild(card, tagName) {
  return [card, ...card.querySelectorAll("*")].find((element) => element.tagName === tagName);
}
function runNextTimer() {
  const [id, callback] = timers.entries().next().value;
  timers.delete(id);
  callback();
}

assert.equal(elementFor("#coverPromptInput").value, "恢复中的封面提示词", "a reload restores the prompt of the in-flight script state");
assert.equal(elementFor("#coverResultsRegion").hidden, false, "a reload keeps the results region visible while a job is in flight");
assert.equal(resultCards().length, 2, "a reload renders the completed slot and the in-flight slot");
assert.equal(findChild(resultCards()[0], "img").src, "/api/files/covers/old-3x4.png", "the completed 3:4 slot keeps its image while resuming");
assert.equal(resultCards()[1].classList.contains("is-generating"), true, "the in-flight 4:3 slot shows a generating state after reload");
assert.equal(elementFor("#coverGenerateButton").disabled, false, "a resumed 4:3 job leaves the idle 3:4 aspect available");
const currentWrite = [...stored.entries()].find(([key]) => key === "coverScriptState.script-resume.v1")?.[1];
assert.ok(JSON.parse(currentWrite).pendingJobs.length === 1, "the in-flight job stays persisted while running");

runNextTimer();
await new Promise((resolve) => setImmediate(resolve));

assert.equal(findChild(resultCards()[1], "img").src, "/api/files/covers/new-4x3.png", "the resumed job renders the new 4:3 image when it completes");
assert.equal(resultCards()[1].classList.contains("is-generating"), false, "the resumed slot leaves the generating state after completion");
assert.equal(elementFor("#coverGenerateButton").disabled, false, "a resumed job releases the generate control on completion");
const persisted = JSON.parse(stored.get("coverScriptState.script-resume.v1"));
assert.equal(persisted.pendingJobs.length, 0, "the completed job clears the persisted pending jobs");

console.log("frontend cover refresh resume: ok");
