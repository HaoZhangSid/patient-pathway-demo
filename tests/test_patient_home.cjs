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
const route = { route_id: "health-centre-nurse", label: "Ask the clinic nurse to call", service_name: "North Health Centre", hours: "Weekdays", track_ids: ["respiratory"] };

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

async function runtime(initial = makeView(), { routes = [route], urgentContacts = [], healthCentres = { cities: [] }, providerSites = { sites_by_system: {} } } = {}) {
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
    } else if (endpoint.endsWith("/contacts")) payload = { routes: clone(routes), requests: [], urgent_contacts: clone(urgentContacts) };
    else if (endpoint.endsWith("/api/health-centre-contacts")) payload = healthCentres;
    else if (endpoint.endsWith("/api/provider-sites")) payload = providerSites;
    else if (endpoint.includes("patient-explanations")) payload = { entries: [], sources: [], snapshotId: "empty-knowledge" };
    else if (endpoint.endsWith("/published-sources") || endpoint.endsWith("/sources")) payload = { sources };
    else if (/\/pathway(?:\?|$)/.test(endpoint)) payload = serverView;
    else if (endpoint.endsWith("/api/typical-pathways")) payload = window.__typicalPathways || { pathways: [] };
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
    home: () => window.document.querySelector(".patient-page-home"),
    priorities: () => window.document.querySelector(".patient-home-priorities"),
    next: () => window.document.querySelector("#patient-next-arrangement"),
    stateView: () => JSON.parse(vm.runInContext("JSON.stringify(state.view)", context)),
    publish: async (next) => {
      serverView = clone(next);
      assert.equal(await vm.runInContext("refreshPatient({quiet:true,automatic:true})", context), true, "发布后的正式读取必须成功");
      await settle();
    },
    run: (code) => vm.runInContext(code, context),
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
  assert.match(r.priorities().textContent, /Rest and drink fluids/);
  assert.match(r.priorities().textContent, /waiting for the doctor's explanation/);
  assert.match(r.priorities().textContent, /doctor will explain the result at the arranged call/);
  assert.doesNotMatch(current.textContent, /Rest and drink fluids|waiting for the doctor's explanation/);
  assert.doesNotMatch(r.home().textContent, /OLD:/);
  assert.equal(current.querySelector(".patient-arrangement"), null, "完整下一安排应独立呈现");
  assert.equal(buttons(current, route.label).length, 0, "当前情况不再内嵌第二个回拨入口");
});

test("首页在当前情况旁解释同次评估原因和检测目的", async (t) => {
  const view = makeView();
  view.patient_summary.overview.assessment_context = {
    text: "Why you were assessed: You had fever and breathing symptoms. Why the test was ordered: A PCR test checks the suspected cause.",
    fact_ids: ["assessment", "symptoms", "test-order"],
    source_keys: ["assessment-record"],
  };
  const r = await runtime(view); t.after(r.close);

  const context = r.current().querySelector("details.patient-now-context");
  assert.equal(context.open, false);
  assert.equal(context.querySelector("summary").textContent, "Why you were assessed");
  context.querySelector("summary").click();
  assert.equal(context.open, true);
  assert.match(context.textContent, /Why you were assessed: You had fever and breathing symptoms/);
  assert.match(context.textContent, /Why the test was ordered: A PCR test checks the suspected cause/);
  assert.match(r.next().textContent, /Doctor's results call.*12:00–14:00/s,
    "显示原因不应取代原有的下一步安排");
});

test("首页总能找到完整就医路径，并能直接进入 Pathway 页", async (t) => {
  const r = await runtime(); t.after(r.close);
  const entries = r.document.querySelector(".patient-home-entries");
  const link = entries?.querySelector('a[data-patient-page="history"]');
  assert.ok(entries, "首页应把完整路径入口放在当前情况和行动之后");
  assert.ok(r.home().querySelector(".patient-home-next").compareDocumentPosition(entries) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(link?.textContent.trim(), "View current pathway");
  assert.equal(new URL(link.href).pathname, "/patient/home-patient/history");
  // 2026-12-07 按设计稿首页只留 “View current pathway”；护理说明从底部 Learn 进入。
  assert.equal(entries.querySelectorAll("a").length, 1, "首页入口只有完整路径一项");
  link.click(); await r.settle();
  assert.equal(r.document.getElementById("page-title").textContent, "Your current care pathway");
  assert.ok(r.document.querySelector(".patient-page-history .patient-journey"));
});
test("有已发布步骤时首页卡片显示当前一步，完整记录在 Pathway 页从早到晚列出", async (t) => {
  const view = makeView();
  const events = Array.from({length:8}, (_, index) => ({event_id:`event-${index}`, event_revision:"v1",
    title:`Patient record ${index}`, status:"completed", status_label:"Completed",
    occurred_time:{value:`2026-02-0${index+1}T10:00:00+02:00`,precision:"instant"},
    summary:{text:`Approved summary ${index}.`}}));
  view.patient_content = {schema_version:"patient-history-test", events,
    events_by_id:Object.fromEntries(events.map(event => [event.event_id,event]))};
  const r = await runtime(view); t.after(r.close);
  const focus = r.home().querySelector(".patient-home-next");
  // 有已发布步骤时，首页卡片就是 Pathway 标出的当前一步（都已完成时为最新一步）。
  const card = focus.querySelector(".patient-now-step");
  assert.ok(card);
  assert.equal(card.querySelector(".patient-now-label").textContent, "Current step");
  assert.equal(card.querySelector("h2").textContent, "Patient record 7");
  assert.match(card.textContent, /Approved summary 7/);
  assert.equal(new URL(card.querySelector("a.patient-next-details").href).searchParams.get("event_id"), "event-7");
  assert.equal(r.home().querySelector(".patient-pathway-card"), null, "首页不再堆放时间线（2026-12-03 按 Figma）");
  r.home().querySelector('.patient-home-entries a[data-patient-page="history"]').click(); await r.settle();
  const cards = [...r.document.querySelectorAll("a.patient-pathway-card")];
  assert.deepEqual(cards.map(card => card.querySelector("h3").textContent),
    [0,1,2,3,4,5,6,7].map(index => `Patient record ${index}`), "Pathway 保留全部事件，按 Figma ITERATION3 从早到晚");
  cards[7].click(); await r.settle();
  assert.equal(r.window.location.pathname,"/patient/home-patient/step");
  assert.equal(new URL(r.window.location.href).searchParams.get("event_id"),"event-7");
  assert.equal(r.document.getElementById("detail-dialog").open,false);
  assert.equal(r.document.querySelector(".patient-step-page h1").textContent,"Patient record 7");
  assert.match(r.document.querySelector(".patient-step-content").textContent,/Approved summary 7/);
});
test("首页不再放 What changed 变化说明", async (t) => {
  const view = makeView();
  const cancelled = {activity_id:"doctor-call", kind:"cancelled", patient_title:"Arrangement cancelled",
    patient_text:"This arrangement has been cancelled.", previous_start:"2026-02-11T10:00:00+02:00", previous_end:null,
    scheduled_start:null, scheduled_end:null, source_keys:["call-source"], fact_ids:["call-fact"]};
  view.patient_summary.updates = [clone(cancelled)];
  view.patient_summary.overview.updates = [clone(cancelled)];
  const r = await runtime(view); t.after(r.close);
  assert.equal(r.document.querySelector(".patient-updates"), null, "用户 2026-12-07 要求首页不放 What changed，取消说明在 Updates 通知里");
});

test("“Who is arranging this”只回答由谁安排，不把给患者的指示原文当作负责人", async (t) => {
  for (const [label, text, expected] of [
    ["You", "You were told to check in at 09:40,", null],
    ["Your care team", "The clinic will send the confirmed appointment;", "The clinic will send the confirmed appointment"],
  ]) {
    const view = makeView();
    for (const holder of [view.patient_summary.overview, view.patient_summary]) {
      Object.assign(holder.next_arrangement, {responsibility_label: label, responsibility_text: text,
        contact: {mode: "in_person", period_label: "Appointment time", who_contacts_whom: null}});
      holder.arrangements = [clone(holder.next_arrangement)];
    }
    const r = await runtime(view); t.after(r.close);
    const row = [...r.next().querySelectorAll(".patient-info-row")]
      .find((item) => item.querySelector(".patient-info-label")?.textContent === "Who is arranging this");
    if (expected === null) {
      assert.equal(row, undefined, "责任在患者本人时不显示负责人行");
      assert.doesNotMatch(r.next().textContent, /told to check in at 09:40,/);
    } else {
      assert.equal(row.querySelector(".patient-info-value").textContent, expected, "其他负责方照常显示，去掉断句残留标点");
    }
  }
});

test("Pathway 卡片只显示状态、日期和标题，不把其它事实摘作卡片正文；审核改写的摘要在详情中优先", async (t) => {
  const view = makeView();
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"booking", event_revision:"v1", title:"Nurse follow-up call booked", status:"cancelled", status_label:"Cancelled",
      occurred_time:{value:"2026-02-04T11:00:00+02:00",precision:"instant"},
      claims:[{text:"The laboratory PCR detected influenza A RNA."}],
      detail_sections:[{text:"Your nurse follow-up appointment was cancelled. No new time has been recorded."}]},
    {event_id:"reviewed", event_revision:"v1", title:"Nose sample collected", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T09:00:00+02:00",precision:"instant"},
      claims:[{text:"Earlier generated wording."}], summary:{text:"Reviewed wording chosen by the care team."}},
  ]};
  const r = await runtime(view); t.after(r.close);
  r.document.querySelector('#patient-navigation a[data-patient-page="history"]').click(); await r.settle();
  const cards = [...r.document.querySelectorAll(".patient-pathway-card")];
  assert.equal(cards.length, 2);
  const booking = cards.find((card) => card.textContent.includes("Nurse follow-up call booked"));
  assert.doesNotMatch(booking.textContent, /PCR detected/, "取消的预约卡片不显示同一记录中别的事实");
  assert.match(booking.textContent, /Cancelled/);
  cards.find((card) => card.textContent.includes("Nose sample collected")).click(); await r.settle();
  assert.match(r.document.querySelector(".patient-step-content").textContent, /Reviewed wording chosen by the care team/);
});
test("Pathway 标出当前一步：有已安排未发生的步骤时取最早一个，否则取最新一步", async (t) => {
  const completedOnly = makeView();
  completedOnly.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"earlier-care", event_revision:"v1", title:"Earlier care event", status:"recorded",
      occurred_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"}},
    {event_id:"latest-care", event_revision:"v1", title:"Latest care event", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T09:47:00+02:00",precision:"instant"}},
  ]};
  let r = await runtime(completedOnly); t.after(r.close);
  r.document.querySelector('#patient-navigation a[data-patient-page="history"]').click(); await r.settle();
  let current = r.document.querySelectorAll(".patient-pathway-current");
  assert.equal(current.length, 1);
  assert.equal(current[0].querySelector("h3").textContent, "Latest care event");
  assert.match(current[0].textContent, /Current step/);
  assert.doesNotMatch(current[0].textContent, /Current step ·/);
  assert.ok([...r.document.querySelectorAll("a.patient-pathway-card")].filter((card) => !card.closest(".patient-pathway-current")).every((card) => /Completed step|Upcoming step/.test(card.textContent)));

  const withPlanned = makeView();
  withPlanned.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"done", event_revision:"v1", title:"First contact", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T08:15:00+02:00",precision:"instant"}},
    {event_id:"next", event_revision:"v1", title:"Doctor's appointment", status:"planned", status_label:"Booked",
      planned_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"}},
    {event_id:"later", event_revision:"v1", title:"Nurse call", status:"planned", status_label:"Booked",
      planned_time:{value:"2026-02-10T10:00:00+02:00",precision:"instant"}},
  ]};
  r = await runtime(withPlanned); t.after(r.close);
  r.document.querySelector('#patient-navigation a[data-patient-page="history"]').click(); await r.settle();
  current = r.document.querySelectorAll(".patient-pathway-current");
  assert.equal(current.length, 1);
  assert.equal(current[0].querySelector("h3").textContent, "Doctor's appointment");
  assert.equal(r.document.querySelectorAll(".patient-pathway-upcoming").length, 1, "更晚的已安排步骤显示为以后");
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

test("预约身份不一致时，当前情况仍不会重复下一安排的完整段落", async (t) => {
  const view = makeView();
  const next = view.patient_summary.overview.next_arrangement;
  const appointmentText = next.patient_text;
  Object.assign(view.patient_summary.overview, {
    kind: "arranged", headline: "Your appointment is arranged", description: appointmentText,
    activity_id: "legacy-appointment-identity", fact_ids: ["legacy-appointment-fact"], source_keys: ["legacy-appointment-source"],
    arrangements: [clone(next)], next_arrangement: clone(next),
  });
  view.patient_summary.arrangements = [clone(next)];
  view.patient_summary.next_arrangement = clone(next);
  const r = await runtime(view); t.after(r.close);
  assert.doesNotMatch(r.current().textContent, new RegExp(appointmentText.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
  assert.match(r.next().textContent, /Doctor's results call|12:00–14:00/, "下一安排卡仍保留预约身份和时间");
});

test("同一护士电话被整理成不同活动时，不会同时出现在下一安排和Later arrangements", async (t) => {
  const view = makeView();
  const next = view.patient_summary.overview.next_arrangement;
  const duplicate = clone(next);
  duplicate.activity_id = "duplicate-nurse-call";
  duplicate.fact_ids = ["duplicate-nurse-call-fact"];
  duplicate.source_keys = ["call-source"];
  duplicate.patient_title = next.patient_title;
  const summary = view.patient_summary;
  const later = {...clone(next), activity_id:"nurse-follow-up", fact_ids:["follow-up"], source_keys:["follow-up-source"],
    patient_title:"Nurse follow-up call", scheduled_start:"2026-02-06T10:00:00+02:00", scheduled_end:null};
  summary.overview.arrangements = [clone(next), duplicate, later];
  const r = await runtime(view); t.after(r.close);
  const other = r.document.querySelector(".patient-home-arrangements details");
  assert.equal(other.open, false);
  assert.equal(other.querySelectorAll(".patient-arrangement").length, 1);
  assert.match(other.textContent, /Nurse follow-up call/);
  assert.doesNotMatch(other.textContent, /Doctor's results call/);
  assert.equal(r.document.querySelectorAll("#patient-next-arrangement").length, 1);
});

test("当前情况明确没有下一安排时，不从旧字段复活预约", async (t) => {
  const view = makeView();
  Object.assign(view.patient_summary.overview, { kind: "complete", headline: "This follow-up is complete", description: "No further arrangement is recorded.",
    action: {kind: "not_recorded", text: "No new action for you is recorded."}, waiting: null, actions: [], next_arrangement: null, arrangements: [] });
  view.patient_summary.today = [];
  const r = await runtime(view); t.after(r.close);
  assert.match(r.current().textContent, /This follow-up is complete/);
  assert.match(r.current().textContent, /No further arrangement is recorded/);
  assert.equal(r.next(), null, "没有安排时不再创建占位预约卡");
  assert.equal(r.home().querySelector(".patient-arrangement"), null);
  assert.doesNotMatch(r.home().textContent, /12:00|14:00|The doctor will call you/);
  assert.ok(r.document.querySelector('#patient-navigation a[href$="/contact"]'), "结束后仍能从底部 Contact 栏目找到联系入口");
});

test("预约目录使用明确的预约身份，采样标题无需包含 appointment 一词", async (t) => {
  const view = makeView();
  const next = view.patient_summary.overview.next_arrangement;
  const context = {state:"scheduled", status_label:"Booked", is_current_arrangement:true, historical:false};
  const activity = view.tracks[0].activities[0];
  Object.assign(activity, {title:"Blood and urine collection", activity_type:"test", arrangement_context:context});
  Object.assign(activity.patient_display, {patient_title:"Blood and urine collection", patient_text:"Bring identification and your glucose meter.",
    contact:{}, arrangement_context:context});
  Object.assign(next, {patient_title:"Blood and urine collection", patient_text:"Bring identification and your glucose meter.",
    activity_type:"test", arrangement_context:context, contact:{}});
  view.patient_summary.overview.arrangements = [clone(next), {...clone(next), activity_id:"mentioned-in-note",
    patient_title:"Date mentioned in a care note", schedule_role:"care_note_date"}];
  const r = await runtime(view); t.after(r.close);
  r.home().querySelector('.patient-home-arrangements a[data-patient-page="appointments"]').click();
  await r.settle();
  const directory = r.document.querySelector(".patient-appointments-page");
  assert.match(directory.textContent, /Blood and urine collection/);
  assert.doesNotMatch(directory.textContent, /Date mentioned in a care note/);
  assert.equal(directory.querySelectorAll(".patient-arrangement").length, 1);
});

test("当前安排的明确空值单独出现时也阻止另一旧字段复活预约", async (t) => {
  for (const explicitField of ["next_arrangement", "arrangements"]) {
    await t.test(explicitField, async (subtest) => {
      const view = makeView(), current = view.patient_summary.overview;
      delete current.next_arrangement; delete current.arrangements;
      current[explicitField] = explicitField === "next_arrangement" ? null : [];
      const r = await runtime(view); subtest.after(r.close);
      assert.equal(r.next(), null);
      assert.equal(r.home().querySelector(".patient-arrangement"), null);
      assert.doesNotMatch(r.home().textContent, /12:00|14:00|The doctor will call you/);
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
  assert.match(r.current().textContent, /Care at home/);
  assert.match(r.priorities().textContent, /Rest and drink fluids/);
  assert.match(r.next().textContent, /Doctor's results call.*12:00–14:00/s);
});

test("四项当前任务直接可见，同一活动中的不同事实不会互相覆盖", async (t) => {
  const view = makeView(), summary = view.patient_summary;
  const care = view.tracks[0].activities.find((activity) => activity.id === "home-care");
  const instructions = ["Drink fluids regularly.", "Rest when tired.", "Keep a note of your symptoms.", "Keep the recorded care instructions nearby."];
  const actions = instructions.map((text, index) => ({
    activity_id: care.id, track_id: care.track_id, fact_ids: [`care-fact-${index}`], source_keys: ["care-source"],
    status: "active", patient_title: `Care instruction ${index + 1}`, patient_text: text,
    instruction_lines: [text], responsibility_label: "You",
  }));
  care.facts = actions.map((action) => ({fact_id: action.fact_ids[0], source_key: "care-source", fact_type: "instruction",
    status: "active", patient_action: true, responsible_party: "patient", text: action.patient_text}));
  summary.overview.actions = clone(actions);
  summary.overview.action = {kind: "recorded", activity_id: care.id, fact_ids: actions[0].fact_ids, text: actions[0].patient_text};
  summary.today = [actions[0]];
  const r = await runtime(view); t.after(r.close);
  const tasks = [...r.priorities().querySelectorAll(".patient-task")];
  assert.equal(tasks.length, 4, "当前事实列表不能被旧today或默认三条上限裁减");
  instructions.forEach((text, index) => {
    assert.match(tasks[index].textContent, new RegExp(text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")));
    assert.equal(tasks[index].closest("details:not([open])"), null, "必要当前任务不能藏在默认关闭的折叠中");
  });
});

test("当前任务明确为空时不复活旧today，缺少字段的旧保存结果才回退", async (t) => {
  for (const hasCurrentField of [true, false]) {
    await t.test(hasCurrentField ? "明确空列表" : "旧结果缺少字段", async (subtest) => {
      const view = makeView(), home = view.patient_summary.overview;
      if (hasCurrentField) home.actions = []; else delete home.actions;
      home.action = {kind: "not_recorded", text: "No new patient task is recorded."};
      const r = await runtime(view); subtest.after(r.close);
      if (hasCurrentField) assert.doesNotMatch(r.home().textContent, /Rest and drink fluids/);
      else assert.match(r.priorities().textContent, /Rest and drink fluids/);
    });
  }
});

test("旧结果仅保留单项action时仍能阅读，明确空actions不能复活单项旧行动", async (t) => {
  for (const hasCurrentField of [false, true]) {
    await t.test(hasCurrentField ? "当前明确空列表" : "旧结果只存单项行动", async (subtest) => {
      const view = makeView(), summary = view.patient_summary, home = summary.overview;
      summary.today = []; summary.sections.now = [];
      if (hasCurrentField) home.actions = []; else delete home.actions;
      const r = await runtime(view); subtest.after(r.close);
      if (hasCurrentField) assert.doesNotMatch(r.home().textContent, /Rest and drink fluids/);
      else {
        assert.match(r.priorities().textContent, /Rest and drink fluids/);
        assert.equal(r.home().textContent.split("Rest and drink fluids.").length - 1, 1);
        assert.equal(r.priorities().closest("details:not([open])"), null);
      }
    });
  }
});

test("旧分区的等待说明不能作为当前等待复活，首页只使用已确认当前对象", async (t) => {
  for (const hasCurrentWaiting of [false, true]) {
    await t.test(hasCurrentWaiting ? "有当前等待" : "当前没有等待", async (subtest) => {
      const view = makeView(), home = view.patient_summary.overview;
      home.waiting = hasCurrentWaiting ? {kind: "booking", text: "The clinic is arranging the current review.",
        responsibility_text: "The clinic will send the confirmed appointment."} : null;
      view.patient_summary.sections.waiting = [{activity_id: "old-test", fact_ids: ["old-test-fact"],
        patient_title: "Superseded test request", patient_text: "OLD WAIT: the previous test result has not arrived."}];
      const r = await runtime(view); subtest.after(r.close);
      assert.doesNotMatch(r.home().textContent, /OLD WAIT|Superseded test request/);
      if (hasCurrentWaiting) assert.match(r.priorities().textContent, /clinic is arranging the current review/);
      else assert.equal(r.home().querySelector(".patient-home-waiting"), null);
    });
  }
});

test("当前护理在未来电话前，导语不再重复完整护理指令", async (t) => {
  const r = await runtime(); t.after(r.close);
  const careTask = [...r.priorities().querySelectorAll(".patient-task")].find((task) => /Rest and drink fluids/.test(task.textContent));
  assert.ok(careTask);
  assert.ok(careTask.compareDocumentPosition(r.next()) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(r.current().textContent.includes("Rest and drink fluids"), false);
  assert.equal(r.home().textContent.split("Rest and drink fluids.").length - 1, 1, "同一事实只在当前任务区说明一次");
});

test("没有预约但仍在等报告时，等待内容与负责方直接可见", async (t) => {
  const view = makeView(), home = view.patient_summary.overview;
  Object.assign(home, {kind: "waiting", headline: "Waiting for your test result", description: "A sample has been collected.",
    actions: [], action: {kind: "not_recorded", text: "No new task is recorded."}, next_arrangement: null, arrangements: [],
    waiting: {kind: "result", activity_id: "sample", fact_ids: ["pending-result"], text: "The test result has not been recorded yet.",
      responsibility_text: "The laboratory is processing the sample."}});
  const r = await runtime(view); t.after(r.close);
  assert.equal(r.next(), null);
  assert.match(r.current().textContent, /A sample has been collected/);
  assert.match(r.priorities().textContent, /test result has not been recorded yet/);
  assert.match(r.priorities().textContent, /laboratory is processing the sample/);
  assert.equal(r.priorities().closest("details:not([open])"), null);
  assert.doesNotMatch(r.home().textContent, /12:00|14:00|The doctor will call you/);
});

test("长安排说明搬到对应安排一次，联系期限和未联系时的办法不丢失", async (t) => {
  const view = makeView(), home = view.patient_summary.overview, next = home.next_arrangement;
  const description = "The clinic has put you on its list for a nurse review. The clinic will contact you by 15 August to agree the booking. If you have not heard by then, ask the clinic nurse to call you. A day and time have not yet been agreed.";
  Object.assign(home, {kind: "arranged", headline: "Your next appointment is planned", description,
    activity_id: next.activity_id, fact_ids: next.fact_ids, actions: [], waiting: null,
    action: {kind: "arrangement", activity_id: next.activity_id, fact_ids: next.fact_ids, text: description}});
  Object.assign(next, {patient_title: "Planned nurse review", patient_text: description, scheduled_start: "2026-09", scheduled_end: null,
    contact: {mode: "unknown"}, patient_missed_call_text: null});
  home.arrangements = [clone(next)];
  const r = await runtime(view); t.after(r.close);
  assert.match(r.next().textContent, /clinic will contact you by 15 August/);
  assert.match(r.next().textContent, /If you have not heard by then, ask the clinic nurse/);
  assert.match(r.next().textContent, /day and time have not yet been agreed/);
  assert.equal(r.home().textContent.split("15 August").length - 1, 1);
  assert.doesNotMatch(r.current().textContent, /15 August|If you have not heard/);
});

test("唯一下一安排保留完整来电时段、谁来电、准备和超时办法", async (t) => {
  const r = await runtime(); t.after(r.close);
  const next = r.next();
  assert.equal(r.home().querySelectorAll(".patient-arrangement").length, 1);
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
  for (const routes of [[], [{route_id: "diabetes-nurse", label: "Ask diabetes nurse", track_ids: ["diabetes"]}]]) {
    await t.test(routes.length ? "只有其它病程渠道" : "没有渠道", async (subtest) => {
      const r = await runtime(makeView(), {routes}); subtest.after(r.close);
      assert.match(r.next().textContent, /12:00–14:00/);
      assert.match(r.next().textContent, /If no one calls by 14:00, ask the clinic nurse to call you back/,
        "尚无适用在线渠道时，原记录中的超时联系办法仍应可读");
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
  const r = await runtime(view, {routes: [{route_id: "diabetes-nurse", label: "Ask diabetes nurse", track_ids: ["diabetes"]}]}); t.after(r.close);
  assert.match(r.next().textContent, /Sept(?:ember)? 2026/);
  assert.match(r.next().textContent, /time to be confirmed/);
  assert.doesNotMatch(r.next().textContent, /00:00|12:00|14:00|1 September|1 Sept |The doctor will call|North Health Centre/);
  assert.match(r.priorities().textContent, /clinic will contact you by 15 August/);
  assert.match(r.priorities().textContent, /If you have not heard by then/);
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

test("Figma 对齐：变化框、步骤详情 Clinical Notes、Contact 消息和 Learn 入口卡", async (t) => {
  const view = makeView();
  const events = [
    {event_id:"first", event_revision:"v1", kind:"assessment", title:"First contact", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T08:15:00+02:00",precision:"instant"},
      claims:[{text:"You contacted the health centre."},{text:"A same-day appointment was arranged."}],
      detail_sections:[{text:"Your highest temperature at home was 39.1 C."}]},
    {event_id:"message", event_revision:"v1", kind:"message", title:"Your test result and home care instructions", status:"recorded",
      status_label:"Recorded by your care team", occurred_time:{value:"2026-02-04T12:42:00+02:00",precision:"instant"},
      summary:{text:"Your care team sent your result."}},
    {event_id:"doctor", event_revision:"v2", kind:"appointment", title:"Doctor's appointment", status:"planned", status_label:"Booked",
      planned_time:{value:"2026-02-05T10:00:00+02:00",precision:"instant"},
      changes:[{text:"Your appointment moved from 09:20 to 10:00. The date and place are unchanged."}],
      schedule_change:{previous_start:"2026-02-05T09:20:00+02:00", current_start:"2026-02-05T10:00:00+02:00", date_changed:false, time_changed:true},
      actions:[{text:"Bring identification."}]},
  ];
  view.patient_content = {schema_version:"patient-history-test", events};
  const r = await runtime(view); t.after(r.close);
  const card = r.home().querySelector(".patient-now-step");
  assert.equal(card.querySelector(".patient-now-label").textContent, "Current step");
  const changeBox = card.querySelector(".patient-change-box");
  assert.match(changeBox.textContent, /moved from 09:20 to 10:00/);
  assert.equal(changeBox.querySelector(".patient-change-title").textContent, "Appointment time updated");
  assert.equal(changeBox.querySelector(".patient-change-new strong").textContent, "10:00");
  assert.match(changeBox.textContent, /Previously 9:20/);
  assert.doesNotMatch(changeBox.textContent, /Date unchanged/, "设计稿黄框只写新时间和原时间");
  assert.equal(card.querySelector("a.patient-next-details").textContent.trim(), "View appointment details");

  r.document.querySelector('#patient-navigation a[data-patient-page="history"]').click(); await r.settle();
  assert.match(r.document.querySelector(".patient-pathway-current .patient-change-box").textContent, /moved from 09:20 to 10:00/);
  [...r.document.querySelectorAll("a.patient-pathway-card")].find((item) => item.textContent.includes("First contact")).click(); await r.settle();
  const step = r.document.querySelector(".patient-step-content");
  const sections = [...step.querySelectorAll(":scope > .patient-event-copy h4")].map((h) => h.textContent);
  assert.deepEqual(sections, ["Overview"], "没有概述时用前两句记录做 Overview");
  assert.equal(step.querySelector(":scope > .patient-event-copy p").textContent, "You contacted the health centre. A same-day appointment was arranged.");
  const notes = step.querySelector("details.patient-clinical-notes");
  assert.ok(notes && !notes.open, "其余记录收进默认收起的 Clinical Notes");
  assert.doesNotMatch(notes.textContent, /same-day appointment was arranged/, "Overview 用过的句子不在 Clinical Notes 重复");
  assert.match(notes.textContent, /39\.1 C/);

  r.document.querySelector('#patient-navigation a[data-patient-page="contact"]').click(); await r.settle();
  const messages = [...r.document.querySelectorAll(".patient-message-card")];
  assert.equal(messages.length, 1);
  assert.match(messages[0].textContent, /Your test result and home care instructions/);
  assert.equal(new URL(messages[0].href).searchParams.get("return_to"), "contact");

  r.document.querySelector('#patient-navigation a[data-patient-page="care"]').click(); await r.settle();
  const learnCards = [...r.document.querySelectorAll(".patient-learn-card")];
  assert.ok(learnCards.length >= 1);
  assert.match(learnCards[0].textContent, /Your care instructions/);
  // 用户 2026-12-07：Learn 主页按设计稿只放入口卡，说明内容在独立子页。
  assert.equal(learnCards[0].getAttribute("href"), "/patient/home-patient/learn-instructions");
  assert.equal(r.document.getElementById("learn-care-instructions"), null);
  learnCards[0].click(); await r.settle();
  assert.equal(r.document.querySelector("h1").textContent, "Your care instructions");
  assert.ok(r.document.getElementById("learn-care-instructions"));
  assert.equal(r.document.querySelector('#patient-navigation a[data-patient-page="care"]').getAttribute("aria-current"), "location", "子页仍属于 Learn 栏目");
});

test("Pathway 的可能下一步：只在有匹配诊断时显示，只列最近已记录步骤之后的一般步骤，并写明不是个人计划", async (t) => {
  const view = makeView();
  view.tracks[0].activities[0].facts.push({fact_id:"flu-dx", fact_type:"diagnosis", status:"suspected", concept_keys:["influenza_a"], text:"Influenza A is suspected.", source_key:"call-source"});
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"contact", event_revision:"v1", kind:"contact", title:"First contact", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T08:15:00+02:00",precision:"instant"}, summary:{text:"You called."}},
    {event_id:"visit", event_revision:"v1", kind:"assessment", title:"Doctor's appointment", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"}, summary:{text:"A doctor examined you."}},
  ]};
  const pathways = {pathways:[{pathwayId:"flu", diagnosisConceptKeys:["influenza_a"], sourceUrl:"https://www.terveyskirjasto.fi/dlk00570", sourceLabel:"Terveyskirjasto",
    steps:[{stepId:"contact", title:"Contact about symptoms", doneWhen:{kinds:["contact","assessment"]}},
           {stepId:"assessment", title:"Doctor's assessment", doneWhen:{kinds:["assessment"]}},
           {stepId:"result", title:"Test result", doneWhen:{kinds:["result"]}},
           {stepId:"follow-up", title:"Follow-up if needed", doneWhen:{kinds:["contact"], titlePattern:"follow-up"}}]}]};
  const r = await runtime(view); t.after(r.close);
  r.window.__typicalPathways = pathways;
  r.document.querySelector('#patient-navigation a[data-patient-page="history"]').click(); await r.settle();
  const group = r.document.querySelector(".patient-possible-steps");
  assert.ok(group, "有匹配诊断时显示可能的下一步");
  assert.deepEqual([...group.querySelectorAll(".patient-possible-item strong")].map((item) => item.textContent), ["Test result", "Follow-up if needed"]);
  assert.match(group.textContent, /not a plan made for you/);
  assert.equal(group.querySelector("a").getAttribute("href"), "https://www.terveyskirjasto.fi/dlk00570");
  assert.equal(r.document.querySelectorAll(".patient-pathway-card").length, 2, "一般步骤不混入已记录的经历卡片");

  const withoutDiagnosis = makeView();
  withoutDiagnosis.patient_content = view.patient_content;
  const plain = await runtime(withoutDiagnosis); t.after(plain.close);
  plain.window.__typicalPathways = pathways;
  plain.document.querySelector('#patient-navigation a[data-patient-page="history"]').click(); await plain.settle();
  assert.equal(plain.document.querySelector(".patient-possible-steps"), null, "没有匹配诊断时不显示一般流程");
});

test("已完成且没有概述的步骤，Overview 优先用依据已执行事实的细节，不用“已预约”旧句", async (t) => {
  const view = makeView();
  view.tracks[0].activities[0].facts.push(
    {fact_id:"sample-booked", fact_type:"appointment", status:"booked", text:"Sample booked.", source_key:"call-source"},
    {fact_id:"sample-done", fact_type:"appointment", status:"completed", text:"Sample collected.", source_key:"call-source"});
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"sample", event_revision:"v1", kind:"care", title:"Sample collected for testing", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T09:47:00+02:00",precision:"instant"},
      detail_sections:[{text:"Your sample collection is booked for 09:45.", fact_ids:["sample-booked"]},
                       {text:"A sample was collected at 09:47.", fact_ids:["sample-done"]}]},
  ]};
  const r = await runtime(view); t.after(r.close);
  r.document.querySelector('#patient-navigation a[data-patient-page="history"]').click(); await r.settle();
  r.document.querySelector("a.patient-pathway-card").click(); await r.settle();
  const step = r.document.querySelector(".patient-step-content");
  assert.equal(step.querySelector(":scope > .patient-event-copy p").textContent, "A sample was collected at 09:47.");
  assert.match(step.querySelector("details.patient-clinical-notes").textContent, /booked for 09:45/, "预约原句仍保留在 Clinical Notes");
});

test("尚未发生的预约：首页卡与预约详情用预约时间和该预约自己的地点，不用订约时间", async (t) => {
  const view = makeView();
  view.tracks[0].activities.push({id:"physician-booking", activity_type:"contact", title:"Physician assessment", location:"North Health Centre, main entrance A",
    facts:[{fact_id:"booking-fact", fact_type:"appointment", status:"booked", text:"Physician assessment booked.", source_key:"call-source"}], source_keys:["call-source"]});
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"booking", event_revision:"v1", kind:"appointment", title:"Physician assessment booked", status:"planned", status_label:"Planned",
      occurred_time:{value:"2026-02-04T08:15:00+02:00",precision:"instant"}, planned_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"},
      fact_ids:["booking-fact"], summary:{text:"The nurse booked a doctor's appointment."}},
  ]};
  const r = await runtime(view); t.after(r.close);
  const card = r.home().querySelector(".patient-now-step");
  assert.match(card.textContent, /9:20/);
  assert.doesNotMatch(card.textContent, /8:15/);
  // 设计稿首页卡的 Where 只写地点名；入口等完整指引在预约详情页。
  assert.match(card.textContent, /WhereNorth Health Centre/);
  assert.doesNotMatch(card.textContent, /main entrance A/);
  card.querySelector("a.patient-next-details").click(); await r.settle();
  const page = r.document.querySelector(".patient-step-page");
  assert.equal(page.querySelector(".patient-detail-eyebrow").textContent, "Appointment details");
  assert.match(page.textContent, /Appointment time/i);
  assert.match(page.textContent, /9:20/);
  assert.doesNotMatch(page.textContent, /8:15/, "订约时间不当作就诊时间");
  assert.match(page.querySelector(".patient-appointment-place").textContent, /^North Health Centre$/);
  assert.match(page.textContent, /Main entrance A/, "预约详情保留完整入口指引");
  assert.ok(page.querySelector("a.patient-detail-close[data-patient-page=home]"), "预约详情右上角关闭回到首页");
});

test("设计稿首页：有医护发来的未读消息时显示消息卡，Contact 图标带小圆点；读过后都消失", async (t) => {
  const view = makeView();
  view.tracks[0].activities.push({id:"message-activity", activity_type:"contact", title:"Result message",
    facts:[{fact_id:"message-fact", fact_type:"communication", status:"completed", text:"Your care team sent your result.", source_key:"message-source"}], source_keys:["message-source"]});
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"first", event_revision:"v1", kind:"assessment", title:"First contact", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T08:15:00+02:00",precision:"instant"}, claims:[{text:"You contacted the health centre."}]},
    {event_id:"message", event_revision:"v1", kind:"message", title:"Your test result and home care instructions", status:"recorded",
      status_label:"Recorded by your care team", occurred_time:{value:"2026-02-04T12:42:00+02:00",precision:"instant"},
      activity_ids:["message-activity"], source_keys:["message-source"], summary:{text:"Your care team sent your result."}},
  ]};
  const r = await runtime(view); t.after(r.close);
  const contact = () => r.document.querySelector('#patient-navigation a[data-patient-page="contact"]');
  assert.equal(r.home().querySelector(".patient-home-unread-message"), null, "没有未读消息时不显示");
  assert.equal(contact().classList.contains("has-unread-message"), false);
  // 通知只带活动 ID（真实通知常见的情况）时，也要找回对应的消息步骤。
  r.run('state.notifications={patient_id:"home-patient",items:[{notification_id:"n1",kind:"message",activity_id:"message-activity",title:"Message from your care team"}]}; renderPathway(); updateControls();');
  await r.settle();
  const unread = r.home().querySelector(".patient-home-unread-message");
  assert.ok(unread, "未读消息卡出现在首页");
  assert.equal(unread.querySelector("h2").textContent, "You have an unread message");
  const card = unread.querySelector("a.patient-message-card");
  assert.match(card.textContent, /Your test result and home care instructions/);
  assert.equal(new URL(card.href).searchParams.get("event_id"), "message");
  assert.equal(new URL(card.href).searchParams.get("return_to"), "home");
  assert.equal(contact().classList.contains("has-unread-message"), true, "Contact 图标带未读小圆点");
  r.run('state.notifications.items[0].read_at="2026-02-04T13:00:00+02:00"; renderPathway(); updateControls();');
  await r.settle();
  assert.equal(r.home().querySelector(".patient-home-unread-message"), null, "读过后首页不再显示");
  assert.equal(contact().classList.contains("has-unread-message"), false);
});

test("设计稿 Contact：紧急求助按全国号码显示固定名称和说明，卫生站按城市列出并可直接拨打或发短信", async (t) => {
  const healthCentres = {cities:[
    {cityId:"jyvaskyla", name:"Jyväskylä", services:[
      {serviceId:"a", name:"Kyllö Health Centre, Jyväskylä", openingHours:["Monday–Friday 8:00–16:00"], phones:[{number:"014 266 2011"}]},
      {serviceId:"b", name:"Palokka Health Centre, Jyväskylä", openingHours:["Monday–Friday 8:00–15:00 (non-urgent matters)"],
        phones:[{label:"Surnames beginning with A–Manninen", number:"014 336 6146"}, {label:"Surnames beginning with Manniola–Ö", number:"014 336 6147"}]},
      {serviceId:"c", name:"Appointment booking service for people with hearing impairments", note:"Text messages.", phones:[{number:"050 303 7722", channel:"sms"}]}]},
    {cityId:"other", name:"Other town", services:[{serviceId:"d", name:"Other Health Centre", phones:[{number:"014 000 0001"}]}]}]};
  const r = await runtime(makeView(), {healthCentres,
    urgentContacts:[{number:"116117", label:"Urgent medical advice"}, {number:"112", label:"Life-threatening emergency"}]}); t.after(r.close);
  r.document.querySelector('#patient-navigation a[data-patient-page="contact"]').click(); await r.settle(); await r.settle();
  const urgent = r.document.querySelector("#patient-urgent-slot");
  assert.equal(urgent.querySelector("h2").textContent, "Need urgent help?");
  const rows = [...urgent.querySelectorAll(".patient-urgent-row")].map((row) => [row.querySelector(".patient-urgent-label").textContent,
    row.querySelector(".patient-urgent-description").textContent, row.querySelector("a").getAttribute("href")]);
  assert.deepEqual(rows, [["Medical Helpline", "When you need urgent care after hours", "tel:116117"], ["Emergency", "When you need emergency help", "tel:112"]]);
  const section = r.document.querySelector("#patient-health-centres");
  assert.ok(urgent.compareDocumentPosition(section) & r.window.Node.DOCUMENT_POSITION_FOLLOWING, "卫生站一节在紧急求助之后");
  assert.equal(section.querySelector("h2").textContent, "Contact information for health centers");
  const select = section.querySelector("select");
  assert.equal(select.value, "jyvaskyla");
  const cards = () => [...section.querySelectorAll(".patient-health-card")];
  assert.equal(cards().length, 3);
  assert.match(cards()[0].textContent, /Opening hoursMonday–Friday 8:00–16:00/);
  assert.deepEqual([...cards()[1].querySelectorAll("a")].map((a) => a.getAttribute("href")), ["tel:0143366146", "tel:0143366147"]);
  assert.match(cards()[1].textContent, /Surnames beginning with A–Manninen/);
  assert.equal(cards()[2].querySelector("a").getAttribute("href"), "sms:0503037722", "听障预约服务用短信");
  select.value = "other"; select.dispatchEvent(new r.window.Event("change"));
  assert.deepEqual(cards().map((card) => card.querySelector("h3").textContent), ["Other Health Centre"]);
});

test("预约详情：预约系统的短条目代替同义长句，楼层图可在本页全屏放大并关闭", async (t) => {
  const view = makeView();
  view.source_documents = { "call-source": { source_identity: ["system-north"] } };
  view.tracks[0].activities.push({id:"physician-booking", activity_type:"contact", title:"Physician assessment", location:"North Health Centre, main entrance A, ground floor",
    facts:[{fact_id:"booking-fact", fact_type:"appointment", status:"booked", text:"Physician assessment booked.", source_key:"call-source",
      scheduled_start:"2026-02-04T09:20:00+02:00", arrival_time:"2026-02-04T09:10:00+02:00",
      details:[{name:"bringItems", value:'["Your identification","List of medication"]'},
               {name:"preparationItems", value:'["You do not need to fast"]'},
               {name:"clinician", value:"Doctor Matti Korhonen"}]}], source_keys:["call-source"]});
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"booking", event_revision:"v1", kind:"appointment", title:"Doctor's appointment", status:"planned", status_label:"Planned",
      occurred_time:{value:"2026-02-04T08:15:00+02:00",precision:"instant"}, planned_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"},
      fact_ids:["booking-fact"], actions:[{text:"Bring your identification and a list of your medicines."}, {text:"No fasting is needed."}]},
  ]};
  const providerSites = { sites_by_system: { "system-north": { sites: [{ name: "North Health Centre", streetAddress: "Esimerkkikatu 35",
    postalCode: "12345", city: "Jyväskylä", floorPlans: [{ floor: "Ground floor", asset: "/ui/sites/plan.png" }] }] } } };
  const r = await runtime(view, { providerSites }); t.after(r.close);
  r.home().querySelector("a.patient-next-details").click(); await r.settle();
  const page = r.document.querySelector(".patient-step-page");
  const section = (label) => [...page.querySelectorAll(".patient-appointment-section")].find((item) => item.querySelector("h2").textContent === label);
  assert.deepEqual([...section("Bring with you").querySelectorAll("li")].map((li) => li.textContent), ["Your identification", "List of medication"]);
  assert.deepEqual([...section("How to prepare for the appointment").querySelectorAll("li")].map((li) => li.textContent), ["You do not need to fast"]);
  assert.match(section("Healthcare professional").textContent, /Doctor Matti Korhonen/);
  assert.doesNotMatch(page.querySelector(".patient-step-content").textContent.split("Clinical Notes")[0], /a list of your medicines/, "长句不再在小节里重复");
  assert.equal(page.querySelector(".patient-appointment-address").textContent, "Esimerkkikatu 35, 12345 Jyväskylä");
  const zoom = page.querySelector(".patient-site-plan-zoom");
  assert.equal(zoom.getAttribute("aria-label"), "View larger floor plan");
  zoom.click();
  const viewer = r.document.querySelector(".patient-plan-viewer[role=dialog]");
  assert.ok(viewer, "放大按钮在本页打开全屏查看，不另开窗口");
  assert.equal(viewer.querySelector("img").getAttribute("src"), "/ui/sites/plan.png");
  viewer.querySelector("img").click();
  assert.ok(viewer.classList.contains("is-zoomed"), "点图放大");
  viewer.querySelector(".patient-plan-viewer-close").click();
  assert.equal(r.document.querySelector(".patient-plan-viewer"), null);
  assert.equal(r.document.activeElement, zoom, "关闭后焦点回到放大按钮");
});

test("电话预约详情：时间段叫 Call window，求助句单列 When to seek help，没接到电话的办法归到 Changes or questions", async (t) => {
  const view = makeView();
  view.tracks[0].activities.push({id:"call-booking", activity_type:"contact", title:"Nurse follow-up call", location:"Telephone",
    contact:{mode:"phone", period_label:"Call window", how:"The nurse will call you."},
    facts:[{fact_id:"call-fact", fact_type:"appointment", status:"booked", text:"Nurse call booked.", source_key:"call-source",
      scheduled_start:"2026-02-10T10:00:00+02:00", scheduled_end:"2026-02-10T11:00:00+02:00"}], source_keys:["call-source"]});
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"call", event_revision:"v1", kind:"appointment", title:"Nurse follow-up call", status:"planned", status_label:"Planned",
      occurred_time:{value:"2026-02-04T12:25:00+02:00",precision:"instant"}, planned_time:{value:"2026-02-10T10:00:00+02:00",precision:"instant"},
      fact_ids:["call-fact"], waiting:[{text:"You are waiting for the nurse's call."}],
      actions:[{text:"Contact your health centre if you feel worse overall."}, {text:"Contact your health centre if you develop trouble breathing."},
        {text:"Use this care record to ask a nurse to call you back if you have not received the call by 11:00."}]},
  ]};
  const r = await runtime(view); t.after(r.close);
  r.home().querySelector("a.patient-next-details").click(); await r.settle();
  const page = r.document.querySelector(".patient-step-page");
  const labels = [...page.querySelectorAll(".patient-appointment-label")].map((h) => h.textContent);
  assert.equal(labels[0], "Call window");
  const section = (label) => [...page.querySelectorAll(".patient-appointment-section")].find((item) => item.querySelector("h2").textContent === label);
  assert.deepEqual([...section("When to seek help").querySelectorAll("li")].map((li) => li.textContent),
    ["You feel worse overall.", "You develop trouble breathing."]);
  assert.match(section("Changes or questions").textContent, /have not received the call/);
  assert.equal(section("How to prepare for the appointment"), undefined, "求助句不放进准备事项");
  assert.doesNotMatch(page.textContent, /What happens next\?/, "预约详情不重复 What happens next");
});
