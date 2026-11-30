/* 历史页的延迟详情检查：首屏只创建摘要，打开记录后再创建完整正文。 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");

const web = path.join(__dirname, "..", "pathway_generator", "web");
const read = (file) => fs.readFileSync(path.join(web, file), "utf8");
const appSource = read("app.js").replace(/\binitialize\(\);\s*$/, "");
const clone = (value) => JSON.parse(JSON.stringify(value));

function makeView() {
  const events = Array.from({length: 40}, (_, index) => ({
    event_id: `history-${index + 1}`, event_revision: "r1", status: "completed", status_label: "Recorded",
    occurred_at: `2026-02-${String((index % 9) + 1).padStart(2, "0")}T10:00:00+02:00`,
    title: `Recorded care ${index + 1}`,
    claims: [{text: `The care team recorded detail ${index + 1}.`}],
    actions: [{text: `Follow the recorded plan for item ${index + 1}.`}],
    waiting: [{text: "No further result is recorded here."}],
    detail_sections: [{text: "This is the full detail for this care record."}],
    source_keys: [`source-${index + 1}`],
  }));
  return {
    patient_id: "history-patient", patient_name: "History Patient", version: 1, publication_id: "history-publication",
    status: "ready", as_of: "2026-02-10T12:00:00+02:00", summary: {presentation_version: "history-check", knowledge_snapshot_id: "empty"},
    tracks: [{id: "general", title: "Care", status: "active", activities: [{id: "history-activity", title: "History", status: "active", facts: []}]}],
    source_documents: {}, report_history: [],
    patient_content: {schema_version: "1", events},
    patient_summary: {overview: {kind: "care", headline: "Care", description: "Recorded care", actions: [], arrangements: [], next_arrangement: null}, sections: {}, results: [], today: [], arrangements: [], recent_completed: []},
  };
}

function makeLegacyView() {
  const facts = [1, 2, 3].map((index) => ({
    fact_id: `legacy-fact-${index}`,
    source_key: `legacy-source-${index}`,
    fact_type: "instruction",
    text: `Recorded instruction ${index} for this care step.`,
    status: "active",
  }));
  const activity = {
    id: "legacy-activity", title: "Long recorded care step", status: "confirmed", activity_type: "care",
    facts,
    patient_display: {patient_title: "Long recorded care step", patient_text: facts[0].text},
  };
  return {
    patient_id: "history-patient", patient_name: "History Patient", version: 1, publication_id: "history-publication",
    status: "ready", as_of: "2026-02-10T12:00:00+02:00", summary: {presentation_version: "legacy-history-check", knowledge_snapshot_id: "empty"},
    tracks: [{id: "care", title: "Current care", status: "active", activities: [activity], journey: [{
      id: "legacy-event", kind: "completed", status_label: "Recorded by your care team", clinical_time: "2026-02-10T10:00:00+02:00",
      title: "Long recorded care step", activity_ids: [activity.id], explanation_ids: ["legacy-explanation"], highlights: facts.map((fact) => ({
        text: fact.text, activity_id: activity.id, fact_ids: [fact.fact_id], kind: "instruction", status_label: "Recorded",
      })),
    }]}],
    source_documents: {}, report_history: [],
    patient_summary: {
      overview: {kind: "care", headline: "Care", description: "Recorded care", actions: [], arrangements: [], next_arrangement: null},
      sections: {}, results: [], today: [], arrangements: [], recent_completed: [],
      care_team_records: facts.slice(1).map((fact) => ({activity_id: activity.id, fact_ids: [fact.fact_id], source_keys: [fact.source_key], record_role: "implementation_receipt", recorded_at: "2026-02-10T10:00:00+02:00"})),
    },
  };
}

async function runtime({view = makeView()} = {}) {
  const dom = new JSDOM(read("patient.html"), {url: "http://localhost/patient/history-patient/history", runScripts: "outside-only", pretendToBeVisual: true});
  const {window} = dom, context = dom.getInternalVMContext();
  const errors = [];
  window.matchMedia = () => ({matches: true, addEventListener() {}, removeEventListener() {}});
  window.setInterval = () => 1; window.clearInterval = () => {}; window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url) => {
    const endpoint = String(url);
    let payload = endpoint.endsWith("/contacts") ? {routes: [], requests: [], urgent_contacts: []}
      : endpoint.endsWith("/notifications") ? {items: [], unread_count: 0}
      : endpoint.includes("patient-explanations") ? {entries: [], sources: [], snapshotId: "empty"}
      : endpoint.endsWith("/published-sources") ? {sources: []}
      : endpoint.includes("/pathway") ? view : null;
    if (payload === null) throw new Error(`Unexpected request: ${endpoint}`);
    return {ok: true, status: 200, json: async () => clone(payload)};
  };
  vm.runInContext(read("ui/format.js"), context, {filename: "ui/format.js"});
  vm.runInContext(read("patient-ui.js"), context, {filename: "patient-ui.js"});
  vm.runInContext(appSource, context, {filename: "app.js"});
  vm.runInContext(`state.patientId="history-patient"; state.patientPage="history";
    state.selectedCase={id:"history-case",patient_id:"history-patient",name:"History Patient"};
    state.sources=[]; state.view=(${JSON.stringify(view)}); PatientUI.render();`, context);
  await new Promise((resolve) => setTimeout(resolve, 20));
  assert.deepEqual(errors, []);
  return {window, context, document: window.document, close: () => window.close()};
}

test("历史页初始只创建摘要，展开后创建完整记录并保留全部事件", async (t) => {
  const r = await runtime(); t.after(r.close);
  const cards = [...r.document.querySelectorAll(".patient-content-event-card")];
  assert.equal(cards.length, 40);
  assert.equal(r.document.querySelectorAll(".patient-content-event-content").length, 0);
  assert.equal(r.document.querySelectorAll(".patient-content-event-card .patient-source-links").length, 0);
  const first = cards[0].querySelector("details");
  assert.equal(first.open, false);
  first.querySelector("summary").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(first.open, true);
  assert.equal(cards[0].querySelector(".patient-content-event-content").textContent.includes("full detail"), true);
  assert.equal(cards[0].querySelector(".patient-source-links") !== null, true);
  assert.equal(r.document.querySelectorAll(".patient-content-event-card").length, 40);
  vm.runInContext("PatientUI.render()", r.context);
  const reopened = r.document.querySelector('.patient-content-event-card details[data-patient-section*="history-1"]');
  assert.ok(reopened?.open, "重新渲染后仍保留打开的记录");
  assert.match(reopened.textContent, /full detail/);
});

test("人工审核的事件摘要在患者卡片和详情中取代旧生成文案", async (t) => {
  const view = makeView();
  const event = view.patient_content.events[0];
  event.title = "Your foot scan result";
  event.summary = {text:"The scan did not show a bone infection.", fact_ids:["fact-1"], source_revision_refs:[], visibility:"summary"};
  event.claims = [{text:"Old generated wording that must not remain beside the reviewed summary."}];
  const r = await runtime({view}); t.after(r.close);
  const card = r.document.querySelector(".patient-content-event-card");
  assert.match(card.textContent, /Your foot scan result/);
  assert.match(card.textContent, /The scan did not show a bone infection\./);
  assert.doesNotMatch(card.textContent, /Old generated wording/);
  card.querySelector("summary").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const body = card.querySelector(".patient-content-event-content");
  assert.match(body.textContent, /The scan did not show a bone infection\./);
  assert.doesNotMatch(body.textContent, /Old generated wording/);
  const pageLink = card.querySelector('a[data-patient-page="step"]');
  assert.ok(pageLink);
  assert.equal(new URL(pageLink.href).searchParams.get("event_id"),event.event_id);
  vm.runInContext(`state.patientPage="step"; state.patientContentEventId=${JSON.stringify(event.event_id)}; PatientUI.render()`,r.context);
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  assert.match(r.document.querySelector(".patient-step-page").textContent, /The scan did not show a bone infection\./);
  assert.doesNotMatch(r.document.querySelector(".patient-step-page").textContent, /Old generated wording/);
});

test("展开患者就诊记录不会显示被过滤的同住和职业背景", async (t) => {
  const view = makeView();
  view.patient_content.events = [{
    event_id: "foot-triage", event_revision: 1, kind: "contact", status: "recorded",
    status_label: "Recorded by your care team", title: "Foot assessment",
    occurred_time: {value: "2025-10-05T09:20:00+03:00", precision: "instant"},
    planned_time: {value: null, precision: "unknown"}, recorded_at: "2025-10-05T09:20:00+03:00",
    claims: [{text: "A new foot wound was reported.", fact_ids: ["symptom"]}],
    summary: null,
    actions: [{text: "Attend the urgent foot assessment today.", fact_ids: ["appointment"]}],
    waiting: [], historical_plan_details: [],
    changes: [], detail_sections: [{text: "Bring your medicine list and glucose meter.", fact_ids: ["preparation"]}],
    missing_fields: [], source_keys: [], relations: [], fact_ids: ["symptom", "appointment", "preparation"],
    legacy_detail_route: null,
  }];
  const r = await runtime({view}); t.after(r.close);
  const card = r.document.querySelector(".patient-content-event-card");
  assert.match(card.textContent, /A new foot wound was reported/);
  assert.match(card.textContent, /Attend the urgent foot assessment today/);
  assert.doesNotMatch(card.textContent, /lives with her spouse|school catering/i);

  card.querySelector("summary").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const detail = card.querySelector(".patient-content-event-content");
  assert.match(detail.textContent, /What happened/);
  assert.match(detail.textContent, /A new foot wound was reported/);
  assert.match(detail.textContent, /What you need to do/);
  assert.match(detail.textContent, /Attend the urgent foot assessment today/);
  assert.match(detail.textContent, /Bring your medicine list and glucose meter/);
  assert.doesNotMatch(detail.textContent, /lives with her spouse|school catering/i);

  const pageLink = card.querySelector('a[data-patient-page="step"]');
  assert.ok(pageLink);
  vm.runInContext('state.patientPage="step"; state.patientContentEventId="foot-triage"; PatientUI.render()',r.context);
  const page = r.document.querySelector(".patient-step-page");
  assert.match(page.textContent, /A new foot wound was reported/);
  assert.match(page.textContent, /Attend the urgent foot assessment today/);
  assert.doesNotMatch(page.textContent, /lives with her spouse|school catering/i);
});

test("医护审核预览使用人工审核的摘要而不再显示旧自动摘要", async (t) => {
  const r = await runtime(); t.after(r.close);
  const candidate = {patient_content:{
    events_by_id:{"event-1":{event_id:"event-1",kind:"result",clinical_status:"completed",source_refs:[]}},
    copy_by_event_id:{"event-1":{title:"Your foot scan result",summary:{text:"The scan did not show a bone infection."},
      claims:[{text:"Old generated wording that must not be shown."}],actions:[],waiting:[],detail_sections:[],missing_fields:[],validation_issues:[]}},
  }};
  const preview = vm.runInContext(`reviewEventCandidate(${JSON.stringify(candidate)})`, r.context);
  assert.match(preview.textContent, /The scan did not show a bone infection\./);
  assert.doesNotMatch(preview.textContent, /Old generated wording/);
});

test("已结束预约的审核候选把旧行动标成历史，不再显示为患者当前任务", async (t) => {
  const r = await runtime(); t.after(r.close);
  const candidate = {patient_content:{
    events_by_id:{"sample-booking":{event_id:"sample-booking",kind:"appointment",clinical_status:"ended",
      fact_ids:["booking"],source_refs:[{source_key:"arr-flu-sample-fulfilled",source_revision:"fulfilled"}],relations:[]}},
    copy_by_event_id:{"sample-booking":{title:"Sample collection booked",claims:[{text:"Your sample was collected at 09:47.",fact_ids:["booking"]}],
      actions:[{text:"Go to the ground-floor sampling reception.",fact_ids:["booking"]}],waiting:[],detail_sections:[],missing_fields:[],validation_issues:[]}},
  }};

  const preview = vm.runInContext(`reviewEventCandidate(${JSON.stringify(candidate)})`, r.context);

  assert.match(preview.textContent, /Appointment · Ended/);
  assert.match(preview.textContent, /Earlier plan \(not a current patient action\)/);
  assert.doesNotMatch(preview.textContent, /What the patient may need to do/);
  assert.match(preview.textContent, /Go to the ground-floor sampling reception\./);
});

test("同一预约的多个审核事件合并显示全部患者文案和来源", async (t) => {
  const r = await runtime(); t.after(r.close);
  const candidate = {patient_content:{
    events_by_id:{
      "booking":{event_id:"booking",kind:"appointment",clinical_status:"planned",fact_ids:["booking-fact"],
        source_refs:[{source_key:"booking-source",source_revision:"original"}],
        relations:[{kind:"corroborates-same-arrangement",target_event_id:"collection"}]},
      "collection":{event_id:"collection",kind:"procedure",clinical_status:"completed",fact_ids:["collection-fact"],
        source_refs:[{source_key:"collection-source",source_revision:"original"}],relations:[]},
    },
    copy_by_event_id:{
      "booking":{title:"Sample collection",claims:[{text:"A nose sample was booked.",fact_ids:["booking-fact"]}],
        actions:[{text:"Go to the sampling reception.",fact_ids:["booking-fact"]}],waiting:[],detail_sections:[],missing_fields:[],validation_issues:[]},
      "collection":{title:"Sample collected",claims:[{text:"The sample was collected.",fact_ids:["collection-fact"]}],actions:[],waiting:[],
        detail_sections:[{text:"The sample was sent to the laboratory.",fact_ids:["collection-fact"]}],
        missing_fields:[{field:"result_time"}],validation_issues:["Check the linked collection record"]},
    },
  }};

  const preview = vm.runInContext(`reviewEventCandidate(${JSON.stringify(candidate)})`, r.context);

  assert.equal(preview.querySelectorAll(".review-event-item").length, 1);
  assert.match(preview.textContent, /A nose sample was booked\./);
  assert.match(preview.textContent, /The sample was collected\./);
  assert.match(preview.textContent, /Go to the sampling reception\./);
  assert.match(preview.textContent, /The sample was sent to the laboratory\./);
  assert.match(preview.textContent, /booking-source \(original\)/);
  assert.match(preview.textContent, /collection-source \(original\)/);
  assert.match(preview.textContent, /Not recorded: Result time\./);
  assert.match(preview.textContent, /Needs review: Check the linked collection record\./);
});

test("人工清空说明后患者页不回退到旧自动文案", async (t) => {
  const view = makeView();
  const event = view.patient_content.events[0];
  event.title = "Foot scan";
  event.wording_edited = true;
  event.claims = [{text:"Old generated wording that was intentionally removed."}];
  const r = await runtime({view}); t.after(r.close);
  const card = r.document.querySelector(".patient-content-event-card");
  assert.match(card.textContent, /Foot scan/);
  assert.doesNotMatch(card.textContent, /Old generated wording/);
  card.querySelector("summary").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const pageLink = card.querySelector('a[data-patient-page="step"]');
  assert.ok(pageLink);
  vm.runInContext(`state.patientPage="step"; state.patientContentEventId=${JSON.stringify(view.patient_content.events[0].event_id)}; PatientUI.render()`,r.context);
  assert.equal(r.document.getElementById("detail-dialog").open,false);
  assert.doesNotMatch(r.document.querySelector(".patient-step-page").textContent, /Old generated wording/);
});

test("旧格式历史卡片只在展开后创建完整详情并保留护理团队入口", async (t) => {
  const r = await runtime({view: makeLegacyView()}); t.after(r.close);
  const card = r.document.querySelector(".patient-story-card");
  assert.ok(card);
  const collapsedBody = card.querySelector(":scope > details > .patient-story-content");
  assert.ok(collapsedBody, "卡片保留稳定的详情容器");
  assert.equal(collapsedBody.childElementCount, 0, "折叠时详情容器保持为空");
  assert.equal(card.querySelectorAll(":scope > details > .patient-story-content .patient-story-highlights").length, 0);
  assert.equal(card.querySelector("button") === null, true, "折叠卡片不提前创建详情入口");
  assert.equal(card.textContent.includes("Recorded instruction 1"), true);
  assert.equal(card.textContent.includes("Recorded instruction 2"), false);
  const disclosure = card.querySelector("details");
  disclosure.querySelector("summary").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(disclosure.open, true);
  assert.equal(card.querySelector(".patient-story-highlights") !== null, true);
  assert.equal([...card.querySelectorAll("button")].some((button) => button.textContent === "View details"), true);
  assert.equal([...card.querySelectorAll("button")].filter((button) => button.textContent === "View care-team record").length, 2);
  const knowledge = card.querySelector(".patient-story-content .patient-knowledge-slot");
  assert.equal(knowledge?.dataset.explanationIds, "legacy-explanation", "知识入口只在展开后创建");
  [...card.querySelectorAll("button")].find((button) => button.textContent === "View care-team record").click();
  assert.equal(r.document.getElementById("detail-dialog").open, true, "医护记录来源仍在详情层中查看");
  assert.match(r.document.querySelector("#drawer-body").textContent, /Recorded instruction 2/, "内部执行记录在对应的只读详情中显示");
  assert.equal(r.document.querySelector("#drawer-body .patient-source-links") !== null, true, "详情中仍可查看来源入口");
  vm.runInContext("PatientUI.render()", r.context);
  const reopened = r.document.querySelector('.patient-story-card details[data-patient-section*="legacy-event"]');
  assert.ok(reopened?.open, "旧格式卡片重绘后仍保持展开");
  [...reopened.querySelectorAll("button")].filter((button) => button.textContent === "View care-team record")[1].click();
  assert.match(r.document.querySelector("#drawer-body").textContent, /Recorded instruction 3/);
});

test("已结束事项不再显示当前行动，旧安排在展开详情中保留", async (t) => {
  const view = makeView();
  const target = view.patient_content.events[0];
  target.status = "ended";
  target.status_label = "Ended";
  target.actions = [];
  target.historical_plan_details = [{text: "The former dressing plan applied at that time."}];
  view.patient_content.events[1].relations = [{kind: "closes-plan", target_event_id: target.event_id,
    target_event_revision: target.event_revision, evidence_fact_ids: ["closure-fact"]}];
  const r = await runtime({view}); t.after(r.close);
  const first = r.document.querySelector(".patient-content-event-card");
  assert.match(first.textContent, /Ended/);
  assert.match(first.textContent, /not as a task to do now/);
  assert.doesNotMatch(first.textContent, /What you need to do:/);
  first.querySelector("summary").click();
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.match(first.textContent, /Earlier plan details/);
  assert.match(first.textContent, /former dressing plan applied at that time/);
  assert.doesNotMatch(first.textContent, /What you need to do/);
});
