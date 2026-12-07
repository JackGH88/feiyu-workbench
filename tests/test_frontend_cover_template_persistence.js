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
  focus() { this.focused = true; }
  closest(selector) {
    if (selector === "button[data-stage]" && this.dataset.stage) return this;
    if (selector === "[data-cover-template]" && this.dataset.coverTemplate) return this;
    if (selector === "[data-cover-template-edit]" && this.dataset.coverTemplateEdit) return this;
    if (selector === "[data-cover-template-delete]" && this.dataset.coverTemplateDelete) return this;
    if (selector === "[data-cover-template-remove]" && this.dataset.coverTemplateRemove) return this;
    if (selector === "[data-cover-mention-id]" && this.dataset.coverMentionId) return this;
    if (selector === "[data-cover-upload-thumb]" && this.dataset.coverUploadThumb) return this;
    if (selector === "[data-cover-ratio]" && this.dataset.coverRatio) return this;
    if (selector === "[data-cover-modal-close]" && this.dataset.coverModalClose) return this;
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
  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || new FakeElement(selector);
  }
}

const source = fs.readFileSync("static/app.js", "utf8");

async function createSession(stored, remoteTemplates) {
  const elements = new Map();
  const elementFor = (selector) => {
    if (!elements.has(selector)) elements.set(selector, new FakeElement(selector));
    return elements.get(selector);
  };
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
  let referenceUploadSequence = 0;
  const sandbox = {
    console,
    document,
    fetch(url, options = {}) {
      if (url === "/api/accounts" && !options.method) return Promise.resolve({ ok: true, json: async () => ({ items: [{ id: "acct-1", name: "我的账号", platform: "both" }] }) });
      if (url === "/api/accounts/acct-1/scripts" && !options.method) return Promise.resolve({ ok: true, json: async () => ({ items: [] }) });
      if (url === "/api/accounts/acct-1/cover-templates" && !options.method) return Promise.resolve({ ok: true, json: async () => ({ items: remoteTemplates.map((item) => ({ ...item })) }) });
      if (url === "/api/accounts/acct-1/cover-templates" && options.method === "POST") {
        const body = JSON.parse(options.body);
        const existing = body.legacyId && remoteTemplates.find((item) => item.legacyId === body.legacyId);
        if (existing) return Promise.resolve({ ok: true, json: async () => ({ ...existing }) });
        const created = { ...body, id: `template-${remoteTemplates.length + 1}` };
        remoteTemplates.push(created);
        return Promise.resolve({ ok: true, json: async () => ({ ...created }) });
      }
      const templateMatch = url.match(/^\/api\/accounts\/acct-1\/cover-templates\/(.+)$/);
      if (templateMatch && options.method === "PUT") {
        const index = remoteTemplates.findIndex((item) => item.id === templateMatch[1]);
        const updated = { ...remoteTemplates[index], ...JSON.parse(options.body) };
        remoteTemplates[index] = updated;
        return Promise.resolve({ ok: true, json: async () => ({ ...updated }) });
      }
      if (templateMatch && options.method === "DELETE") {
        remoteTemplates.splice(remoteTemplates.findIndex((item) => item.id === templateMatch[1]), 1);
        return Promise.resolve({ ok: true, status: 204, json: async () => null });
      }
      if (url === "/api/cover/references" && options.method === "POST") {
        const body = JSON.parse(options.body);
        const items = (body.images || []).map((image) => {
          referenceUploadSequence += 1;
          return { name: image.name, url: `/api/files/covers-refs/ref-${referenceUploadSequence}.png` };
        });
        return Promise.resolve({ ok: true, json: async () => ({ items }) });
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

  const timers = new Map();
  let nextTimer = 0;

  elementFor("#coverTemplateModal").hidden = true;
  elementFor("#coverTemplateNameModal").hidden = true;
  elementFor("#coverResultsRegion").hidden = true;
  elementFor("#coverMentionPopup").hidden = true;
  elementFor("#coverRatioMenu").hidden = true;
  elementFor("#coverUploadPreview").hidden = true;
  elementFor("#coverUploadRemove").hidden = true;
  vm.runInNewContext(source, sandbox, { filename: "static/app.js" });
  await new Promise((resolve) => setImmediate(resolve));

  return {
    elementFor,
    timers,
    click(selector, event = {}) {
      const handler = elementFor(selector).listeners.get("click")?.[0];
      assert.equal(typeof handler, "function", `production cover click handler must be registered: ${selector}`);
      return handler({ target: elementFor(selector), ...event });
    },
    coverChildren(selector) { return elementFor(selector).children; },
    flushMicrotasks() { return new Promise((resolve) => setImmediate(resolve)); },
  };
}

async function uploadCoverReference(session, name) {
  const input = session.elementFor("#coverFileInput");
  input.files = [{ name }];
  const handler = input.listeners.get("change")?.[0];
  assert.equal(typeof handler, "function", "production cover file input change handler must be registered");
  handler({ target: input });
  await session.flushMicrotasks();
}

async function saveTemplate(session, name, prompt) {
  session.elementFor("#coverPromptInput").value = prompt;
  await session.click("#coverSaveTemplateButton");
  session.elementFor("#coverTemplateNameInput").value = name;
  await session.click("#confirmCoverTemplateSaveButton");
}

// ---- session one: save a custom template into an empty library ----
const stored = new Map();
const remoteTemplates = [];
const sessionOne = await createSession(stored, remoteTemplates);

await sessionOne.click("#coverReferencePicker");
assert.equal(sessionOne.elementFor("#coverTemplateModal").hidden, false, "the template modal opens for template selection");
assert.equal(sessionOne.coverChildren("#coverTemplateGrid")[0].classList.contains("cover-template-empty-state"), true, "a first-time library shows an empty state instead of built-in presets");
await sessionOne.click("#coverTemplateCloseButton");
await uploadCoverReference(sessionOne, "夏日冰饮.png");
assert.equal(sessionOne.coverChildren("#coverUploadThumbs").length, 1, "the current cover reference is ready to be saved into a template");
await saveTemplate(sessionOne, "夏日冰饮", "人物手持冰饮，咖啡馆背景，暖色调特写。");
await sessionOne.click("#coverReferencePicker");
assert.equal(sessionOne.coverChildren("#coverTemplateGrid").length, 1, "saving a custom template replaces the empty state with one card");

assert.equal(remoteTemplates.length, 1, "saving persists the custom template to the shared account library");
assert.equal(remoteTemplates[0].label, "夏日冰饮", "the shared template keeps its label");
assert.equal(remoteTemplates[0].images.length, 1, "the shared template keeps its reference image");

// ---- session two: a page refresh must restore the template library ----
const sessionTwo = await createSession(new Map(), remoteTemplates);

await sessionTwo.click("#coverReferencePicker");
assert.equal(sessionTwo.coverChildren("#coverTemplateGrid").length, 1, "a refresh restores only the saved template card");
const restoredCards = sessionTwo.coverChildren("#coverTemplateGrid").map((wrap) => (
  [wrap, ...wrap.querySelectorAll("*")].find((element) => element.dataset.coverTemplate)
));
assert.ok(restoredCards.some((card) => card.dataset.coverTemplate === "template-1"), "a second browser restores the saved account template");

const customCard = restoredCards.find((card) => card.dataset.coverTemplate === "template-1");
const sessionTwoGridHandler = sessionTwo.elementFor("#coverTemplateGrid").listeners.get("click")?.[0];
sessionTwoGridHandler({ target: customCard });
assert.equal(sessionTwo.elementFor("#coverTemplateModal").hidden, true, "selecting the restored template closes the modal");
assert.equal(
  sessionTwo.elementFor("#coverPromptInput").value,
  "人物手持冰饮，咖啡馆背景，暖色调特写。",
  "a refresh restores the template prompt into the cover editor",
);
assert.equal(sessionTwo.coverChildren("#coverUploadThumbs").length, 1, "a refresh restores the template reference into the cover editor");
assert.equal(
  sessionTwo.elementFor("#coverUploadPreviewImage").src,
  "/api/files/covers-refs/ref-1.png",
  "the restored template reference loads its saved image",
);

// creating another template after refresh continues the id sequence without collision
await sessionTwo.click("#coverReferencePicker");
await sessionTwo.click("#coverTemplateCloseButton");
await uploadCoverReference(sessionTwo, "咖啡馆场景.png");
await saveTemplate(sessionTwo, "咖啡馆场景", "生活化场景中的人物与饮品，暖色调。");
await sessionTwo.click("#coverReferencePicker");
assert.equal(sessionTwo.coverChildren("#coverTemplateGrid").length, 2, "a new template after refresh joins the restored library");
const restoredTemplateIds = sessionTwo.coverChildren("#coverTemplateGrid")
  .map((wrap) => [wrap, ...wrap.querySelectorAll("*")].find((element) => element.dataset.coverTemplate))
  .filter((card) => card && /^template-\d+$/.test(card.dataset.coverTemplate))
  .map((card) => card.dataset.coverTemplate)
  .sort();
assert.deepEqual(restoredTemplateIds, ["template-1", "template-2"], "the shared library keeps stable server template ids");

assert.equal(remoteTemplates.length, 2, "the shared account library persists both templates");

// ---- legacy local templates migrate once, then are visible to another browser ----
const legacyStored = new Map([["coverTemplates.v1", JSON.stringify({
  customTemplates: [{
    id: "custom-legacy",
    label: "旧版模板",
    prompt: "从旧浏览器导入的模板。",
    accent: "#345678",
    images: [],
  }],
})]]);
const migratedRemoteTemplates = [];
const legacySession = await createSession(legacyStored, migratedRemoteTemplates);
await legacySession.click("#coverReferencePicker");
assert.equal(migratedRemoteTemplates.length, 1, "a legacy browser template is imported into the account library once");
const migratedBrowserSession = await createSession(new Map(), migratedRemoteTemplates);
await migratedBrowserSession.click("#coverReferencePicker");
assert.equal(migratedBrowserSession.coverChildren("#coverTemplateGrid").length, 1, "another browser sees the migrated account template");

console.log("frontend cover template persistence: ok");
