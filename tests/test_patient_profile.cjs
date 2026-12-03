/* 健康档案的正式 DOM 行为检查；不访问服务或数据库。
 * 重点保护事实、历史身份、原始来源与回看地址。实际尺寸和大字由页面走查确认。
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");

// 页面上的“返回”指向上一条历史时会真正后退；jsdom 稍后才触发 popstate，settle 时等它完成。
function trackHistoryBack(window) {
  const original = window.history.back.bind(window.history);
  const tracker = {pending:null};
  window.history.back = () => {
    tracker.pending = new Promise((resolve) => {
      // 后退若被紧接着的新跳转取消，popstate 不会触发；最多等 200 毫秒。
      const timer = setTimeout(resolve, 200);
      window.addEventListener("popstate", () => { clearTimeout(timer); setTimeout(resolve, 0); }, {once:true});
    });
    original();
  };
  tracker.wait = async () => { while (tracker.pending) { const pending = tracker.pending; tracker.pending = null; await pending; } };
  return tracker;
}

const web = path.join(__dirname, "..", "pathway_generator", "web");
const read = (name) => fs.readFileSync(path.join(web, name), "utf8");
const originalApp = read("app.js");
assert.match(originalApp, /\binitialize\(\);\s*$/);
const appSource = originalApp.replace(/\binitialize\(\);\s*$/, "");
const clone = (value) => JSON.parse(JSON.stringify(value));

async function runtime(items, { playback = false } = {}) {
  const route = playback
    ? "/patient/profile-patient/playback?step=3&mode=source&playback_id=profile-history&section=profile&review_session=profile-review"
    : "/patient/profile-patient/profile";
  const dom = new JSDOM(read("patient.html"), { url: `http://localhost${route}`, runScripts: "outside-only", pretendToBeVisual: true });
  const historyBack = trackHistoryBack(dom.window);
  const { window } = dom, context = dom.getInternalVMContext();
  const errors = [], writes = [];
  window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
  window.setInterval = () => 1; window.clearInterval = () => {}; window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    if (options.method && options.method !== "GET") { writes.push(String(url)); throw Error("档案查看不能写入"); }
    let payload;
    if (String(url).endsWith("/contacts")) payload = { routes: [], requests: [], urgent_contacts: [] };
    else if (String(url).includes("patient-explanations")) payload = { entries: [], sources: [], snapshotId: "empty" };
    else throw Error(`未约定的读取：${url}`);
    return { ok: true, status: 200, json: async () => clone(payload) };
  };
  vm.runInContext(read("ui/format.js"), context, { filename: "ui/format.js" });
  vm.runInContext(read("patient-ui.js"), context, { filename: "patient-ui.js" });
  vm.runInContext(appSource, context, { filename: "app.js" });
  const run = (source) => vm.runInContext(source, context);
  const sources = [...new Set(items.flatMap((item) => item.source_keys || []))].map((key) => ({
    key, revisionId: `revision-${key}`,
    sourcePayload: { documentType: `Original ${key}`, content: `ORIGINAL CONTENT ONLY FOR ${key}.` },
  }));
  window.__profileView = {
    patient_id: "profile-patient", patient_name: "Profile Patient", version: 1, status: "ready",
    as_of: "2026-02-05T12:00:00+02:00", summary: { knowledge_snapshot_id: "empty" },
    tracks: [{ id: "general", title: "Current care", status: "active", activities: [{
      id: "earlier-contact", track_id: "general", activity_type: "contact", title: "Earlier care contact",
      status: "completed", source_keys: [], facts: [], patient_display: {},
    }] }],
    source_documents: Object.fromEntries(sources.map((source) => [source.key, {
      source_revision: source.revisionId, source_identity: ["synthetic-clinic", "profile-patient", source.key],
      ...source.sourcePayload,
    }])), report_history: [],
    patient_summary: { overview: { kind: "care", headline: "Your recorded care", actions: [], arrangements: [] },
      profile_items: clone(items), sections: {}, results: [], today: [], arrangements: [], recent_completed: [] },
  };
  window.__profileSources = sources;
  run(`state.patientId="profile-patient"; state.patientPage="profile";
    state.selectedCase={id:"profile-case",patient_id:"profile-patient",name:"Profile Patient"};
    state.view=__profileView; state.sources=__profileSources;
    if(state.playbackMode) {state.playbackReadOnly=true;state.playbackStep=3;state.playbackKind="source";state.playbackManifest={playback_id:"profile-history"};}
    PatientUI.render();`);
  const settle = async () => { await historyBack.wait(); await new Promise((resolve) => setTimeout(resolve, 15)); assert.deepEqual(errors, []); };
  await settle();
  return { window, document: window.document, run, writes, settle,
    page: () => window.document.querySelector(".patient-profile-page"), close: () => window.close() };
}

test("档案保留所有事实、同名条目和历史身份，标题层次不重复", async (t) => {
  const items = [
    { category: "condition", title: "Recorded condition", patient_text: "A long-term condition recorded by the clinician.", status_label: "Current", recorded_at: "2026-02-05" },
    { category: "condition", title: "Recorded condition", patient_text: "A separate historical condition with the same title.", historical: true, status_label: "Past record", recorded_at: "2025-10-05" },
    { category: "device", title: "Recorded device", patient_text: "Device instructions remain exactly as shared." },
    { category: "allergy", title: "Recorded allergy", patient_text: "The original allergy statement remains visible." },
    { category: "future-category", title: "Care information", patient_text: "An unrecognised category still retains its full facts." },
  ];
  const r = await runtime(items); t.after(r.close);
  assert.equal(r.document.querySelectorAll("h1").length, 1);
  assert.equal(r.document.querySelector("h1").textContent, "Health profile");
  assert.deepEqual([...r.page().querySelectorAll("h2")].map((h) => h.textContent),
    ["Long-term conditions", "Devices used in your care", "Medication allergies", "Important for your care"]);
  const cards = [...r.page().querySelectorAll("article")]; assert.equal(cards.length, items.length);
  cards.forEach((card, index) => {
    assert.equal(card.querySelector("h3").textContent, items[index].title);
    assert.ok(card.textContent.includes(items[index].patient_text));
    if (items[index].status_label) assert.ok(card.textContent.includes(items[index].status_label));
  });
  assert.match(cards[0].textContent, /Recorded: 5 February 2026/);
  assert.match(cards[1].textContent, /past record.*may not describe your current care/);
  assert.match(cards[1].textContent, /Recorded: 5 October 2025/);
  assert.deepEqual(clone(r.run("state.view.patient_summary.profile_items")), items);
});

test("每条事实的全部原始来源可以独立打开，不混入另一条记录", async (t) => {
  const r = await runtime([
    { category: "condition", title: "Shared condition", patient_text: "Condition fact.", source_keys: ["first", "second"] },
    { category: "device", title: "Shared device", patient_text: "Device fact.", source_keys: ["third"] },
  ]); t.after(r.close);
  // 原始来源已改为整页阅读：每个来源是一条独立链接，打开后只显示这份记录，返回后回到健康档案。
  const cards = () => [...r.page().querySelectorAll("article")];
  assert.deepEqual(cards().map((card) => card.querySelectorAll(".patient-source-links a,.patient-source-links button").length), [2, 1]);
  for (const [index, key] of ["first", "second", "third"].entries()) {
    const card = cards()[index < 2 ? 0 : 1], disclosure = card.querySelector("details");
    assert.match(disclosure.querySelector("summary").textContent, /Where this information comes from/);
    disclosure.open = true;
    const links = [...card.querySelectorAll(".patient-source-links a,.patient-source-links button")];
    links[index < 2 ? index : 0].click(); await r.settle();
    const body = r.document.querySelector(".patient-step-page").textContent;
    assert.ok(body.includes(`ORIGINAL CONTENT ONLY FOR ${key}.`));
    for (const other of ["first", "second", "third"].filter((entry) => entry !== key)) assert.ok(!body.includes(`ORIGINAL CONTENT ONLY FOR ${other}.`));
    r.document.querySelector(".patient-step-page .patient-step-back").click(); await r.settle();
    assert.ok(r.page(), "返回后应回到健康档案");
  }
  assert.deepEqual(r.writes, []);
});

test("My care 链接在正式页和回看页都保持当前患者和对应过程", async (t) => {
  for (const playback of [false, true]) {
    const r = await runtime([{ category: "device", title: "Recorded device", patient_text: "Device fact." }], { playback }); t.after(r.close);
    const link = r.page().querySelector("a.patient-link"); assert.ok(link); assert.match(link.textContent, /My care/);
    const url = new URL(link.href);
    assert.equal(url.pathname, playback ? "/patient/profile-patient/playback" : "/patient/profile-patient/care");
    if (playback) assert.deepEqual(Object.fromEntries(url.searchParams), {
      step: "3", section: "care", mode: "source", playback_id: "profile-history", review_session: "profile-review",
    });
    assert.deepEqual(r.writes, []);
  }
});

test("未分享档案时明确事实未知，不推断没有疾病、设备或过敏", async (t) => {
  const r = await runtime([]); t.after(r.close);
  assert.match(r.page().textContent, /No health profile information has been shared/);
  assert.match(r.page().textContent, /does not mean that a condition, device or allergy is absent/);
  assert.equal(r.page().querySelectorAll("article").length, 0);
  assert.deepEqual(clone(r.run("state.view.patient_summary.profile_items")), []);
});
