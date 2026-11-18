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
  const clinician = route.startsWith("/clinician/");
  const dom = new JSDOM(read(clinician ? "index.html" : "patient.html"), {
    url: `http://localhost${route}`, runScripts: "outside-only", pretendToBeVisual: true,
  });
  const { window } = dom, context = dom.getInternalVMContext();
  const requests = [], errors = [], writes = [], sourceHolds = [];
  let holdNextSources = false;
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
    if (parsed.pathname.endsWith("/playback")) payload = manifest(parsed.searchParams.get("mode") || "published");
    else if (/\/playback\/\d+$/.test(parsed.pathname)) {
      const mode = parsed.searchParams.get("mode") || "published";
      const step = Number(parsed.pathname.split("/").at(-1));
      payload = { kind: mode, step, step_meta: manifest(mode).steps[step], pathway: view(mode, step) };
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

test("连续切步和切换模式后仍保留两类回放数量", async (t) => {
  const r = await runtime(); t.after(r.close);
  assert.deepEqual(r.state().counts, { patient_id: "review-patient", published: 3, source: 5 });
  await r.run("setPlaybackStep(1)");
  assert.deepEqual(r.state().counts, { patient_id: "review-patient", published: 3, source: 5 });
  assert.match(r.document.querySelector(".playback-review-description").textContent, /5 (?:reconstructed )?source (?:records|steps)/i);
  await r.run('setPlaybackKind("source")');
  await r.run("setPlaybackStep(2)");
  assert.equal(r.state().counts.published, 3);
  assert.equal(r.state().counts.source, 5);
  const labels = [...r.document.querySelectorAll('[aria-label="What are you reviewing?"] option')].map((option) => option.textContent);
  assert.ok(labels.some((label) => /Published.*3/.test(label)));
  assert.ok(labels.some((label) => /Source.*5/.test(label)));
});

test("上下一步真实推进 URL，正文相同时明确说明无可见变化", async (t) => {
  const r = await runtime(); t.after(r.close);
  button(r, "Next").click();
  await r.waitFor(() => r.state().step === 1 && !r.state().transitioning);
  assert.equal(new URL(r.window.location.href).searchParams.get("step"), "1");
  assert.match(r.document.querySelector(".playback-review-change").textContent, /no visible change.*step 1/i);
  button(r, "Next").click();
  await r.waitFor(() => r.state().step === 2 && !r.state().transitioning);
  assert.match(r.document.querySelector(".playback-review-change").textContent, /changed.*step 2/i);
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
