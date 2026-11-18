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

async function runtime(route = "/patient/review-patient/playback?mode=published&step=0") {
  const clinician = route === "/clinician" || route.startsWith("/clinician/");
  const dom = new JSDOM(read(clinician ? "index.html" : "patient.html"), {
    url: `http://localhost${route}`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { window } = dom, context = dom.getInternalVMContext();
  const requests = [], errors = [], writes = [], sourceHolds = [], manifestHolds = [], stepHolds = [];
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
      payload = { kind: mode, step, step_meta: manifest(mode).steps[step], pathway: view(mode, step) };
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
    close: () => window.close(),
  };
}

function button(r, text) {
  return [...r.document.querySelectorAll("button")].find((node) => node.textContent.trim() === text);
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
  const paragraphs = [...help().querySelectorAll("p")].map((p) => p.textContent);
  assert.equal(paragraphs.length, 2);
  assert.match(paragraphs[0], /Previous.*Next.*Choose a step.*patient pages/i);
  assert.match(paragraphs[1], /approved records.*does not generate or publish/i);
  assert.ok(paragraphs.join(" ").length < 350, "帮助应短而直接");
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
  for (const label of ["Home", "My care", "Reports", "History"]) {
    const link = [...r.document.querySelectorAll('nav a')].find((a) => a.textContent.trim() === label);
    assert.ok(link, `应有${label}入口`);
    const target = new URL(link.href);
    assert.equal(target.searchParams.get("step"), "3");
    assert.equal(target.searchParams.get("mode"), "source");
    assert.equal(target.searchParams.get("playback_id"), "source-history");
  }
});

test("医护首页回看入口直接打开患者完整过程", async (t) => {
  const r = await runtime("/clinician"); t.after(r.close);
  r.run("updateWorkflowSwitcher()");
  const replay = new URL(r.document.getElementById("open-replay-button").href);
  assert.equal(replay.pathname, "/patient/review-patient/playback");
  assert.equal(replay.searchParams.get("step"), "0");
  assert.notEqual(replay.searchParams.get("mode"), "published");
  assert.match(r.document.getElementById("replay-status").textContent, /full patient journey.*one step at a time/i);
});

test("上下一步真实推进 URL，正文相同时明确说明无可见变化", async (t) => {
  const r = await runtime(); t.after(r.close);
  button(r, "Next").click();
  await r.waitFor(() => r.state().step === 1 && !r.state().transitioning);
  assert.equal(new URL(r.window.location.href).searchParams.get("step"), "1");
  assert.match(r.document.querySelector(".playback-review-change").textContent, /no visible change.*saved page 1/i);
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
  // 模拟从本步骤打开 Reports 后，浏览器保留的完整页面地址。
  const reports = new URL(r.window.location.href);
  reports.searchParams.set("section", "reports");
  r.window.history.replaceState(null, "", reports.href);
  r.run('state.patientPage="reports"; renderPathway();');
  await r.run("setPlaybackStep(2)");
  r.window.history.back();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "reports" && !r.state().transitioning, "后退应回到来源第 1 步的报告页");
  r.window.history.back();
  await r.waitFor(() => r.state().kind === "published" && r.state().step === 1 && r.state().page === "home" && !r.state().transitioning, "再次后退应回到已发布第 2 步首页");
  assert.equal(new URL(r.window.location.href).searchParams.get("mode"), "published");
  r.window.history.forward();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 0 && r.state().page === "reports" && !r.state().transitioning, "前进应恢复来源模式及报告页");
  r.window.history.forward();
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 2 && r.state().page === "reports" && !r.state().transitioning, "再次前进应恢复来源第 3 步");
});

test("历史地址没有模式时恢复默认完整过程及指定页面和步骤", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.window.history.replaceState(null, "", "/patient/review-patient/playback?step=2&section=reports");
  r.window.dispatchEvent(new r.window.PopStateEvent("popstate"));
  await r.waitFor(() => r.state().kind === "source" && r.state().step === 2 && r.state().page === "reports" && !r.state().transitioning);
  assert.equal(new URL(r.window.location.href).searchParams.get("mode"), "source");
  assert.equal(r.document.querySelector('[aria-current="page"]').textContent.trim(), "Reports");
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
  assert.equal(r.document.querySelector('[aria-current="page"]').textContent.trim(), "Reports");
  assert.deepEqual(r.writes, []);
});
