/* 报告目录的实际DOM行为检查，不启动服务、模型或数据库。
 * 运行正式患者渲染与报告阅读层。jsdom没有CSS布局；手机、大字及视觉质量另行验收。
 * 通过NODE_PATH使用系统临时目录中已有的jsdom，不安装项目依赖。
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

function report(id, title, date, options = {}) {
  const sourceKind = options.kind || "formal_report";
  return {
    report_id: id, report_revision: `${id}-revision`, revision: `${id}-revision`,
    activity_id: options.activity || id, activity_ids: [options.activity || id], track_id: "general",
    source_kind: sourceKind,
    source_label: sourceKind === "formal_report" ? "Laboratory report" : sourceKind === "patient_message" ? "From a secure message" : "Care record",
    title, patient_title: title, result_subject_title: options.subject || title,
    source_document_title: `${title} original document`,
    patient_text: options.text || `The recorded result for ${title}.`,
    patient_detail_lines: [`Technical details belonging only to ${id}.`],
    report_time: date, clinical_time: date, report_time_label: options.timeLabel || "Report issued",
    report_source_keys: [`source-${id}`], source_keys: [`source-${id}`],
    status: sourceKind === "formal_report" ? "final" : "reported",
    status_label: sourceKind === "formal_report" ? "Report available" : "Result recorded",
    review_status: "awaiting_discussion",
    review_summary_text: `EXPLANATION FOR ${id}: whether this specific result was discussed is not recorded.`,
    corrected: false, care_context: { kind: "information", actions: [] }, related_messages: [],
    ...options.extra,
  };
}

function makeView(results) {
  const byActivity = new Map();
  for (const result of results) {
    if (!byActivity.has(result.activity_id)) byActivity.set(result.activity_id, {
      id: result.activity_id, track_id: "general", activity_type: "test", title: result.patient_title,
      status: "final", facts: [], source_keys: [],
      patient_display: { patient_title: result.patient_title, patient_text: "This activity may contain more than one report.", contact: {}, preparation: [] },
    });
    const activity = byActivity.get(result.activity_id);
    activity.facts.push({ fact_id: `fact-${result.report_id}`, source_key: result.source_keys[0], fact_type: "result", status: "final", text: result.patient_text });
    activity.source_keys.push(...result.source_keys);
  }
  if (!byActivity.size) byActivity.set("earlier-contact", { id: "earlier-contact", track_id: "general", activity_type: "contact",
    title: "Earlier care contact", status: "completed", source_keys: [], facts: [], patient_display: {} });
  return {
    patient_id: "reports-patient", patient_name: "Reports Patient", version: 1,
    status: "ready", as_of: "2026-03-01T12:00:00+02:00", review_pending: false, update_status: "published",
    summary: { presentation_version: "reports-directory-check", knowledge_snapshot_id: "empty" },
    tracks: [{ id: "general", title: "Current care", status: "active", activities: [...byActivity.values()] }],
    source_documents: Object.fromEntries(results.map((item) => [item.source_keys[0], {
      source_revision: item.report_revision, source_identity: ["synthetic-lab", "reports-patient", item.report_id],
      documentType: item.source_document_title, content: `ORIGINAL DOCUMENT FOR ${item.report_id}.`,
    }])),
    report_history: [],
    patient_summary: {
      overview: { kind: "result", headline: "Your recorded results are available", actions: [], arrangements: [], next_arrangement: null },
      results, activity_report_ids: Object.fromEntries([...byActivity.keys()].map((id) => [id, results.filter((item) => item.activity_id === id).map((item) => item.report_id)])),
      today: [], sections: {}, arrangements: [], recent_completed: [],
    },
  };
}

async function runtime(results, { playback = false } = {}) {
  const view = makeView(results);
  const route = playback ? "/patient/reports-patient/playback?step=3&mode=source&playback_id=reports-history&section=reports" : "/patient/reports-patient/reports";
  const dom = new JSDOM(read("patient.html"), { url: `http://localhost${route}`, runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom, context = dom.getInternalVMContext();
  const errors = [], writes = [], requests = [];
  window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
  window.setInterval = () => 1; window.clearInterval = () => {}; window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    requests.push(String(url));
    if (options.method && options.method !== "GET") { writes.push(String(url)); throw Error("报告查看不能写入"); }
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
  window.__reportsView = clone(view);
  window.__reportSources = results.map((item) => ({
    key: item.source_keys[0], revisionId: item.report_revision,
    sourcePayload: { documentType: item.source_document_title, content: `ORIGINAL DOCUMENT FOR ${item.report_id}.` },
  }));
  run(`state.patientId="reports-patient"; state.patientPage="reports";
    state.selectedCase={id:"reports-case",patient_id:"reports-patient",name:"Reports Patient"};
    state.view=__reportsView; state.sources=__reportSources;
    if(state.playbackMode) {state.playbackStep=3;state.playbackKind="source";state.playbackManifest={playback_id:"reports-history"};}
    renderPathway();`);
  const settle = async () => { await new Promise((resolve) => setTimeout(resolve, 20)); assert.deepEqual(errors, []); };
  await settle();
  return { window, document: window.document, view, writes, requests, run, settle,
    page: () => window.document.querySelector(".patient-page-reports"),
    body: () => window.document.querySelector(".patient-step-page .patient-detail-content") || window.document.getElementById("drawer-body"), close: () => window.close() };
}

function headings(r, level = "h3") { return [...r.page().querySelectorAll(level)]; }
function rowFor(heading) {
  const entry = heading.closest("article,li");
  if (entry) return entry;
  for (let row = heading.parentElement; row; row = row.parentElement) {
    if (row.querySelector("a,button") && row.querySelectorAll("h3").length === 1) return row;
  }
  assert.fail("报告标题应属于一条具有打开入口的目录记录");
}
function rows(r) { return headings(r).map(rowFor); }
function resultAction(row) {
  const entry = [...row.querySelectorAll("a,button")].find((item) => /(?:Read|View|Open) result and explanation/i.test(item.textContent));
  assert.ok(entry, "目录入口应明确说明可以查看结果及解释"); return entry;
}
function openResult(row) {
  const entry = resultAction(row); entry.click(); return entry;
}
function groupFor(row) {
  for (let group = row.parentElement; group; group = group.parentElement) {
    const heading = group.querySelector(":scope > h2");
    if (heading) return heading.textContent.trim();
  }
  assert.fail("每条报告应属于一个有h2日期标题的分组");
}

test("报告目录只有一个主标题，按年月列出全部条目，不再复制13份完整阅读层", async (t) => {
  const results = Array.from({ length: 13 }, (_, index) => report(`report-${index}`, `Complete result name ${index + 1}`, `2026-02-${String(index + 1).padStart(2, "0")}`));
  const r = await runtime(results); t.after(r.close);
  assert.equal(r.document.querySelectorAll("h1").length, 1);
  assert.equal(r.document.querySelector("h1").textContent, "Test reports");
  assert.equal(headings(r).length, 13);
  assert.ok(headings(r, "h2").some((heading) => heading.textContent.trim() === "February 2026"));
  assert.equal(headings(r, "h2").some((heading) => /Your test results|Test reports/i.test(heading.textContent)), false);
  assert.equal(r.page().querySelector(".patient-result-review"), null);
  assert.equal(r.page().querySelector(".patient-word-help"), null);
  assert.doesNotMatch(r.page().textContent, /EXPLANATION FOR/);
  assert.equal(r.page().querySelectorAll("select,input[type=search]").length, 0, "本单元不引入需要维护的新筛选状态");
});

test("目录保留完整标题、通俗结果、日期性质和明确来源身份，入口名称指向具体对象", async (t) => {
  const long = "This is the complete patient-facing result. ".repeat(8) + "IMPORTANT FINAL SENTENCE REMAINS AVAILABLE.";
  const results = [
    report("sample", "A complete respiratory laboratory result title", "2026-02-05T09:30:00+02:00", { timeLabel: "Sample time", text: long,
      extra: { language_explanations: [{ term_id: "example-term", term: "recorded result", explanation: "EXPLANATION STORED WITH THIS REPORT." }] } }),
    report("care-note", "Result in your discharge note", "2026-02-04", { kind: "clinical_recap", timeLabel: "Record date" }),
    report("message", "Result mentioned in your message", "2026-02-03", { kind: "patient_message", timeLabel: "Record date" }),
  ];
  const r = await runtime(results); t.after(r.close);
  for (const result of results) {
    const heading = headings(r).find((entry) => entry.textContent === result.patient_title); assert.ok(heading);
    const row = rowFor(heading);
    assert.ok(row.textContent.includes(result.patient_text), "患者摘要完整保留，不能通过截断丢掉句末信息");
    assert.ok(row.textContent.includes(result.report_time_label));
    assert.match(row.textContent, /February 2026/);
    const action = [...row.querySelectorAll("a,button")].find((entry) => /result and explanation/i.test(entry.textContent)); assert.ok(action);
    const name = action.getAttribute("aria-label") || action.textContent;
    assert.ok(name.includes(result.patient_title)); assert.match(name, /February 2026/);
    if (result.source_kind === "formal_report") assert.match(name, /test report|laboratory report/i);
    else assert.match(name, /care record|care note|message/i);
  }
  assert.match(rows(r)[0].textContent, /Sample time.*5 February 2026.*09:30/s);
  assert.equal(r.page().querySelector(".patient-word-help"), null, "目录不重复完整词义区");
  assert.doesNotMatch(r.page().textContent, /EXPLANATION STORED WITH THIS REPORT/);
  openResult(rowFor(headings(r).find((heading) => heading.textContent === results[0].patient_title))); await r.settle();
  assert.match(r.body().textContent, /EXPLANATION STORED WITH THIS REPORT/, "词义解释仍能在原报告阅读层找到");
});

test("同名、同日和同一活动的不同报告全部保留，只去掉同id同版本的重复项", async (t) => {
  const first = report("first", "Blood test results", "2026-02-05T09:00:00+02:00", { activity: "shared-activity", text: "The two reports use the same recorded wording." });
  const second = report("second", "Blood test results", "2026-02-05T09:00:00+02:00", { activity: "shared-activity", text: first.patient_text });
  const recap = report("recap", "Blood test results", "2026-02-05T09:00:00+02:00", { kind: "clinical_recap", activity: "shared-activity", text: first.patient_text });
  const r = await runtime([first, second, recap, clone(second)]); t.after(r.close);
  assert.equal(headings(r).length, 3);
  assert.ok(rows(r).some((row) => /care record|care note/i.test(row.textContent)));
  const addresses = rows(r).map((row) => [...row.querySelectorAll("a,button")].find((entry) => /result and explanation/i.test(entry.textContent))?.dataset.patientDetailAddress);
  assert.equal(new Set(addresses).size, 3, "三个入口必须绑定三份实际报告，不能根据同一活动任选第一份");
});

test("按芬兰当地年月组织并倒序查找，冬夏令时间跨午夜不能归错月", async (t) => {
  const results = [
    report("winter-before", "Before the winter month boundary", "2026-02-28T21:30:00Z"),
    report("winter-after", "After the winter month boundary", "2026-02-28T22:30:00Z"),
    report("summer-after", "After the summer month boundary", "2026-07-31T21:30:00Z"),
    report("old-mri", "Foot MRI report", "2025-10-05T10:00:00+03:00"),
  ];
  const input = clone(results);
  const r = await runtime(results); t.after(r.close);
  const expected = { "Before the winter month boundary": "February 2026", "After the winter month boundary": "March 2026", "After the summer month boundary": "August 2026", "Foot MRI report": "October 2025" };
  for (const heading of headings(r)) assert.equal(groupFor(rowFor(heading)), expected[heading.textContent]);
  assert.deepEqual(headings(r).map((heading) => heading.textContent), [results[2].patient_title, results[1].patient_title, results[0].patient_title, results[3].patient_title]);
  assert.match(rowFor(headings(r).find((entry) => entry.textContent === results[1].patient_title)).textContent, /1 March 2026.*00:30/s);
  assert.match(rowFor(headings(r).find((entry) => entry.textContent === results[2].patient_title)).textContent, /1 August 2026.*00:30/s);
  assert.deepEqual(results, input, "目录排序不能修改调用者传入的报告数组或临床对象");
  assert.deepEqual(clone(r.run("state.view.patient_summary.results")), input);
});

test("只有日期、月份或年份时保持原精度，无效和缺失日期不冒充某个年月", async (t) => {
  const results = [
    report("day", "Date-only result", "2026-02-05"), report("month", "Month-only result", "2026-03"),
    report("year", "Year-only result", "2024"), report("missing", "Missing date result", null),
    report("invalid", "Invalid date result", "2026-02-30"),
  ];
  const r = await runtime(results); t.after(r.close);
  const entry = (title) => rowFor(headings(r).find((heading) => heading.textContent === title));
  assert.match(entry("Date-only result").textContent, /5 February 2026/);
  assert.doesNotMatch(entry("Date-only result").textContent, /\d{2}:\d{2}/);
  assert.match(entry("Month-only result").textContent, /March 2026/);
  assert.doesNotMatch(entry("Month-only result").textContent, /\b1 March|\d{2}:\d{2}/);
  assert.equal(groupFor(entry("Month-only result")), "March 2026");
  assert.match(entry("Year-only result").textContent, /2024/);
  assert.doesNotMatch(entry("Year-only result").textContent, /January|\d{2}:\d{2}/);
  assert.equal(groupFor(entry("Year-only result")), "2024");
  for (const title of ["Missing date result", "Invalid date result"]) {
    const row = entry(title);
    assert.doesNotMatch(groupFor(row), /February 2026|March 2026|2024/);
    assert.match(row.textContent, /date.*(?:not recorded|checking|unavailable)|(?:not recorded|checking).*date/i);
    assert.doesNotMatch(row.textContent, /30 February|2 March|2026-02-30|00:00/);
  }
});

test("更正与补充提醒直接可见，但目录不推断医生解释或重新安排护理", async (t) => {
  const corrected = report("corrected", "Corrected laboratory report", "2026-02-05", { extra: { corrected: true, correction_kind: "correction", corrected_at: "2026-02-09T10:00:00+02:00",
    result_changes: [{ previous_text: "Earlier result.", current_text: "Current result." }] } });
  const amended = report("amended", "Amended imaging report", "2026-02-03", { extra: { corrected: true, correction_kind: "amendment", corrected_at: "2026-02-10T10:00:00+02:00" } });
  const r = await runtime([corrected, amended]); t.after(r.close);
  const correctedRow = rowFor(headings(r).find((heading) => heading.textContent === corrected.patient_title));
  const amendedRow = rowFor(headings(r).find((heading) => heading.textContent === amended.patient_title));
  assert.match(correctedRow.textContent, /Corrected/i); assert.match(amendedRow.textContent, /Updated/i);
  assert.match(correctedRow.textContent, /Report issued.*5 February 2026/s, "更正时间不能替代原报告日期");
  assert.doesNotMatch(r.page().textContent, /doctor has explained|your treatment has changed|EXPLANATION FOR/i);
  openResult(correctedRow); await r.settle();
  assert.match(r.body().textContent, /EXPLANATION FOR corrected/);
  assert.match(r.body().textContent, /What was corrected/);
});

test("点击同一活动的第二份报告打开它自己的解释和原文，返回时保持对象", async (t) => {
  const results = [report("first", "First laboratory report", "2026-02-05", { activity: "shared" }), report("second", "Second laboratory report", "2026-02-05", { activity: "shared" })];
  const r = await runtime(results); t.after(r.close);
  const row = rowFor(headings(r).find((heading) => heading.textContent === results[1].patient_title));
  openResult(row); await r.settle();
  assert.match(r.body().textContent, /EXPLANATION FOR second/); assert.doesNotMatch(r.body().textContent, /EXPLANATION FOR first/);
  assert.equal(r.document.querySelector(".patient-step-page h1").textContent, results[1].patient_title);
  const original = [...r.body().querySelectorAll("a,button")].find((entry) => entry.textContent.includes(results[1].source_document_title));
  assert.ok(original, "应保留这份报告对应的原始文档入口"); original.click(); await r.settle();
  assert.match(r.document.querySelector(".patient-step-page").textContent, /ORIGINAL DOCUMENT FOR second/);
  assert.doesNotMatch(r.document.querySelector(".patient-step-page").textContent, /ORIGINAL DOCUMENT FOR first/);
  r.document.querySelector(".patient-step-page .patient-step-back").click(); await r.settle();
  assert.match(r.body().textContent, /EXPLANATION FOR second/, "从原文返回应回到同一份报告");
  r.document.querySelector(".patient-step-page .patient-step-back").click(); await r.settle();
  assert.ok(r.page(), "再返回应回到报告目录");
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  assert.deepEqual(r.writes, []);
});

test("未分享报告是诚实空态，不能理解成没有做检查", async (t) => {
  const r = await runtime([]); t.after(r.close);
  assert.ok(r.page(), "有历史但无报告时应显示报告专页空态");
  assert.match(r.page().textContent, /No test reports have been shared/i);
  assert.match(r.page().textContent, /does not mean that no test was done/i);
  assert.equal(headings(r).length, 0);
});

test("回看报告目录复用同一阅读层，跨页入口保持步骤且查看不写入", async (t) => {
  const result = report("reviewed-step", "Report at the selected step", "2026-02-05");
  const r = await runtime([result], { playback: true }); t.after(r.close);
  openResult(rows(r)[0]); await r.settle();
  assert.match(r.body().textContent, /EXPLANATION FOR reviewed-step/);
  for (const link of r.document.querySelectorAll(".patient-page-nav a")) {
    const url = new URL(link.href);
    assert.equal(url.pathname, "/patient/reports-patient/playback");
    assert.equal(url.searchParams.get("step"), "3");
    assert.equal(url.searchParams.get("mode"), "source");
    assert.equal(url.searchParams.get("playback_id"), "reports-history");
  }
  assert.deepEqual(r.writes, []);
});

test("后台真实重建目录后仍聚焦第二份同名同日报告，而不是第一个同名按钮", async (t) => {
  const results = ["first", "second", "third"].map((id) => report(id, "Blood test results", "2026-02-05"));
  const r = await runtime(results); t.after(r.close);
  const before = rows(r).map(resultAction);
  assert.equal(new Set(before.map((entry) => entry.textContent)).size, 1, "反例必须具有重复的可见按钮文字");
  assert.equal(new Set(before.map((entry) => entry.getAttribute("aria-label"))).size, 1, "不能仅凭原来的辅助名称区分这些报告");
  before[1].focus(); assert.equal(r.document.activeElement, before[1]);
  const address = before[1].dataset.patientDetailAddress;
  r.run("PatientUI.render()"); await r.settle();
  const after = rows(r).map(resultAction);
  assert.equal(before[1].isConnected, false, "执行真实重建，不能靠未被替换的旧按钮绕过检查");
  assert.notEqual(after[1], before[1]);
  assert.equal(r.document.activeElement, after[1]);
  assert.equal(r.document.activeElement.dataset.patientDetailAddress, address);
});

test("报告重排并插入新结果后，焦点跟随原报告身份而不是原来的序号", async (t) => {
  const results = ["first", "second", "third"].map((id) => report(id, "Blood test results", "2026-02-05"));
  const r = await runtime(results); t.after(r.close);
  const original = resultAction(rows(r)[1]); original.focus();
  const address = original.dataset.patientDetailAddress;
  r.window.__insertedReport = report("inserted", "Blood test results", "2026-02-05");
  r.run(`{
    const [first, second, third] = state.view.patient_summary.results;
    state.view.patient_summary.results = [third, __insertedReport, first, second];
    PatientUI.render();
  }`); await r.settle();
  const after = rows(r).map(resultAction);
  assert.equal(after.length, 4);
  assert.equal(r.document.activeElement, after[3]);
  assert.equal(r.document.activeElement.dataset.patientDetailAddress, address);
  assert.notEqual(r.document.activeElement, after[1]);
});

test("同一报告标题、日期和版本更新后仍保留焦点，不依赖旧文字和辅助名称", async (t) => {
  const r = await runtime([report("first", "Earlier laboratory result", "2026-02-05"), report("second", "Original MRI title", "2026-02-04")]); t.after(r.close);
  const original = resultAction(rows(r)[1]); original.focus();
  const address = original.dataset.patientDetailAddress, accessibleName = original.getAttribute("aria-label");
  r.run(`{
    const result = state.view.patient_summary.results.find((item) => item.report_id === "second");
    result.patient_title = "Updated foot imaging result";
    result.report_time = result.clinical_time = "2026-04-01T10:30:00+03:00";
    result.report_revision = result.revision = "second-revised";
    state.view.version += 1;
    PatientUI.render();
  }`); await r.settle();
  const updated = resultAction(rowFor(headings(r).find((heading) => heading.textContent === "Updated foot imaging result")));
  assert.notEqual(updated.getAttribute("aria-label"), accessibleName);
  assert.match(updated.getAttribute("aria-label"), /1 April 2026/);
  assert.equal(updated.dataset.patientDetailAddress, address);
  assert.equal(r.document.activeElement, updated);
});

test("原报告移除后回到主标题并提示变化，不能悄悄聚焦另一份同名报告", async (t) => {
  const results = ["first", "second", "third"].map((id) => report(id, "Blood test results", "2026-02-05"));
  const r = await runtime(results); t.after(r.close);
  const original = resultAction(rows(r)[1]); original.focus();
  r.document.getElementById("live-status").textContent = "";
  r.document.getElementById("notice").hidden = true;
  r.run(`state.view.patient_summary.results = state.view.patient_summary.results.filter((item) => item.report_id !== "second"); PatientUI.render();`);
  await r.settle();
  assert.equal(headings(r).length, 2);
  assert.equal(r.document.activeElement, r.document.getElementById("page-title"));
  assert.equal(rows(r).map(resultAction).includes(r.document.activeElement), false);
  const notice = r.document.getElementById("notice");
  const message = [r.document.getElementById("live-status").textContent, notice.hidden ? "" : notice.textContent].join(" ");
  assert.match(message, /information|report|care|item/i, "提示应让患者知道变化涉及当前信息");
  assert.match(message, /changed|updated|removed|no longer|not available/i, "不能无提示地丢掉原来的阅读位置");
});

test("后台目录重建不会抢走报告阅读层的键盘焦点或关闭已展开的细节", async (t) => {
  const r = await runtime([report("first", "First laboratory result", "2026-02-05"), report("second", "Second laboratory result", "2026-02-04")]); t.after(r.close);
  openResult(rows(r)[1]); await r.settle();
  const details = [...r.body().querySelectorAll("details")].find((item) => /Full result details/.test(item.querySelector(":scope > summary")?.textContent || ""));
  assert.ok(details); details.open = true;
  const focused = details.querySelector(":scope > summary"); focused.focus();
  assert.equal(r.document.activeElement, focused);
  r.run("PatientUI.render()"); await r.settle();
  assert.equal(r.document.getElementById("detail-dialog").open, false, "报告详情使用整页阅读");
  // 整页重画会换成新元素；要求同一份报告、同一个折叠区仍展开，焦点回到它的标题上。
  const rebuilt = [...r.body().querySelectorAll("details")].find((item) => /Full result details/.test(item.querySelector(":scope > summary")?.textContent || ""));
  assert.ok(rebuilt);
  assert.equal(rebuilt.open, true);
  assert.equal(r.document.activeElement, rebuilt.querySelector(":scope > summary"));
  assert.match(r.body().textContent, /EXPLANATION FOR second/);
});

for (const change of ["patient", "step", "directory", "mode", "page"]) {
  const labels = { patient: "患者", step: "回看步骤", directory: "回看目录", mode: "回看模式", page: "患者页面" };
  test(`更换${labels[change]}后，不把旧目录焦点套到恰好同名或同id的新控件`, async (t) => {
    const playback = ["step", "directory", "mode"].includes(change);
    const results = ["first", "second"].map((id) => report(id, "Blood test results", "2026-02-05"));
    const r = await runtime(results, { playback }); t.after(r.close);
    const original = resultAction(rows(r)[1]); original.focus();
    assert.equal(r.document.activeElement, original);
    if (change === "patient") {
      r.run(`state.patientId = state.view.patient_id = state.selectedCase.patient_id = "another-patient";
        window.history.replaceState({}, "", "/patient/another-patient/reports");`);
    } else if (change === "step") {
      r.run(`state.playbackStep = 4;
        window.history.replaceState({}, "", "/patient/reports-patient/playback?step=4&mode=source&playback_id=reports-history&section=reports");`);
    } else if (change === "directory") {
      r.run(`state.playbackManifest = {playback_id:"replacement-history"};
        window.history.replaceState({}, "", "/patient/reports-patient/playback?step=3&mode=source&playback_id=replacement-history&section=reports");`);
    } else if (change === "mode") {
      r.run(`state.playbackKind = "published";
        state.playbackManifest = {playback_id:"published-history"};
        window.history.replaceState({}, "", "/patient/reports-patient/playback?step=3&mode=published&playback_id=published-history&section=reports");`);
    } else {
      r.run(`state.patientPage = "home"; window.history.replaceState({}, "", "/patient/reports-patient");`);
    }
    r.run("PatientUI.render()"); await r.settle();
    assert.equal(original.isConnected, false);
    assert.equal(r.document.activeElement.closest(".patient-report-entry, .patient-result"), null,
      "旧焦点只属于原患者、页面和回看上下文，不能因新对象同名而延用");
  });
}
