/* 患者首页的实际页面结构和操作检查；运行正式前端，不启动服务或浏览器。
 * 通过 NODE_PATH 使用系统临时目录中的 jsdom。
 * 这些检查保护事实、责任及发布边界，不代替真实网页的视觉和阅读验收。
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");

const web = path.join(__dirname, "..", "pathway_generator", "web");
const html = fs.readFileSync(path.join(web, "patient.html"), "utf8");
const formatSource = fs.readFileSync(path.join(web, "ui", "format.js"), "utf8");
const uiSource = fs.readFileSync(path.join(web, "patient-ui.js"), "utf8");
const originalApp = fs.readFileSync(path.join(web, "app.js"), "utf8");
assert.match(originalApp, /\binitialize\(\);\s*$/);
const appSource = originalApp.replace(/\binitialize\(\);\s*$/, "");
const clone = (value) => JSON.parse(JSON.stringify(value));
const route = { route_id: "health-centre-nurse", label: "Ask the clinic nurse to call", service_name: "North Health Centre", hours: "Weekdays" };

function makeView() {
  const call = {
    id: "results-call", track_id: "respiratory", activity_type: "contact", title: "Doctor's results call", status: "booked",
    clinical_time: "2026-02-04T09:30:00+02:00", planned_start: "2026-02-04T12:00:00+02:00", planned_end: "2026-02-04T14:00:00+02:00",
    source_keys: ["call-source"],
    facts: [{ fact_id: "call-fact", source_key: "call-source", fact_type: "appointment", status: "booked", text: "The doctor will call between 12:00 and 14:00." }],
    patient_display: { patient_title: "Doctor's results call", patient_text: "The doctor will call between 12:00 and 14:00.", preparation: [],
      contact: { mode: "phone", period_label: "Expected call period", who_contacts_whom: "The doctor will call you." } },
  };
  const care = {
    id: "home-care", track_id: "respiratory", activity_type: "care", title: "Home care", status: "active", source_keys: ["care-source"],
    facts: [{ fact_id: "rest-fact", source_key: "care-source", fact_type: "instruction", status: "active", patient_action: true, responsible_party: "patient", text: "Rest and drink fluids." }],
    patient_display: { patient_title: "Home care", patient_text: "Rest and drink fluids.", preparation: [], contact: {} },
  };
  const next = {
    activity_id: call.id, track_id: call.track_id, fact_ids: ["call-fact"], source_keys: ["call-source"],
    status: "booked", bucket: "scheduled", patient_title: call.title, patient_text: call.patient_display.patient_text,
    scheduled_start: call.planned_start, scheduled_end: call.planned_end, preparation: ["Keep your phone nearby."],
    contact: clone(call.patient_display.contact), patient_missed_call_text: "If no one calls by 14:00, ask the clinic nurse to call you back.",
  };
  const action = { activity_id: care.id, track_id: care.track_id, fact_ids: ["rest-fact"], source_keys: ["care-source"],
    status: "active", patient_title: "Home care", patient_text: "Rest and drink fluids.", instruction_lines: ["Rest and drink fluids."], responsibility_label: "You" };
  return {
    patient_id: "home-patient", patient_name: "Home Patient", version: 1, publication_id: "home-publication-1", status: "ready",
    as_of: "2026-02-04T12:04:00+02:00", review_pending: false, update_status: "published",
    summary: { presentation_version: "home-check", knowledge_snapshot_id: "empty-knowledge" },
    tracks: [{ id: "respiratory", title: "Respiratory care", status: "active", current_stage: "treatment", activities: [call, care] }],
    source_documents: {}, report_history: [],
    patient_summary: {
      home: { kind: "result", headline: "OLD: waiting for a report", description: "OLD: previous result summary", track_id: "respiratory" },
      overview: { kind: "care", headline: "Care at home", description: "Your doctor has confirmed the recorded illness.", track_id: "respiratory",
        action: { kind: "recorded", activity_id: care.id, text: "Rest and drink fluids." },
        waiting: { kind: "result", text: "You are waiting for the doctor's explanation.", responsibility_text: "The doctor will explain the result at the arranged call." },
        actions: [clone(action)], next_arrangement: clone(next), arrangements: [clone(next)] },
      today: [action], sections: {}, results: [], recent_completed: [], next_arrangement: clone(next), arrangements: [clone(next)],
    },
  };
}

async function runtime(initial = makeView(), { routes = [route] } = {}) {
  let serverView = clone(initial);
  const sources = initial.tracks.flatMap((track) => track.activities.flatMap((activity) => activity.source_keys.map((key) => ({
    key, revisionId: `${key}-1`, sourcePayload: { documentType: "Care note", content: activity.facts.map((fact) => fact.text).join(" ") },
  }))));
  const dom = new JSDOM(html, { url: "http://localhost/patient/home-patient", runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom, context = dom.getInternalVMContext();
  const errors = [], posts = [];
  window.setInterval = () => 1;
  window.clearInterval = () => {};
  window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; this.setAttribute("open", ""); };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.removeAttribute("open"); this.dispatchEvent(new window.Event("close")); };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    const endpoint = String(url);
    let payload;
    if (endpoint.endsWith("/contacts") && options.method === "POST") {
      posts.push(JSON.parse(options.body)); payload = { request_id: "home-question", status: "received" };
    } else if (endpoint.endsWith("/contacts")) payload = { routes: clone(routes), requests: [], urgent_contacts: [] };
    else if (endpoint.includes("patient-explanations")) payload = { entries: [], sources: [], snapshotId: "empty-knowledge" };
    else if (endpoint.endsWith("/published-sources") || endpoint.endsWith("/sources")) payload = { sources };
    else if (/\/pathway(?:\?|$)/.test(endpoint)) payload = serverView;
    else throw new Error(`Unexpected mocked request: ${endpoint}`);
    return { ok: true, status: 200, json: async () => clone(payload) };
  };
  vm.runInContext(formatSource, context, { filename: "ui/format.js" });
  vm.runInContext(uiSource, context, { filename: "patient-ui.js" });
  vm.runInContext(appSource, context, { filename: "app.js" });
  window.__homeView = clone(initial); window.__homeSources = clone(sources);
  vm.runInContext('state.selectedCase={id:"home-case",patient_id:"home-patient",name:"Home Patient"}; state.patientId="home-patient"; state.view=__homeView; state.sources=__homeSources; renderPathway(); updateControls();', context);
  const settle = async () => { await new Promise((resolve) => setTimeout(resolve, 35)); assert.deepEqual(errors, [], "页面操作不能抛出错误"); };
  await settle();
  return {
    window, posts, document: window.document,
    current: () => window.document.querySelector(".patient-overview .patient-now"),
    next: () => window.document.querySelector("#patient-next-arrangement"),
    stateView: () => JSON.parse(vm.runInContext("JSON.stringify(state.view)", context)),
    publish: async (next) => {
      serverView = clone(next);
      assert.equal(await vm.runInContext("refreshPatient({quiet:true,automatic:true})", context), true, "发布后的正式读取必须成功");
      await settle();
    },
    settle, close: () => window.close(),
  };
}

function buttons(scope, label) {
  return [...scope.querySelectorAll("button")].filter((button) => button.textContent.trim() === label);
}

test("首页以已整理的当前情况为准，保留本人行动、等待及负责方", async (t) => {
  const r = await runtime(); t.after(r.close);
  const current = r.current();
  assert.ok(current);
  assert.match(current.textContent, /Care at home/);
  assert.match(current.textContent, /Your doctor has confirmed the recorded illness/);
  assert.match(current.textContent, /Rest and drink fluids/);
  assert.match(current.textContent, /waiting for the doctor's explanation/);
  assert.match(current.textContent, /doctor will explain the result at the arranged call/);
  assert.doesNotMatch(current.textContent, /OLD:/);
  assert.equal(current.querySelector(".patient-arrangement"), null, "完整下一安排应独立呈现");
  assert.equal(buttons(current, route.label).length, 0, "当前情况不再内嵌第二个回拨入口");
});

test("所有当前状态共用当前情况和下一安排骨架，顺序不随状态改变", async (t) => {
  for (const kind of ["waiting", "result", "assessment", "care", "home_care", "arranged", "corrected"]) {
    await t.test(kind, async (subtest) => {
      const view = makeView(); view.patient_summary.overview.kind = kind;
      const r = await runtime(view); subtest.after(r.close);
      const current = r.current(), next = r.next();
      assert.ok(current && next);
      assert.ok(next.matches(".patient-next-card.patient-arrangement"));
      assert.ok(current.compareDocumentPosition(next) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
      assert.equal(current.contains(next), false);
      assert.equal(r.document.querySelectorAll("#patient-next-arrangement").length, 1);
    });
  }
});

test("当前情况明确没有下一安排时，不从旧字段复活预约", async (t) => {
  const view = makeView();
  Object.assign(view.patient_summary.overview, { kind: "complete", headline: "This follow-up is complete", description: "No further arrangement is recorded.",
    action: {kind: "not_recorded", text: "No new action for you is recorded."}, waiting: null, actions: [], next_arrangement: null, arrangements: [] });
  view.patient_summary.today = [];
  const r = await runtime(view); t.after(r.close);
  assert.match(r.current().textContent, /This follow-up is complete/);
  assert.ok(!r.next().matches(".patient-arrangement"), "无安排说明不能伪装成有效预约");
  assert.equal(r.document.querySelector(".patient-dashboard .patient-arrangement"), null);
  assert.doesNotMatch(r.current().textContent + r.next().textContent, /12:00|14:00|The doctor will call you/);
});

test("当前安排的明确空值单独出现时也阻止另一旧字段复活预约", async (t) => {
  for (const explicitField of ["next_arrangement", "arrangements"]) {
    await t.test(explicitField, async (subtest) => {
      const view = makeView(), current = view.patient_summary.overview;
      delete current.next_arrangement; delete current.arrangements;
      current[explicitField] = explicitField === "next_arrangement" ? null : [];
      const r = await runtime(view); subtest.after(r.close);
      assert.ok(!r.next().matches(".patient-arrangement"));
      assert.equal(r.document.querySelector(".patient-dashboard .patient-arrangement"), null);
      assert.doesNotMatch(r.next().textContent, /12:00|14:00|The doctor will call you/);
    });
  }
});

test("尚无overview的已有整理结果仍显示自己的当前情况和有效安排", async (t) => {
  const view = makeView();
  view.patient_summary.home = clone(view.patient_summary.overview);
  delete view.patient_summary.home.next_arrangement;
  delete view.patient_summary.home.arrangements;
  delete view.patient_summary.overview;
  const r = await runtime(view); t.after(r.close);
  assert.match(r.current().textContent, /Care at home.*Rest and drink fluids/s);
  assert.match(r.next().textContent, /Doctor's results call.*12:00–14:00/s);
});

test("唯一下一安排保留完整来电时段、谁来电、准备和超时办法", async (t) => {
  const r = await runtime(); t.after(r.close);
  const next = r.next();
  assert.equal(r.document.querySelectorAll(".patient-dashboard .patient-arrangement").length, 1);
  assert.match(next.textContent, /Expected call period/);
  assert.match(next.textContent, /12:00–14:00/);
  assert.match(next.textContent, /The doctor will call you/);
  assert.match(next.textContent, /Keep your phone nearby/);
  assert.match(next.textContent, /If no one calls by 14:00/);
  assert.equal(buttons(next, route.label).length, 1);
  assert.doesNotMatch(next.textContent, /T12:00|\+02:00/);
});

test("下一安排的回拨按钮可以发送关于该安排的请求并显示收到确认", async (t) => {
  const r = await runtime(); t.after(r.close);
  buttons(r.next(), route.label)[0].click();
  const dialog = r.document.getElementById("detail-dialog");
  assert.equal(dialog.open, true);
  assert.match(dialog.textContent, /About: Doctor's results call/);
  const input = r.document.getElementById("callback-reason");
  input.value = "No doctor has called me yet.";
  input.closest("form").dispatchEvent(new r.window.Event("submit", {bubbles: true, cancelable: true}));
  await r.settle();
  assert.deepEqual(r.posts, [{route_id: route.route_id, message: "No doctor has called me yet.", activity_id: "results-call"}]);
  assert.match(dialog.textContent, /Your request has been received/);
});

test("无已发布适用服务时仍显示安排，但不借另一病程的护士回拨", async (t) => {
  for (const routes of [[], [{route_id: "diabetes-nurse", label: "Ask diabetes nurse"}]]) {
    await t.test(routes.length ? "只有其它病程渠道" : "没有渠道", async (subtest) => {
      const r = await runtime(makeView(), {routes}); subtest.after(r.close);
      assert.match(r.next().textContent, /12:00–14:00/);
      assert.equal(r.next().querySelector(".patient-contact-button"), null);
    });
  }
});

test("月份待定安排和门诊联系期限分别显示，不虚构日时、地点或方式", async (t) => {
  const view = makeView(), summary = view.patient_summary, next = summary.overview.next_arrangement;
  const call = view.tracks[0].activities[0];
  Object.assign(call, {planned_start: "2026-09", planned_end: null, title: "Diabetes nurse review", track_id: "diabetes"});
  call.patient_display = {patient_title: "Diabetes nurse review", patient_text: "The nurse review is planned for September. The date and time are not recorded.", preparation: [], contact: {mode: "unknown"}};
  Object.assign(next, {patient_title: "Diabetes nurse review", patient_text: call.patient_display.patient_text,
    scheduled_start: "2026-09", scheduled_end: null, preparation: [], contact: {mode: "unknown"}, patient_missed_call_text: null});
  summary.overview.waiting = {text: "The appointment date and time are not recorded yet.",
    responsibility_text: "The diabetes clinic will contact you by 15 August. If you have not heard by then, ask the diabetes nurse to call you."};
  summary.overview.arrangements = [clone(next)];
  summary.arrangements = [clone(next)]; summary.next_arrangement = clone(next);
  const r = await runtime(view, {routes: [{route_id: "diabetes-nurse", label: "Ask diabetes nurse"}]}); t.after(r.close);
  assert.match(r.next().textContent, /Sept(?:ember)? 2026/);
  assert.match(r.next().textContent, /time to be confirmed/);
  assert.doesNotMatch(r.next().textContent, /00:00|12:00|14:00|1 September|1 Sept |The doctor will call|North Health Centre/);
  assert.match(r.current().textContent, /clinic will contact you by 15 August/);
  assert.match(r.current().textContent, /If you have not heard by then/);
});

test("安排正式更新后显示新时段和旧时间失效，待审不提前替换已发布安排", async (t) => {
  const initial = makeView(), r = await runtime(initial); t.after(r.close);
  const pending = clone(initial); pending.review_pending = true; pending.update_status = "under_review";
  await r.publish(pending);
  assert.match(r.next().textContent, /12:00–14:00/);
  const updated = clone(initial); updated.version = 2; updated.publication_id = "home-publication-2";
  const call = updated.tracks[0].activities[0];
  call.source_operations = {"call-source": "reschedule"};
  Object.assign(call, {planned_start: "2026-02-05T10:00:00+02:00", planned_end: "2026-02-05T11:00:00+02:00"});
  const next = updated.patient_summary.overview.next_arrangement;
  Object.assign(next, {scheduled_start: call.planned_start, scheduled_end: call.planned_end,
    patient_text: "The call was moved to tomorrow morning.", patient_missed_call_text: "If no one calls by 11:00, ask the clinic nurse to call you back."});
  updated.patient_summary.overview.arrangements = [clone(next)];
  updated.patient_summary.arrangements = [clone(next)]; updated.patient_summary.next_arrangement = clone(next);
  await r.publish(updated);
  assert.match(r.next().textContent, /10:00–11:00/);
  assert.match(r.next().textContent, /earlier time is no longer active/);
  assert.doesNotMatch(r.next().textContent, /12:00–14:00|by 14:00/);
});

test("首页渲染和联系信息到达不修改传入的医疗事实、当前状态或安排", async (t) => {
  const view = makeView(), before = clone(view), r = await runtime(view); t.after(r.close);
  assert.deepEqual(view, before);
  assert.deepEqual(r.stateView(), before);
});
