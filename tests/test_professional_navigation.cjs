/* 专业端导航的状态与焦点检查；只在内存加载模板，不启动服务、不请求真实数据。
 * jsdom 无法证明实际布局和原生键盘操作，需由主代理在内置浏览器分别复核。
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");
const web = path.join(__dirname, "..", "pathway_generator", "web");
const script = fs.readFileSync(path.join(web, "ui", "professional-navigation.js"), "utf8");
const templates = [
  { file: "index.html", current: "/clinician" },
  { file: "knowledge.html", current: "/knowledge" },
  { file: "case-flow.html", current: "/flow" },
  { file: "how-it-works.html", current: "/how" },
  { file: "user-guide.html", current: "/help" },
];
function runtime(file = "index.html", { mobile = true, run = true, media = true, legacy = false } = {}) {
  const dom = new JSDOM(fs.readFileSync(path.join(web, file), "utf8"), {
    url: "http://localhost/" + file, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { window } = dom, document = window.document, listeners = new Set(), errors = [];
  const query = { matches: mobile, media: "(max-width: 48rem)" };
  if (legacy) query.addListener = listener => listeners.add(listener);
  else query.addEventListener = (type, listener) => { assert.equal(type, "change"); listeners.add(listener); };
  if (media) window.matchMedia = value => { assert.equal(value, query.media); return query; };
  else window.matchMedia = undefined;
  window.addEventListener("error", event => errors.push(event.error || event.message));
  const $ = selector => document.querySelector(selector);
  function evaluate() { vm.runInContext(script, dom.getInternalVMContext(), { filename: "professional-navigation.js" }); }
  if (run) evaluate();
  return { window, document, $, query, errors, evaluate, listeners,
    toggle: $(".professional-menu-toggle"), navigation: $("#professional-navigation"),
    resize(value) { query.matches = value; for (const listener of listeners) listener({ matches: value }); },
    escape(target) { const event = new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }); target.dispatchEvent(event); return event; },
    close() { window.close(); },
  };
}

for (const { file, current } of templates) {
  test(`${file}: no-script navigation stays usable with the original destinations`, () => {
    const r = runtime(file, { run: false });
    try {
      assert.equal(r.toggle.hidden, true);
      assert.equal(r.toggle.tagName, "BUTTON");
      assert.equal(r.toggle.type, "button");
      assert.equal(r.toggle.textContent.trim(), "Menu");
      assert.equal(r.toggle.getAttribute("aria-controls"), r.navigation.id);
      assert.equal(r.navigation.hidden, false);
      assert.deepEqual([...r.navigation.querySelectorAll("a")].map(a => a.getAttribute("href")), ["/clinician", "/knowledge", "/flow", "/how", "/help"]);
      assert.equal(r.navigation.querySelector('[aria-current="page"]').getAttribute("href"), current);
      assert.equal(r.document.querySelectorAll('[src="/ui/professional-navigation.js"]').length, 1);
      assert.equal(r.document.querySelectorAll("#professional-navigation").length, 1);
    } finally { r.close(); }
  });

  test(`${file}: mobile Menu opens and Escape closes with focus returned`, () => {
    const r = runtime(file);
    try {
      assert.equal(r.toggle.hidden, false);
      assert.equal(r.navigation.hidden, true);
      assert.equal(r.toggle.getAttribute("aria-expanded"), "false");
      r.toggle.focus(); r.toggle.click();
      assert.equal(r.navigation.hidden, false);
      assert.equal(r.toggle.getAttribute("aria-expanded"), "true");
      const link = r.navigation.querySelector('[aria-current="page"]'); link.focus();
      assert.equal(r.escape(link).defaultPrevented, true);
      assert.equal(r.navigation.hidden, true);
      assert.equal(r.toggle.getAttribute("aria-expanded"), "false");
      assert.equal(r.document.activeElement, r.toggle);
      assert.deepEqual(r.errors, []);
    } finally { r.close(); }
  });
}

test("desktop links stay visible; crossing into mobile keeps the same focused link", () => {
  const r = runtime("knowledge.html", { mobile: false });
  try {
    assert.equal(r.navigation.hidden, false); assert.equal(r.toggle.hidden, true);
    const link = r.navigation.querySelector('a[href="/help"]'); link.focus();
    r.resize(true);
    assert.equal(r.document.activeElement, link);
    assert.equal(r.navigation.hidden, false); assert.equal(r.toggle.hidden, false);
    assert.equal(r.toggle.getAttribute("aria-expanded"), "true");
    r.resize(false);
    assert.equal(r.document.activeElement, link); assert.equal(r.navigation.hidden, false);
  } finally { r.close(); }
});

test("when Menu disappears at desktop width, focus returns to the current destination", () => {
  const r = runtime("user-guide.html");
  try {
    r.toggle.focus(); r.resize(false);
    assert.equal(r.toggle.hidden, true); assert.equal(r.navigation.hidden, false);
    assert.equal(r.document.activeElement, r.navigation.querySelector('[aria-current="page"]'));
    assert.equal(r.document.activeElement.getAttribute("href"), "/help");
  } finally { r.close(); }
});

test("resizing does not move focus from working content or reopen a collapsed mobile menu", () => {
  const r = runtime("index.html");
  try {
    const field = r.$("#case-select"); field.focus();
    r.resize(false); r.resize(true);
    assert.equal(r.document.activeElement, field);
    assert.equal(r.navigation.hidden, true);
    assert.equal(r.escape(field).defaultPrevented, false);
    assert.equal(r.document.activeElement, field);
  } finally { r.close(); }
});

test("background content updates preserve an expanded menu, exact nodes and navigation focus", () => {
  const r = runtime("index.html");
  try {
    r.toggle.click();
    const nav = r.navigation, link = nav.querySelector('a[href="/knowledge"]'); link.focus();
    r.$("#demo-run-status").textContent = "Record 3 of 12 published.";
    r.$("#page-meta").textContent = "Updated care records";
    assert.equal(r.navigation, nav);
    assert.equal(r.document.activeElement, link);
    assert.equal(r.navigation.hidden, false);
    assert.equal(r.toggle.getAttribute("aria-expanded"), "true");
    assert.equal(r.$("#demo-run-status").textContent, "Record 3 of 12 published.");
    assert.equal(r.$("#demo-run-summary").getAttribute("aria-live"), "polite");
    // 演示控制在主区，不再挤在侧栏里。
    assert.ok(!r.navigation.closest("aside").querySelector("#demo-controls"));
    assert.equal(r.$("#demo-controls").tagName, "DETAILS");
    assert.equal(r.$("#demo-controls").open, false);
    for (const id of ["case-select", "advance-button", "reset-button", "scenario-select", "scenario-button", "import-button"]) assert.ok(r.$("#" + id), id);
  } finally { r.close(); }
});

test("initialising twice does not reset expansion or install duplicate handlers", () => {
  const r = runtime();
  try {
    r.toggle.click(); r.evaluate();
    assert.equal(r.navigation.hidden, false); assert.equal(r.listeners.size, 1);
    r.toggle.click();
    assert.equal(r.navigation.hidden, true); assert.equal(r.toggle.getAttribute("aria-expanded"), "false");
  } finally { r.close(); }
});

test("missing media support keeps readable no-script navigation", () => {
  const r = runtime("knowledge.html", { media: false });
  try { assert.equal(r.navigation.hidden, false); assert.equal(r.toggle.hidden, true); assert.deepEqual(r.errors, []); }
  finally { r.close(); }
});

test("legacy media listeners retain the same focus protection", () => {
  const r = runtime("knowledge.html", { mobile: false, legacy: true });
  try {
    const link = r.navigation.querySelector('[aria-current="page"]'); link.focus(); r.resize(true);
    assert.equal(r.document.activeElement, link); assert.equal(r.navigation.hidden, false);
  } finally { r.close(); }
});

test("the professional navigation helper is absent from the patient template", () => {
  const html = fs.readFileSync(path.join(web, "patient.html"), "utf8");
  assert.doesNotMatch(html, /professional-navigation\.js|professional-menu-toggle|id="professional-navigation"/);
});
