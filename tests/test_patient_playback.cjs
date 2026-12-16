/* 只读患者回放的实际前端行为检查。
 * 通过 NODE_PATH 使用系统临时目录中的 jsdom；不启动服务、模型或数据库。
 * 这些检查保护回放边界和切换行为，不能代替内置浏览器的逐步阅读与视觉验收。
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");

const web = path.join(__dirname, "..", "pathway_generator", "web");
const read = (name) => fs.readFileSync(path.join(web, name), "utf8");
const originalApp = read("app.js");
assert.match(originalApp, /\binitialize\(\);\s*$/);
const appSource = originalApp.replace(/\binitialize\(\);\s*$/, "");
const clone = (value) => JSON.parse(JSON.stringify(value));
const tick = () => new Promise((resolve) => setTimeout(resolve, 5));

// 模拟多个真实窗口共享的广播通道。旧的患者全局频道也能实际投递，
// 避免仅检查频道字符串而漏掉旧控制器覆盖独立回看的问题。
function broadcastBus() {
  const channels = new Set(), messages = [];
  const deliver = (name, data, sender = null) => {
    messages.push({ name, data: clone(data) });
    for (const channel of channels) {
      if (channel === sender || channel.name !== name) continue;
      setTimeout(() => {
        if (!channels.has(channel)) return;
        for (const listener of channel.listeners) listener({ data: clone(data) });
      }, 0);
    }
  };
  return {
    messages,
    send: (name, data) => deliver(name, data),
    install(window) {
      const owned = new Set();
      window.BroadcastChannel = class {
        constructor(name) { this.name = name; this.listeners = new Set(); channels.add(this); owned.add(this); }
        addEventListener(type, listener) { if (type === "message") this.listeners.add(listener); }
        postMessage(data) { deliver(this.name, data, this); }
        close() { channels.delete(this); owned.delete(this); }
      };
      return () => { for (const channel of owned) channels.delete(channel); };
    },
  };
}

function view(mode, step) {
  // 两个已发布版本的正文相同是合法情况，回放必须解释这一点，而不是伪造变化。
  const wordingStep = mode === "published" && step === 1 ? 0 : step;
  const text = `${mode} care instruction ${wordingStep}`;
  const key = `${mode}-source-${step}`;
  const activity = {
    id: "home-care", track_id: "general", activity_type: "care", title: text,
    status: "active", source_keys: [key],
    facts: [{ fact_id: `fact-${key}`, source_key: key, fact_type: "instruction", status: "active", text }],
    patient_display: { patient_title: text, patient_text: text, preparation: [], contact: {} },
  };
  return {
    patient_id: "review-patient", patient_name: "Review Patient", version: step + 1,
    status: "ready", as_of: "2026-02-04T12:00:00+02:00", review_pending: false,
    summary: { presentation_version: "playback-check", knowledge_snapshot_id: "empty" },
    tracks: [{ id: "general", title: "Current care", status: "active", activities: [activity] }],
    source_documents: { [key]: { source_revision: `revision-${step}`, content: `Original ${key}` } },
    source_state: { current_keys: [key] }, report_history: [],
    patient_summary: {
      overview: { kind: "care", headline: text, description: text, track_id: "general", actions: [] },
      home: { kind: "care", headline: text, description: text, track_id: "general" },
      today: [], arrangements: [], results: [], sections: {}, recent_completed: [],
    },
  };
}

function manifest(mode) {
  const total = mode === "source" ? 5 : 3;
  return {
    kind: mode, patient_id: "review-patient", playback_id: `${mode}-history`,
    total, label: `${mode} playback`,
    steps: Array.from({ length: total }, (_, step) => ({
      step, source_key: `${mode}-source-${step}`, record_title: `Source record ${step + 1}`,
      published_at: `2026-02-0${step + 1}T12:00:00+02:00`,
    })),
  };
}

async function runtime(route = "/patient/review-patient/playback?mode=published&step=0", options = {}) {
  const clinician = route === "/clinician" || route.startsWith("/clinician/");
  const dom = new JSDOM(read(clinician ? "index.html" : "patient.html"), {
    url: `${options.origin || "http://localhost"}${route}`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { window } = dom, context = dom.getInternalVMContext();
  const requests = [], errors = [], writes = [], sourceHolds = [], manifestHolds = [], stepHolds = [];
  const resizeObservers = [];
  if (options.observeResize) window.ResizeObserver = class {
    constructor(callback) { this.callback = callback; resizeObservers.push(this); }
    observe(target) { this.target = target; }
  };
  const failures = [...(options.failures || [])], responseChanges = [...(options.responseChanges || [])];
  const releaseBroadcast = options.bus?.install(window) || (() => {});
  if (options.noRandomUUID) Object.defineProperty(window.crypto, "randomUUID", { configurable: true, value: undefined });
  let holdNextSources = false, holdNextManifest = false, holdNextStep = false;
  window.setInterval = () => 1;
  window.clearInterval = () => {};
  window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  // jsdom 没有布局；innerText 仅用于本轮前后文字比较，以实际渲染的文本代替。
  Object.defineProperty(window.HTMLElement.prototype, "innerText", {
    configurable: true, get() { return this.textContent; }, set(value) { this.textContent = value; },
  });
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    const endpoint = String(url), parsed = new URL(endpoint, window.location.origin);
    requests.push(endpoint);
    if (options.method && options.method !== "GET") {
      writes.push(endpoint);
      throw new Error(`只读检查不允许写入：${endpoint}`);
    }
    const requestKind = parsed.pathname.endsWith("/playback") ? "manifest"
      : /\/playback\/\d+$/.test(parsed.pathname) ? "step"
      : parsed.pathname.endsWith("/published-sources") ? "sources" : "other";
    const requestMode = parsed.searchParams.get("mode") || "published";
    const requestStep = Number(parsed.pathname.split("/").at(-1));
    const matches = (rule) => rule.kind === requestKind && (!rule.mode || rule.mode === requestMode)
      && (rule.step === undefined || rule.step === requestStep);
    const failureIndex = failures.findIndex(matches);
    const failure = failureIndex < 0 ? null : failures.splice(failureIndex, 1)[0];
    let payload;
    if (parsed.pathname.endsWith("/playback")) {
      payload = manifest(parsed.searchParams.get("mode") || "published");
      if (holdNextManifest) {
        holdNextManifest = false;
        await new Promise((resolve) => manifestHolds.push(resolve));
      }
    }
    else if (/\/playback\/\d+$/.test(parsed.pathname)) {
      const mode = parsed.searchParams.get("mode") || "published";
      const step = Number(parsed.pathname.split("/").at(-1));
      payload = { kind: mode, patient_id: "review-patient", playback_id: `${mode}-history`, step,
        total: manifest(mode).total, step_meta: manifest(mode).steps[step], pathway: view(mode, step) };
      if (holdNextStep) {
        holdNextStep = false;
        await new Promise((resolve) => stepHolds.push(resolve));
      }
    } else if (parsed.pathname.endsWith("/published-sources")) {
      const captured = { sources: [] };
      if (holdNextSources) {
        holdNextSources = false;
        await new Promise((resolve) => sourceHolds.push(resolve));
      }
      payload = captured;
    } else if (parsed.pathname.endsWith("/contacts")) payload = { routes: [], requests: [], urgent_contacts: [] };
    else if (endpoint.includes("patient-explanations")) payload = { entries: [], sources: [], snapshotId: "empty" };
    else throw new Error(`未约定的模拟读取：${endpoint}`);
    if (failure) return { ok: false, status: failure.status || 503,
      json: async () => ({ detail: failure.message || "The selected step is temporarily unavailable." }) };
    const changeIndex = responseChanges.findIndex(matches);
    if (changeIndex >= 0) {
      const change = responseChanges.splice(changeIndex, 1)[0];
      payload = change.transform ? change.transform(clone(payload)) : { ...payload, ...change.patch };
    }
    return { ok: true, status: 200, json: async () => clone(payload) };
  };
  vm.runInContext(read("ui/format.js"), context, { filename: "ui/format.js" });
  vm.runInContext(read("ui/clinician-review.js"), context, { filename: "ui/clinician-review.js" });
  vm.runInContext(read("patient-ui.js"), context, { filename: "patient-ui.js" });
  vm.runInContext(appSource, context, { filename: "app.js" });
  const run = (code) => vm.runInContext(code, context);
  if (route.includes("/playback")) await run("initializePlayback()");
  else {
    window.__initial = view("published", 0);
    run('state.patientId="review-patient"; state.selectedCase={id:"review",patient_id:"review-patient",name:"Review Patient"}; state.view=__initial; renderPathway();');
  }
  await tick();
  return {
    window, document: window.document, run, requests, writes,
    failNext: (kind, details = {}) => failures.push({ kind, ...details }),
    alterNext: (kind, patch, details = {}) => responseChanges.push({ kind, patch, ...details }),
    resizeObservers,
    state: () => clone(run("({kind:state.playbackKind,step:state.playbackStep,page:state.patientPage,counts:state.playbackCounts,transitioning:state.playbackTransitioning,sources:state.sources})")),
    holdSources: () => { holdNextSources = true; },
    releaseSources: () => { assert.ok(sourceHolds.length, "应已有等待中的来源读取"); sourceHolds.shift()(); },
    holdManifest: () => { holdNextManifest = true; },
    releaseManifest: () => { assert.ok(manifestHolds.length, "应已有等待中的回放目录读取"); manifestHolds.shift()(); },
    holdStep: () => { holdNextStep = true; },
    releaseStep: () => { assert.ok(stepHolds.length, "应已有等待中的回放步骤读取"); stepHolds.shift()(); },
    waitFor: async (predicate, message) => {
      for (let index = 0; index < 100; index++) {
        if (predicate()) { assert.deepEqual(errors, [], "页面不能抛出错误"); return; }
        await tick();
      }
      assert.fail(message || "回放操作未完成");
    },
    close: () => { releaseBroadcast(); window.close(); },
  };
}

function button(r, text) {
  return [...r.document.querySelectorAll("button")].find((node) => node.textContent.trim() === text);
}

function assertReportsPage(r) {
  assert.equal(r.document.getElementById("page-title").textContent, "Test reports");
  assert.ok(r.document.querySelector(".patient-page-reports"));
  // 2026-12-03 起报告列表属于 Pathway 栏目。
  const activeLink = r.document.querySelector('.patient-page-nav a[aria-current="location"]');
  assert.equal(activeLink?.dataset.patientPage, "history");
  assert.equal(activeLink?.textContent.trim(), "Pathway");
}

// jsdom不执行CSS布局。这里只提供已测得的几何输入及正常的滚动坐标，
// 位置判断仍通过真实DOM前后顺序、焦点、状态和事件来验证。
function toolGeometry(r, { height = 180, viewport = 667, scroll = 0 } = {}) {
  const shell = r.document.getElementById("playback-review-shell"), page = r.document.querySelector(".app-shell");
  const scrollCalls = [], revealCalls = [];
  let measuredHeight = height, viewportHeight = viewport, scrollPosition = scroll;
  Object.defineProperty(r.window, "innerHeight", { configurable: true, get: () => viewportHeight });
  Object.defineProperty(r.window, "scrollY", { configurable: true, get: () => scrollPosition });
  const pageTop = () => 100 + (shell.nextElementSibling === page && !shell.hidden ? measuredHeight + 16 : 0) - scrollPosition;
  shell.getBoundingClientRect = () => ({ top: 0, bottom: measuredHeight, left: 0, right: 374, width: 374, height: measuredHeight });
  page.getBoundingClientRect = () => ({ top: pageTop(), bottom: pageTop() + 1800, left: 0, right: 390, width: 390, height: 1800 });
  shell.scrollIntoView = (options) => revealCalls.push(options);
  r.window.scrollBy = (x, y) => { scrollCalls.push([x, y]); scrollPosition += y; };
  return { shell, page, scrollCalls, revealCalls, pageTop,
    setHeight(value) { measuredHeight = value; }, setViewport(value) { viewportHeight = value; } };
}

test("普通患者正文没有回放工具，回放外壳在正文外，医患两端均无自动播放", async (t) => {
  const ordinary = await runtime("/patient/review-patient"); t.after(ordinary.close);
  assert.equal(ordinary.document.getElementById("playback-review-shell").hidden, true);
  assert.equal(ordinary.document.querySelectorAll(".patient-playback-controls").length, 0);
  const playback = await runtime(); t.after(playback.close);
  const shell = playback.document.getElementById("playback-review-shell");
  const content = playback.document.getElementById("pathway-content");
  assert.equal(shell.hidden, false);
  assert.equal(content.contains(shell), false);
  assert.equal(content.querySelectorAll(".patient-playback-controls").length, 0);
  assert.equal(shell.querySelectorAll(".patient-playback-controls").length, 1);
  assert.equal(button(playback, "Play"), undefined);
  const clinician = await runtime("/clinician/playback/review-patient?mode=published"); t.after(clinician.close);
  assert.equal([...clinician.document.querySelectorAll("button")].some((node) => /^Play(?: records| versions)?$/.test(node.textContent.trim())), false);
  assert.doesNotMatch(originalApp, /function\s+togglePlayback|playbackPlaying|playbackTimer/);
  assert.deepEqual(playback.writes, []);
  assert.deepEqual(clinician.writes, []);
});

test("完整过程和发布存档都不把没有保存的通知说成加载失败", async (t) => {
  for (const mode of ["source", "published"]) {
    const r = await runtime(`/patient/review-patient/playback?mode=${mode}&step=1&section=updates`);
    t.after(r.close);
    const inbox = r.document.querySelector(".patient-updates-page");
    assert.match(inbox.textContent, /Updates are not part of this view/);
    assert.doesNotMatch(inbox.textContent, /could not be checked|No new information|Try loading/);
    assert.equal(r.document.querySelector('.patient-updates-link').getAttribute("aria-label"), "Updates");
    const history = inbox.querySelector('a[data-patient-page="history"]');
    assert.equal(new URL(history.href).searchParams.get("step"), "1");
    history.click();
    assert.equal(r.state().page, "history");
    assert.equal(r.state().step, 1);
    assert.equal(r.requests.some((request) => request.includes("/notifications")), false);
    assert.deepEqual(r.writes, []);
  }
});

test("没有指定模式时默认打开完整患者过程，已发布存档仍可显式打开", async (t) => {
  const journey = await runtime("/patient/review-patient/playback?step=0"); t.after(journey.close);
  assert.equal(journey.state().kind, "source");
  assert.equal(journey.state().step, 0);
  assert.equal(journey.document.querySelector(".playback-review-label").textContent, "Journey review");
  assert.match(journey.document.querySelector(".playback-review-change").textContent, /Next.*Choose a step/i);
  const controls = journey.document.querySelector(".patient-playback-controls");
  const jump = controls.querySelector('[aria-label="Choose a step"]');
  assert.ok(jump, "无需先打开帮助就能直接选步");
  assert.equal(jump.disabled, false);
  assert.match(jump.selectedOptions[0].textContent, /^Step 1 of 5 · Source record 1$/);
  assert.deepEqual([...controls.children].map((control) => control.tagName), ["BUTTON", "SELECT", "BUTTON"]);
  assert.deepEqual([...controls.querySelectorAll("button")].map((control) => control.textContent), ["Previous", "Next"]);
  assert.equal(journey.document.getElementById("playback-review-help").hidden, true);
  assert.equal(button(journey, "Options"), undefined);
  const published = await runtime("/patient/review-patient/playback?mode=published&step=0"); t.after(published.close);
  assert.equal(published.state().kind, "published");
  assert.equal(published.document.querySelector(".playback-review-label").textContent, "Published page archive");
  assert.match(published.document.querySelector(".playback-review-change").textContent, /Saved pages only/i);
  const saved = published.document.querySelector('[aria-label="Choose a saved page"]');
  assert.match(saved.selectedOptions[0].textContent, /^Page 1 of 3 · Published /);
  assert.ok([...saved.options].every((option) => /^Page \d+ of 3 ·/.test(option.textContent)), "存档是保存的页面，不冒称就医步骤");
  assert.equal(published.document.querySelector('[aria-label="Choose a step"]'), null);
});

test("简短教学按需展开，存档入口只在帮助内，切换后默认收起", async (t) => {
  const r = await runtime("/patient/review-patient/playback?step=0"); t.after(r.close);
  const help = () => r.document.getElementById("playback-review-help");
  const archive = () => r.document.querySelector(".playback-archive-link");
  assert.equal(help().hidden, true);
  assert.equal(help().contains(archive()), true);
  assert.equal(r.document.querySelectorAll(".playback-archive-link").length, 1);
  button(r, "How to use").click();
  assert.equal(help().hidden, false);
  assert.equal(button(r, "How to use").getAttribute("aria-expanded"), "true");
  const paragraphs = [...help().querySelectorAll("p")].filter((p) => !p.querySelector("a")).map((p) => p.textContent);
  assert.equal(paragraphs.length, 2);
  assert.match(paragraphs[0], /Previous.*Next.*Choose a step.*patient pages/i);
  assert.match(paragraphs[1], /approved records.*does not generate or publish/i);
  assert.ok(paragraphs.join(" ").length < 350, "帮助应短而直接");
  assert.equal(new URL(help().querySelector('a[href*="/help"]').href).hash, "#review");
  assert.equal(archive().textContent, "View published page archive (3)");
  archive().click();
  await r.waitFor(() => r.state().kind === "published" && !r.state().transitioning);
  assert.equal(help().hidden, true);
  assert.equal(button(r, "How to use").getAttribute("aria-expanded"), "false");
  button(r, "How to use").click();
  assert.equal(archive().textContent, "Back to full journey (5 steps)");
  archive().click();
  await r.waitFor(() => r.state().kind === "source" && !r.state().transitioning);
  assert.equal(help().hidden, true);
  assert.deepEqual(r.writes, [], "回看和切换存档不得生成或发布内容");
});

test("连续切步和切换模式后仍保留两类回放数量", async (t) => {
  const r = await runtime(); t.after(r.close);
  assert.deepEqual(r.state().counts, { patient_id: "review-patient", published: 3, source: 5 });
  await r.run("setPlaybackStep(1)");
  assert.deepEqual(r.state().counts, { patient_id: "review-patient", published: 3, source: 5 });
  assert.match(r.document.querySelector(".playback-review-change").textContent, /No visible change|This page changed/i);
  await r.run('setPlaybackKind("source")');
  await r.run("setPlaybackStep(2)");
  assert.equal(r.state().counts.published, 3);
  assert.equal(r.state().counts.source, 5);
  assert.equal(r.document.querySelector(".playback-archive-link").textContent, "View published page archive (3)");
  await r.run('setPlaybackKind("published")');
  assert.equal(r.document.querySelector(".playback-archive-link").textContent, "Back to full journey (5 steps)");
});

test("中央选步直接跳转，患者各页面链接保持同一步和模式", async (t) => {
  const r = await runtime("/patient/review-patient/playback?step=0"); t.after(r.close);
  const jump = r.document.querySelector('[aria-label="Choose a step"]');
  jump.value = "3";
  jump.dispatchEvent(new r.window.Event("change", { bubbles: true }));
  await r.waitFor(() => r.state().step === 3 && !r.state().transitioning);
  assert.equal(new URL(r.window.location.href).searchParams.get("step"), "3");
  assert.match(r.document.querySelector(".patient-page-content").textContent, /source care instruction 3/);
  const requestCount = r.requests.length;
  r.document.querySelector('.patient-page-nav a[data-patient-page="my-profile"]').click();
  assert.equal(r.state().page, "my-profile");
  assert.equal(r.state().step, 3);
  assert.equal(r.requests.length, requestCount, "打开档案目录要复用当前回看步骤");
  const primaryLinks = [...r.document.querySelectorAll(".patient-page-nav a, .patient-updates-link")];
  const profileLinks = [...r.document.querySelectorAll(".patient-profile-hub a")];
  assert.deepEqual([...r.document.querySelectorAll(".patient-page-nav a")].map((link) => link.dataset.patientPage), ["home", "history", "care", "contact", "my-profile"]);
  assert.ok(r.document.querySelector(".patient-updates-link"), "页头 Updates 入口也保持同一步");
  assert.deepEqual(profileLinks.map((link) => link.dataset.patientPage), ["history", "appointments", "reports", "profile", "language", "contact"]);
  for (const link of [...primaryLinks, ...profileLinks]) {
    const target = new URL(link.href);
    assert.equal(target.pathname, "/patient/review-patient/playback");
    assert.equal(target.searchParams.get("step"), "3");
    assert.equal(target.searchParams.get("mode"), "source");
    assert.equal(target.searchParams.get("playback_id"), "source-history");
    assert.equal(target.searchParams.get("section"), link.dataset.patientPage === "home" ? null : link.dataset.patientPage);
  }
});

test("医护首页回看入口直接打开患者完整过程", async (t) => {
  const r = await runtime("/clinician"); t.after(r.close);
  r.run("updateWorkflowSwitcher()");
  const replay = new URL(r.document.getElementById("open-replay-button").href);
  assert.equal(replay.pathname, "/patient/review-patient/playback");
  assert.equal(replay.searchParams.get("step"), "0");
  assert.notEqual(replay.searchParams.get("mode"), "published");
  assert.match(r.document.getElementById("replay-status").textContent, /read-only.*approved records/i);
});

test("上下一步真实推进 URL，正文相同时明确说明无可见变化", async (t) => {
  const r = await runtime(); t.after(r.close);
  button(r, "Next").click();
  await r.waitFor(() => r.state().step === 1 && !r.state().transitioning);
  assert.equal(new URL(r.window.location.href).searchParams.get("step"), "1");
  assert.match(r.document.querySelector(".playback-review-change").textContent, /no visible change.*saved page 1/i);
  // 当前页没变时要说明：是其它页面变了，还是这份记录只重复了已显示的信息。
  assert.match(r.document.querySelector(".playback-review-change").textContent, /repeats information|other pages changed/i);
  button(r, "Next").click();
  await r.waitFor(() => r.state().step === 2 && !r.state().transitioning);
  assert.match(r.document.querySelector(".playback-review-change").textContent, /changed.*saved page 2/i);
  assert.match(r.document.querySelector(".patient-page-content").textContent, /published care instruction 2/);
  assert.equal(button(r, "Next").disabled, true);
  button(r, "Previous").click();
  await r.waitFor(() => r.state().step === 1 && !r.state().transitioning);
  assert.equal(new URL(r.window.location.href).searchParams.get("step"), "1");
});

test("浏览器前进后退跨模式时恢复 URL 中的模式、分区与步骤", async (t) => {
  const r = await runtime(); t.after(r.close);
  await r.run("setPlaybackStep(1)");
  await r.run('setPlaybackKind("source")');
  r.document.querySelector('.patient-page-nav a[data-patient-page="my-profile"]').click();
  r.document.querySelector('.patient-profile-hub a[data-patient-page="reports"]').click();
  assertReportsPage(r);
  await r.run("setPlaybackStep(2)");
  r.window.history.back();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "reports" && !r.state().transitioning, "后退应回到来源第 1 步的报告页");
  r.window.history.back();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "my-profile" && !r.state().transitioning, "再次后退应回到本步档案目录");
  r.window.history.back();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "home" && !r.state().transitioning, "继续后退应回到完整过程首页");
  r.window.history.back();
  await r.waitFor(() => r.state().kind === "published" && r.state().step === 1 && r.state().page === "home" && !r.state().transitioning, "跨模式后退应回到已发布第 2 步首页");
  assert.equal(new URL(r.window.location.href).searchParams.get("mode"), "published");
  r.window.history.forward();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "home" && !r.state().transitioning, "前进应恢复完整过程首页");
  r.window.history.forward();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "my-profile" && !r.state().transitioning, "再次前进应恢复本步档案目录");
  r.window.history.forward();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "reports" && !r.state().transitioning, "继续前进应恢复本步报告页");
  r.window.history.forward();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 2 && r.state().page === "reports" && !r.state().transitioning, "再次前进应恢复来源第 3 步");
});

test("历史地址没有模式时恢复默认完整过程及指定页面和步骤", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.window.history.replaceState(null, "", "/patient/review-patient/playback?step=2&section=reports");
  r.window.dispatchEvent(new r.window.PopStateEvent("popstate"));
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 2 && r.state().page === "reports" && !r.state().transitioning);
  assert.equal(new URL(r.window.location.href).searchParams.get("mode"), "source");
  assertReportsPage(r);
  assert.match(r.document.querySelector('[aria-label="Choose a step"]').selectedOptions[0].textContent, /^Step 3 of 5 ·/);
  assert.deepEqual(r.writes, []);
});

test("来源读取延迟时保持切换锁，快速 Next 不跨过尚未加载的步骤", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.holdSources();
  const pending = r.run("setPlaybackStep(1)");
  await r.waitFor(() => r.requests.filter((url) => url.endsWith("/published-sources")).length === 2);
  assert.equal(r.state().transitioning, true);
  assert.equal(button(r, "Next").disabled, true);
  await r.run("setPlaybackStep(2)");
  assert.equal(r.requests.filter((url) => /\/playback\/2\?/.test(url)).length, 0);
  r.releaseSources();
  await pending;
  assert.equal(r.state().step, 1);
  assert.equal(r.state().transitioning, false);
  assert.equal(new URL(r.window.location.href).searchParams.get("step"), "1");
});

test("慢切换模式时旧来源不被临时标成存档页，新目录和正文一起切换", async (t) => {
  const r = await runtime("/patient/review-patient/playback?step=3"); t.after(r.close);
  r.holdManifest();
  r.holdStep();
  const pending = r.run('setPlaybackKind("published")');
  await r.waitFor(() => r.requests.filter((url) => /\/playback\?mode=published$/.test(url)).length === 2);
  const assertOldJourney = () => {
    assert.equal(r.document.querySelector(".playback-review-label").textContent, "Journey review");
    const jump = r.document.querySelector('[aria-label="Choose a step"]');
    assert.ok(jump, "当前仍显示来源过程，不能先变成保存页面");
    assert.equal(jump.options.length, 5);
    assert.equal(jump.disabled, true);
    assert.match(jump.selectedOptions[0]?.textContent || "", /^Step 4 of 5 · Source record 4$/);
    assert.match(r.document.querySelector(".patient-page-content").textContent, /source care instruction 3/);
    assert.equal(button(r, "Next").disabled, true);
    assert.equal(button(r, "Previous").disabled, true);
    for (const link of r.document.querySelectorAll('nav a[href*="/playback?"]')) {
      const target = new URL(link.href);
      assert.equal(target.searchParams.get("mode"), "source", "等待时跨页链接仍指向当前来源步骤");
      assert.equal(target.searchParams.get("playback_id"), "source-history", "模式和回放身份必须属于同一已加载内容");
      assert.equal(target.searchParams.get("step"), "3");
    }
  };
  assertOldJourney();
  r.releaseManifest();
  await r.waitFor(() => r.requests.some((url) => /\/playback\/0\?mode=published&/.test(url)));
  // 网络停在新目录与新正文之间，展开帮助会重新渲染工具；仍必须维持已加载的那一步。
  button(r, "How to use").click();
  assertOldJourney();
  r.releaseStep();
  await pending;
  assert.equal(r.state().transitioning, false);
  assert.equal(r.document.querySelector(".playback-review-label").textContent, "Published page archive");
  assert.match(r.document.querySelector('[aria-label="Choose a saved page"]').selectedOptions[0].textContent, /^Page 1 of 3 · Published /);
  assert.match(r.document.querySelector(".patient-page-content").textContent, /published care instruction 0/);
  for (const link of r.document.querySelectorAll('nav a[href*="/playback?"]')) {
    const target = new URL(link.href);
    assert.equal(target.searchParams.get("mode"), "published");
    assert.equal(target.searchParams.get("playback_id"), "published-history");
    assert.equal(target.searchParams.get("step"), "0");
  }
  assert.deepEqual(r.writes, []);
});

test("历史导航取代慢请求后，旧来源请求不能覆盖新步骤", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.holdSources();
  const stale = r.run("setPlaybackStep(1)");
  await r.waitFor(() => r.requests.filter((url) => url.endsWith("/published-sources")).length === 2);
  // popstate 可在任何网络等待期间发生，必须让新的历史位置取代旧读取。
  r.window.history.replaceState(null, "", "/patient/review-patient/playback?mode=source&step=3&section=reports");
  r.window.dispatchEvent(new r.window.PopStateEvent("popstate"));
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 3 && !r.state().transitioning);
  const before = r.state();
  r.releaseSources();
  await stale;
  assert.deepEqual(r.state(), before, "过期请求不能回写来源、步骤、模式或切换状态");
  assert.equal(new URL(r.window.location.href).searchParams.get("mode"), "source");
  assert.equal(new URL(r.window.location.href).searchParams.get("step"), "3");
  assert.equal(new URL(r.window.location.href).searchParams.get("section"), "reports");
  assertReportsPage(r);
  assert.deepEqual(r.writes, []);
});

test("旧配对页面会同步到医护当前版本，版本与步号对齐后才显示已连接", async (t) => {
  const bus = broadcastBus();
  const controller = await runtime("/clinician/playback/review-patient?mode=source&step=2", { bus }); t.after(controller.close);
  const patientUrl = new URL([...controller.document.querySelectorAll("a")].find((link) => link.textContent === "Open patient view").href);
  const session = patientUrl.searchParams.get("review_session");
  assert.ok(session);

  const paired = await runtime(patientUrl.pathname + patientUrl.search, { bus }); t.after(paired.close);
  await controller.waitFor(() => controller.run("state.playbackPeerConnected")
    && paired.state().kind === controller.state().kind && paired.state().step === controller.state().step);
  await controller.run("setPlaybackKind('published')");
  await controller.waitFor(() => controller.state().kind === "published" && !controller.state().transitioning);
  await controller.waitFor(() => paired.state().kind === "published" && paired.state().step === controller.state().step
    && controller.run("state.playbackPeerConnected"));

  const stalePatient = await runtime(patientUrl.pathname + patientUrl.search, { bus }); t.after(stalePatient.close);

  await stalePatient.waitFor(() => stalePatient.run("state.playbackPeerConnected")
    && stalePatient.state().kind === "published" && stalePatient.state().step === controller.state().step);
  await controller.waitFor(() => controller.document.querySelector(".playback-sync-status")?.textContent.includes("connected"));
  assert.equal(stalePatient.state().kind, "published", "患者窗口应跟随医护端切换后的回看版本");
  assert.equal(stalePatient.state().step, controller.state().step, "患者窗口应显示同一步");
  assert.equal(stalePatient.run("state.playbackManifest.playback_id"), "published-history");
  assert.equal(stalePatient.run("state.playbackPeerConnected"), true);
  assert.equal(controller.run("state.playbackPeerConnected"), true);
  assert.equal(controller.document.querySelector(".playback-sync-status").textContent,
    "Patient view connected. Step changes here will appear there.");
  assert.deepEqual(controller.writes, []);
  assert.deepEqual(stalePatient.writes, []);
});

test("旧医护频道与其它会话不能覆盖独立患者回看，只有明确连接的窗口跟随", async (t) => {
  const bus = broadcastBus();
  const controller = await runtime("/clinician/playback/review-patient?mode=source&step=0", { bus }); t.after(controller.close);
  const independent = await runtime("/patient/review-patient/playback?mode=source&step=3&playback_id=source-history", { bus }); t.after(independent.close);
  const pairedUrl = new URL([...controller.document.querySelectorAll("a")].find((link) => link.textContent === "Open patient view").href);
  const session = pairedUrl.searchParams.get("review_session");
  assert.ok(session, "明确打开的联动患者页要有自己的连接会话");
  const unrelated = await runtime("/patient/review-patient/playback?mode=source&step=2&playback_id=source-history&review_session=another-controller", { bus }); t.after(unrelated.close);
  const paired = await runtime(pairedUrl.pathname + pairedUrl.search, { bus }); t.after(paired.close);
  await controller.run("setPlaybackStep(1)");
  await paired.waitFor(() => paired.state().step === 1 && !paired.state().transitioning);
  bus.send("pathway-playback:review-patient", { type: "controller_step", patient_id: "review-patient", mode: "source", playback_id: "source-history", step: 0 });
  bus.send(`pathway-playback:review-patient:${session}`, { type: "controller_step", patient_id: "other-patient", mode: "source", playback_id: "source-history", step: 4 });
  await tick(); await tick();
  assert.equal(independent.state().step, 3, "独立患者页不能被同患者旧控制器重置");
  assert.equal(unrelated.state().step, 2, "另一控制会话不能抢占当前进度");
  assert.equal(paired.state().step, 1, "其它患者消息必须隔离");
  assert.equal(bus.messages.some((message) => message.name === "pathway-playback:review-patient" && message.data.type === "patient_ready"), false);
  assert.deepEqual(independent.writes, []);
});

test("局域网HTTP没有randomUUID时医护回看仍可启动并明确连接患者页", async (t) => {
  const bus = broadcastBus();
  const r = await runtime("/clinician/playback/review-patient?mode=source&step=2", {
    origin: "http://192.168.1.20:8782", noRandomUUID: true, bus,
  }); t.after(r.close);
  assert.equal(r.state().step, 2);
  const link = [...r.document.querySelectorAll("a")].find((entry) => entry.textContent === "Open patient view");
  assert.ok(new URL(link.href).searchParams.get("review_session"));
  assert.match(r.document.querySelector(".playback-patient-preview").textContent, /source care instruction 2/);
});

test("非零步骤跨页真正打开为新页面并刷新，仍显示原来的步骤与版本", async (t) => {
  const bus = broadcastBus();
  const home = await runtime("/patient/review-patient/playback?step=3&mode=source&playback_id=source-history", { bus }); t.after(home.close);
  home.document.querySelector('.patient-page-nav a[data-patient-page="my-profile"]').click();
  assert.equal(home.state().page, "my-profile");
  assert.equal(home.state().step, 3);
  for (const [page, heading] of [["contact", "Contact"], ["reports", "Test reports"]]) {
    await t.test(heading, async (subtest) => {
      const link = home.document.querySelector(`.patient-profile-hub a[data-patient-page="${page}"]`)
        || home.document.querySelector(`.patient-page-nav a[data-patient-page="${page}"]`);
      assert.ok(link, `应有${heading}入口`);
      const target = new URL(link.href);
      const next = await runtime(target.pathname + target.search, { bus }); subtest.after(next.close);
      assert.equal(next.state().step, 3);
      assert.equal(next.state().kind, "source");
      assert.equal(next.state().page, page);
      assert.equal(next.document.getElementById("page-title").textContent, heading);
      assert.equal(next.requests.some((url) => /\/playback\/0\?/.test(url)), false, "新页面不能随后被旧频道归零");
      const refreshed = await runtime(new URL(next.window.location.href).pathname + next.window.location.search, { bus }); subtest.after(refreshed.close);
      assert.equal(refreshed.state().step, 3);
      assert.equal(refreshed.state().page, page);
      assert.equal(refreshed.document.getElementById("page-title").textContent, heading);
      assert.equal(new URL(refreshed.window.location.href).searchParams.get("playback_id"), "source-history");
    });
  }
});

test("失效版本和非法步骤明确拒绝，不偷偷替换成最新目录或第1步", async (t) => {
  const queries = [
    "step=3&mode=source&playback_id=old-source-history",
    "step=5&mode=source&playback_id=source-history",
    "step=-1&mode=source", "step=1.5&mode=source", "step=wrong&mode=source", "step=3&mode=unknown",
  ];
  for (const query of queries) {
    await t.test(query, async (subtest) => {
      const route = `/patient/review-patient/playback?${query}`;
      const r = await runtime(route); subtest.after(r.close);
      assert.equal(r.document.querySelector(".patient-page-content"), null, "错误链接不能显示其它步骤冒充原目标");
      assert.ok(button(r, "Open latest journey") || [...r.document.querySelectorAll("a")].some((link) => link.textContent === "Open latest journey"));
      assert.equal(r.requests.some((url) => /\/playback\/\d+\?/.test(url)), false);
      assert.equal(r.window.location.search, `?${query}`, "错误链接不能被静默改写为有效链接");
      assert.equal(r.state().transitioning, false);
    });
  }
});

test("后端返回的患者、目录、模式或步骤不匹配时不提交新画面", async (t) => {
  const cases = [
    ["step", { step: 4 }], ["patient", { patient_id: "other-patient" }],
    ["playback", { playback_id: "other-history" }], ["mode", { kind: "published" }],
    ["pathway patient", { pathway: { ...view("source", 2), patient_id: "other-patient" } }],
    ["total", { total: 8 }], ["empty pathway", { pathway: null }],
  ];
  for (const [name, patch] of cases) {
    await t.test(name, async (subtest) => {
      const r = await runtime("/patient/review-patient/playback?step=1&mode=source"); subtest.after(r.close);
      const previous = r.document.getElementById("pathway-content").firstElementChild;
      const address = r.window.location.href;
      r.alterNext("step", patch);
      await r.run("setPlaybackStep(2)");
      assert.equal(r.state().step, 1, `${name}不匹配不能替换当前步骤`);
      assert.equal(r.document.getElementById("pathway-content").firstElementChild, previous);
      assert.equal(r.window.location.href, address);
      assert.ok(button(r, "Try this step again"));
    });
  }
});

test("目录元数据与请求患者或模式不符时，不以错误目录载入正文", async (t) => {
  for (const [name, patch] of [["patient", { patient_id: "other-patient" }], ["mode", { kind: "published" }]]) {
    await t.test(name, async (subtest) => {
      const r = await runtime("/patient/review-patient/playback?step=3&mode=source", {
        responseChanges: [{ kind: "manifest", mode: "source", patch }],
      }); subtest.after(r.close);
      assert.equal(r.document.querySelector(".patient-page-content"), null);
      assert.equal(r.requests.some((url) => /\/playback\/\d+\?/.test(url)), false);
    });
  }
});

test("目录或步骤失败保留当前正文和详情，重试真正进入先前失败的目标", async (t) => {
  for (const kind of ["manifest", "step"]) {
    await t.test(kind, async (subtest) => {
      const r = await runtime("/patient/review-patient/playback?step=2&mode=source"); subtest.after(r.close);
      r.run('PatientUI.openActivity(findActivity("home-care"))');
      const before = r.document.getElementById("pathway-content").firstElementChild;
      const dialog = r.document.getElementById("detail-dialog");
      const details = r.document.querySelector(".patient-generic-detail-content").textContent;
      const address = r.window.location.href;
      r.failNext(kind, { mode: "source" });
      await r.run("setPlaybackStep(3)");
      assert.equal(r.state().step, 2);
      assert.equal(r.document.getElementById("pathway-content").firstElementChild, before, "失败不能清掉已成功的患者信息");
      assert.equal(dialog.open, false, "详情继续显示为患者页，不打开抽屉");
      assert.equal(r.document.querySelector(".patient-generic-detail-content").textContent, details);
      assert.equal(r.window.location.href, address);
      assert.match(r.document.querySelector('[aria-label="Choose a step"]').selectedOptions[0].textContent, /^Step 3 of 5/);
      button(r, "Try this step again").click();
      await r.waitFor(() => r.state().step === 3 && !r.state().transitioning);
      assert.equal(dialog.open, false, "成功进入下一步后旧详情必须关闭");
      assert.equal(r.state().page, "home");
      assert.match(r.document.querySelector(".patient-page-content").textContent, /source care instruction 3/);
      assert.equal(button(r, "Try this step again"), undefined);
      assert.deepEqual(r.writes, []);
    });
  }
});

test("初次打开失败后可重试原来的非零步骤，来源库失败仍可读本步原文", async (t) => {
  const r = await runtime("/patient/review-patient/playback?step=3&mode=source&section=contact", {
    failures: [{ kind: "manifest", mode: "source" }],
  }); t.after(r.close);
  assert.equal(r.document.querySelector(".patient-page-content"), null);
  button(r, "Try this step again").click();
  await r.waitFor(() => r.state().step === 3 && r.state().page === "contact" && !r.state().transitioning);
  r.failNext("sources");
  await r.run("setPlaybackStep(4)");
  assert.equal(r.state().step, 4);
  r.run('PatientUI.openSource("source-source-4")');
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  assert.equal(r.state().page, "detail");
  assert.match(r.document.querySelector(".patient-generic-detail-content").textContent, /Original source-source-4/);
});

test("历史加载失败前不提前切页面，失败后地址与原正文一致，重试保留目标分区", async (t) => {
  const r = await runtime("/patient/review-patient/playback?step=2&mode=source"); t.after(r.close);
  r.run('PatientUI.openActivity(findActivity("home-care"))');
  const address = r.window.location.href;
  r.holdManifest(); r.failNext("manifest", { mode: "source" });
  r.window.history.replaceState(null, "", "/patient/review-patient/playback?step=4&mode=source&section=reports&playback_id=source-history");
  r.window.dispatchEvent(new r.window.PopStateEvent("popstate"));
  await r.waitFor(() => r.state().transitioning);
  assert.equal(r.state().page, "detail", "旧画面仍存在时不能先改成Reports");
  assert.match(r.document.querySelector(".patient-generic-detail-content").textContent, /source care instruction 2/);
  r.releaseManifest();
  await r.waitFor(() => !r.state().transitioning);
  assert.equal(r.state().page, "detail");
  assert.equal(r.window.location.href, address);
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  button(r, "Try this step again").click();
  await r.waitFor(() => r.state().step === 4 && r.state().page === "reports" && !r.state().transitioning);
  assertReportsPage(r);
  assert.equal(r.document.getElementById("detail-dialog").open, false);
});

test("只读回看中的来源使用整页；切步和切换模式会离开旧来源", async (t) => {
  const r = await runtime("/patient/review-patient/playback?step=2&mode=source"); t.after(r.close);
  r.run('PatientUI.openActivity(findActivity("home-care")); PatientUI.openSource("source-source-2", true)');
  assert.equal(r.document.getElementById("detail-dialog").open, false, "来源详情不再用抽屉遮住患者页面");
  assert.equal(r.state().page, "detail");
  assert.match(r.document.querySelector(".patient-generic-detail-content").textContent, /Original source-source-2/);
  await r.run("refreshPlayback({step:2})");
  assert.equal(r.state().page, "detail", "同一步刷新保留原文整页");
  assert.match(r.document.querySelector(".patient-generic-detail-content").textContent, /Original source-source-2/);
  await r.run("setPlaybackStep(3)");
  assert.equal(r.state().page, "home", "切换步骤后回到患者页面，不把上一条原文带到新步骤");
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  assert.equal(r.run("PatientUI.backDetails()"), false, "不能退回另一步留下的原文或护理");
  r.run('PatientUI.openSource("source-source-3")');
  assert.match(r.document.querySelector(".patient-generic-detail-content").textContent, /Original source-source-3/);
  await r.run('setPlaybackKind("published")');
  assert.equal(r.state().page, "home", "切换回看模式后回到患者页");
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  assert.equal(r.run("PatientUI.backDetails()"), false);
  r.run('PatientUI.openSource("published-source-0")');
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  assert.match(r.document.querySelector(".patient-generic-detail-content").textContent, /Original published-source-0/);
  assert.doesNotMatch(r.document.querySelector(".patient-generic-detail-content").textContent, /Original source-source-2/);
});

test("旧hash入口保留非零步骤、模式、目录与明确连接会话", async (t) => {
  for (const [hash, page] of [["#patient-contact", "contact"], ["#patient-records", "history"], ["#patient-journey", "history"]]) {
    await t.test(hash, async (subtest) => {
      const r = await runtime(`/patient/review-patient/playback?step=2&mode=published&playback_id=published-history&review_session=chosen-controller${hash}`); subtest.after(r.close);
      assert.equal(r.state().step, 2);
      assert.equal(r.state().kind, "published");
      assert.equal(r.state().page, page);
      const target = new URL(r.window.location.href);
      assert.equal(target.searchParams.get("step"), "2");
      assert.equal(target.searchParams.get("mode"), "published");
      assert.equal(target.searchParams.get("playback_id"), "published-history");
      assert.equal(target.searchParams.get("review_session"), "chosen-controller");
      assert.equal(target.searchParams.get("section"), page);
      assert.equal(target.hash, "");
    });
  }
});

test("过高的回看工具移入正常文档流，恢复高度后回到底部且始终只有同一份控件", async (t) => {
  const r = await runtime("/patient/review-patient/playback?mode=source&step=2"); t.after(r.close);
  const geometry = toolGeometry(r), { shell, page } = geometry;
  const selector = shell.querySelector('[aria-label="Choose a step"]');
  r.run("updatePlaybackToolPlacement()");
  assert.equal(r.document.body.classList.contains("has-flow-playback-review"), false);
  assert.equal(page.nextElementSibling, shell);
  assert.equal(r.document.documentElement.style.getPropertyValue("--playback-review-height"), "204px");
  geometry.setHeight(381);
  r.run("updatePlaybackToolPlacement()");
  assert.equal(r.document.body.classList.contains("has-flow-playback-review"), true);
  assert.equal(shell.nextElementSibling, page, "大字工具应先出现在文档流中，让患者正文能够完整滚动阅读");
  assert.equal(r.document.documentElement.style.getPropertyValue("--playback-review-height"), "0px");
  assert.equal(shell.querySelector('[aria-label="Choose a step"]'), selector, "改变布局不得复制或重新创建选择器");
  assert.equal(r.document.querySelectorAll("#playback-review-shell").length, 1);
  assert.equal(r.document.getElementById("pathway-content").contains(shell), false);
  assert.equal(r.state().step, 2, "改变字体或窗口大小不应切换病例步骤");
  // 同一工具高度不变，仅增加可用视口；恢复底部放置不能留下旧占位。
  geometry.setViewport(1200);
  r.run("updatePlaybackToolPlacement()");
  assert.equal(r.document.body.classList.contains("has-flow-playback-review"), false);
  assert.equal(page.nextElementSibling, shell);
  assert.equal(r.document.documentElement.style.getPropertyValue("--playback-review-height"), "405px");
  assert.equal(shell.querySelector('[aria-label="Choose a step"]'), selector);
  assert.deepEqual(r.writes, []);
});

test("回看工具在文档流与底部之间移动时保留键盘焦点，正文阅读位置也能保持", async (t) => {
  const r = await runtime("/patient/review-patient/playback?mode=source&step=2"); t.after(r.close);
  const geometry = toolGeometry(r, { height: 381, scroll: 500 });
  const next = button(r, "Next");
  next.focus();
  r.run("updatePlaybackToolPlacement()");
  assert.equal(r.document.activeElement, next, "移动工具DOM后焦点仍应在同一个Next按钮");
  assert.equal(geometry.revealCalls.length, 1, "保留工具焦点时应让该工具进入可见区");
  assert.deepEqual(geometry.scrollCalls, [], "焦点在工具内时不另做正文位置补偿");
  const main = r.document.getElementById("main-content");
  main.focus();
  const beforeRestore = geometry.pageTop();
  geometry.setViewport(1200);
  r.run("updatePlaybackToolPlacement()");
  assert.equal(r.document.activeElement, main, "阅读正文时不能把焦点抢回检查工具");
  assert.equal(geometry.pageTop(), beforeRestore, "从文档流收回工具后，正文所在的屏幕位置不变");
  const beforeFlow = geometry.pageTop();
  geometry.setViewport(667);
  r.run("updatePlaybackToolPlacement()");
  assert.equal(geometry.pageTop(), beforeFlow, "工具展开至文档流后，也不能让正在阅读的正文突然跳动");
  assert.deepEqual(geometry.scrollCalls, [[0, -397], [0, 397]]);
  assert.equal(r.document.activeElement, main);
});

test("窗口和工具自身高度变化均重新评估放置，重复渲染不重复注册观察器", async (t) => {
  const r = await runtime("/patient/review-patient/playback?mode=source&step=2", { observeResize: true }); t.after(r.close);
  const geometry = toolGeometry(r);
  assert.equal(r.resizeObservers.length, 1);
  assert.equal(r.resizeObservers[0].target, geometry.shell);
  geometry.setHeight(381);
  r.resizeObservers[0].callback();
  assert.equal(geometry.shell.nextElementSibling, geometry.page, "工具内容变高时，不必等待用户调整窗口");
  geometry.setViewport(1200);
  r.window.dispatchEvent(new r.window.Event("resize"));
  assert.equal(geometry.page.nextElementSibling, geometry.shell, "窗口变高后恢复底部工具");
  button(r, "How to use").focus();
  r.run("renderPatientPlaybackShell()");
  assert.equal(r.resizeObservers.length, 1);
  assert.equal(r.document.activeElement.dataset.playbackControl, "help", "重绘后键盘仍停留在同一用途的控制上");
});

test("隐藏回看后清理布局占位，普通患者页面始终不出现检查工具", async (t) => {
  const r = await runtime("/patient/review-patient/playback?mode=source&step=2"); t.after(r.close);
  const geometry = toolGeometry(r, { height: 381 });
  r.run("updatePlaybackToolPlacement()");
  assert.equal(r.document.body.classList.contains("has-flow-playback-review"), true);
  r.run("state.playbackMode=false; renderPatientPlaybackShell()");
  assert.equal(geometry.shell.hidden, true);
  assert.equal(geometry.shell.childElementCount, 0);
  assert.equal(r.document.body.classList.contains("has-playback-review"), false);
  assert.equal(r.document.body.classList.contains("has-flow-playback-review"), false);
  assert.equal(r.document.documentElement.style.getPropertyValue("--playback-review-height"), "");
  r.window.dispatchEvent(new r.window.Event("resize"));
  assert.equal(r.document.documentElement.style.getPropertyValue("--playback-review-height"), "");
  const ordinary = await runtime("/patient/review-patient"); t.after(ordinary.close);
  ordinary.run("updatePlaybackToolPlacement()");
  assert.equal(ordinary.document.getElementById("playback-review-shell").hidden, true);
  assert.equal(ordinary.document.querySelector(".patient-playback-controls"), null);
  assert.equal(ordinary.document.body.classList.contains("has-playback-review"), false);
  assert.equal(ordinary.document.documentElement.style.getPropertyValue("--playback-review-height"), "");
});

test("键盘切步成功或失败后回到原来的Next，选择器和Previous也保持操作位置", async (t) => {
  for (const fail of [false, true]) {
    await t.test(fail ? "读取失败" : "读取成功", async (subtest) => {
      const r = await runtime("/patient/review-patient/playback?mode=source&step=2"); subtest.after(r.close);
      r.holdStep();
      if (fail) r.failNext("step");
      button(r, "Next").focus(); button(r, "Next").click();
      await r.waitFor(() => r.state().transitioning && r.requests.some((url) => /\/playback\/3\?/.test(url)));
      assert.equal(button(r, "Next").disabled, true);
      r.releaseStep();
      await r.waitFor(() => !r.state().transitioning);
      assert.equal(r.state().step, fail ? 2 : 3);
      assert.equal(r.document.activeElement.dataset.playbackControl, "next", "网络等待结束后不应一直停在How to use");
      assert.equal(r.document.activeElement.disabled, false);
    });
  }
  const r = await runtime("/patient/review-patient/playback?mode=source&step=2"); t.after(r.close);
  button(r, "Previous").focus(); button(r, "Previous").click();
  await r.waitFor(() => r.state().step === 1 && !r.state().transitioning);
  assert.equal(r.document.activeElement.dataset.playbackControl, "previous");
  const select = r.document.querySelector('[aria-label="Choose a step"]');
  select.focus(); select.value = "3"; select.dispatchEvent(new r.window.Event("change", { bubbles: true }));
  await r.waitFor(() => r.state().step === 3 && !r.state().transitioning);
  assert.equal(r.document.activeElement.dataset.playbackControl, "step");
  assert.equal(r.document.activeElement.value, "3");
});

test("切步等待期间用户转去阅读正文或帮助，完成后不抢回原切步按钮", async (t) => {
  for (const destination of ["main", "help"]) {
    await t.test(destination, async (subtest) => {
      const r = await runtime("/patient/review-patient/playback?mode=source&step=2"); subtest.after(r.close);
      r.holdStep();
      button(r, "Next").focus(); button(r, "Next").click();
      await r.waitFor(() => r.state().transitioning && r.requests.some((url) => /\/playback\/3\?/.test(url)));
      if (destination === "main") r.document.getElementById("main-content").focus();
      else button(r, "How to use").click();
      r.releaseStep();
      await r.waitFor(() => r.state().step === 3 && !r.state().transitioning);
      if (destination === "main") assert.equal(r.document.activeElement, r.document.getElementById("main-content"));
      else {
        assert.equal(r.document.activeElement.dataset.playbackControl, "help");
        assert.equal(r.document.getElementById("playback-review-help").hidden, false);
      }
    });
  }
});

test("到达第一步或最后一步时，焦点落在可操作工具而不是已禁用按钮", async (t) => {
  for (const [initial, label, target] of [[3, "Next", 4], [1, "Previous", 0]]) {
    await t.test(label, async (subtest) => {
      const r = await runtime(`/patient/review-patient/playback?mode=source&step=${initial}`); subtest.after(r.close);
      button(r, label).focus(); button(r, label).click();
      await r.waitFor(() => r.state().step === target && !r.state().transitioning);
      assert.equal(button(r, label).disabled, true);
      const active = r.document.activeElement;
      assert.equal(r.document.getElementById("playback-review-shell").contains(active), true);
      assert.equal(active.matches("button,a,select"), true);
      assert.notEqual(active, button(r, label));
      assert.notEqual(active.disabled, true);
    });
  }
});

test("等待期间Tab转到退出或使用说明链接，加载完成后仍保留该链接的焦点", async (t) => {
  for (const label of ["Exit review", "Full user guide · 使用说明"]) {
    await t.test(label, async (subtest) => {
      const r = await runtime("/patient/review-patient/playback?mode=source&step=2"); subtest.after(r.close);
      button(r, "How to use").click();
      r.holdStep();
      button(r, "Next").focus(); button(r, "Next").click();
      await r.waitFor(() => r.state().transitioning && r.requests.some((url) => /\/playback\/3\?/.test(url)));
      const link = [...r.document.getElementById("playback-review-shell").querySelectorAll("a")]
        .find((entry) => entry.textContent.trim() === label);
      assert.ok(link, `等待时仍可前往${label}`);
      link.focus();
      assert.equal(r.document.activeElement, link, "模拟用户通过Tab主动移到另一个链接");
      const destination = link.href;
      r.releaseStep();
      await r.waitFor(() => r.state().step === 3 && !r.state().transitioning);
      assert.equal(r.document.activeElement.tagName, "A", "用户已换到链接时不能被自动拉回Next或How to use");
      assert.equal(r.document.activeElement.textContent.trim(), label);
      assert.equal(r.document.activeElement.href, destination);
    });
  }
});

// 回看里“现在”取这一步的时间：结束记录到达那一步是“刚结束”，即使今天距结束已超过 30 天。
test("回看按这一步的时间判断路径刚结束还是没有进行中的路径", async (t) => {
  const ended = (asOf) => (payload) => {
    const pathway = payload.pathway;
    pathway.as_of = asOf;
    pathway.patient_summary = {home:{kind:"complete", headline:"This care episode is complete",
      description:"Your records show no further appointments for this care episode.", ended_at:"2026-02-10T10:15:00+02:00"},
      today:[], arrangements:[], results:[], sections:{}, recent_completed:[]};
    pathway.patient_content = {schema_version:"playback-check", possible_next:null, events:[
      {event_id:"call", event_revision:"v1", kind:"contact", title:"Nurse follow-up call", status:"completed", status_label:"Completed",
        occurred_time:{value:"2026-02-10T10:15:00+02:00", precision:"instant"}, summary:{text:"The nurse called you."}}]};
    return payload;
  };
  const r = await runtime("/patient/review-patient/playback?mode=source&step=0", {responseChanges:[
    {kind:"step", mode:"source", step:0, transform:ended("2026-02-10T10:20:00+02:00")},
    {kind:"step", mode:"source", step:1, transform:ended("2026-03-13T10:20:00+02:00")}]});
  t.after(r.close);
  await r.waitFor(() => r.document.querySelector(".patient-now-no-pathway"));
  assert.equal(r.document.querySelector(".patient-now-no-pathway h2").textContent, "Your care pathway has ended");
  button(r, "Next").click();
  await r.waitFor(() => r.state().step === 1 && !r.state().transitioning);
  assert.equal(r.document.querySelector(".patient-now-no-pathway h2").textContent, "You have no active care pathways");
});

// 回看里没有已读记录：消息从送达起到当天结束都按未读显示原文入口，第二天不再提示；消息不当作首页的“当前步骤”。
test("回看中当天送达的消息显示为未读，且不顶替首页当前步骤", async (t) => {
  const withMessage = (asOf) => (payload) => {
    const pathway = payload.pathway;
    pathway.as_of = asOf;
    pathway.patient_summary.home = {kind:"care", headline:"Care", description:"", track_id:"general"};
    delete pathway.patient_summary.overview;
    pathway.patient_content = {schema_version:"playback-check", possible_next:null, events:[
      {event_id:"care", event_revision:"v1", kind:"care", title:"Doctor reviewed your test result", status:"recorded", status_label:"Recorded",
        occurred_time:{value:"2026-02-04T12:25:00+02:00", precision:"instant"}, summary:{text:"The doctor reviewed your result."},
        actions:[{text:"Rest."}, {text:"Drink enough fluids."}]},
      {event_id:"message", event_revision:"v1", kind:"message", title:"Message from your nurse", status:"recorded", status_label:"Recorded",
        occurred_time:{value:"2026-02-04T12:42:00+02:00", precision:"instant"}, summary:{text:"Your nurse sent you the message below."},
        source_keys:["message-source"], message:{sender_name:"Nurse", subject:"Your result", body:"Hello."}},
      {event_id:"call", event_revision:"v1", kind:"appointment", title:"Nurse follow-up call", status:"planned", status_label:"Planned",
        planned_time:{value:"2026-02-10T10:00:00+02:00", precision:"instant"}}]};
    return payload;
  };
  const r = await runtime("/patient/review-patient/playback?mode=source&step=0", {responseChanges:[
    {kind:"step", mode:"source", step:0, transform:withMessage("2026-02-04T12:57:00+02:00")},
    {kind:"step", mode:"source", step:1, transform:withMessage("2026-02-05T09:00:00+02:00")}]});
  t.after(r.close);
  await r.waitFor(() => r.document.querySelector(".patient-now-step"));
  assert.equal(r.document.querySelector(".patient-now-step h2").textContent, "Doctor reviewed your test result");
  assert.ok(r.document.querySelector(".patient-home-unread-message"), "当天送达的消息显示为未读");
  button(r, "Next").click();
  await r.waitFor(() => r.state().step === 1 && !r.state().transitioning);
  assert.equal(r.document.querySelector(".patient-home-unread-message"), null, "第二天不再显示为未读");
});
