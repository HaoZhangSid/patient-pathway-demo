/* 护理专页的实际 DOM 行为检查：运行正式前端，不启动服务、模型或数据库。
 * 这里的陌生药物和护理事项仅用于验证呈现边界，不代表临床用法或完整病例。
 * 通过 NODE_PATH 使用系统临时目录中的 jsdom；布局和真实阅读另行验收。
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

function instruction(id, title, text, options = {}) {
  const state = options.state || "current";
  return {
    activity_id: options.activityId || id, track_id: "general", fact_ids: [id], source_keys: [`source-${options.activityId || id}`],
    activity_type: options.type || "care", item_type: options.type === "medication" ? "medication" : "care_plan",
    status: state === "conditional" ? "conditional" : "active", patient_title: title, patient_text: text,
    instruction_lines: [text], responsibility_label: "You", patient_action: true, responsible_party: "patient",
    applicability: { state, ...(options.temporalId ? { temporal_item_ids: [options.temporalId] } : {}) },
    ...(state === "conditional" ? { conditional: true } : {}),
    ...(options.medicine ? { medicine_summary: options.medicine } : {}),
  };
}

function medicine(id, name, state = "current") {
  const item = instruction(id, name, state === "conditional" ? "Only if the recorded pain condition applies." : `Recorded instruction for ${name}.`, {
    type: "medication", state,
    medicine: {
      prescription_fact_id: id, named_medicine: name, strength: "10 mg", dose: "One tablet",
      schedules: [{ state, kind: "regular", text: state === "upcoming" ? "From the recorded future date, every morning." : "Every morning, as recorded." }],
      precautions: ["Follow the precautions written in this test record."],
    },
  });
  if (state === "upcoming") item.scheduled_start = "2026-02-10T09:00:00+02:00";
  if (state === "ended") item.history_only = true;
  return item;
}

function makeView() {
  const currentMedicine = medicine("current-medicine", "Current example medicine");
  const care = [
    instruction("care-one", "Check the dressing", "Check the dressing as recorded.", { activityId: "shared-care-note" }),
    instruction("care-two", "Protect the foot", "Protect the foot using the recorded method.", { activityId: "shared-care-note" }),
    instruction("care-three", "Record your measurements", "Record the measurements requested by your care team."),
    instruction("care-four", "Keep the supplies ready", "Keep the listed supplies ready for the next care visit."),
  ];
  const ongoing = instruction("long-term-care", "Continue the recorded monitoring", "Continue the recorded home monitoring plan.");
  ongoing.instruction_lines.push("Use the recorded urgent help plan if the stated condition occurs.");
  const conditionalMedicine = medicine("conditional-medicine", "Conditional example medicine", "conditional");
  conditionalMedicine.instruction_context = { context_items: [
    { fact_id: "conditional-safety", patient_text: "Do not use another product containing the same recorded ingredient." },
    { fact_id: "conditional-contact", patient_text: "Ask the clinic nurse if the recorded condition or dose is unclear." },
  ] };
  const conditionalCare = instruction("conditional-care", "Use the backup monitoring plan", "Only while the recorded sensor is unavailable, use the backup monitoring plan.", { state: "conditional" });
  const futureMedicine = medicine("future-medicine", "Future example medicine", "upcoming");
  const endedMedicine = medicine("ended-medicine", "Ended example medicine", "ended");
  endedMedicine.applicability.reason = "recorded_instruction_ended";
  const view = {
    patient_id: "care-patient", patient_name: "Care Patient", version: 1, publication_id: "care-publication-1",
    status: "ready", review_pending: false, update_status: "published", as_of: "2026-02-04T12:00:00+02:00",
    summary: { presentation_version: "care-page-check", knowledge_snapshot_id: "empty" },
    tracks: [], source_documents: {}, report_history: [],
    patient_summary: {
      overview: { kind: "care", headline: "Your ongoing care continues", description: "Your shared record contains current care instructions.",
        actions: [currentMedicine, ...care], arrangements: [], next_arrangement: null },
      today: clone([currentMedicine, ...care]),
      sections: { now: [], ongoing: [clone(care[0]), ongoing], conditional: [conditionalMedicine, conditionalCare], information: [] },
      results: [], arrangements: [], recent_completed: [], upcoming_instructions: [futureMedicine], ended_instructions: [endedMedicine],
      current_information_gaps: [{
        activity_id: "medicine-to-check", fact_ids: ["missing-dose"], patient_title: "Medicine details to check",
        patient_text: "The medicine name and dose are not recorded. Ask the clinic nurse before relying on this instruction.",
        missing_fields: ["medicine_name", "dose"],
        question_context: { gap_id: "medicine-gap-1", gap_revision: "gap-r1", instruction_title: "Medicine details to check", recorded_at: "2026-02-04T11:00:00+02:00" },
      }],
      unresolved_information_gaps: [],
    },
  };
  buildActivities(view);
  return view;
}

function buildActivities(view) {
  const summary = view.patient_summary;
  const items = [
    ...list(summary.overview?.actions), ...list(summary.home?.actions), ...list(summary.today),
    ...Object.values(summary.sections || {}).flatMap(list), ...list(summary.upcoming_instructions), ...list(summary.ended_instructions),
  ];
  const byActivity = new Map();
  for (const item of items) {
    if (!item.activity_id) continue;
    if (!byActivity.has(item.activity_id)) byActivity.set(item.activity_id, {
      id: item.activity_id, track_id: "general", activity_type: item.activity_type, title: item.patient_title, status: "active",
      source_keys: [`source-${item.activity_id}`], facts: [],
      patient_display: { patient_title: item.patient_title, patient_text: `PARENT ACTIVITY: ${item.patient_title}`, preparation: [], contact: {} },
    });
    const activity = byActivity.get(item.activity_id);
    for (const factId of item.fact_ids || []) {
      if (activity.facts.some((fact) => fact.fact_id === factId)) continue;
      activity.facts.push({ fact_id: factId, source_key: `source-${item.activity_id}`, fact_type: "instruction", status: "active",
        text: item.instruction_lines.join(" "), patient_action: true, responsible_party: "patient" });
    }
  }
  // 保留一份历史活动时，护理页的局部空态不能误用整位患者的“尚未分享资料”。
  if (!byActivity.size) byActivity.set("historical-contact", { id: "historical-contact", track_id: "general", activity_type: "contact",
    title: "Previous contact", status: "completed", source_keys: ["history-source"], facts: [], patient_display: {} });
  view.tracks = [{ id: "general", title: "Internal technical grouping", status: "active", current_stage: "ongoing", activities: [...byActivity.values()] }];
}

const list = (value) => Array.isArray(value) ? value : [];

async function runtime(initial = makeView(), { playback = false } = {}) {
  const url = playback
    ? "http://localhost/patient/care-patient/playback?step=4&mode=source&playback_id=care-patient%3Asource-history%3Aabc&review_session=care-review&section=learn-instructions"
    : "http://localhost/patient/care-patient/learn-instructions";
  const dom = new JSDOM(read("patient.html"), { url, runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom, context = dom.getInternalVMContext();
  const errors = [], requests = [];
  window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
  window.setInterval = () => 1; window.clearInterval = () => {}; window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  const sources = initial.tracks.flatMap((track) => track.activities.map((activity) => ({
    key: activity.source_keys[0], revisionId: "source-r1", sourcePayload: { documentType: "Care note", content: activity.facts.map((fact) => fact.text).join("\n") },
  })));
  window.fetch = async (url, options = {}) => {
    const endpoint = String(url); requests.push({ endpoint, method: options.method || "GET" });
    if (options.method && options.method !== "GET") throw new Error(`护理页面查看不能写入：${endpoint}`);
    let payload;
    if (endpoint.endsWith("/contacts")) payload = { routes: [], requests: [], urgent_contacts: [] };
    else if (endpoint.includes("patient-explanations")) payload = { entries: [], sources: [], snapshotId: "empty" };
    else if (endpoint.endsWith("/published-sources")) payload = { sources };
    else if (endpoint.endsWith("/notifications")) payload = { notifications: [], unread_count: 0 };
    else if (/\/pathway(?:\?|$)/.test(endpoint)) payload = initial;
    else throw new Error(`未约定的模拟读取：${endpoint}`);
    return { ok: true, status: 200, json: async () => clone(payload) };
  };
  vm.runInContext(read("ui/format.js"), context, { filename: "ui/format.js" });
  vm.runInContext(read("patient-ui.js"), context, { filename: "patient-ui.js" });
  vm.runInContext(appSource, context, { filename: "app.js" });
  const run = (source) => vm.runInContext(source, context);
  window.__careView = clone(initial); window.__careSources = sources; window.__carePlayback = playback;
  run(`state.patientId="care-patient"; state.patientPage="learn-instructions";
    state.selectedCase={id:"care-case",patient_id:"care-patient",name:"Care Patient"};
    state.view=__careView; state.sources=__careSources;
    if (__carePlayback) { state.playbackReadOnly=true; state.playbackMode=true; state.playbackStep=4;
      state.playbackKind="source"; state.playbackManifest={playback_id:"care-patient:source-history:abc"}; }
    PatientUI.render();`);
  const settle = async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
    assert.deepEqual(errors, [], "患者护理操作不能抛出错误");
  };
  await settle();
  return {
    window, document: window.document, run, requests, settle,
    page: () => window.document.querySelector(".patient-page-care"),
    // 详情已改为整页阅读；仍兼容少数保留弹窗的入口。
    body: () => window.document.querySelector(".patient-step-page .patient-detail-content") || window.document.getElementById("drawer-body"),
    close: () => window.close(),
  };
}

function heading(scope, text, level = "h2") {
  return [...scope.querySelectorAll(level)].find((element) => element.textContent.trim() === text) || null;
}

function section(scope, text) {
  const title = heading(scope, text);
  assert.ok(title, `应有独立h2栏目：${text}`);
  return title.closest("section") || title.parentElement;
}

function card(scope, title) {
  const label = heading(scope, title, "h3,h4");
  assert.ok(label, `应显示具体护理事项：${title}`);
  return label.closest("article,li") || label.parentElement;
}

function assertDirectlyReadable(element) {
  assert.equal(element.closest("details:not([open])"), null, "当前必要说明不能在关闭的details里");
  assert.equal(element.closest("[hidden]"), null, "当前必要说明不能被hidden隐藏");
}

function openInstructions(runtime, card) {
  const link = [...card.querySelectorAll("button,a")].find((item) => /Read full instructions/.test(item.textContent));
  assert.ok(link, "具体事项应能打开完整护理说明");
  link.click();
  assert.equal(runtime.document.getElementById("detail-dialog").open, false, "护理详情使用整页阅读");
  assert.ok(runtime.document.querySelector(".patient-generic-detail-page, .patient-step-page"));
}

test("护理说明子页只有一个主标题，待确认信息优先，当前护理和药物各用h2", async (t) => {
  const r = await runtime(); t.after(r.close);
  assert.equal(r.document.querySelectorAll("h1").length, 1);
  assert.equal(r.document.querySelector("h1").textContent, "Your care instructions");
  assert.equal(r.document.querySelector(".patient-learn-subpage .patient-step-back").getAttribute("href"), "/patient/care-patient/care", "子页可返回 Learn");
  const page = r.page(); assert.ok(page);
  assert.equal([...page.querySelectorAll("h2,h3")].some((title) => ["Learn", "My care", "What you need to do"].includes(title.textContent.trim())), false);
  const check = section(page, "Instructions to check"), medicines = section(page, "Current medicines"), care = section(page, "Current care");
  assert.ok(check.compareDocumentPosition(medicines) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.ok(check.compareDocumentPosition(care) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.match(check.textContent, /medicine name and dose are not recorded/);
  assert.match(check.textContent, /Ask the clinic nurse/);
  assertDirectlyReadable(check);
  assert.doesNotMatch(medicines.textContent, /Medicine details to check/);
});

test("所有当前护理直接可见，不再限制前三条，长期护理也不整组折叠", async (t) => {
  const r = await runtime(); t.after(r.close);
  const current = section(r.page(), "Current care");
  for (const title of ["Check the dressing", "Protect the foot", "Record your measurements", "Keep the supplies ready", "Continue the recorded monitoring"]) {
    const item = card(current, title); assertDirectlyReadable(item);
    const text = item.querySelector(".patient-bullets, .patient-body");
    assert.ok(text); assertDirectlyReadable(text);
    if (title === "Continue the recorded monitoring") {
      assert.match(text.textContent, /Continue the recorded home monitoring plan/);
      assert.match(text.textContent, /Use the recorded urgent help plan/);
    }
  }
  assert.equal([...current.querySelectorAll("h3,h4")].filter((title) => title.textContent === "Check the dressing").length, 1,
    "同一个事实同时在today和ongoing只显示一次");
  assert.doesNotMatch(r.page().textContent, /Ongoing internal technical grouping/);
});

test("同一活动的不同护理事实都保留，详情不会打开另一条事实的整卡内容", async (t) => {
  const initial = makeView();
  // 将第二项放在ongoing，第一项留在当前行动，复现整卡activity_id排重的风险。
  const second = clone(initial.patient_summary.overview.actions.find((item) => item.fact_ids.includes("care-two")));
  initial.patient_summary.overview.actions = initial.patient_summary.overview.actions.filter((item) => !item.fact_ids.includes("care-two"));
  initial.patient_summary.today = clone(initial.patient_summary.overview.actions);
  initial.patient_summary.sections.ongoing.push(second);
  const r = await runtime(initial); t.after(r.close);
  const current = section(r.page(), "Current care");
  assertDirectlyReadable(card(current, "Check the dressing"));
  const secondCard = card(current, "Protect the foot"); assertDirectlyReadable(secondCard);
  openInstructions(r, secondCard); await r.settle();
  assert.match(r.body().textContent, /Protect the foot using the recorded method/);
  assert.doesNotMatch(r.body().textContent, /Check the dressing as recorded/);
  assert.doesNotMatch(r.body().textContent, /could not be found|no longer available|PARENT ACTIVITY:/i);
});

test("明确空today不能从旧now复活行动，ongoing的真实当前说明仍保留", async (t) => {
  const initial = makeView(), summary = initial.patient_summary;
  delete summary.overview.actions; summary.today = [];
  summary.sections.now = [instruction("stale", "OLD now instruction", "OLD instruction must not return.")];
  summary.sections.ongoing = [instruction("still-current", "Recorded ongoing care", "The ongoing instruction remains recorded.")];
  buildActivities(initial);
  const r = await runtime(initial); t.after(r.close);
  assert.doesNotMatch(r.page().textContent, /OLD now instruction|OLD instruction/);
  assertDirectlyReadable(card(section(r.page(), "Current care"), "Recorded ongoing care"));
});

test("新格式明确空actions压过旧today，旧格式仍依次兼容today和now", async (t) => {
  for (const variant of ["overview", "home", "legacy-today", "legacy-now"]) {
    await t.test(variant, async (subtest) => {
      const initial = makeView(), summary = initial.patient_summary;
      summary.sections.ongoing = [];
      summary.sections.now = [instruction("legacy", "Legacy current instruction", "The legacy current instruction is still available.")];
      if (variant === "legacy-now") { delete summary.overview.actions; delete summary.today; }
      else if (variant === "legacy-today") { delete summary.overview.actions; }
      else {
        summary.overview.actions = [];
        if (variant === "home") { summary.home = summary.overview; delete summary.overview; }
      }
      buildActivities(initial);
      const r = await runtime(initial); subtest.after(r.close);
      if (variant === "legacy-now") assertDirectlyReadable(card(section(r.page(), "Current care"), "Legacy current instruction"));
      else if (variant === "legacy-today") {
        assertDirectlyReadable(card(section(r.page(), "Current care"), "Check the dressing"));
        assert.doesNotMatch(r.page().textContent, /Legacy current instruction/);
      }
      else assert.doesNotMatch(r.page().textContent, /Current example medicine|Check the dressing|Legacy current instruction/);
    });
  }
});

test("旧记录中明确的当前护理不会仅因缺少新scope元数据被改成必须重新确认", async (t) => {
  const initial = makeView(), summary = initial.patient_summary;
  const legacy = instruction("legacy-scope", "Recorded explicit current care", "Continue this explicitly recorded care instruction.");
  delete legacy.applicability;
  summary.overview.actions = []; summary.today = [];
  summary.sections.ongoing = [legacy];
  summary.current_information_gaps = []; summary.unresolved_information_gaps = [];
  buildActivities(initial);
  const r = await runtime(initial); t.after(r.close);
  assertDirectlyReadable(card(section(r.page(), "Current care"), legacy.patient_title));
  const check = [...r.page().querySelectorAll("section")].find((item) => item.querySelector("h2")?.textContent === "Instructions to check");
  if (check) assert.doesNotMatch(check.textContent, /Recorded explicit current care/);
});

test("派生unknown优先于旧conditional、分区和scope_not_recorded，保留可读与准确详情", async (t) => {
  const initial=makeView(),summary=initial.patient_summary;
  const uncertain=instruction("unconfirmed-context","Unclear earlier hospital instruction","Use this method only in the recorded situation.",{state:"conditional"});
  uncertain.applicability={state:"unknown",reason:"scope_not_recorded"};
  summary.sections.conditional=[uncertain];buildActivities(initial);
  const r=await runtime(initial);t.after(r.close);
  const check=section(r.page(),"Instructions to check"),entry=card(check,uncertain.patient_title);assertDirectlyReadable(entry);
  assert.match(check.textContent,/record does not confirm when/);assert.match(entry.textContent,/Check with your care team/);
  assert.doesNotMatch(section(r.page(),"Current care").textContent,/Unclear earlier hospital/);
  assert.equal(heading(r.page(),"Only in these situations"),null);
  openInstructions(r,entry);await r.settle();
  // 整页详情把状态标签放在标题行，仍在患者第一眼能看到的位置。
  assert.match(r.document.querySelector(".patient-step-page .patient-step-meta").textContent,/Needs checking/);
  assert.match(r.body().textContent,/Use this method only in the recorded situation/);assert.doesNotMatch(r.body().textContent,/For you to do/);
});

test("旧条件分区中的ended和upcoming按派生状态处理，结束护理不复活", async(t)=>{
  const initial=makeView(),summary=initial.patient_summary;
  const ended=instruction("old-surgery","Earlier surgery preparation","Do not use this as a current instruction.",{state:"conditional"});ended.applicability.state="ended";
  const later=instruction("future-care","Future care condition","Use this only at the recorded later stage.",{state:"conditional"});later.applicability.state="upcoming";
  summary.sections.conditional=[ended,later];buildActivities(initial);
  const r=await runtime(initial);t.after(r.close);
  assert.doesNotMatch(r.page().textContent,/Earlier surgery preparation|Do not use this as a current instruction/);
  assert.match(section(r.page(),"Instructions for later").textContent,/Future care condition/);
  assert.equal(heading(r.page(),"Only in these situations"),null);
  assert.ok(section(r.page(),"Earlier care").querySelector('a[href="/patient/care-patient/history"]'));
});

test("派生current压过旧条件标签，已核实独立安全条件仍保留", async(t)=>{
  const initial=makeView(),summary=initial.patient_summary;
  const current=instruction("current-stale","Current care with old status","Continue the current recorded care.",{state:"conditional"});current.applicability.state="current";
  const safety=instruction("independent-safety","Recorded safety condition","Only in the explicitly recorded safety situation.",{state:"conditional"});
  summary.sections.conditional=[current,safety];buildActivities(initial);
  const r=await runtime(initial);t.after(r.close);
  const entry=card(section(r.page(),"Current care"),current.patient_title);assert.match(entry.textContent,/What you need to do/);
  assert.doesNotMatch(entry.textContent,/Only in the situation/);
  assert.match(section(r.page(),"Only in these situations").textContent,/Recorded safety condition/);
});

test("空派生结果或缺派生的旧conditional保留待确认，不能靠原状态升级", async(t)=>{
  for(const applicability of [null,{},undefined]) {
    const initial=makeView(),summary=initial.patient_summary;
    const item=instruction("legacy-condition","Earlier conditional instruction","The earlier recorded instruction remains readable.",{state:"conditional"});
    if(applicability===undefined)delete item.applicability;else item.applicability=applicability;
    summary.sections.conditional=[item];buildActivities(initial);
    const r=await runtime(initial);t.after(r.close);
    assert.match(section(r.page(),"Instructions to check").textContent,/Earlier conditional instruction/);
    assert.equal(heading(r.page(),"Only in these situations"),null);
    assert.doesNotMatch(section(r.page(),"Current care").textContent,/Earlier conditional instruction/);
  }
});

test("仅overview或home.actions中的新事项可打开精确详情，不依赖旧today复制", async (t) => {
  for (const owner of ["overview", "home"]) {
    await t.test(owner, async (subtest) => {
      const initial = makeView(), summary = initial.patient_summary;
      const only = instruction("new-action", "New authoritative instruction", "Use the authoritative instruction shown at this step.");
      summary.overview.actions = [only]; summary.today = []; summary.sections.now = []; summary.sections.ongoing = [];
      if (owner === "home") { summary.home = summary.overview; delete summary.overview; }
      buildActivities(initial);
      const r = await runtime(initial); subtest.after(r.close);
      openInstructions(r, card(section(r.page(), "Current care"), only.patient_title)); await r.settle();
      assert.match(r.body().textContent, /Use the authoritative instruction shown at this step/);
      assert.doesNotMatch(r.body().textContent, /could not be found|no longer available|PARENT ACTIVITY:/i);
    });
  }
});

test("当前药物保留明确用法，条件、未来和结束药物不会混进当前药物", async (t) => {
  const r = await runtime(); t.after(r.close);
  const current = section(r.page(), "Current medicines");
  assertDirectlyReadable(card(current, "Current example medicine"));
  assert.match(current.textContent, /10 mg/); assert.match(current.textContent, /One tablet/);
  assert.match(current.textContent, /Every morning, as recorded/);
  assert.doesNotMatch(current.textContent, /Conditional example medicine|Future example medicine|Ended example medicine/);
  assert.doesNotMatch(section(r.page(), "Current care").textContent, /Conditional example medicine|Future example medicine|Ended example medicine/);
  assert.match(section(r.page(), "Instructions for later").textContent, /Future example medicine/);
});

test("每条条件护理独立折叠，具体标题和完整条件在summary直接可见", async (t) => {
  const r = await runtime(); t.after(r.close);
  const conditions = section(r.page(), "Only in these situations");
  assertDirectlyReadable(conditions);
  const details = [...conditions.querySelectorAll("details")].filter((element) => !element.parentElement.closest("details"));
  assert.equal(details.length, 2, "不能把所有条件藏在一个总折叠里");
  for (const item of r.run("state.view.patient_summary.sections.conditional")) {
    const detail = details.find((element) => element.querySelector(":scope > summary")?.textContent.includes(item.patient_title));
    assert.ok(detail, `应有独立条件入口：${item.patient_title}`);
    const summary = detail.querySelector(":scope > summary");
    assert.ok(summary.textContent.includes(item.patient_text), "未展开前就知道具体适用条件");
    assert.equal(summary.closest("details:not([open])"), detail, "条件摘要本身由原生summary保持可见");
    assert.equal(detail.parentElement.closest("details:not([open])"), null, "不能再套一个关闭的总栏目");
  }
  const medicine = details.find((element) => element.textContent.includes("Conditional example medicine"));
  medicine.open = true;
  assert.match(medicine.textContent, /One tablet/);
  assert.match(medicine.textContent, /Do not use another product containing the same recorded ingredient/);
  assert.match(medicine.textContent, /Ask the clinic nurse if the recorded condition or dose is unclear/);
  openInstructions(r, medicine); await r.settle();
  assert.match(r.body().textContent, /Conditional example medicine/);
  assert.match(r.body().textContent, /Do not use another product containing the same recorded ingredient/);
});

test("同一来源事实的不同时段条款不能因相同事实编号互相覆盖", async (t) => {
  const initial = makeView(), summary = initial.patient_summary;
  const first = instruction("shared-temporal-fact", "Morning care instruction", "Follow the recorded morning instruction.", { activityId: "temporal-care", temporalId: "morning-clause" });
  const second = instruction("shared-temporal-fact", "Evening care instruction", "Follow the separately recorded evening instruction.", { activityId: "temporal-care", temporalId: "evening-clause" });
  summary.overview.actions = [first]; summary.today = [clone(first)]; summary.sections.ongoing = [second];
  buildActivities(initial);
  const r = await runtime(initial); t.after(r.close);
  const current = section(r.page(), "Current care");
  assertDirectlyReadable(card(current, first.patient_title));
  const evening = card(current, second.patient_title); assertDirectlyReadable(evening);
  openInstructions(r, evening); await r.settle();
  assert.match(r.body().textContent, /Follow the separately recorded evening instruction/);
  assert.doesNotMatch(r.body().textContent, /Follow the recorded morning instruction/);
});

test("护理结束和只有历史时有明确局部说明，不把旧用法变成现在的任务", async (t) => {
  const initial = makeView(), summary = initial.patient_summary;
  summary.overview = { kind: "complete", headline: "This episode of care is complete", description: "No further care arrangement is recorded.", actions: [], arrangements: [], next_arrangement: null };
  summary.today = []; summary.sections = {}; summary.upcoming_instructions = [];
  summary.current_information_gaps = []; summary.unresolved_information_gaps = [];
  const r = await runtime(initial); t.after(r.close);
  assert.match(r.page().textContent, /This episode of care is complete|This care is complete|This follow-up is complete/);
  assert.equal(heading(r.page(), "Current medicines"), null);
  assert.equal(heading(r.page(), "Current care"), null);
  const earlier = section(r.page(), "Earlier care");
  assert.ok([...earlier.querySelectorAll("a")].some((link) => new URL(link.href).pathname === "/patient/care-patient/history"));
  assert.doesNotMatch(r.page().textContent, /Ended example medicine.*One tablet/s, "已结束用药不能作为可执行的当前方案铺开");
  assert.doesNotMatch(r.page().textContent, /No care information has been shared here yet|What you need to do/);
});

test("仅无当前指引不等于护理结束，也不能声称停止所有药物", async (t) => {
  const initial = makeView(), summary = initial.patient_summary;
  summary.overview = { kind: "waiting", headline: "Your care team is reviewing the record", description: "No new instruction has been shared yet.", actions: [], arrangements: [], next_arrangement: null };
  summary.today = []; summary.sections = {}; summary.upcoming_instructions = [];
  summary.current_information_gaps = []; summary.unresolved_information_gaps = []; summary.ended_instructions = [];
  const r = await runtime(initial); t.after(r.close);
  assert.ok(r.page().textContent.trim().length > 30, "有效患者有历史时仍要解释护理页当前状态");
  assert.doesNotMatch(r.page().textContent, /episode of care is complete|care has ended|stop (?:all |your )?medicines|No action is needed/i);
  assert.ok([...r.page().querySelectorAll("a")].some((link) => /\/(history|contact)$/.test(new URL(link.href).pathname)));
});

test("回看护理中的历史入口保持同一步，具体事项详情不借其它事实且不写入", async (t) => {
  const r = await runtime(makeView(), { playback: true }); t.after(r.close);
  const earlier = section(r.page(), "Earlier care");
  const history = [...earlier.querySelectorAll("a")].find((link) => new URL(link.href).searchParams.get("section") === "history");
  assert.ok(history);
  const url = new URL(history.href);
  assert.equal(url.pathname, "/patient/care-patient/playback");
  assert.equal(url.searchParams.get("step"), "4");
  assert.equal(url.searchParams.get("mode"), "source");
  assert.equal(url.searchParams.get("playback_id"), "care-patient:source-history:abc");
  assert.equal(url.searchParams.get("review_session"), "care-review");
  openInstructions(r, card(section(r.page(), "Current care"), "Protect the foot")); await r.settle();
  assert.match(r.body().textContent, /Protect the foot using the recorded method/);
  assert.doesNotMatch(r.body().textContent, /Check the dressing as recorded/);
  assert.equal(r.requests.some((request) => request.method !== "GET"), false);
});

function sameNamedConditionalView() {
  const initial = makeView();
  initial.patient_summary.sections.conditional = ["first", "second"].map((name) => {
    const item = instruction(`focus-condition-${name}`, "Conditional care", "Only when the recorded condition applies.", { state: "conditional" });
    item.instruction_context = { context_items: [{ fact_id: `focus-context-${name}`, patient_text: `Specific ${name} condition instruction.` }] };
    return item;
  });
  buildActivities(initial);
  return initial;
}

const conditionDisclosures = (r) => [...section(r.page(), "Only in these situations").querySelectorAll(":scope > details")];

test("同名条件第二项的summary在重新排序渲染后仍定位同一事实并保留展开", async (t) => {
  const r = await runtime(sameNamedConditionalView()); t.after(r.close);
  const second = conditionDisclosures(r)[1], key = second.dataset.patientSection;
  second.open = true;
  second.querySelector(":scope > summary").focus();
  r.run("state.view.patient_summary.sections.conditional.reverse(); PatientUI.render();");
  await r.settle();
  const current = conditionDisclosures(r).find((entry) => entry.dataset.patientSection === key);
  assert.ok(current); assert.equal(current.open, true);
  assert.equal(conditionDisclosures(r).find((entry) => entry !== current).open, false, "另一条同名条件不能跟着展开");
  assert.equal(r.document.activeElement, current.querySelector(":scope > summary"));
  assert.match(current.textContent, /Specific second condition instruction/);
  assert.doesNotMatch(current.textContent, /Specific first condition instruction/);
});

test("同名Read full instructions重绘后留在第二条事实，点击不会打开第一条", async (t) => {
  const r = await runtime(sameNamedConditionalView()); t.after(r.close);
  const second = conditionDisclosures(r)[1], key = second.dataset.patientSection;
  second.open = true;
  second.querySelector("a,button").focus();
  r.run("state.view.patient_summary.sections.conditional.reverse(); PatientUI.render();");
  await r.settle();
  const current = conditionDisclosures(r).find((entry) => entry.dataset.patientSection === key);
  assert.equal(current.open, true);
  assert.equal(r.document.activeElement, current.querySelector("a,button"));
  r.document.activeElement.click(); await r.settle();
  assert.match(r.body().textContent, /Specific second condition instruction/);
  assert.doesNotMatch(r.body().textContent, /Specific first condition instruction/);
});

test("第二条同名条件已移除时，焦点不能转到剩下的第一条条件", async (t) => {
  const r = await runtime(sameNamedConditionalView()); t.after(r.close);
  const second = conditionDisclosures(r)[1]; second.open = true;
  second.querySelector(":scope > summary").focus();
  r.run("state.view.patient_summary.sections.conditional=state.view.patient_summary.sections.conditional.slice(0,1); PatientUI.render();");
  assert.equal(r.document.activeElement, r.document.getElementById("page-title"));
  assert.equal(conditionDisclosures(r)[0].open, false);
});

test("同名通知按钮不可在身份不同的内容替换后匹配另一条通知", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.run(`state.patientPage="updates";
    state.notifications={items:[{notification_id:"old-notification",title:"Old notice",body:"Old notice text.",action_label:"View details",priority:"routine",read_at:"2026-02-04T10:00:00+02:00"}],unread_count:0};
    PatientUI.render();`);
  const old = r.document.querySelector(".patient-notification-action"); old.focus();
  r.run(`state.notifications.items=[{notification_id:"new-notification",title:"Different notice",body:"Different notice text.",action_label:"View details",priority:"routine",read_at:"2026-02-04T10:00:00+02:00"}]; PatientUI.render();`);
  assert.notEqual(r.document.activeElement, r.document.querySelector(".patient-notification-action"), "不能凭相同按钮文字跳到另一条通知");
  assert.equal(r.document.activeElement, r.document.getElementById("page-title"));
});

test("完全没有稳定身份的同名通知按钮即使前后各只有一个也不能互相匹配", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.run(`state.patientPage="updates";
    state.notifications={items:[{title:"Unidentified old notice",body:"Old notice text.",action_label:"View details",priority:"routine",read_at:"2026-02-04T10:00:00+02:00"}],unread_count:0};
    PatientUI.render();`);
  r.document.querySelector(".patient-notification-action").focus();
  r.run(`state.notifications.items=[{title:"Unidentified replacement notice",body:"Replacement text.",action_label:"View details",priority:"routine",read_at:"2026-02-04T10:00:00+02:00"}]; PatientUI.render();`);
  assert.notEqual(r.document.activeElement, r.document.querySelector(".patient-notification-action"));
  assert.equal(r.document.activeElement, r.document.getElementById("page-title"));
});

test("相同通知身份内容更新后可保持焦点，不因拒绝模糊匹配而丢掉可靠定位", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.run(`state.patientPage="updates";
    state.notifications={items:[{notification_id:"same-notification",title:"Notice",body:"Original explanation.",action_label:"View details",priority:"routine",read_at:"2026-02-04T10:00:00+02:00"}],unread_count:0};
    PatientUI.render();`);
  r.document.querySelector(".patient-notification-action").focus();
  r.run('state.notifications.items[0].body="Updated explanation of the same notice."; PatientUI.render();');
  assert.equal(r.document.activeElement, r.document.querySelector(".patient-notification-action"));
});

test("同名无身份按钮存在歧义时即使更新后只剩一个，也不能自动选中剩余按钮", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.run(`state.patientPage="updates";
    state.notifications={items:["first","second"].map(label=>({title:label,body:label,action_label:"View details",priority:"routine",read_at:"2026-02-04T10:00:00+02:00"})),unread_count:0};
    PatientUI.render();`);
  r.document.querySelectorAll(".patient-notification-action")[1].focus();
  r.run("state.notifications.items=state.notifications.items.slice(0,1); PatientUI.render();");
  assert.notEqual(r.document.activeElement, r.document.querySelector(".patient-notification-action"));
  assert.equal(r.document.activeElement, r.document.getElementById("page-title"));
});

test("焦点已移到页外导航或详情弹窗时，护理页重绘不能抢走焦点", async (t) => {
  for (const place of ["navigation", "dialog"]) await t.test(place, async (subtest) => {
    const r = await runtime(sameNamedConditionalView()); subtest.after(r.close);
    const second = conditionDisclosures(r)[1]; second.open = true;
    second.querySelector(":scope > summary").focus();
    let outside;
    if (place === "navigation") outside = r.document.querySelector('.patient-page-nav a[data-patient-page="home"]');
    else {
      openInstructions(r, second); await r.settle();
      outside = r.document.getElementById("drawer-close");
      if (!outside) outside = r.document.querySelector('#detail-dialog button');
    }
    assert.ok(outside); outside.focus(); assert.equal(r.document.activeElement, outside);
    r.run("PatientUI.render();"); await r.settle();
    assert.equal(r.document.activeElement, outside);
  });
});

test("护理说明开头按设计稿写居家护理要点和何时求助，来源步骤及其后的求助句原样保留且不重复", async (t) => {
  const view = makeView();
  view.patient_content = { schema_version: 1, events: [
    { event_id: "assessment", kind: "assessment", status: "completed", title: "Doctor's assessment",
      occurred_time: { value: "2026-02-04T09:20:00+02:00" }, summary: { text: "You have influenza A." },
      actions: [{ text: "Rest." }, { text: "Drink enough fluids." }, { text: "If breathing gets harder, call 116117." }] },
    { event_id: "booking", kind: "appointment", status: "planned", title: "Nurse follow-up",
      actions: [{ text: "Bring your identification." }] },
    { event_id: "result", kind: "result", status: "completed", title: "Test result",
      actions: [{ text: "Contact your health centre if your symptoms do not improve." },
        { text: "If breathing gets harder, call 116117." }] },
  ] };
  const r = await runtime(view); t.after(r.close);
  const prose = r.document.querySelector(".patient-home-care");
  assert.ok(prose, "有居家护理要点时显示设计稿的说明段");
  assert.deepEqual([...prose.querySelectorAll("h2")].map((h) => h.textContent), ["Home care instructions", "When to seek help"]);
  const [home] = prose.querySelectorAll(".patient-home-care-list");
  assert.deepEqual([...home.querySelectorAll("li")].map((li) => li.textContent), ["Rest.", "Drink enough fluids."]);
  const paragraphs = [...prose.querySelectorAll(".patient-home-care-text")].map((p) => p.textContent);
  assert.deepEqual(paragraphs, ["You have influenza A.", "Here are some instructions to help you recover:",
    "If breathing gets harder, call 116117.", "Contact your health centre if your symptoms do not improve."]);
  assert.equal(prose.querySelector(".patient-home-care-text strong").textContent, "116117", "求助电话号码加粗");
  assert.match(prose.querySelector(".patient-home-care-source").textContent, /^From: Doctor's assessment/);
  assert.doesNotMatch(prose.textContent, /Bring your identification/, "预约的携带物品不算居家护理");
  assert.equal(r.document.querySelector(".patient-care-conditions"), null, "条件说明已并入 When to seek help");
});

test("多条“Contact your health centre if …”合成设计稿的引导句加列表，112 单独成段", async (t) => {
  const view = makeView();
  view.patient_content = { schema_version: 1, events: [
    { event_id: "note", kind: "assessment", status: "completed", title: "Result note",
      occurred_time: { value: "2026-02-04T12:25:00+02:00" },
      actions: [{ text: "Rest." }, { text: "Contact your health centre if your general condition gets worse." },
        { text: "Contact your health centre if you develop difficulty breathing." },
        { text: "In case of severe breathing difficulty or a life-threatening emergency, call 112." },
        { text: "For severe chest pain, call 112." }] },
  ] };
  const r = await runtime(view); t.after(r.close);
  const prose = r.document.querySelector(".patient-home-care");
  const lists = prose.querySelectorAll(".patient-home-care-list");
  assert.deepEqual([...lists[1].querySelectorAll("li")].map((li) => li.textContent),
    ["Your general condition gets worse.", "You develop difficulty breathing."]);
  const paragraphs = [...prose.querySelectorAll(".patient-home-care-text")].map((p) => p.textContent);
  assert.ok(paragraphs.includes("Contact your health centre if:"));
  assert.ok(paragraphs.includes("In case of severe breathing difficulty or a life-threatening emergency, call 112."));
  assert.ok(paragraphs.includes("For severe chest pain, call 112."), "提到拨打 112 的句子归到求助，不进居家护理列表");
  assert.deepEqual([...lists[0].querySelectorAll("li")].map((li) => li.textContent), ["Rest."]);
});
