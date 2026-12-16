/* 患者导航的实际 DOM 行为检查；不启动服务、浏览器或数据库。
 * 通过 NODE_PATH 使用 E 盘测试目录中的 jsdom。
 * 手机导航的位置与尺寸通过实际页面复核。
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
// 2026-12-03 按团队 Figma：底部五个栏目；Updates 改为页头铃铛，Profile 目录只放不占栏目的页面。
const primaryPages = ["home", "history", "care", "contact", "my-profile"];
// Profile 目录里只属于目录的三个专页；目录另有 Pathway、Contact 两个底部栏目的入口。
const profilePages = new Map([
  ["appointments", "Appointments"],
  ["reports", "Test reports"],
  ["profile", "Health profile"],
]);
const profileHubPages = ["history", "appointments", "reports", "profile", "language", "contact"];

function view(version = 1) {
  const text = "Follow the instructions shared by your care team.";
  return {
    patient_id: "navigation-patient", patient_name: "Navigation Patient", version,
    publication_id: `publication-${version}`, status: "ready", as_of: "2026-02-04T12:00:00+02:00",
    summary: { presentation_version: "navigation-check", knowledge_snapshot_id: "empty" },
    tracks: [{ id: "general", title: "Current care", status: "active", activities: [{
      id: "care-record", track_id: "general", activity_type: "care", title: "Recorded care", status: "active",
      source_keys: ["care-source"],
      facts: [{ fact_id: "care-fact", source_key: "care-source", fact_type: "instruction", status: "active", text }],
      patient_display: { patient_title: "Recorded care", patient_text: text, preparation: [], contact: {} },
    }] }],
    source_documents: {}, report_history: [],
    patient_summary: {
      overview: { kind: "care", headline: "Your recorded care", description: text, actions: [], arrangements: [], next_arrangement: null },
      sections: {}, results: [], today: [], arrangements: [], recent_completed: [],
    },
  };
}

function notifications(count = 3) {
  return {
    patient_id: "navigation-patient", status: "ready",
    unread_count: count,
    items: Array.from({ length: Math.min(count, 3) }, (_, index) => ({
      notification_id: `notice-${index}`, title: `Care information ${index + 1}`, body: "Your care team shared this information.",
      priority: "routine", kind: "care", available_at: "2026-02-04T12:00:00+02:00",
      target: { route: "care", activity_id: "care-record" },
    })),
  };
}

function assessmentView() {
  const result = view();
  const facts = [
    { fact_id:"diagnosis-influenza", fact_type:"diagnosis", status:"suspected", concept_keys:["influenza_a"], text:"Influenza A is suspected but is not yet confirmed.", patient_text:"Influenza A is suspected but is not yet confirmed.", details:[{name:"Diagnostic status",value:"Suspected, not yet confirmed"}] },
    { fact_id:"no-pneumonia", fact_type:"diagnosis", is_negated:true, concept_keys:["pneumonia"], text:"No focal finding suggesting pneumonia was recorded.", patient_text:"No focal finding suggesting pneumonia was recorded." },
    { fact_id:"symptoms", fact_type:"symptom", text:"The patient reported acute fever and respiratory symptoms on illness day 4.", patient_text:"You reported acute fever and respiratory symptoms on illness day 4." },
    { fact_id:"temp", fact_type:"measurement", concept_keys:["temperature"], details:[{name:"Temperature",value:"37.8 C"}] },
    { fact_id:"pulse", fact_type:"measurement", concept_keys:["pulse"], details:[{name:"Pulse",value:"92/min"}] },
    { fact_id:"resp-rate", fact_type:"measurement", concept_keys:["respiratory_rate"], details:[{name:"Respiratory rate",value:"18/min"}] },
    { fact_id:"bp", fact_type:"measurement", concept_keys:["blood_pressure"], details:[{name:"Blood pressure",value:"138/82 mmHg"}] },
    { fact_id:"oxygen", fact_type:"measurement", concept_keys:["oxygen_saturation"], details:[{name:"Oxygen saturation",value:"97% on room air"}] },
    { fact_id:"exam", fact_type:"outcome", text:"You were alert, speaking in full sentences, had moist oral mucosa, clear lungs, and no observed respiratory distress.", patient_text:"You were alert, speaking in full sentences, had moist oral mucosa, clear lungs, and no observed respiratory distress." },
    { fact_id:"pcr-order", fact_type:"order", concept_keys:["pcr","influenza_a","influenza_b","sars_cov_2"], text:"A nasopharyngeal PCR panel was ordered for influenza A, influenza B, and SARS-CoV-2.", patient_text:"A nose sample test was ordered to check for influenza A, influenza B, and COVID-19.", details:[{name:"Specimen and targets",value:"Nasopharyngeal PCR panel for influenza A, influenza B, and SARS-CoV-2"}] },
    { fact_id:"secure-message", fact_type:"work_plan", text:"The physician will review the report and send the result and care plan in a secure message." },
    { fact_id:"stable-home", fact_type:"context", text:"The doctor considered you stable enough to wait at home while results were pending." },
    { fact_id:"raw-only", fact_type:"outcome", text:"RAW SOURCE TEXT MUST NOT APPEAR WITHOUT PATIENT COPY." },
  ];
  const activities = [
    {id:"assessment-diagnosis",track_id:"respiratory",activity_type:"diagnosis",title:"Influenza A",status:"suspected",facts:[facts[0],facts[1]]},
    {id:"assessment-symptoms",track_id:"respiratory",activity_type:"symptom",title:"Reported symptoms",status:"recorded",facts:[facts[2]]},
    {id:"assessment-measurements",track_id:"respiratory",activity_type:"measurement",title:"Recorded measurements",status:"final",facts:facts.slice(3,8)},
    {id:"assessment-exam",track_id:"respiratory",activity_type:"outcome",title:"Clinical examination",status:"final",facts:[facts[8]]},
    {id:"assessment-pcr",track_id:"respiratory",activity_type:"test",title:"PCR test",status:"ordered",facts:[facts[9]]},
    {id:"assessment-plan",track_id:"respiratory",activity_type:"communication",title:"Result message",status:"planned",facts:[facts[10]]},
    {id:"assessment-context",track_id:"respiratory",activity_type:"context",title:"Home care status",status:"active",facts:[facts[11],facts[12]]},
  ];
  const event = {
    id:"doctor-assessment-event", title:"Doctor's assessment", kind:"recorded_visit", clinical_time:"2026-02-04T09:20:00+02:00",
    status_label:"Care recorded", activity_ids:activities.map((item) => item.id),
    fact_ids:facts.map((fact) => fact.fact_id),
    source_keys:["doc-flu-002-physician-assessment"],
    explanation_ids:["library-flu-general"],
    highlights:[
      {title:"Influenza A",kind:"diagnosis",text:"Influenza A is suspected but is not yet confirmed."},
      {title:"Clinical examination",kind:"outcome",text:facts[7].patient_text},
      {title:"Respiratory virus test",kind:"order",text:facts[8].patient_text},
      {title:"Home care status",kind:"context",fact_ids:["stable-home"],text:"The doctor considered you stable enough to wait at home while results were pending."},
    ],
  };
  result.tracks = [{id:"respiratory",title:"Acute influenza-like respiratory illness",status:"active",activities,journey:[event]}];
  const contentEventId = "assessment-copy-event";
  const contentFactIds = facts.slice(0, 12).map((fact) => fact.fact_id);
  const sourceRef = {source_key:"doc-flu-002-physician-assessment",source_revision:"original"};
  result.patient_content = {
    schema_version:"patient-content-1",
    events:[{
      event_id:contentEventId,title:"Doctor assessment",status:"recorded",source_keys:[sourceRef.source_key],fact_ids:contentFactIds,
      claims:[
        {fact_ids:["symptoms","diagnosis-influenza"],text:"You reported acute fever and respiratory symptoms on illness day 4. Influenza A was suspected but not yet confirmed."},
        {fact_ids:["no-pneumonia"],text:"No focal finding suggesting pneumonia was recorded."},
      ],
      actions:[],changes:[],
      waiting:[{fact_ids:["secure-message"],text:"You are waiting for the physician to review the report and send you the result and care plan in a secure message."}],
      detail_sections:[
        {fact_ids:["temp","pulse","resp-rate","bp","oxygen"],text:"Five measurements were recorded."},
        {fact_ids:["exam"],text:"The examination recorded that you were alert, speaking in full sentences, had moist oral mucosa and clear lungs, and showed no respiratory distress."},
        {fact_ids:["pcr-order"],text:"A nose sample test was ordered to check for influenza A, influenza B and COVID-19."},
      ],
    }],
  };
  result.patient_summary = {
    overview:{kind:"waiting",headline:"Waiting for your test result",actions:[],arrangements:[],next_arrangement:null},
    recent_completed:[{activity_id:"sample-collected",patient_title:"Sample collected",patient_text:"A sample from the back of your nose was collected at 09:47 on 4 February 2026."}],
    primary_next_action:{status:"waiting",text:"The sample was collected and sent to the laboratory. The result has not arrived yet."},
    sections:{},results:[],today:[],arrangements:[],
  };
  return result;
}

function assessmentPatientContentView() {
  const result = assessmentView();
  result.patient_content = {
    ...result.patient_content,
    schema_version:"patient-content-1",
    events:[
      {event_id:"content-assessment",event_revision:1,title:"Assessment for acute respiratory illness",status:"recorded",status_label:"Recorded by your care team",occurred_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"},source_keys:["doc-flu-002-physician-assessment"],fact_ids:["diagnosis-influenza"]},
      {event_id:"content-measurements",event_revision:1,title:"Respiratory rate 18/min",status:"recorded",status_label:"Recorded by your care team",occurred_time:{value:"2026-02-04T09:20:00+02:00",precision:"instant"},source_keys:["doc-flu-002-physician-assessment"],fact_ids:["temp","pulse","resp-rate","bp","oxygen"]},
      {event_id:"content-sample",event_revision:1,title:"Nose sample collected",status:"completed",status_label:"Completed",occurred_time:{value:"2026-02-04T09:47:00+02:00",precision:"instant"},source_keys:["doc-flu-002-physician-assessment","doc-flu-003-specimen-collection"],fact_ids:["pcr-order","sample-collected"],claims:[{text:"A sample from the back of your nose was collected at 09:47 on 4 February 2026.",fact_ids:["sample-collected"]}],detail_sections:[{text:"The sample was sent to the laboratory for analysis.",fact_ids:["sample-collected"]}]},
    ],
  };
  return result;
}

async function runtime({ page = "home", unread = 3, playback = null, readFailure = false, preview = null, sourceView = null, patientLibrary = [], missingSnapshots = [], assessmentEventId = "doctor-assessment-event", patientEventId = "content-sample" } = {}) {
  const route = playback
    ? `/patient/navigation-patient/playback?step=${playback.step}&mode=${playback.mode}&playback_id=${encodeURIComponent(playback.id)}&review_session=review-session${page === "home" ? "" : `&section=${page}`}`
    : page === "assessment"
      ? `/patient/navigation-patient/assessment?event_id=${encodeURIComponent(assessmentEventId)}&return_to=home`
      : page === "step"
        ? `/patient/navigation-patient/step?event_id=${encodeURIComponent(patientEventId)}&return_to=home`
    : `/patient/navigation-patient${page === "home" ? "" : `/${page}`}${preview ? `?preview_proposal=${encodeURIComponent(preview.id)}&preview_edits=${encodeURIComponent(preview.edits)}` : ""}`;
  const dom = new JSDOM(read("patient.html"), { url: `http://localhost${route}`, runScripts: "outside-only", pretendToBeVisual: true });
  const historyBack = trackHistoryBack(dom.window);
  const { window } = dom, context = dom.getInternalVMContext();
  let serverView = sourceView || view(), serverNotifications = notifications(unread);
  const serverPatientLibrary = clone(patientLibrary);
  let notificationsUnavailable = false;
  const errors = [], requests = [];
  window.setInterval = () => 1;
  window.clearInterval = () => {};
  window.scrollTo = () => {};
  window.HTMLElement.prototype.scrollIntoView = function () {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
  window.HTMLDialogElement.prototype.close = function () { this.open = false; this.dispatchEvent(new window.Event("close")); };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    const parsed = new URL(String(url), window.location.origin);
    const endpoint = parsed.pathname;
    const method = options.method || "GET";
    requests.push({ endpoint, method, snapshot: parsed.searchParams.get("snapshot_id") });
    let payload;
    if (method === "POST" && endpoint.includes("/notifications/")) {
      if (readFailure) return { ok: false, status: 503, json: async () => ({ detail: "The update could not be marked as read." }) };
      const readAt = "2026-02-04T12:10:00+02:00";
      if (endpoint.endsWith("/read-all")) {
        serverNotifications.items.forEach((item) => { item.read_at = readAt; });
        serverNotifications.unread_count = 0;
        payload = { read_at: readAt, unread_count: 0 };
      } else {
        const id = decodeURIComponent(endpoint.split("/").at(-2));
        const item = serverNotifications.items.find((entry) => entry.notification_id === id);
        assert.ok(item, "只能标记已有消息");
        item.read_at = readAt;
        serverNotifications.unread_count -= 1;
        payload = { notification: item, unread_count: serverNotifications.unread_count };
      }
    } else if (method !== "GET") throw new Error(`未约定的模拟写入：${endpoint}`);
    else if (endpoint.endsWith("/notifications")) {
      if (notificationsUnavailable) return { ok: false, status: 503, json: async () => ({ detail: "Care updates are unavailable." }) };
      payload = serverNotifications;
    } else if (endpoint.endsWith("/contacts")) payload = { routes: [], requests: [], urgent_contacts: [] };
    else if (endpoint.includes("patient-explanations")) {
      if (missingSnapshots.includes(parsed.searchParams.get("snapshot_id"))) return { ok: false, status: 404, json: async () => ({ detail: "The requested knowledge version is no longer available." }) };
      payload = { entries: serverPatientLibrary, sources: [], snapshotId: "empty" };
    }
    else if (endpoint.endsWith("/published-sources")) payload = { sources: [] };
    else if (endpoint.endsWith("/pathway")) payload = serverView;
    else throw new Error(`未约定的模拟读取：${endpoint}`);
    return { ok: true, status: 200, json: async () => clone(payload) };
  };
  vm.runInContext(read("ui/format.js"), context, { filename: "ui/format.js" });
  vm.runInContext(read("patient-ui.js"), context, { filename: "patient-ui.js" });
  vm.runInContext(appSource, context, { filename: "app.js" });
  const run = (source) => vm.runInContext(source, context);
  window.__navigationView = clone(serverView);
  window.__navigationNotifications = clone(serverNotifications);
  window.__navigationInitial = { page, playback, assessmentEventId, patientEventId };
  run(`state.patientId="navigation-patient";
    state.selectedCase={id:"navigation-case",patient_id:"navigation-patient",name:"Navigation Patient"};
    state.view=__navigationView; state.sources=[]; state.notifications=__navigationNotifications;
    state.patientPage=__navigationInitial.page;
    state.patientAssessmentEventId=__navigationInitial.assessmentEventId;
    state.patientContentEventId=__navigationInitial.patientEventId;
    if (__navigationInitial.playback) {
      state.playbackReadOnly=true; state.playbackMode=true;
      state.playbackStep=__navigationInitial.playback.step;
      state.playbackKind=__navigationInitial.playback.mode;
      state.playbackManifest={playback_id:__navigationInitial.playback.id};
      bindPlaybackHistory();
    }
    PatientUI.render();`);
  const settle = async () => {
    await historyBack.wait();
    await new Promise((resolve) => setTimeout(resolve, 15));
    assert.deepEqual(errors, [], "页面操作不能抛出错误");
  };
  await settle();
  return {
    window, document: window.document, run, requests, settle,
    navigation: () => window.document.getElementById("patient-navigation"),
    link: (name) => window.document.querySelector(name === "updates" ? ".patient-updates-link"
      : `.patient-page-nav a[data-patient-page="${name}"]`),
    profileLink: (name) => window.document.querySelector(`.patient-profile-hub a[data-patient-page="${name}"]`),
    refresh: async ({ count = serverNotifications.unread_count, unavailable = false } = {}) => {
      serverView = view(serverView.version + 1); serverNotifications = notifications(count);
      notificationsUnavailable = unavailable;
      assert.equal(await run("refreshPatient({quiet:true,automatic:true})"), true, "正式页面读取应成功");
      await settle();
    },
    close: () => window.close(),
  };
}

function allPageLinks(runtime) {
  return [
    ...[...primaryPages, "updates"].map((page) => [page, runtime.link(page)]),
    ...[...profilePages.keys()].map((page) => [page, runtime.profileLink(page)]),
    ["home", runtime.document.querySelector(".patient-brand-inner .brand")],
  ];
}

function assertBadge(runtime, count) {
  const updates = runtime.link("updates");
  const badge = updates.querySelector(".patient-nav-badge");
  assert.equal(badge.hidden, count === 0);
  assert.equal(badge.textContent, count > 99 ? "99+" : String(count));
  assert.equal(badge.getAttribute("aria-hidden"), "true");
  assert.equal(updates.getAttribute("aria-label"), count ? `Updates, ${count} unread` : "Updates");
}

test("五个主栏目始终可用，图标由可读文字标识；Updates 在页头", async (t) => {
  const r = await runtime(); t.after(r.close);
  const nav = r.navigation().querySelector("nav");
  const links = [...nav.querySelectorAll("a")];
  assert.equal(r.navigation().hidden, false);
  assert.deepEqual(links.map((link) => link.dataset.patientPage), primaryPages);
  assert.deepEqual(links.map((link) => link.querySelector(".patient-nav-label").textContent), ["Home", "Pathway", "Learn", "Contact", "Profile"]);
  assert.ok(links.every((link) => link.querySelector('svg[aria-hidden="true"]')));
  assert.ok(r.link("updates").closest(".page-header"), "Updates 入口在页头，不占底部栏目");
});

test("档案目录连到三个独立页面并将焦点移到目的页的标题", async (t) => {
  const r = await runtime(); t.after(r.close);
  const title = r.document.getElementById("page-title");
  r.requests.length = 0;
  for (const [page, heading] of profilePages) {
    r.link("my-profile").click();
    assert.equal(r.window.location.pathname, "/patient/navigation-patient/my-profile");
    assert.equal(title.textContent, "Profile");
    assert.equal(r.document.activeElement, title);
    assert.equal(r.document.querySelectorAll(".patient-profile-hub a").length, profileHubPages.length);
    assert.equal(r.link("my-profile").getAttribute("aria-current"), "page");
    const entry = r.profileLink(page);
    assert.equal(new URL(entry.href).pathname, `/patient/navigation-patient/${page}`);
    entry.click();
    assert.equal(r.window.location.pathname, `/patient/navigation-patient/${page}`);
    assert.equal(title.textContent, heading);
    assert.equal(r.document.activeElement, title);
    // 报告和预约属于 Pathway 栏目；Updates 是页头入口，不点亮任何底部栏目。
    const section = { appointments: "history", reports: "history", profile: "my-profile" }[page];
    if (section) assert.equal(r.link(section).getAttribute("aria-current"), "location");
    else assert.equal(r.navigation().querySelector("[aria-current]"), null);
  }
  await r.settle();
  assert.deepEqual(r.requests, [], "目录与专页切换复用当前患者资料");
});

test("Profile 的 Language 打开独立语言页：每种语言一行、当前语言打勾、可返回档案", async (t) => {
  const r = await runtime({ page: "my-profile" }); t.after(r.close);
  r.run(`globalThis.PathwayI18n = { lang: "en", isDefault: true, languages: { en: { name: "English", dir: "ltr" }, ar: { name: "العربية", dir: "rtl" } },
    t: (text) => text, setLanguage(code) { globalThis.chosenLanguage = code; } };`);
  r.profileLink("language").click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/language");
  assert.equal(r.document.getElementById("page-title").textContent, "Language");
  assert.equal(r.link("my-profile").getAttribute("aria-current"), "location", "语言页属于 Profile 栏目");
  const rows = [...r.document.querySelectorAll(".patient-language-list [role=radio]")];
  assert.deepEqual(rows.map((row) => row.querySelector("strong").textContent), ["English", "العربية"]);
  assert.deepEqual(rows.map((row) => row.getAttribute("aria-checked")), ["true", "false"]);
  assert.ok(rows[0].querySelector(".patient-language-row-mark svg"), "当前语言有勾号");
  assert.equal(rows[0].querySelector(".patient-language-row-copy > span"), null, "名字相同时不重复写第二行");
  assert.equal(rows[1].querySelector(".patient-language-row-copy > span").textContent, "Arabic");
  assert.equal(rows[1].querySelector("bdi").getAttribute("dir"), "rtl");
  rows[1].click(); await r.settle();
  assert.equal(r.run("globalThis.chosenLanguage"), "ar");
  const back = r.document.querySelector(".patient-language-page .patient-step-back");
  assert.equal(back.textContent.trim(), "Back to Profile");
  back.click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/my-profile");
});

test("无已发布路径时仍可打开档案目录和联系页", async (t) => {
  const r = await runtime({ page: "my-profile" }); t.after(r.close);
  r.run('state.view = { ...state.view, tracks: [] }; PatientUI.render();');
  assert.equal(r.document.querySelectorAll(".patient-profile-hub a").length, profileHubPages.length);
  r.link("contact").click(); await r.settle();
  assert.equal(r.document.getElementById("page-title").textContent, "Contact");
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/contact");
});

test("背景刷新保持原导航节点、档案入口焦点以及可见未读数", async (t) => {
  const r = await runtime({ page: "my-profile" }); t.after(r.close);
  const nav = r.navigation().querySelector("nav");
  const links = primaryPages.map((page) => r.link(page));
  r.profileLink("reports").focus();
  await r.refresh({ count: 2 });
  assert.equal(r.navigation().querySelector("nav"), nav);
  primaryPages.forEach((page, index) => assert.equal(r.link(page), links[index]));
  assert.equal(r.navigation().hidden, false);
  assert.equal(r.document.activeElement, r.profileLink("reports"));
  assertBadge(r, 2);
});

test("未读数随刷新更新，超过99仍读出真实数量", async (t) => {
  const r = await runtime({ unread: 123 }); t.after(r.close);
  assertBadge(r, 123);
  await r.refresh({ count: 1 }); assertBadge(r, 1);
  await r.refresh({ count: 0 }); assertBadge(r, 0);
  await r.refresh({ count: 4 }); assertBadge(r, 4);
});

test("更新加载失败时保留已知未读数，恢复后显示最新状态", async (t) => {
  const r = await runtime({ unread: 3 }); t.after(r.close);
  const updates = r.link("updates");
  await r.refresh({ count: 0, unavailable: true });
  assert.equal(updates.querySelector(".patient-nav-badge").textContent, "3");
  assert.equal(updates.querySelector(".patient-nav-badge").hidden, false);
  assert.match(updates.getAttribute("aria-label"), /^Updates, .*could not be checked, 3 previously unread$/);
  await r.refresh({ count: 0 });
  assert.equal(r.link("updates"), updates);
  assertBadge(r, 0);
});

test("打开一条更新标记已读后，导航的徽标立即同步并进入整页通知", async (t) => {
  const r = await runtime({ page: "updates" }); t.after(r.close);
  const updates = r.link("updates");
  r.document.querySelector('.patient-notification-card[data-notification-id="notice-0"] .patient-notification-action').click();
  await r.settle();
  assert.ok(r.requests.some((request) => request.method === "POST" && request.endpoint.endsWith("/notice-0/read")));
  assertBadge(r, 2);
  assert.equal(r.link("updates"), updates);
  assert.equal(r.document.getElementById("detail-dialog").open, false, "通知详情使用整页内容");
  assert.equal(r.run("state.patientPage"),"update-detail");
  assert.ok(r.document.querySelector(".patient-update-detail-page"));
});

test("全部标记已读后 Updates 徽标消失，主导航仍可用", async (t) => {
  const r = await runtime({ page: "updates" }); t.after(r.close);
  r.document.querySelector(".patient-notifications-mark-all").click();
  await r.settle();
  assert.ok(r.requests.some((request) => request.method === "POST" && request.endpoint.endsWith("/notifications/read-all")));
  assertBadge(r, 0);
  assert.equal(r.navigation().hidden, false);
  assert.equal(r.link("updates").getAttribute("aria-current"), "page");
});

test("标记已读失败时保留导航未读提示，仍可在整页阅读更新", async (t) => {
  const r = await runtime({ page: "updates", readFailure: true }); t.after(r.close);
  r.document.querySelector(".patient-notification-action").click(); await r.settle();
  assertBadge(r, 3);
  assert.equal(r.document.getElementById("detail-dialog").open, false, "保存已读失败不能阻止患者阅读原来关联的信息");
  assert.equal(r.run("state.patientPage"),"update-detail");
  assert.match(r.document.querySelector(".patient-notification-read-error").textContent, /still unread/);
  assert.match(r.document.getElementById("live-status").textContent, /still unread/, "已读失败时页面明确保留未读状态");
});

test("五个主栏目与品牌使用当前患者地址，选中态随实际页面更新", async (t) => {
  const r = await runtime(); t.after(r.close);
  for (const page of primaryPages) {
    const expected = `/patient/navigation-patient${page === "home" ? "" : `/${page}`}`;
    assert.equal(new URL(r.link(page).href).pathname, expected);
    r.link(page).click();
    assert.equal(r.link(page).getAttribute("aria-current"), "page");
    assert.equal(r.navigation().querySelectorAll('[aria-current="page"]').length, 1);
  }
  assert.equal(new URL(r.document.querySelector(".patient-brand-inner .brand").href).pathname, "/patient/navigation-patient");
});

test("正常患者页点品牌回首页时页内切换并保留当前患者", async (t) => {
  const r = await runtime({ page: "contact" }); t.after(r.close);
  r.requests.length = 0;
  const brand = r.document.querySelector(".patient-brand-inner .brand");
  brand.click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient");
  assert.equal(r.document.getElementById("page-title").textContent, "Hello, Navigation");
  assert.equal(r.requests.length, 0, "返回首页不应重新读取患者路径");
});

test("患者切换页面不重新读取大份路径、来源或通知数据", async (t) => {
  const r = await runtime({ page: "my-profile" }); t.after(r.close);
  r.requests.length = 0;
  r.link("history").click();
  await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/history");
  assert.equal(r.document.getElementById("page-title").textContent, "Your current care pathway");
  assert.equal(r.link("history").getAttribute("aria-current"), "page");
  assert.equal(r.document.activeElement, r.document.getElementById("page-title"));
  assert.deepEqual(r.requests, [], "同一患者已有资料时，切页只重画当前内容，不请求5MB路径等数据");
});

test("同一份路径绘制复用活动索引，换步骤或新路径后正确重建", async (t) => {
  const r = await runtime({ page: "care" }); t.after(r.close);
  const first = r.run("activeActivities()");
  assert.equal(first.length, 1);
  assert.equal(r.run("findActivity('care-record')"), first[0], "编号查找使用同一索引中的活动对象");
  assert.equal(r.run("activeActivities()"), first, "重复绘制不重新展开所有轨道");

  r.run("state.view = { ...state.view, tracks: [{ ...state.view.tracks[0], activities: [{ ...state.view.tracks[0].activities[0], id: 'new-care-record', title: 'Updated care' }] }] }; state.patientPage='care'; PatientUI.render();");
  const second = r.run("activeActivities()");
  assert.notEqual(second, first, "替换路径对象后建立新索引");
  assert.equal(second.length, 1);
  assert.equal(r.run("findActivity('care-record')"), undefined, "旧步骤活动不留在新路径索引");
  assert.equal(r.run("findActivity('new-care-record').title"), "Updated care");
});

test("浏览器前进和后退按原地址切页，不重新读取患者路径", async (t) => {
  const r = await runtime({ page: "my-profile" }); t.after(r.close);
  await new Promise((resolve) => setTimeout(resolve, 40));
  r.requests.length = 0;
  r.profileLink("reports").click(); await r.settle();
  assert.equal(r.document.getElementById("page-title").textContent, "Test reports");
  const back = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.back(); await back; await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/my-profile");
  assert.equal(r.document.getElementById("page-title").textContent, "Profile");
  const forward = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.forward(); await forward; await r.settle();
  assert.equal(r.document.getElementById("page-title").textContent, "Test reports");
  assert.deepEqual(r.requests, [], "前进和后退也复用已加载内容");
});

test("只读回看切换患者页面时保留当前步骤和回看身份且不读取新资料", async (t) => {
  const playback = { step: 4, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ page: "my-profile", playback }); t.after(r.close);
  r.requests.length = 0;
  r.link("history").click(); await r.settle();
  const url = new URL(r.window.location.href);
  assert.equal(url.pathname, "/patient/navigation-patient/playback");
  assert.equal(url.searchParams.get("step"), "4");
  assert.equal(url.searchParams.get("mode"), "source");
  assert.equal(url.searchParams.get("playback_id"), playback.id);
  assert.equal(url.searchParams.get("review_session"), "review-session");
  assert.equal(url.searchParams.get("section"), "history");
  assert.equal(r.document.getElementById("page-title").textContent, "Your current care pathway");
  assert.deepEqual(r.requests, []);
});

test("回看中的浏览器前进和后退可以切换页面且不丢失回看步骤", async (t) => {
  const playback = { step: 4, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ page: "my-profile", playback }); t.after(r.close);
  r.requests.length = 0;
  r.link("history").click(); await r.settle();
  assert.equal(new URL(r.window.location.href).searchParams.get("section"), "history");
  const back = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.back(); await back; await r.settle();
  assert.equal(new URL(r.window.location.href).searchParams.get("section"), "my-profile");
  assert.equal(r.document.getElementById("page-title").textContent, "Profile");
  const forward = new Promise((resolve) => r.window.addEventListener("popstate", resolve, { once: true }));
  r.window.history.forward(); await forward; await r.settle();
  const url = new URL(r.window.location.href);
  assert.equal(url.searchParams.get("section"), "history");
  assert.equal(url.searchParams.get("step"), "4");
  assert.equal(url.searchParams.get("mode"), "source");
  assert.equal(url.searchParams.get("playback_id"), playback.id);
  assert.equal(url.searchParams.get("review_session"), "review-session");
  assert.deepEqual(r.requests, []);
});

test("打开专页时不构建首页和完整历史内容", async (t) => {
  const r = await runtime({ page: "reports" }); t.after(r.close);
  assert.ok(r.document.querySelector("#patient-navigation .patient-page-nav"), "提前渲染专页时导航仍保留");
  assert.equal(r.link("history").getAttribute("aria-current"), "location", "报告列表属于 Pathway 栏目");
  assert.ok(r.document.querySelector(".patient-page-reports"));
  assert.equal(r.document.querySelector(".patient-profile-hub"), null);
  assert.equal(r.document.querySelector(".patient-overview"), null);
  assert.equal(r.document.querySelector(".patient-page-history"), null);
  assert.equal(r.document.querySelector(".patient-records"), null);
});

test("正文里的页面入口也使用同页导航", async (t) => {
  const r = await runtime(); t.after(r.close);
  r.requests.length = 0;
  const link = r.document.querySelector('main a[data-patient-page="history"]');
  assert.ok(link, "页面入口保留可复制的真实地址");
  link.click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/history");
  assert.equal(r.document.getElementById("page-title").textContent, "Your current care pathway");
  assert.deepEqual(r.requests, []);
});

test("只读回看也显示知识库说明；回看版本引用的知识版本已删除时改用当前版本，且不写入", async (t) => {
  const patientLibrary = [{
    explanationId:"library-flu-general", title:"Flu information from the Library", version:"1.0.0",
    audiences:["patient"], sourceIds:[],
    contentBlocks:[{blockId:"library-flu-text",type:"text",text:"Only this Library text appears as general health information.",displayOrder:1,audiences:["patient"]}],
  }];
  const sourceView = assessmentView();
  sourceView.summary = {...sourceView.summary, knowledge_snapshot_id:"deleted-snapshot"};
  const playback = { step: 2, mode: "source", id: "navigation-patient:source-history:knowledge" };
  const r = await runtime({page:"assessment", sourceView, patientLibrary, playback, missingSnapshots:["deleted-snapshot"]}); t.after(r.close);
  await r.settle();
  const page = r.document.querySelector(".patient-assessment-page");
  assert.ok(page, "回看中打开医生评估详情");
  assert.match(page.querySelector(".patient-knowledge")?.textContent || "", /Only this Library text appears as general health information/,
    "回看时知识库说明不能是空白");
  const reads = r.requests.filter((request) => request.endpoint === "/api/patient-explanations");
  assert.deepEqual(reads.map((request) => request.snapshot), ["deleted-snapshot", null], "旧版本不存在时只改用一次当前版本");
  assert.deepEqual(r.requests.filter((request) => request.method !== "GET"), [], "回看仍然只读");
  r.run("PatientUI.render()"); await r.settle();
  assert.equal(r.requests.filter((request) => request.endpoint === "/api/patient-explanations").length, 2, "已确认删除的版本不再反复请求");
});

test("了解里的病情专页显示路径上全部说明文章，讲病情本身的排最前", async (t) => {
  const entry = (id, title, topicTags) => ({explanationId:id, title, version:"1.0.0", audiences:["patient"], sourceIds:[], topicTags,
    contentBlocks:[{blockId:`${id}-text`,type:"text",text:`${title} text.`,displayOrder:1,audiences:["patient"]}]});
  const patientLibrary = [entry("route", "Who gives me my test result?", ["communication"]),
    entry("sample", "What is a nose sample?", ["test"]), entry("report", "What does a test report tell me?", ["test_result"]),
    entry("flu", "What is flu?", ["influenza", "condition"])];
  const sourceView = assessmentView();
  const activities = sourceView.tracks[0].activities;
  activities[4].explanation_ids = ["route", "sample", "report"];
  activities[0].explanation_ids = ["flu"];
  const r = await runtime({page:"learn-general", sourceView, patientLibrary}); t.after(r.close);
  await r.settle();
  assert.deepEqual([...r.document.querySelectorAll(".patient-learn-general .patient-knowledge-entry h3")].map((h) => h.textContent),
    ["What is flu?", "Who gives me my test result?", "What is a nose sample?", "What does a test report tell me?"],
    "专页不能只截前三篇；标题是“关于流感”，流感说明排第一");
});

test("Pathway 的医生评估打开标准步骤页：已审核文案在前，测量和检查收进 Clinical Notes", async (t) => {
  const r = await runtime({page:"history",sourceView:assessmentView()}); t.after(r.close);
  const card = [...r.document.querySelectorAll(".patient-pathway-card")].find((item) => /Doctor assessment/.test(item.textContent));
  assert.ok(card, "Pathway 页显示医生评估入口");
  // 设计稿每个步骤页同一结构（Petra 意见）：有已发布步骤内容时不再改走单独的评估页。
  assert.equal(card.dataset.patientPage, "step");
  card.click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/step");
  assert.equal(new URL(r.window.location.href).searchParams.get("event_id"), "assessment-copy-event");
  assert.equal(r.document.getElementById("detail-dialog").open, false);
  assert.equal(r.link("history").getAttribute("aria-current"), "location", "医生评估位于 Pathway 栏目");
  const page = r.document.querySelector(".patient-step-page");
  assert.ok(page);
  assert.equal(page.querySelector("h1").textContent, "Doctor assessment");
  assert.ok(page.querySelector(".patient-step-badge"), "状态用胶囊标签");
  assert.match(page.textContent, /Influenza A was suspected but not yet confirmed/);
  assert.match(page.textContent, /What happens next\?[\s\S]*secure message/);
  const notes = page.querySelector("details.patient-clinical-notes");
  assert.ok(notes, "有 Clinical Notes 折叠区");
  assert.match(notes.textContent, /Five measurements were recorded/);
  assert.match(notes.textContent, /A nose sample test was ordered/);
  assert.doesNotMatch(page.textContent, /RAW SOURCE TEXT MUST NOT APPEAR/);
  assert.equal(page.querySelector("img"), null, "不复用Figma示例医疗图片");
  page.querySelector(".patient-step-back").click(); await r.settle();
  assert.equal(r.window.location.pathname, "/patient/navigation-patient/history");
  assert.ok(r.document.querySelector(".patient-page-history"));
});

test("已完成的评估步骤没有“在等什么”时，用本步骤开出的检查说明接下来的事", async (t) => {
  const sourceView = assessmentView();
  const event = sourceView.patient_content.events[0];
  Object.assign(event, {kind:"assessment", status:"completed", waiting:[]});
  const r = await runtime({page:"step", sourceView, patientEventId:"assessment-copy-event"}); t.after(r.close);
  const page = r.document.querySelector(".patient-step-page");
  const next = [...page.querySelectorAll("section.patient-event-copy")].find((section) => /What happens next\?/.test(section.textContent));
  assert.ok(next);
  assert.match(next.textContent, /A nose sample test was ordered/);
  assert.doesNotMatch(next.textContent, /Five measurements/, "只取由开检查事实支撑的句子");
  assert.doesNotMatch(page.querySelector("details.patient-clinical-notes").textContent, /A nose sample test was ordered/, "不在 Clinical Notes 里重复");
  // 取样等非评估步骤里的“已开检查”发生在这一步之前，不当作“接下来”。
  event.kind = "procedure";
  const other = await runtime({page:"step", sourceView, patientEventId:"assessment-copy-event"}); t.after(other.close);
  assert.doesNotMatch(other.document.querySelector(".patient-step-page").textContent, /What happens next\?/);
});

test("评估页没有知识库匹配时不补写通用医学说明", async (t) => {
  const r = await runtime({page:"assessment",sourceView:assessmentView()}); t.after(r.close);
  const page = r.document.querySelector(".patient-assessment-page");
  assert.ok(page);
  assert.equal(page.querySelector(".patient-knowledge"), null);
  assert.doesNotMatch(page.textContent, /The test checks for:|The doctor recorded this assessment|The result has not arrived yet\.$/);
});

test("评估页标题和正文沿用共享设计令牌", async (t) => {
  const r = await runtime({page:"assessment",sourceView:assessmentView()}); t.after(r.close);
  const css = read("ui/patient-assessment.css");
  // 页头标题由所有整页详情共用的 patient-step.css 提供，评估页只定义自己的分区。
  assert.match(read("ui/patient-step.css"), /\.patient-step-heading h1 \{[^}]*var\(--font-size-heading-2\)/);
  assert.match(css, /font: var\(--type-patient-item\)/);
  assert.equal(r.document.querySelector(".patient-assessment-page > header.patient-step-heading h1") !== null, true);
  assert.doesNotMatch(css, /font:\s*\d+\s+\d+(?:\.\d+)?px\//);
  assert.equal(r.document.querySelector(".patient-assessment-page")?.classList.contains("patient-page-content"), true);
});

test("按已发布记录查看时，诊断卡与测量卡各自打开自己的步骤页", async (t) => {
  const r = await runtime({page:"history",sourceView:assessmentPatientContentView()}); t.after(r.close);
  const cards = [...r.document.querySelectorAll(".patient-pathway-card")];
  for (const [title, eventId] of [["Assessment for acute respiratory illness", "content-assessment"], ["Respiratory rate 18/min", "content-measurements"]]) {
    const card = cards.find((item) => item.textContent.includes(title));
    assert.equal(card?.dataset.patientPage, "step", `已发布历史事件打开自己的步骤页：${title}`);
    assert.equal(new URL(card.href).searchParams.get("event_id"), eventId);
  }
  const sample = cards.find((item) => item.textContent.includes("Nose sample collected"));
  assert.equal(sample.dataset.patientPage, "step");
});

test("Pathway 的已完成步骤和结束安排与记录评估一样打开全屏详情", async (t) => {
  const sourceView = assessmentPatientContentView();
  sourceView.patient_content.events.push({
    event_id:"content-ended-arrival",event_revision:1,title:"Arrival time and location",status:"ended",
    status_label:"Ended",occurred_time:{value:"2026-02-04T08:15:00+02:00",precision:"instant"},
    source_keys:["doc-old-arrival"],fact_ids:["old-arrival-fact"],
    historical_plan_details:[{text:"The earlier arrival arrangement is kept for your history."}],
  });
  const r = await runtime({page:"history",sourceView}); t.after(r.close);
  const nav = r.navigation().querySelector("nav");
  const cards = [...r.document.querySelectorAll(".patient-pathway-card")];
  const completed = cards.find((card) => /Nose sample collected/.test(card.textContent));
  const ended = cards.find((card) => /Arrival time and location/.test(card.textContent));
  assert.ok(completed);
  assert.ok(ended);
  for (let [card, eventId, title, status, detail] of [
    [completed,"content-sample","Nose sample collected","Completed","A sample from the back of your nose was collected"],
    [ended,"content-ended-arrival","Arrival time and location","Current","earlier arrival arrangement is kept for your history"],
  ]) {
    card = [...r.document.querySelectorAll(".patient-pathway-card")].find((item) => item.textContent.includes(title));
    assert.equal(card.dataset.patientPage,"step");
    assert.equal(new URL(card.href).searchParams.get("event_id"),eventId);
    assert.equal(r.run("state.patientPage"),"history");
    card.click(); await r.settle();
    assert.equal(r.run("state.patientPage"),"step","路径入口点击应切换到对应的全屏详情页");
    assert.equal(r.window.location.pathname,"/patient/navigation-patient/step");
    assert.equal(r.document.getElementById("detail-dialog").open,false,"路径事项不再从首页打开模态框");
    assert.equal(r.navigation().querySelector("nav"),nav,"全屏详情保留同一个底部导航");
    const page = r.document.querySelector(".patient-step-page");
    assert.ok(page);
    assert.match(page.querySelector("h1").textContent,new RegExp(title));
    assert.match(page.querySelector(".patient-step-meta").textContent,new RegExp(status));
    assert.match(page.textContent,new RegExp(detail,"i"));
    page.querySelector(".patient-step-back").click(); await r.settle();
    assert.equal(r.window.location.pathname,"/patient/navigation-patient/history");
    assert.ok(r.document.querySelector(".patient-pathway-card"));
  }
});

test("路径已结束时，最后一步的步骤页标 Completed，不标 Current", async (t) => {
  const sourceView = assessmentPatientContentView();
  sourceView.patient_summary.home = {kind:"complete", headline:"Your care pathway has ended", description:"No further steps are planned."};
  const r = await runtime({page:"history", sourceView}); t.after(r.close);
  const pathwayCards = [...r.document.querySelectorAll(".patient-pathway-card")];
  assert.equal(r.document.querySelector(".patient-pathway-current"), null, "Pathway 页也没有当前一步");
  pathwayCards.find((card) => card.textContent.includes("Nose sample collected")).click(); await r.settle();
  const badge = r.document.querySelector(".patient-step-page .patient-step-badge");
  assert.ok(badge);
  assert.match(badge.textContent, /Completed/);
  assert.equal(badge.classList.contains("patient-step-badge-current"), false);
});

function upcomingCallView() {
  const sourceView = assessmentPatientContentView();
  sourceView.tracks[0].activities.push({id:"nurse-call",track_id:"respiratory",activity_type:"contact",title:"Nurse follow-up call",status:"booked",
    facts:[{fact_id:"call-fact",fact_type:"appointment",status:"booked",scheduled_start:"2026-02-10T10:00:00+02:00",text:"A nurse follow-up call is booked."}]});
  sourceView.patient_content.events.push({event_id:"content-call",event_revision:1,kind:"appointment",title:"Nurse follow-up call",status:"planned",
    planned_time:{value:"2026-02-10T10:00:00+02:00",precision:"instant"},source_keys:["doc-call"],fact_ids:["call-fact"],
    claims:[{text:"A nurse will call you to check how you are recovering.",fact_ids:["call-fact"]}]});
  return sourceView;
}

test("从 Pathway 打开即将到来的预约是步骤页；从首页打开仍是预约详情", async (t) => {
  const r = await runtime({page:"history", sourceView:upcomingCallView()}); t.after(r.close);
  const card = [...r.document.querySelectorAll(".patient-pathway-card")].find((item) => item.textContent.includes("Nurse follow-up call"));
  assert.ok(card);
  card.click(); await r.settle();
  const page = r.document.querySelector(".patient-step-page");
  assert.ok(page.querySelector(".patient-step-back"), "保留返回 Pathway 的链接");
  assert.equal(page.querySelector(".patient-detail-close"), null, "不用首页弹窗样式的右上角关闭");
  assert.match(page.querySelector(".patient-step-badge").textContent, /Current/);
  const overview = [...page.querySelectorAll("section.patient-event-copy")].find((section) => /Overview/.test(section.textContent));
  assert.ok(overview, "Overview 在页面上，不收进 Clinical Notes");
  assert.match(overview.textContent, /A nurse will call you/);
  assert.equal(overview.closest("details"), null);

  const home = await runtime({page:"step", sourceView:upcomingCallView(), patientEventId:"content-call"}); t.after(home.close);
  assert.ok(home.document.querySelector(".patient-step-page .patient-detail-close"), "从首页打开仍是预约详情样式");
  assert.equal(home.document.querySelector(".patient-step-page .patient-step-back"), null);
});

test("首页当前情况的View details按唯一已发布事项打开全屏详情", async (t) => {
  const sourceView = assessmentPatientContentView();
  sourceView.patient_summary.overview = {
    kind:"waiting",headline:"Waiting for your test result",description:"The result has not been recorded yet.",
    activity_id:"assessment-pcr",track_id:"respiratory",fact_ids:["sample-collected"],
    source_keys:["doc-flu-003-specimen-collection"],
    selection:{fact_ids:["sample-collected"],source_keys:["doc-flu-003-specimen-collection"]},
  };
  const r = await runtime({sourceView}); t.after(r.close);
  const nav = r.navigation().querySelector("nav");
  const detailsLink = [...r.document.querySelectorAll("main .patient-next-details")]
    .find((link) => link.textContent.includes("View details"));
  assert.ok(detailsLink, "首页当前情况应提供详情入口");
  assert.equal(detailsLink.dataset.patientPage,"step");
  assert.equal(new URL(detailsLink.href).pathname,"/patient/navigation-patient/step");
  assert.equal(new URL(detailsLink.href).searchParams.get("event_id"),"content-sample");
  assert.equal(new URL(detailsLink.href).searchParams.get("return_to"),"home");
  detailsLink.click(); await r.settle();
  assert.equal(r.window.location.pathname,"/patient/navigation-patient/step");
  assert.equal(r.document.getElementById("detail-dialog").open,false,"View details不应再打开模态框");
  assert.equal(r.navigation().querySelector("nav"),nav,"打开详情后保留底部导航");
  assert.equal(r.document.querySelector(".patient-step-page h1").textContent,"Nose sample collected");
  // 从首页打开按设计稿详情样式：右上角关闭、小标签，不放返回链接和状态胶囊。
  assert.equal(r.document.querySelector(".patient-step-back"),null);
  assert.equal(r.document.querySelector(".patient-step-badge"),null);
  assert.ok(r.document.querySelector(".patient-detail-eyebrow").textContent.trim());
  const close = r.document.querySelector("a.patient-detail-close");
  assert.equal(close.getAttribute("aria-label"),"Close and go back to Home");
  close.click(); await r.settle();
  assert.equal(r.window.location.pathname,"/patient/navigation-patient");
  assert.ok(r.document.querySelector("a.patient-next-details"),"返回后仍在首页当前情况");
});

test("没有已发布步骤时，首页View details不猜测患者事件目标，保留原目标并整页打开", async (t) => {
  const sourceView = assessmentPatientContentView();
  // 有已发布步骤时首页卡片直接对应“当前一步”；这里检查没有步骤数据的旧发布内容。
  sourceView.patient_content = null;
  sourceView.patient_summary.overview = {
    kind:"waiting",headline:"Waiting for your test result",description:"The result has not been recorded yet.",
    activity_id:"assessment-pcr",track_id:"respiratory",fact_ids:["not-published-fact"],
    source_keys:["doc-flu-002-physician-assessment"],
  };
  const r = await runtime({sourceView}); t.after(r.close);
  const detailsLink = [...r.document.querySelectorAll("main .patient-next-details")]
    .find((link) => link.textContent.includes("View details"));
  assert.ok(detailsLink);
  assert.equal(detailsLink.dataset.patientPage,"detail","找不到对应已发布事项时不猜测患者事件目标");
  assert.equal(JSON.parse(new URL(detailsLink.href).searchParams.get("detail_route")).type,"activity");
  detailsLink.click(); await r.settle();
  assert.equal(r.document.getElementById("detail-dialog").open,false,"兼容旧活动目标也使用整页详情");
  assert.equal(r.run("state.patientPage"),"detail");
  assert.match(r.document.querySelector(".patient-generic-detail-content").textContent,/nasopharyngeal PCR panel was ordered/);
});

test("普通路径详情可以通过独立地址直接打开", async (t) => {
  const r = await runtime({page:"step",sourceView:assessmentPatientContentView(),patientEventId:"content-sample"}); t.after(r.close);
  assert.equal(r.document.getElementById("detail-dialog").open,false);
  assert.equal(r.document.querySelector(".patient-step-page h1").textContent,"Nose sample collected");
  assert.equal(r.link("home").getAttribute("aria-current"),"location");
  assert.equal(new URL(r.window.location.href).searchParams.get("event_id"),"content-sample");
});

test("回看各入口和品牌保持步号、模式、历史身份、会话；换步后使用新上下文", async (t) => {
  const playback = { step: 4, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ page: "my-profile", playback }); t.after(r.close);
  const nav = r.navigation().querySelector("nav");
  function checkContext(expected) {
    for (const [page, link] of allPageLinks(r)) {
      const url = new URL(link.href);
      assert.equal(url.pathname, "/patient/navigation-patient/playback");
      assert.equal(url.searchParams.get("step"), String(expected.step));
      assert.equal(url.searchParams.get("mode"), expected.mode);
      assert.equal(url.searchParams.get("playback_id"), expected.id);
      assert.equal(url.searchParams.get("review_session"), "review-session");
      assert.equal(url.searchParams.get("section"), page === "home" ? null : page);
    }
  }
  checkContext(playback);
  const updates = r.link("updates"); updates.focus();
  const next = { step: 2, mode: "published", id: "navigation-patient:publication-history:456" };
  r.window.__nextNavigationContext = next;
  r.run("state.playbackStep=__nextNavigationContext.step; state.playbackKind=__nextNavigationContext.mode; state.playbackManifest={playback_id:__nextNavigationContext.id}; PatientUI.render();");
  checkContext(next);
  assert.equal(r.navigation().querySelector("nav"), nav);
  assert.equal(r.document.activeElement, updates);
  assert.equal(r.navigation().hidden, false);
  assert.equal(r.requests.some((request) => request.method !== "GET"), false, "查看回看导航不得写入患者状态");
});

test("从联系页点品牌首页时按页内导航处理，不重载并保留配对回看步号", async (t) => {
  const playback = { step: 12, mode: "source", id: "navigation-patient:source-history:123" };
  const r = await runtime({ page: "my-profile", playback }); t.after(r.close);
  r.requests.length = 0;
  r.link("contact").click(); await r.settle();
  let url = new URL(r.window.location.href);
  assert.equal(url.searchParams.get("step"), "12");
  assert.equal(url.searchParams.get("section"), "contact");

  const brand = r.document.querySelector(".patient-brand-inner .brand");
  assert.equal(brand.dataset.patientPage, "home", "品牌首页必须走同一页内导航处理器");
  brand.click(); await r.settle();
  url = new URL(r.window.location.href);
  assert.equal(url.pathname, "/patient/navigation-patient/playback");
  assert.equal(url.searchParams.get("step"), "12");
  assert.equal(url.searchParams.get("mode"), "source");
  assert.equal(url.searchParams.get("playback_id"), playback.id);
  assert.equal(url.searchParams.get("review_session"), "review-session");
  assert.equal(url.searchParams.get("section"), null);
  assert.equal(r.document.getElementById("page-title").textContent, "Hello, Navigation");
  // 联系页只读一次的卫生站通讯录是固定参考资料，不算重载患者资料。
  assert.deepEqual(r.requests.filter((request) => request.endpoint !== "/api/health-centre-contacts"), [],
    "页内返回首页不应重载资料或触发回看重连");
});

test("未发布预览的所有患者页入口保留同一提案及编辑版，不跳到正式患者页面", async(t)=>{
  const r=await runtime({page:"my-profile",unread:0,preview:{id:"scope-proposal / original",edits:0}});t.after(r.close);
  for(const [page,link] of allPageLinks(r)) {
    const url=new URL(link.href);
    assert.equal(url.pathname,`/patient/navigation-patient${page==="home"?"":`/${page}`}`);
    assert.equal(url.searchParams.get("preview_proposal"),"scope-proposal / original");
    assert.equal(url.searchParams.get("preview_edits"),"0");assert.equal(url.searchParams.get("mode"),null);
  }
  r.requests.length = 0;
  r.document.querySelector(".patient-brand-inner .brand").click(); await r.settle();
  const home = new URL(r.window.location.href);
  assert.equal(home.pathname, "/patient/navigation-patient");
  assert.equal(home.searchParams.get("preview_proposal"), "scope-proposal / original");
  assert.equal(home.searchParams.get("preview_edits"), "0");
  assert.equal(r.document.getElementById("page-title").textContent, "Hello, Navigation");
  assert.equal(r.requests.length, 0, "未发布预览返回首页不能跳出提案或重新读取路径");
  assert.equal(r.requests.some(request=>request.method!=="GET"),false);
});
