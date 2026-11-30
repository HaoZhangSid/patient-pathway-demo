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
    home: () => window.document.querySelector(".patient-page-home"),
    priorities: () => window.document.querySelector(".patient-home-priorities"),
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

test("首页总能找到完整就医路径，并能直接进入历史页", async (t) => {
  const r = await runtime(); t.after(r.close);
  const section = r.document.querySelector(".patient-home-history-link");
  const link = section?.querySelector('a[data-patient-page="history"]');
  assert.ok(section, "首页应把完整路径入口放在当前情况和行动之后");
  assert.equal(link?.textContent.trim(), "View your full care pathway");
  assert.equal(new URL(link.href).pathname, "/patient/home-patient/history");
  link.click(); await r.settle();
  assert.equal(r.document.getElementById("page-title").textContent, "Care history");
  assert.ok(r.document.querySelector(".patient-page-history .patient-journey"));
});

test("首页把当前行动和安排放在同一张卡，下面直接显示近期记录", async (t) => {
  const view = makeView();
  const events = Array.from({length:8}, (_, index) => ({event_id:`event-${index}`, event_revision:"v1",
    title:`Patient record ${index}`, status:"completed", status_label:"Completed",
    occurred_time:{value:`2026-02-0${index+1}T10:00:00+02:00`,precision:"instant"},
    summary:{text:`Approved summary ${index}.`}}));
  view.patient_content = {schema_version:"patient-history-test", events,
    events_by_id:Object.fromEntries(events.map(event => [event.event_id,event]))};
  const r = await runtime(view); t.after(r.close);
  const focus = r.home().querySelector(".patient-home-next");
  assert.ok(focus.contains(r.priorities()));
  assert.ok(focus.contains(r.next()));
  const timeline = focus.nextElementSibling;
  assert.equal(timeline.querySelector("h2").textContent,"Your current care pathway");
  const cards = [...timeline.querySelectorAll("a.patient-home-timeline-card")];
  assert.deepEqual(cards.map(card => card.querySelector("strong").textContent),
    [7,6,5,4,3,2].map(index => `Patient record ${index}`));
  cards[0].click();
  assert.equal(r.window.location.pathname,"/patient/home-patient/step");
  assert.equal(new URL(r.window.location.href).searchParams.get("event_id"),"event-7");
  assert.equal(r.document.getElementById("detail-dialog").open,false);
  assert.equal(r.document.querySelector(".patient-step-page h1").textContent,"Patient record 7");
  assert.match(r.document.querySelector(".patient-step-content").textContent,/Approved summary 7/);
});

test("取消预约的变化说明写明是哪项安排和原来的时间，并标明已不再有效", async (t) => {
  const view = makeView();
  const cancelled = {activity_id:"doctor-call", kind:"cancelled", patient_title:"Arrangement cancelled",
    patient_text:"This arrangement has been cancelled.", previous_start:"2026-02-11T10:00:00+02:00", previous_end:null,
    scheduled_start:null, scheduled_end:null, source_keys:["call-source"], fact_ids:["call-fact"]};
  view.patient_summary.updates = [clone(cancelled)];
  view.patient_summary.overview.updates = [clone(cancelled)];
  const r = await runtime(view); t.after(r.close);
  const section = r.document.querySelector(".patient-updates");
  assert.ok(section, "首页显示变化说明");
  assert.match(section.textContent, /Cancelled — no longer booked: .*Wednesday 11 February 2026 at 10:00/);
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

test("时间线卡片摘要与标题说同一件事，审核改写的摘要仍优先", async (t) => {
  const view = makeView();
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"booking", event_revision:"v1", title:"Nurse follow-up call booked", status:"cancelled", status_label:"Cancelled",
      occurred_time:{value:"2026-02-04T11:00:00+02:00",precision:"instant"},
      claims:[{text:"The laboratory PCR detected influenza A RNA."}],
      detail_sections:[{text:"Your nurse follow-up appointment was cancelled. No new time has been recorded."}],
      historical_plan_details:[{text:"A nurse follow-up call is arranged for 10 February."}]},
    {event_id:"plan-only", event_revision:"v1", title:"Physician assessment booked", status:"ended", status_label:"Ended",
      occurred_time:{value:"2026-02-04T10:00:00+02:00",precision:"instant"},
      detail_sections:[{text:"You denied shortness of breath."}, {text:"A physician assessment was booked for 4 February."}]},
    {event_id:"reviewed", event_revision:"v1", title:"Nose sample collected", status:"completed", status_label:"Completed",
      occurred_time:{value:"2026-02-04T09:00:00+02:00",precision:"instant"},
      summary:{text:"Reviewed wording chosen by the care team."}},
    {event_id:"unrelated-detail", event_revision:"v1", title:"Blood and urine test booking", status:"planned", status_label:"Planned",
      occurred_time:{value:"2026-02-04T08:00:00+02:00",precision:"instant"},
      detail_sections:[{text:"No fasting was requested for these ordered tests."}], actions:[{text:"Check in at 09:40."}]},
  ]};
  const r = await runtime(view); t.after(r.close);
  const cards = [...r.home().querySelectorAll(".patient-home-timeline-card")];
  assert.match(cards[0].textContent, /nurse follow-up appointment was cancelled/);
  assert.doesNotMatch(cards[0].textContent, /PCR detected/);
  assert.match(cards[1].textContent, /physician assessment was booked/);
  assert.doesNotMatch(cards[1].textContent, /shortness of breath/);
  assert.match(cards[2].textContent, /Reviewed wording chosen by the care team/);
  assert.doesNotMatch(cards[3].textContent, /No fasting/);
});

test("首页按当前事实高亮对应时间线卡", async (t) => {
  const view = makeView();
  view.patient_content = {schema_version:"patient-history-test", events:[
    {event_id:"latest-care", event_revision:"v1", title:"Latest care event", status:"completed", activity_ids:["home-care"],
      occurred_time:{value:"2026-02-04T09:47:00+02:00",precision:"instant"}, fact_ids:["rest-fact"],
      summary:{text:"This is the current care event."}},
    {event_id:"earlier-care", event_revision:"v1", title:"Earlier care event", status:"recorded",
      occurred_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"}, fact_ids:["earlier-fact"],
      summary:{text:"This is an earlier event."}},
  ]};
  const r = await runtime(view); t.after(r.close);
  const cards = [...r.home().querySelectorAll(".patient-home-timeline-card")];
  assert.equal(cards[0].querySelector("strong").textContent, "Latest care event");
  assert.equal(cards[0].classList.contains("is-current"), true);
  assert.equal(cards[0].getAttribute("aria-current"), "step");
  assert.equal(cards[1].classList.contains("is-current"), false);
  assert.equal(cards[0].querySelector("svg").getAttribute("width"), "24");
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
  assert.ok(r.home().querySelector('a[href$="/contact"]'), "结束后仍能找到联系入口");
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
  for (const routes of [[], [{route_id: "diabetes-nurse", label: "Ask diabetes nurse"}]]) {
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
  const r = await runtime(view, {routes: [{route_id: "diabetes-nurse", label: "Ask diabetes nurse"}]}); t.after(r.close);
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
