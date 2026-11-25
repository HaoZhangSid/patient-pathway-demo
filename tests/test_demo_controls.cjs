/* 医护演示控制的实际 DOM 行为检查。只模拟接口，不启动第二个服务、浏览器或模型。
 * 运行前通过 NODE_PATH 提供 jsdom；检查不替代独立患者网页体验验收。
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");

const web = path.join(__dirname, "..", "pathway_generator", "web");
const html = fs.readFileSync(path.join(web, "index.html"), "utf8");
const formatSource = fs.readFileSync(path.join(web, "ui", "format.js"), "utf8");
const clinicianSource = fs.readFileSync(path.join(web, "ui", "clinician-review.js"), "utf8");
const originalApp = fs.readFileSync(path.join(web, "app.js"), "utf8");
assert.match(originalApp, /\binitialize\(\);\s*$/);
const app = originalApp.replace(/\binitialize\(\);\s*$/, "");
const clone = (value) => JSON.parse(JSON.stringify(value));

function demo(overrides = {}) {
  const value = {
    patient_id: "demo-patient", case_id: "demo-case", run_id: "run-1",
    mode: "baseline", scenario_id: "demo-sequential", status: "ready",
    queue_unit: "source_record", requires_restart: false,
    progress: { received: 5, total: 28, change_step: null, change_steps: [], source_count: 28 },
    review: { status: "approved", step: 5, proposal_id: "proposal-5" },
    last_receipt: { step: 5, outcome: "review_required", published: true },
    actions: { advance: true, start: true, reset: true, import: true },
    switch_options: [
      { scenario_id: "demo-sequential", requires_reset: true, can_continue: false },
      { scenario_id: "demo-correction", requires_reset: true, can_continue: false },
    ],
  };
  const merged = { ...value, ...overrides };
  const descriptions = [
    { id: "demo-sequential", title: "Full care journey", kind: "first_contact_and_incremental", baseline_prefix: 28, change_step: null, total: 28 },
    { id: "demo-correction", title: "Prescription correction", kind: "prescription_record_correction", baseline_prefix: 17, change_step: 18, total: 19 },
  ];
  if (!Object.prototype.hasOwnProperty.call(overrides, "scenario_catalog")) {
    merged.scenario_catalog = { version: "demo-scenario-catalog-1", case_id: "demo-case", signature: "catalog-1",
      queue_version: "source-records-v1", queue_unit: "source_record", baseline_source_count: 28,
      options: descriptions.map((item) => ({ ...item, queue_version: "source-records-v1", queue_unit: "source_record",
        ...merged.switch_options.find((option) => option.scenario_id === item.id) })) };
  }
  return merged;
}

function view(activities = []) {
  return { patient_id: "demo-patient", version: 1, status: "ready", review_pending: false,
    as_of: "2026-02-04T12:04:00+02:00", tracks: [{ id: "general", title: "Current care", activities }] };
}

function source(key, title) {
  return { key, revisionId: `revision-${key}`, clinicalTime: "2026-02-04T12:00:00+02:00",
    sourcePayload: { title, documentType: "Care note", content: title } };
}

function activity(id, title, sourceKey, text = title) {
  return { id, title, status: "completed", activity_type: "contact", source_keys: [sourceKey],
    facts: [{ fact_id: `fact-${id}`, source_key: sourceKey, text, details: [] }],
    patient_explanation: text };
}

function runtime({ route = "/clinician", currentDemo = demo(), currentView = view(), review = null, sources = [], contacts = {requests:[]}, job = null, onPost = null } = {}) {
  const dom = new JSDOM(html, { url: `http://localhost${route}`, runScripts: "outside-only", pretendToBeVisual: true });
  const { window } = dom;
  const context = dom.getInternalVMContext();
  const requests = [];
  const errors = [];
  const server = { demo: clone(currentDemo), view: clone(currentView), review: clone(review), sources: clone(sources), contacts:clone(contacts), job:clone(job) };
  const originalTimeout = window.setTimeout.bind(window);
  window.setTimeout = (callback, milliseconds, ...args) => originalTimeout(callback, milliseconds === 850 ? 0 : milliseconds, ...args);
  window.scrollTo = () => {};
  window.HTMLDialogElement.prototype.showModal = function () { this.open = true; this.setAttribute("open", ""); };
  window.HTMLDialogElement.prototype.close = function (returnValue = "") {
    this.returnValue = returnValue; this.open = false; this.removeAttribute("open");
    this.dispatchEvent(new window.Event("close"));
  };
  window.addEventListener("error", (event) => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    const endpoint = String(url);
    const request = { endpoint, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null };
    requests.push(request);
    let payload;
    if (request.method === "POST") {
      if (!onPost) throw new Error(`Unexpected write: ${endpoint}`);
      payload = await onPost(request, server);
    } else if (endpoint.includes("/demo-state?")) payload = server.demo;
    else if (endpoint.endsWith("/pathway")) payload = server.view;
    else if (endpoint.endsWith("/sources")) payload = { sources: server.sources };
    else if (endpoint.endsWith("/review")) payload = server.review;
    else if (endpoint.endsWith("/contacts")) payload = server.contacts;
    else if (endpoint === "/api/record-trials") payload = { trials: [] };
    else if (endpoint === "/api/record-imports") payload = { imports: [] };
    else if (endpoint === "/api/patients") payload = { patients: [] };
    else if (endpoint === "/api/jobs/job-1") payload = server.job || { job_id: "job-1", status: "completed", result: { patient_id: "demo-patient" } };
    else throw new Error(`Unexpected mocked request: ${endpoint}`);
    if (payload?.__httpStatus) return {ok:false,status:payload.__httpStatus,json:async()=>clone(payload.body)};
    return { ok: true, status: 200, json: async () => clone(payload) };
  };
  vm.runInContext(formatSource, context, { filename: "ui/format.js" });
  vm.runInContext(clinicianSource, context, { filename: "ui/clinician-review.js" });
  vm.runInContext(app, context, { filename: "app.js" });
  window.__initial = clone({
    cases: [{ id: "demo-case", patient_id: "demo-patient", name: "Demo patient", delivery_count: 28,
      scenarios: [{ id: "demo-sequential", title: "Full care journey" },
        { id: "demo-correction", title: "Prescription correction", baseline_prefix: 17 }] }],
    patientId: "demo-patient", demoReady: true, demo: currentDemo, view: currentView, review, sources,
  });
  vm.runInContext("Object.assign(state, __initial); state.selectedCase=state.cases[0]; renderStoryOptions(); renderCaseControls(); renderPathway(); updateControls();", context);
  const $ = (id) => window.document.getElementById(id);
  const render = () => vm.runInContext("renderCaseControls(); renderPathway(); updateControls();", context);
  const tick = () => new Promise((resolve) => setTimeout(resolve, 5));
  return {
    $, window, context, server, requests,
    writes: () => requests.filter((request) => request.method === "POST"),
    content: () => $("pathway-content").textContent,
    patch: (patch) => { window.__patch = clone(patch); vm.runInContext("Object.assign(state,__patch)", context); render(); },
    choose: (id) => { $("scenario-select").value = id; $("scenario-select").dispatchEvent(new window.Event("change")); },
    run: (code) => vm.runInContext(code, context),
    tick,
    idle: async () => {
      for (let attempt = 0; attempt < 100; attempt++) {
        await tick();
        if (!vm.runInContext("state.busy", context)) { assert.deepEqual(errors, []); return; }
      }
      assert.fail("The mocked operation did not finish");
    },
    close: () => window.close(),
  };
}

test("医护演示默认折叠，刷新和状态轮询保留使用者的开合选择", async (t) => {
  const r = runtime(); t.after(r.close);
  const controls = r.$("demo-controls");
  assert.equal(controls.open, false, "the secondary demo panel starts closed");
  await r.run("refreshPatient({quiet:true})");
  assert.equal(controls.open, false);
  controls.open = true;
  await r.run("refreshPatient({quiet:true})");
  assert.equal(controls.open, true, "refresh must not close an intentionally open panel");
  controls.open = false;
  await r.run("pollDemoState()");
  assert.equal(controls.open, false, "polling must not reopen a closed panel");
  assert.equal(r.$("delivery-count").textContent, "5 / 28");
  assert.equal(r.$("advance-button").disabled, false, "the receive action remains available inside the panel");
});

test("预约改期从当前发布页创建独立分支，分支状态清楚且保留患者入口", (t) => {
  const current = demo();
  current.scenario_catalog.options.push({ id:"demo-reschedule", title:"Reschedule an appointment",
    kind:"care_arrangement_change", baseline_prefix:6, change_step:7, total:7,
    queue_version:"source-records-v1", queue_unit:"source_record", can_continue:false, requires_reset:true });
  const r = runtime({currentDemo:current}); t.after(r.close);
  assert.equal(r.$("change-branch-controls").hidden, false);
  assert.equal(r.$("change-branch-select").value, "demo-reschedule");
  assert.equal(r.$("change-branch-button").disabled, false);
  assert.match(r.$("change-branch-help").textContent, /appointment is still current.*original page stays unchanged/i);

  const branch = {...r.run("state.cases[0]"), patient_id:"demo-patient-branch", _change_branch:true};
  r.patch({changeBranch:{patient_id:"demo-patient-branch",source_patient_id:"demo-patient",case_id:"demo-case",
      scenario_id:"demo-reschedule",scenario_title:"Reschedule an appointment"},
    selectedCase:branch,patientId:"demo-patient-branch",demo:demo({patient_id:"demo-patient-branch",mode:"change_branch",
      scenario_id:"demo-reschedule",status:"awaiting_review",progress:{received:1,total:1}}),
    demoReady:true,view:view(),review:{status:"pending",proposal:{proposal_id:"branch-review"}}});
  assert.equal(r.$("change-branch-controls").hidden, true);
  assert.equal(r.$("scenario-select").closest("details").hidden, true);
  assert.equal(r.$("change-branch-patient-link").hidden, false);
  assert.equal(r.$("change-branch-patient-link").getAttribute("href"), "/patient/demo-patient-branch");
  assert.match(r.$("demo-run-status").textContent, /branch patient page still shows its starting version/i);
  assert.equal(r.writes().length, 0);
});

test("原病例有待审核更新时仍可从已发布页面另开改期分支", (t) => {
  const current = demo({status:"awaiting_review", actions:{advance:false,start:false,reset:false,import:false}});
  current.scenario_catalog.options.push({ id:"demo-reschedule", title:"Reschedule an appointment",
    kind:"care_arrangement_change", baseline_prefix:6, change_step:7, total:7,
    queue_version:"source-records-v1", queue_unit:"source_record", can_continue:false, requires_reset:true });
  const review = {status:"pending", proposal:{proposal_id:"unpublished-update"}, current:view(), proposed:view()};
  const r = runtime({currentDemo:current,review}); t.after(r.close);
  assert.equal(r.$("change-branch-select").disabled, false);
  assert.equal(r.$("change-branch-button").disabled, false);
  assert.equal(r.$("advance-button").disabled, true, "the original pending update still blocks receiving another source");
  assert.equal(r.$("scenario-button").disabled, true, "replacing the original scenario remains blocked");
});

test("根入口使用医护角色，不再启动实际医患同页切换", (t) => {
  const r = runtime({route:"/"}); t.after(r.close);
  assert.equal(r.window.document.body.dataset.role, "clinician");
  assert.equal(r.window.document.body.dataset.presentation, "clinician");
  for (const id of ["review-view-button","patient-view-button","patient-select","play-button","knowledge-admin-link"]) {
    assert.equal(r.$(id),null,`${id}没有继续留在DOM中依赖隐藏`);
  }
  assert.equal(r.window.document.querySelector('link[href^="/styles.css"]'),null);
  for (const name of ["renderOverview","renderTrackTimeline","renderPatientPathway","renderUpdateSummary","activityCard","playSequence"]) {
    assert.equal(r.run(`typeof ${name}`),"undefined",`${name}旧后备实现已退出`);
  }
  assert.equal(r.$("other-view-link").getAttribute("href"), "/patient/demo-patient");
  assert.match(r.$("page-title").textContent, /Pathway review/);
});

test("医护用途入口默认不可操作，教程收起并区分重建过程与真实发布存档", (t) => {
  const dom = new JSDOM(html); t.after(() => dom.window.close());
  const document = dom.window.document;
  assert.equal(document.getElementById("open-simulation-button").disabled, true);
  const replay = document.getElementById("open-replay-button");
  assert.equal(replay.hasAttribute("href"), false);
  assert.equal(replay.getAttribute("aria-disabled"), "true");
  assert.equal(replay.tabIndex, -1);
  assert.equal(replay.textContent, "Review patient journey");
  assert.equal(document.getElementById("open-simulation-button").textContent, "Open simulation controls");
  const help = document.getElementById("workflow-help");
  assert.equal(help.open, false);
  assert.match(help.textContent, /rebuilt from approved records/);
  assert.match(help.textContent, /pages actually published/);
  assert.equal(help.querySelector("a").getAttribute("href"), "/help");
  assert.equal(document.querySelector(".workflow-card-step, .workflow-card-steps"), null);
});

test("未选患者、首次加载、空病例和首份待审分别说明原因且不能回看", async (t) => {
  const r = runtime(); t.after(r.close);
  const unavailable = () => {
    const replay = r.$("open-replay-button");
    assert.equal(replay.hasAttribute("href"), false);
    assert.equal(replay.getAttribute("aria-disabled"), "true");
    assert.equal(replay.tabIndex, -1);
    for (const type of ["click", "auxclick"]) {
      const event = new r.window.MouseEvent(type, {bubbles:true, cancelable:true, button:type === "auxclick" ? 1 : 0});
      replay.dispatchEvent(event);
      assert.equal(event.defaultPrevented, true, type);
    }
  };
  r.patch({patientId:null, selectedCase:null, view:null});
  unavailable(); assert.match(r.$("replay-status").textContent, /Choose a patient/);
  r.patch({patientId:"demo-patient", selectedCase:r.run("state.cases[0]"), refreshingPatient:"demo-patient"});
  unavailable(); assert.match(r.$("replay-status").textContent, /Opening.*published pathway/);
  r.patch({refreshingPatient:null, view:null});
  unavailable(); assert.match(r.$("replay-status").textContent, /unavailable.*Refresh/);
  r.patch({view:{patient_id:"demo-patient", version:null, status:"empty"}});
  unavailable(); assert.match(r.$("replay-status").textContent, /Publish an update/);
  r.patch({view:{patient_id:"demo-patient", version:null, status:"awaiting_review", review_pending:true},
    review:{proposal:{proposal_id:"first-review",view:view()}}});
  unavailable(); assert.match(r.$("replay-status").textContent, /Publish an update/);
  assert.equal(r.writes().length, 0);
});

test("回看只认本患者正式版本，版本0、partial和无旧发布ID仍可打开", (t) => {
  const r = runtime(); t.after(r.close);
  for (const [version, status] of [[0,"ready"],[1,"partial"],[9,"ready"]]) {
    r.patch({view:{...view(), version, status, publication_id:null}});
    assert.equal(r.$("open-replay-button").hasAttribute("href"), true);
    assert.equal(r.$("open-replay-button").getAttribute("aria-disabled"), null);
    assert.equal(r.$("open-replay-button").tabIndex, 0);
    assert.equal(new URL(r.$("open-replay-button").href).pathname, "/patient/demo-patient/playback");
  }
  for (const invalid of [{...view(),patient_id:"other-patient"},{...view(),version:-1},{...view(),version:"2"},{...view(),version:null}]) {
    r.patch({view:invalid, lastPublishedVersion:99});
    assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
  }
});

test("旧正式过程不受普通生成忙碌、审核失败或演示目录失败影响", (t) => {
  const r = runtime(); t.after(r.close);
  r.patch({busy:true, demoReady:false, reviewError:{message:"Review unavailable"}, refreshingPatient:"demo-patient"});
  const replay = r.$("open-replay-button");
  assert.equal(replay.hasAttribute("href"), true);
  assert.equal(r.$("open-simulation-button").disabled, true);
  assert.match(r.$("replay-status").textContent, /Read-only.*approved records/);
  for (const [type, button, ctrlKey] of [["click",0,true],["auxclick",1,false]]) {
    const guardEvent = new r.window.MouseEvent(type,{bubbles:true,cancelable:true,button,ctrlKey});
    // 观察产品监听器是否拦截，再由测试阻止jsdom真的导航。
    let preventedBeforeTest = null;
    const observe = (captured) => { preventedBeforeTest = captured.defaultPrevented; captured.preventDefault(); };
    replay.addEventListener(type, observe, {once:true});
    replay.dispatchEvent(guardEvent);
    assert.equal(preventedBeforeTest, false, "可用入口应保留Ctrl／中键的新标签行为");
  }
  assert.equal(r.writes().length, 0);
});

test("点击时再次核对当前患者，尚未重绘的旧href也不能打开", (t) => {
  const r = runtime(); t.after(r.close);
  const replay = r.$("open-replay-button");
  assert.equal(replay.hasAttribute("href"), true);
  r.run('state.patientId="another-patient";');
  for (const type of ["click","auxclick"]) {
    replay.setAttribute("href", "/patient/demo-patient/playback?step=0");
    const event = new r.window.MouseEvent(type,{bubbles:true,cancelable:true,button:type === "auxclick" ? 1 : 0});
    replay.dispatchEvent(event);
    assert.equal(event.defaultPrevented, true);
    assert.equal(replay.hasAttribute("href"), false);
  }
  assert.equal(r.writes().length, 0);
});

test("教程和模拟入口只打开说明及现有控件，刷新轮询保留焦点和开合", async (t) => {
  const r = runtime(); t.after(r.close);
  r.$("demo-controls").scrollIntoView = () => {};
  const help = r.$("workflow-help"), summary = help.querySelector("summary");
  help.open = true; summary.focus();
  await r.run("refreshPatient({quiet:true})");
  await r.run("pollDemoState()");
  assert.equal(r.$("workflow-help"), help);
  assert.equal(help.open, true);
  assert.equal(r.window.document.activeElement, summary);
  const before = clone(r.run("state.demo"));
  r.$("open-simulation-button").click();
  assert.equal(r.$("demo-controls").open, true);
  assert.equal(r.$("confirmation-dialog").open, false);
  assert.deepEqual(clone(r.run("state.demo")), before);
  assert.equal(r.writes().length, 0);
});

test("明确重置从提交起撤掉旧回看，目录刷新等待期间也无旧入口", async (t) => {
  let releasePost, releaseCatalog;
  const postGate = new Promise((resolve) => { releasePost = resolve; });
  const catalogGate = new Promise((resolve) => { releaseCatalog = resolve; });
  const r = runtime({onPost:async (_request, server) => {
    await postGate;
    server.view = {...view(), version:null, status:"empty", tracks:[]};
    server.demo = demo({status:"empty", progress:{received:0,total:28}});
    return {status:"empty"};
  }}); t.after(r.close);
  const fetch = r.window.fetch;
  r.window.fetch = async (url, options) => {
    if (String(url) === "/api/record-trials") await catalogGate;
    return fetch(url, options);
  };
  r.$("reset-button").click(); await r.tick();
  assert.equal(r.$("open-replay-button").hasAttribute("href"), true, "尚未确认不会撤销旧版");
  r.$("confirmation-confirm").click(); await r.tick();
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
  releasePost(); await r.tick();
  assert.equal(r.run("state.view"), null);
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
  releaseCatalog(); await r.idle();
  assert.match(r.$("replay-status").textContent, /Publish an update/);
});

test("普通生成保留旧过程，显式重开的生成请求才暂停旧入口", async (t) => {
  for (const reset of [false,true]) {
    await t.test(reset ? "明确重开" : "普通生成", async (t) => {
      let release;
      const gate = new Promise((resolve) => { release = resolve; });
      const r = runtime({onPost:async (_request, server) => {
        await gate;
        server.demo = demo({status:"awaiting_review"});
        if (reset) server.view = {...view(), version:null, status:"awaiting_review"};
        return {job_id:"job-1", patient_id:"demo-patient"};
      }}); t.after(r.close);
      const pending = r.run(`submitPathwayJob("/api/cases/demo-case/advance", {reset:${reset}})`);
      await r.tick();
      assert.equal(r.$("open-replay-button").hasAttribute("href"), !reset);
      release(); await pending;
      assert.equal(r.$("open-replay-button").hasAttribute("href"), !reset);
      assert.equal(r.writes().length, 1);
    });
  }
});

test("重开后读失败不恢复旧资格，当前患者隔离，确认新版本后恢复", async (t) => {
  const r = runtime(); t.after(r.close);
  r.run("pauseJourneyEntryForReset()");
  const fetch = r.window.fetch;
  r.window.fetch = async (url, options) => {
    if (String(url).endsWith("/pathway")) throw new Error("Connection lost");
    return fetch(url, options);
  };
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
  assert.match(r.$("replay-status").textContent, /Refresh to confirm/);
  r.patch({patientId:"other-patient", selectedCase:{id:"other",patient_id:"other-patient"},
    view:{...view(),patient_id:"other-patient"}});
  assert.equal(r.$("open-replay-button").hasAttribute("href"), true, "旧患者的重开不能锁住新患者");
  r.patch({patientId:"demo-patient", selectedCase:r.run("state.cases[0]"), view:view()});
  r.window.fetch = fetch;
  r.server.demo = demo({status:"generating"});
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false, "重开仍在运行，读回旧版不能重新开放");
  r.server.view = {...view(), version:2, publication_id:"new-publication"};
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.$("open-replay-button").hasAttribute("href"), true);
});

test("切患者立即清旧入口和模拟教学提示，保留新患者已选场景", async (t) => {
  const r = runtime(); t.after(r.close);
  r.run('state.cases.push({id:"other-case",patient_id:"other-patient",name:"Other patient",scenarios:[]}); state.demoChoices["other-case"]="saved-other-choice"; state.simulationEntryHint="Full care journey is selected for the previous patient."; selectCase("other-case");');
  assert.equal(r.run("state.simulationEntryHint"), "");
  assert.equal(r.run('state.demoChoices["other-case"]'), "saved-other-choice");
  assert.equal(r.run("state.view"), null);
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
  assert.doesNotMatch(r.$("scenario-help").textContent, /previous patient/);
  await r.tick();
  assert.equal(r.writes().length, 0);
});

test("重置前发出的导入患者旧读取，晚到也不能重新开放即将清空的过程", async (t) => {
  let releaseRead, releaseReset;
  const readGate = new Promise((resolve) => { releaseRead = resolve; });
  const resetGate = new Promise((resolve) => { releaseReset = resolve; });
  const r = runtime({onPost:async (_request, server) => {
    await resetGate;
    server.view = {...view(),version:null,status:"empty",tracks:[]};
    return {status:"empty"};
  }}); t.after(r.close);
  r.patch({cases:[], selectedCase:{id:"demo-patient",patient_id:"demo-patient",name:"Imported patient",_record_kind:"import"}});
  const fetch = r.window.fetch;
  let held = false;
  r.window.fetch = async (url, options) => {
    const response = await fetch(url, options);
    if (String(url).endsWith("/pathway") && !held) { held = true; await readGate; }
    return response;
  };
  const oldRead = r.run("refreshPatient({quiet:true})");
  await r.tick();
  r.$("reset-button").click(); await r.tick();
  r.$("confirmation-confirm").click(); await r.tick();
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
  releaseRead(); await oldRead;
  assert.equal(r.run("state.busy"), true);
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
  assert.equal(r.run("state.journeyResetContext.patientId"), "demo-patient");
  releaseReset(); await r.idle();
  assert.equal(r.$("open-replay-button").hasAttribute("href"), false);
});

test("source-record progress and the receive action use the saved run without silently resetting", async (t) => {
  const r = runtime({ onPost: async (request, server) => {
    assert.equal(request.endpoint, "/api/cases/demo-case/advance");
    server.demo = demo({ status: "awaiting_review", progress: { received: 6, total: 28 },
      review: { status: "pending", step: 6 }, actions: { advance: false, start: false, reset: true, import: false } });
    return { job_id: "job-1", patient_id: "demo-patient" };
  } }); t.after(r.close);
  assert.equal(r.$("delivery-label").textContent, "Source records received");
  assert.equal(r.$("delivery-count").textContent, "5 / 28");
  assert.match(r.$("advance-button").textContent, /Generate next patient update/);
  r.$("advance-button").click(); await r.idle();
  assert.deepEqual(r.writes()[0].body, { patient_id: "demo-patient", run_id: "run-1", catalog_signature: "catalog-1", reset: false });
  assert.equal(r.writes().length, 1);
  assert.match(r.$("demo-run-status").textContent, /Record 6 of 28 is ready for review/);
  assert.match(r.content(), /review is being retrieved/i);
});

test("an old batch queue is kept until the same demo is explicitly restarted and confirmed", async (t) => {
  const r = runtime({ currentDemo: demo({ queue_unit: "delivery_batch", requires_restart: true,
    progress: { received: 3, total: 7 }, actions: { advance: false, start: true, reset: true, import: true } }),
  onPost: async (request, server) => {
    server.demo = demo({ status: "awaiting_review", progress: { received: 1, total: 28 },
      review: { status: "pending", step: 1 }, actions: { advance: false, start: false, reset: true, import: false } });
    return { job_id: "job-1", patient_id: "demo-patient" };
  } }); t.after(r.close);
  assert.equal(r.$("delivery-label").textContent, "Earlier update batches received");
  assert.equal(r.$("delivery-count").textContent, "3 / 7");
  assert.equal(r.$("advance-button").disabled, true);
  r.$("advance-button").click(); assert.equal(r.writes().length, 0);
  assert.equal(r.$("scenario-button").disabled, false);
  r.$("scenario-button").click(); await r.tick();
  assert.equal(r.$("confirmation-dialog").open, true);
  assert.match(r.$("confirmation-title").textContent, /Restart with individual records/);
  assert.match(r.$("confirmation-message").textContent, /clears.*published pathway and saved versions/);
  assert.equal(r.writes().length, 0);
  r.$("confirmation-cancel").click(); await r.tick();
  assert.equal(r.writes().length, 0);
  assert.equal(r.$("delivery-count").textContent, "3 / 7");
  r.$("scenario-button").click(); await r.tick();
  r.$("confirmation-confirm").click(); await r.idle();
  assert.deepEqual(r.writes().map((request) => request.body), [{ patient_id: "demo-patient", run_id: "run-1", catalog_signature: "catalog-1", reset: true, scenario_id: "demo-sequential" }]);
  assert.equal(r.$("delivery-label").textContent, "Source records received");
  assert.equal(r.$("delivery-count").textContent, "1 / 28");
});

test("failed legacy queues offer explicit restart and do not instruct an unavailable retry", (t) => {
  for (const status of ["failed", "interrupted"]) {
    const r = runtime({ currentDemo: demo({ status, queue_unit: "delivery_batch", requires_restart: true,
      progress: { received: 3, total: 7, inflight_step: 4 }, actions: { advance: false, start: true, reset: true, import: true } }) });
    t.after(r.close);
    assert.match(r.content(), /earlier simulation is kept/i);
    assert.doesNotMatch(r.content(), /retry/i);
    assert.doesNotMatch(r.$("demo-run-status").textContent, /retry/i);
    assert.equal(r.$("advance-button").disabled, true);
    assert.equal(r.$("scenario-button").disabled, false);
    assert.match(r.$("scenario-button").textContent, /Restart step-by-step simulation/);
  }
});

test("pending review and a resumed generation prevent receiving or switching demo scenarios", async (t) => {
  for (const status of ["awaiting_review", "generating"]) {
    const r = runtime({ currentDemo: demo({ status,
      active_job: status === "generating" ? { job_id: "job-running", status: "running", progress: { message: "Reading one record" } } : null,
      actions: { advance: false, start: false, reset: status !== "generating", import: false } }) }); t.after(r.close);
    r.choose("demo-correction");
    for (const id of ["advance-button", "scenario-select", "scenario-button", "import-button"]) assert.equal(r.$(id).disabled, true, `${status}: ${id}`);
    r.$("scenario-button").click();
    await r.run('startJob("scenario")');
    assert.equal(r.writes().length, 0);
    assert.equal(r.$("confirmation-dialog").open, false);
    if (status === "generating") assert.match(r.content(), /being prepared/);
    else assert.match(r.content(), /pending proposal/);
  }
});

test("a duplicate without a proposal is never presented as a newly published record", (t) => {
  for (const status of ["ready", "complete"]) {
    const received = status === "complete" ? 28 : 5;
    const r = runtime({ currentDemo: demo({ status, progress: { received, total: 28 }, review: { status: "none" },
      last_receipt: { step: received, outcome: "duplicate", published: false },
      actions: { advance: status !== "complete", start: true, reset: true, import: true } }) }); t.after(r.close);
    assert.match(r.$("demo-run-status").textContent, /already received/);
    assert.match(r.content(), /No new review or publication is needed/);
    assert.doesNotMatch(r.$("demo-run-status").textContent, /has been published/);
    assert.doesNotMatch(r.content(), /All records in this story are published/);
  }
});

test("historical import counts baseline sources instead of pretending one batch is one source", (t) => {
  const r = runtime({ currentDemo: demo({ mode: "historical_import", scenario_id: null, queue_unit: "history_import", status: "complete",
    progress: { received: 1, total: 1, source_count: 104 }, last_receipt: null,
    actions: { advance: false, start: true, reset: true, import: true } }) }); t.after(r.close);
  assert.match(r.$("delivery-label").textContent, /^Baseline records (?:included|in this import)$/);
  assert.equal(r.$("delivery-count").textContent, "104");
  assert.match(r.$("sequence-progress").textContent, /Full-history import is separate/);
  assert.match(r.$("demo-run-status").textContent, /baseline history has been received/i);
  assert.equal(r.$("advance-button").disabled, true);
});

test("an incorrect prescription and its correction remain two visibly distinct change records", (t) => {
  const r = runtime({ currentDemo: demo({ mode: "scenario", scenario_id: "demo-correction",
    progress: { received: 18, total: 19, change_step: 18, change_steps: [
      { step: 18, label: "Incorrect prescription recorded" }, { step: 19, label: "Prescription correction" },
    ] } }) }); t.after(r.close);
  assert.match(r.$("sequence-progress").textContent, /18 — Incorrect prescription recorded/);
  assert.match(r.$("sequence-progress").textContent, /19 — Prescription correction/);
  assert.equal(r.$("delivery-count").textContent, "18 / 19");
  assert.doesNotMatch(r.$("sequence-progress").textContent, /already corrected|correction complete/i);
});

test("a received source without a new proposal does not claim it was reviewed or published", (t) => {
  for (const status of ["ready", "complete"]) {
    const received = status === "complete" ? 28 : 5;
    const r = runtime({ currentDemo: demo({ status, progress: { received, total: 28 }, review: { status: "none" },
      last_receipt: { step: received, outcome: "no_visible_change", proposal_id: null, published: false },
      actions: { advance: status !== "complete", start: true, reset: true, import: true } }) }); t.after(r.close);
    assert.doesNotMatch(r.$("demo-run-status").textContent, /has been reviewed|received and reviewed|has been published/);
    assert.doesNotMatch(r.content(), /Every record has been reviewed/);
    assert.match(r.$("demo-run-status").textContent, /no (?:new )?review|no visible change|unchanged|stays the same/i);
  }
});

test("review separates the just-arrived source from earlier unpublished changes and shows both before publishing", (t) => {
  const a = activity("a", "Already published call", "source-a");
  const b = activity("b", "Earlier unpublished instruction", "source-b");
  const c = activity("c", "New appointment", "source-c");
  const sources = [source("source-a", "Published call source"), source("source-b", "Earlier unpublished source"), source("source-c", "Just arrived source")];
  const proposed = view([a, b, c]);
  // 更正证据也包含已发布原件；它不算这次新收到的第二份来源。
  proposed.last_update = { source_keys: ["source-c"], documents: [{ key: "source-c" }, { key: "source-a" }],
    patient_delta: { source_keys: ["source-b", "source-c"], changes: { added: ["b", "c"], updated: [], removed: [] } } };
  const r = runtime({ currentDemo: demo({ status: "awaiting_review", actions: { advance: false, start: false, reset: true, import: false } }),
    currentView: view([a]), sources,
    review: { proposal: { proposal_id: "proposal-c", view: proposed, source_keys: ["source-c"] }, current: view([a]),
      changes: { added: ["c"], updated: [], removed: [] }, source_records: [sources[2]],
      publication_source_keys: ["source-b", "source-c"], publication_source_records: sources.slice(1) } }); t.after(r.close);
  const document = r.window.document;
  assert.match(document.querySelector(".review-intro h2").textContent, /^1 record received$/);
  assert.match(document.querySelector(".review-intro").textContent, /earlier records that have not been published/);
  assert.deepEqual([...document.querySelectorAll(".review-change h3")].map((item) => item.textContent), ["Earlier unpublished instruction", "New appointment"]);
  const evidence = document.querySelector(".review-sources");
  assert.equal(evidence.querySelector("h2").textContent, "Record received this time");
  assert.match(evidence.querySelector(":scope > .review-source").textContent, /Just arrived source/);
  assert.match(evidence.querySelector("details summary").textContent, /1 earlier record also included/);
  assert.match(evidence.querySelector("details").textContent, /Earlier unpublished source/);
  assert.doesNotMatch(evidence.textContent, /Published call source/);
  assert.equal(r.$("advance-button").disabled, true);
});

test("a confirmation opened for an older run cannot reset the newly refreshed run", async (t) => {
  const r = runtime({ currentDemo: demo({ queue_unit: "delivery_batch", requires_restart: true,
    actions: { advance: false, start: true, reset: true, import: true } }) }); t.after(r.close);
  r.$("scenario-button").click(); await r.tick();
  assert.equal(r.$("confirmation-dialog").open, true);
  r.patch({ demo: demo({ run_id: "run-new", queue_unit: "delivery_batch", requires_restart: true,
    actions: { advance: false, start: true, reset: true, import: true } }) });
  r.$("confirmation-confirm").click(); await r.tick();
  assert.equal(r.writes().length, 0);
  assert.match(r.$("notice-text").textContent, /current demo changed/);
});

test("refresh replaces stale case-menu counts with the same confirmed snapshot as progress", async (t) => {
  const current = clone(demo().scenario_catalog);
  current.signature = "current-source-catalog";
  current.baseline_source_count = 78;
  Object.assign(current.options[0], { baseline_prefix: 78, total: 78 });
  Object.assign(current.options[1], { baseline_prefix: 50, change_step: 51, total: 52 });
  const r = runtime({ currentDemo: demo({ status: "complete", progress: { received: 78, total: 78 },
    scenario_catalog: current }) }); t.after(r.close);
  r.run("state.selectedCase.delivery_count=36; state.selectedCase.scenarios[1].baseline_prefix=27; renderCaseControls()");
  r.choose("demo-correction");
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.$("delivery-count").textContent, "78 / 78");
  assert.match(r.$("scenario-select").selectedOptions[0].textContent, /after 50 earlier records/);
  assert.match(r.$("scenario-help").textContent, /First generate the 50 earlier updates/);
  assert.doesNotMatch(r.$("scenario-help").textContent, /27|28/);
  r.$("scenario-button").click(); await r.tick();
  assert.equal(r.$("confirmation-dialog").open, true);
  assert.match(r.$("confirmation-message").textContent, /record 51, after 50 earlier source records/);
  assert.match(r.$("confirmation-message").textContent, /52 source records/);
  r.$("confirmation-cancel").click(); await r.tick();
  assert.equal(r.writes().length, 0);
});

test("a valid selected change remains selected when its current description is refreshed", async (t) => {
  const r = runtime(); t.after(r.close);
  r.choose("demo-correction");
  const current = clone(r.server.demo.scenario_catalog);
  current.signature = "catalog-renamed";
  current.options[1].title = "Correct the prescription record";
  r.server.demo.scenario_catalog = current;
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.$("scenario-select").value, "demo-correction");
  assert.match(r.$("scenario-select").selectedOptions[0].textContent, /Correct the prescription record/);
  assert.equal(r.writes().length, 0);
});

test("a removed selected demo is explained and never silently changes to the full journey", async (t) => {
  const r = runtime(); t.after(r.close);
  r.choose("demo-correction");
  const current = clone(r.server.demo.scenario_catalog);
  current.signature = "catalog-option-removed";
  current.options = [current.options[0]];
  r.server.demo.scenario_catalog = current;
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.$("scenario-select").value, "");
  assert.match(r.$("scenario-help").textContent, /previously selected demo is no longer available/);
  assert.equal(r.$("scenario-button").disabled, true);
  await r.run('startJob("scenario")');
  assert.equal(r.writes().length, 0);
  r.choose("demo-sequential");
  assert.doesNotMatch(r.$("scenario-help").textContent, /no longer available/);
});

test("polling updates a changed catalog even when the run and progress have not changed", async (t) => {
  const r = runtime(); t.after(r.close);
  r.choose("demo-correction");
  const current = clone(r.server.demo.scenario_catalog);
  current.signature = "catalog-only-update";
  Object.assign(current.options[1], { baseline_prefix: 20, change_step: 21, total: 22 });
  r.server.demo.scenario_catalog = current;
  await r.run("pollDemoState()");
  assert.equal(r.run("state.demo.run_id"), "run-1");
  assert.equal(r.$("delivery-count").textContent, "5 / 28");
  assert.match(r.$("scenario-select").selectedOptions[0].textContent, /20 earlier records/);
  assert.match(r.$("scenario-help").textContent, /First generate the 20 earlier updates/);
  assert.equal(r.requests.filter((request) => request.endpoint.endsWith("/pathway")).length, 1);
  assert.equal(r.writes().length, 0);
});

test("an absent or invalid catalog keeps the patient view but disables demo actions until refreshed", async (t) => {
  for (const invalid of [null, { ...demo().scenario_catalog, case_id: "another-case" },
    { ...demo().scenario_catalog, options: [{ ...demo().scenario_catalog.options[0], total: 1 }] }]) {
    const r = runtime(); t.after(r.close);
    r.server.demo.scenario_catalog = invalid;
    await r.run("refreshPatient({quiet:true})");
    assert.equal(r.run("state.demoReady"), false);
    assert.equal(r.run("state.view.patient_id"), "demo-patient");
    for (const id of ["scenario-select", "scenario-button", "advance-button", "import-button", "reset-button"]) {
      assert.equal(r.$(id).disabled, true, id);
    }
    assert.match(r.$("scenario-help").textContent, /must be confirmed.*Refresh/);
    await r.run('startJob("scenario")');
    assert.equal(r.writes().length, 0);
    r.server.demo = demo();
    await r.run("refreshPatient({quiet:true})");
    assert.equal(r.run("state.demoReady"), true);
    assert.equal(r.$("advance-button").disabled, false);
  }
});

test("a late response from another case cannot replace current progress or options", async (t) => {
  const r = runtime(); t.after(r.close);
  const fetchBefore = r.window.fetch;
  let release;
  const blocked = new Promise((resolve) => { release = resolve; });
  r.window.fetch = async (url, options) => {
    const response = await fetchBefore(url, options);
    if (String(url).includes("/demo-state?")) await blocked;
    return response;
  };
  const pending = r.run("refreshPatient({quiet:true})");
  await r.tick();
  r.patch({ cases: [{ id: "other-case", patient_id: "other-patient", scenarios: [] }],
    selectedCase: { id: "other-case", patient_id: "other-patient", scenarios: [] }, patientId: "other-patient",
    demo: null, demoReady: false, view: null, sources: [], review: null, loadToken: 200 });
  release(); await pending;
  assert.equal(r.run("state.patientId"), "other-patient");
  assert.equal(r.run("state.demo"), null);
  assert.equal(r.run("state.view"), null);
  assert.equal(r.$("delivery-count").textContent, "—");
  assert.doesNotMatch(r.$("scenario-select").textContent, /Prescription correction/);
  assert.equal(r.writes().length, 0);
});

test("a confirmation cannot start a demo using counts superseded while it was open", async (t) => {
  const r = runtime(); t.after(r.close);
  r.choose("demo-correction");
  r.$("scenario-button").click(); await r.tick();
  assert.equal(r.$("confirmation-dialog").open, true);
  const current = clone(r.server.demo.scenario_catalog);
  current.signature = "new-catalog-same-run";
  Object.assign(current.options[1], { baseline_prefix: 20, change_step: 21, total: 22 });
  r.server.demo.scenario_catalog = current;
  await r.run("refreshPatient({quiet:true})");
  r.$("confirmation-confirm").click(); await r.tick();
  assert.equal(r.writes().length, 0);
  assert.match(r.$("notice-text").textContent, /current demo changed/);
});

test("an earlier batch run and a new source-record option keep their units separate", async (t) => {
  const r = runtime({ currentDemo: demo({ queue_unit: "delivery_batch", requires_restart: true,
    progress: { received: 3, total: 7 }, actions: { advance: false, start: true, reset: true, import: true } }) });
  t.after(r.close);
  r.choose("demo-correction");
  assert.equal(r.$("delivery-count").textContent, "3 / 7");
  assert.match(r.$("delivery-label").textContent, /Earlier update batches/);
  assert.match(r.$("scenario-help").textContent, /individual source records/);
  assert.match(r.$("scenario-help").textContent, /First generate the 17 earlier updates/);
  r.$("scenario-button").click(); await r.tick();
  assert.match(r.$("confirmation-message").textContent, /19 source records/);
  r.$("confirmation-cancel").click(); await r.tick();
  assert.equal(r.$("delivery-count").textContent, "3 / 7");
  assert.equal(r.writes().length, 0);
});

test("the post-submit status path also rejects an unconfirmed demo catalog", async (t) => {
  const r = runtime({ onPost: async (request, server) => {
    assert.equal(request.body.catalog_signature, "catalog-1");
    server.demo = demo({ scenario_catalog: null, status: "awaiting_review",
      progress: { received: 6, total: 28 }, actions: { advance: false, start: false, reset: true, import: false } });
    return { job_id: "job-1", patient_id: "demo-patient" };
  } }); t.after(r.close);
  r.$("advance-button").click(); await r.idle();
  assert.equal(r.writes().length, 1);
  assert.equal(r.run("state.demoReady"), false);
  assert.equal(r.run("state.view.patient_id"), "demo-patient");
  assert.equal(r.$("scenario-button").disabled, true);
  assert.equal(r.$("advance-button").disabled, true);
  assert.match(r.$("scenario-help").textContent, /must be confirmed.*Refresh/);
});

test("rejecting the final record-trial proposal does not claim every received record was published", async (t) => {
  const published = activity("published-call", "Earlier published call", "source-one");
  const withheld = activity("withheld-note", "New care note", "source-two");
  const confirmed = view([published]);
  const proposed = view([published, withheld]);
  const pending = { proposal: { proposal_id: "final-trial-proposal", view: proposed }, current: confirmed };
  const r = runtime({ currentView: confirmed, review: pending,
    onPost: async (request, server) => {
      assert.equal(request.endpoint, "/api/patients/demo-patient/review/reject");
      assert.equal(request.body.proposal_id, "final-trial-proposal");
      server.review = { status: "none", proposal: null };
      return { status: "rejected", pathway: confirmed };
    } }); t.after(r.close);
  const trial = { id: "hearing-example", patient_id: "demo-patient", name: "Hearing records",
    _record_kind: "trial", progress: { completed: 2, total: 2 }, delivery_count: 2 };
  r.patch({ cases: [], recordTrials: [trial], selectedCase: trial });
  assert.match(r.content(), /New care note/);
  r.window.document.querySelector(".button-reject").click(); await r.idle();
  assert.match(r.content(), /All records in this story have arrived/);
  assert.match(r.content(), /patient page shows only what you published/i);
  assert.doesNotMatch(r.content(), /All records in this story are published|complete care story/);
  assert.equal(r.run("state.view.version"), confirmed.version);
  assert.equal(r.$("advance-button").disabled, true);
});

function wordingReviewRuntime(before, after) {
  const current = view([before]);
  const proposed = view([after]);
  proposed.wording_review = { id: "clearer-copy-1", remaining_fact_count: 0 };
  return runtime({ currentView: current,
    review: { proposal: { proposal_id: "clearer-copy-proposal", view: proposed }, current } });
}

test("a wording proposal does not ask clinicians to approve cache metadata or reordered identical copy", (t) => {
  const before = activity("scan", "Foot scan", "scan-source", "No bone infection was seen.");
  before.facts.push({ fact_id: "second-fact", text: "The result was recorded.", details: [] });
  before.patient_display = { patient_title: "Foot scan", patient_text: before.patient_explanation,
    fact_copy: { "fact-scan": before.facts[0].text, "second-fact": "The result was recorded." },
    language_status: { version: "old", status: "needs_review", issues: ["old-code"] } };
  const after = clone(before);
  after.patient_display.fact_copy = { "second-fact": "The result was recorded.", "fact-scan": before.facts[0].text };
  after.patient_display.language_status = { version: "new", status: "checked", issues: [] };
  after.patient_display.fact_language = { "fact-scan": { language_status: { version: "new", status: "checked" } } };
  const r = wordingReviewRuntime(before, after); t.after(r.close);
  assert.equal(r.window.document.querySelectorAll(".review-updated").length, 0);
  assert.match(r.content(), /no visible differences/);
  assert.match(r.content(), /Existing steps remain unchanged/);
});

test("a changed patient display fallback has a readable before and after even when extractor fields stay unchanged", (t) => {
  const before = activity("wound", "Wound check", "wound-source", "The wound is fully epithelialized.");
  before.patient_display = { patient_title: "Wound check", patient_text: "The wound was checked.",
    fact_copy: { "fact-wound": "The wound is fully epithelialized." } };
  const after = clone(before);
  after.patient_display.fact_copy["fact-wound"] = "The wound is fully covered with new skin.";
  const r = wordingReviewRuntime(before, after); t.after(r.close);
  const cards = r.window.document.querySelectorAll(".review-updated");
  assert.equal(cards.length, 1);
  const columns = cards[0].querySelectorAll(".review-comparison-values > div");
  assert.match(columns[0].textContent, /The wound is fully epithelialized\./);
  assert.match(columns[1].textContent, /The wound is fully covered with new skin\./);
  assert.notEqual(columns[0].querySelector("p").textContent, columns[1].querySelector("p").textContent);
  assert.match(cards[0].querySelector(".review-evidence").textContent, /fully epithelialized/);
});

test("new word explanations and grounded responsibility are visible review changes", (t) => {
  const before = activity("scan", "Foot scan", "scan-source", "An MRI scan was performed.");
  before.patient_display = { patient_title: "Foot scan", patient_text: before.patient_explanation,
    fact_copy: { "fact-scan": before.facts[0].text } };
  const after = clone(before);
  after.facts[0].responsible_party = "care_team";
  after.facts[0].responsibility_text = "The radiology team performed the scan.";
  after.patient_display.fact_language = { "fact-scan": { language_explanations: [{
    term_id: "mri", term: "MRI", explanation: "A scan that uses a magnet and radio waves.",
    source_title: "About MRI", source_url: "https://example.org/mri" }] } };
  const r = wordingReviewRuntime(before, after); t.after(r.close);
  const card = r.window.document.querySelector(".review-updated");
  const beforeColumns = [...card.querySelectorAll(".review-comparison-value:first-child")].map((cell) => cell.textContent).join("\n");
  const proposedColumns = [...card.querySelectorAll(".review-comparison-value:last-child")].map((cell) => cell.textContent).join("\n");
  assert.match(beforeColumns, /Not previously shown/);
  assert.match(proposedColumns, /The radiology team performed the scan/);
  assert.match(card.textContent, /Word explanation: MRI/);
  assert.match(proposedColumns, /A scan that uses a magnet and radio waves/);
  assert.match(proposedColumns, /https:\/\/example.org\/mri/);
});

test("normal clinical review still detects changed appointment timing", (t) => {
  const before = activity("call", "Nurse call", "call-source", "The nurse will call you.");
  before.planned_start = "2026-02-10T10:00:00+02:00";
  const after = clone(before);
  after.planned_start = "2026-02-11T10:00:00+02:00";
  const current = view([before]), proposed = view([after]);
  const r = runtime({ currentView: current,
    review: { proposal: { proposal_id: "clinical-proposal", view: proposed }, current } }); t.after(r.close);
  assert.equal(r.window.document.querySelectorAll(".review-updated").length, 1);
  assert.doesNotMatch(r.content(), /Only patient wording is being updated/);
});

function pendingReview(before, after, overrides = {}) {
  return {status:"pending", current:view(before ? [before] : []), proposed:view([after]), edits:[],
    proposal:{proposal_id:"saved-proposal",status:"pending",source_revision:1}, ...overrides};
}

function enterWording(r, title, explanation, reason = "Use clearer words") {
  const form = r.window.document.querySelector(".review-edit-form");
  const fields = form.querySelectorAll(".review-edit-input");
  [title,explanation,reason].forEach((value,index) => {
    fields[index].value = value; fields[index].dispatchEvent(new r.window.Event("input",{bubbles:true}));
  });
  return form;
}

function previewReady(r, changes = {}, eventChanges = {}) {
  const frame = r.window.document.querySelector(".review-preview-frame");
  r.window.dispatchEvent(new r.window.MessageEvent("message",{
    origin:r.window.location.origin,source:frame.contentWindow,
    data:{type:"pathway-preview-ready",patientId:"demo-patient",proposalId:"saved-proposal",editCount:0,...changes},
    ...eventChanges,
  }));
}

test("更正换了事实编号仍逐项比较日期、地点和同名的多条记录", (t) => {
  const before = activity("call","Nurse call","old-source","Your nurse will call.");
  before.planned_start = "2026-02-10T10:00:00+02:00";
  before.patient_display = {location:"North clinic"};
  before.facts[0].details = [{name:"Preparation",value:"Bring medicines"},{name:"Preparation",value:"Bring a glucose record"}];
  const after = clone(before); after.planned_start = "2026-02-11T10:00:00+02:00";
  after.patient_display.location = "Central clinic";
  after.facts[0].fact_id = "a-new-revision-id";
  after.facts[0].details[0].value = "Bring medicines and pump";
  const r = runtime({currentView:view([before]),review:pendingReview(before,after)}); t.after(r.close);
  const rows = [...r.window.document.querySelectorAll(".review-comparison-row")];
  assert.equal(rows.filter((row) => row.querySelector("h4").textContent === "Scheduled start").length,1);
  assert.match(rows.find((row) => row.querySelector("h4").textContent === "Scheduled start").textContent,/10 February 2026.*11 February 2026/);
  assert.match(rows.find((row) => row.querySelector("h4").textContent === "Location").textContent,/North clinic.*Central clinic/);
  const preparation = rows.find((row) => row.querySelector("h4").textContent === "Preparation");
  assert.match(preparation.querySelector(".review-comparison-value:first-child").textContent,/Bring a glucose record\nBring medicines/);
  assert.match(preparation.querySelector(".review-comparison-value:last-child").textContent,/Bring a glucose record\nBring medicines and pump/);
  assert.doesNotMatch(r.content(),/2026-02-11T/);
});

test("标题说明草稿刷新不丢，未保存不能发布，一次请求保存两项并重开同版本预览", async (t) => {
  const original = activity("scan","Foot scan","scan-source","Original patient explanation.");
  const published = view();
  const r = runtime({currentView:published,review:pendingReview(null,original),onPost:async(request,server) => {
    assert.equal(request.endpoint,"/api/patients/demo-patient/review/edit");
    assert.deepEqual(request.body,{proposal_id:"saved-proposal",activity_id:"scan",title:"Your scan result",
      patient_explanation:"The scan did not show an infection.",expected_title:"Foot scan",
      expected_patient_explanation:"Original patient explanation.",note:"Use clearer words"});
    const updated = clone(original); updated.title = request.body.title; updated.patient_explanation = request.body.patient_explanation;
    server.review = pendingReview(null,updated,{edits:[{activity_id:"scan",field:"title"},{activity_id:"scan",field:"patient_explanation"}]});
    return {review:server.review};
  }}); t.after(r.close);
  enterWording(r,"Your scan result","The scan did not show an infection.");
  r.run("renderPathway();updateControls()");
  assert.equal(r.window.document.querySelector(".review-edit-input").value,"Your scan result");
  assert.match(r.content(),/Unsaved changes.*preview still shows saved wording/);
  previewReady(r);
  await r.run("decideReview('confirm')");
  assert.equal(r.writes().length,0);
  assert.match(r.$("notice-text").textContent,/unsaved wording changes/i);
  r.window.document.querySelector(".review-edit-form").dispatchEvent(new r.window.Event("submit",{bubbles:true,cancelable:true}));
  await r.idle();
  assert.equal(r.writes().length,1);
  assert.equal(r.window.document.querySelector(".review-edit-input").value,"Your scan result");
  assert.match(r.window.document.querySelector(".review-preview-frame").src,/preview_proposal=saved-proposal&preview_edits=2$/);
  assert.equal(r.window.document.querySelector(".button-confirm").disabled,true);
  assert.deepEqual(r.server.view,published,"措辞保存不修改已发布患者内容");
  assert.match(r.$("notice-text").textContent,/Wording saved.*nothing has been published/);
});

test("保存失败保留整份草稿，刷新后仍能继续输入和保存", async (t) => {
  const original = activity("scan","Foot scan","scan-source","Original wording.");
  const r = runtime({review:pendingReview(null,original),onPost:async() => {throw new Error("Network unavailable");}}); t.after(r.close);
  const form = enterWording(r,"My title","My explanation","My reason");
  form.dispatchEvent(new r.window.Event("submit",{bubbles:true,cancelable:true})); await r.idle();
  assert.match(r.content(),/Saving could not be confirmed.*Your draft is kept/);
  await r.run("refreshPatient({quiet:true})");
  const fields = r.window.document.querySelectorAll(".review-edit-input");
  assert.deepEqual([...fields].map((field) => field.value),["My title","My explanation","My reason"]);
  assert.equal(r.run("ClinicianReview.pending().length"),1);
});

test("别处保存了新措辞时保留本人的稿，明确比较确认后才能以最新版本保存", async (t) => {
  const original = activity("scan","Foot scan","scan-source","Original wording.");
  const r = runtime({review:pendingReview(null,original),onPost:async(request,server) => {
    assert.equal(request.body.expected_title,"A colleague's saved title");
    assert.equal(request.body.expected_patient_explanation,"A colleague's saved explanation");
    const updated = clone(original); updated.title = request.body.title; updated.patient_explanation = request.body.patient_explanation;
    server.review = pendingReview(null,updated,{edits:[{activity_id:"scan"},{activity_id:"scan"},{activity_id:"scan"}]});
    return {review:server.review};
  }}); t.after(r.close);
  enterWording(r,"My draft title","My draft explanation");
  const changed = clone(original); changed.title = "A colleague's saved title"; changed.patient_explanation = "A colleague's saved explanation";
  r.server.review = pendingReview(null,changed,{edits:[{activity_id:"scan"}]});
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.window.document.querySelector(".review-edit-input").value,"My draft title");
  assert.match(r.window.document.querySelector(".review-draft-conflict").textContent,/A colleague's saved title.*A colleague's saved explanation/);
  assert.equal(r.window.document.querySelector(".review-edit-save").disabled,true);
  r.window.document.querySelector(".review-edit-rebase").click();
  assert.equal(r.window.document.querySelector(".review-edit-input").value,"My draft title");
  assert.equal(r.writes().length,0,"确认保留只调整比较基线，不静默保存或发布");
  assert.equal(r.window.document.querySelector(".review-edit-save").disabled,false);
  r.window.document.querySelector(".review-edit-form").dispatchEvent(new r.window.Event("submit",{bubbles:true,cancelable:true})); await r.idle();
  assert.equal(r.writes().length,1);
});

test("干净编辑器随新保存值更新，不会把旧措辞标成已保存", async (t) => {
  const original = activity("scan","Foot scan","scan-source","Original wording.");
  const r = runtime({review:pendingReview(null,original)}); t.after(r.close);
  const changed = clone(original); changed.title = "Latest saved title";
  r.server.review = pendingReview(null,changed,{edits:[{activity_id:"scan"}]});
  await r.run("refreshPatient({quiet:true})");
  assert.equal(r.window.document.querySelector(".review-edit-input").value,"Latest saved title");
  assert.equal(r.window.document.querySelector(".review-edit-save").disabled,true);
  assert.equal(r.run("ClinicianReview.pending().length"),0);
});

test("只接纳当前iframe本人提案编辑版本的预览就绪消息，轮询新编辑会退出旧预览", async (t) => {
  const original = activity("scan","Foot scan","scan-source");
  const r = runtime({review:pendingReview(null,original)}); t.after(r.close);
  const button = () => r.window.document.querySelector(".button-confirm");
  assert.equal(button().disabled,true);
  previewReady(r,{patientId:"another-patient"}); assert.equal(button().disabled,true);
  previewReady(r,{proposalId:"another-proposal"}); assert.equal(button().disabled,true);
  previewReady(r,{editCount:1}); assert.equal(button().disabled,true);
  previewReady(r,{}, {origin:"http://unrelated.example"}); assert.equal(button().disabled,true);
  previewReady(r,{}, {source:r.window}); assert.equal(button().disabled,true);
  previewReady(r); assert.equal(button().disabled,false);
  await r.run("refreshPatient({quiet:true,automatic:true})");
  const oldFrame = r.window.document.querySelector(".review-preview-frame");
  previewReady(r);
  r.server.review.edits.push({activity_id:"scan"});
  await r.run("refreshPatient({quiet:true,automatic:true})");
  assert.notEqual(r.window.document.querySelector(".review-preview-frame"),oldFrame);
  assert.match(r.window.document.querySelector(".review-preview-frame").src,/preview_edits=1$/);
  assert.equal(button().disabled,true);
  previewReady(r,{editCount:1}); assert.equal(button().disabled,false);
});

test("不发布理由随重绘保留，其他患者的未保存稿也会触发离开提醒", (t) => {
  const original = activity("scan","Foot scan","scan-source");
  const r = runtime({review:pendingReview(null,original)}); t.after(r.close);
  const note = r.window.document.querySelector(".review-note"); note.value="Please clarify this source"; note.dispatchEvent(new r.window.Event("input"));
  enterWording(r,"My unsaved title","My unsaved explanation");
  r.run("renderPathway();updateControls()");
  assert.equal(r.window.document.querySelector(".review-note").value,"Please clarify this source");
  r.patch({patientId:"another-patient",review:null});
  const event = new r.window.Event("beforeunload",{cancelable:true}); r.window.dispatchEvent(event);
  assert.equal(event.defaultPrevented,true);
});

test("回电请求未处理优先、标记与护理发布分开，加载失败保留已有问题", async (t) => {
  const r = runtime({contacts:{requests:[
    {request_id:"done",status:"handled",message:"Old handled request",created_at:"2026-02-01T10:00:00Z"},
    {request_id:"new",status:"received",message:"Which medicine should I use?",created_at:"2026-02-04T10:00:00Z"},
  ]}}); t.after(r.close); await r.tick();
  const cards = r.window.document.querySelectorAll(".clinician-callback-item");
  assert.match(cards[0].textContent,/Which medicine should I use/);
  assert.match(cards[1].textContent,/Old handled request/);
  assert.match(r.window.document.querySelector(".clinician-callbacks").textContent,/does not record a completed phone call or confirm treatment/);
  const previousFetch = r.window.fetch;
  r.window.fetch = async(url,options) => {if(String(url).endsWith("/contacts")) throw new Error("Unavailable");return previousFetch(url,options);};
  await r.run("refreshClinicianCallbacks()");
  assert.match(r.window.document.querySelector(".clinician-callbacks").textContent,/could not be refreshed.*Which medicine should I use/s);
  assert.equal(r.window.document.querySelectorAll(".clinician-callback-item").length,2);
  assert.equal(r.writes().length,0);
});

test("患者预览可切换手机与工作区宽度，不换提案或发出发布请求", (t) => {
  const r = runtime({review:pendingReview(null,activity("scan","Foot scan","scan-source"))}); t.after(r.close);
  const frame = r.window.document.querySelector(".review-preview-frame");
  const wide = r.window.document.querySelector('.review-preview-sizes [data-layout="desktop"]');
  assert.equal(wide.getAttribute("aria-pressed"),"false");
  wide.click();
  assert.equal(r.window.document.querySelector(".review-workspace").dataset.previewLayout,"desktop");
  assert.equal(wide.getAttribute("aria-pressed"),"true");
  assert.equal(r.window.document.querySelector(".review-preview-frame"),frame);
  assert.equal(r.writes().length,0);
});

test("请求标记已成功但列表刷新失败时，仍明确显示该请求已处理", async (t) => {
  let marked = false;
  const r = runtime({contacts:{requests:[{request_id:"new",status:"received",message:"Please explain my medicine",created_at:"2026-02-04T10:00:00Z"}]},
    onPost:async(request) => {assert.equal(request.endpoint,"/api/patients/demo-patient/contacts/new/complete");marked=true;return {status:"handled"};}}); t.after(r.close);
  await r.tick();
  const previousFetch = r.window.fetch;
  r.window.fetch = async(url,options) => {if(marked && String(url).endsWith("/contacts")) throw new Error("List unavailable");return previousFetch(url,options);};
  r.window.document.querySelector(".clinician-callback-button").click();
  await r.tick(); await r.tick();
  assert.equal(r.window.document.querySelector(".clinician-callback-state").textContent,"Request handled");
  assert.equal(r.window.document.querySelector(".clinician-callback-button").hidden,true);
  assert.match(r.window.document.querySelector(".clinician-callbacks").textContent,/No phone call was recorded/);
  assert.match(r.window.document.querySelector(".callback-load-error").textContent,/could not be refreshed/);
  assert.equal(r.writes().length,1);
});

test("页头来源库可查看每份原文并返回，审核草稿和未发布预览保持", (t) => {
  const received = source("scan-source","Scan report");
  received.sourcePayload.content = "The original report text remains available.";
  const original = activity("scan","Foot scan","scan-source");
  const r = runtime({sources:[received],review:pendingReview(null,original)}); t.after(r.close);
  enterWording(r,"My draft title","My draft explanation");
  const frame = r.window.document.querySelector(".review-preview-frame");
  assert.equal(r.$("sources-button").closest(".header-actions")?.className,"header-actions");
  assert.equal(r.$("sources-button").disabled,false);
  assert.equal(r.$("source-count").textContent,"1");
  r.$("sources-button").click();
  assert.equal(r.$("detail-dialog").open,true);
  assert.match(r.$("drawer-body").textContent,/Scan report/);
  r.$("drawer-body").querySelector(".source-entry").click();
  assert.match(r.$("drawer-body").textContent,/The original report text remains available/);
  assert.match(r.$("drawer-body").querySelector(".payload-tree pre").textContent,/The original report text remains available/);
  r.$("drawer-body").querySelector(".drawer-back").click();
  assert.equal(r.$("drawer-title").textContent,"Clinical source records");
  r.$("close-drawer").click();
  assert.equal(r.$("detail-dialog").open,false);
  assert.equal(r.window.document.querySelector(".review-edit-input").value,"My draft title");
  assert.equal(r.window.document.querySelector(".review-preview-frame"),frame);
  assert.equal(r.writes().length,0);
});

test("专业端先读临床日期作者与原文，完整来源背景和原字段默认收起且无丢失", (t) => {
  const received = source("triage-source","Telephone triage note");
  const originalText = "The patient reports cough and fever. A same-day face-to-face assessment was arranged.";
  Object.assign(received,{identity:{systemId:"clinic-system",sourcePatientId:"local-patient",recordId:"triage-record"},
    predecessorRevisionId:"earlier-revision",operation:"correct",authorRole:"triage_nurse",organizationId:"North Health Centre",unitId:"telephone-triage",
    authoredAt:"2026-02-04T08:15:00+02:00",received_at:"2026-02-04T08:22:00+02:00",revisionEffectiveAt:"2026-02-04T08:21:00+02:00",is_head:true,active:true});
  received.sourcePayload.content = originalText;
  const r = runtime({sources:[received]}); t.after(r.close);
  r.$("sources-button").click(); r.$("drawer-body").querySelector(".source-entry").click();
  const body = r.$("drawer-body");
  assert.equal(r.$("drawer-title").textContent,"Telephone triage note");
  const context = body.querySelector(".source-reading-context");
  assert.match(context.textContent,/4 February 2026.*Triage nurse.*North Health Centre/);
  const record = body.querySelector(".source-reading-document");
  assert.equal(record.querySelector(".source-content").textContent,originalText,"原文不改写或截断");
  assert.equal(record.closest("details"),null,"来源正文不要求先展开");
  assert.equal(body.querySelector(":scope > .detail-grid"),null,"完整元数据不能先于正文直接占满阅读层");
  const background = body.querySelector(".source-background");
  assert.equal(background.open,false);
  assert.equal(background.querySelectorAll("dt").length,16,"保留原先全部16项完整背景与版本");
  const metadata = Object.fromEntries([...background.querySelectorAll("dt")].map((label) => [label.textContent,label.nextElementSibling.textContent]));
  assert.equal(metadata["Source key"],"triage-source");
  assert.equal(metadata["Source system"],"clinic-system");
  assert.equal(metadata["Patient at source"],"local-patient");
  assert.equal(metadata["Record ID"],"triage-record");
  assert.equal(metadata.Revision,"revision-triage-source");
  assert.equal(metadata["Previous revision"],"earlier-revision");
  assert.equal(metadata["Current revision"],"Yes");
  assert.equal(metadata["Active record"],"Yes");
  assert.equal(metadata.Unit,"telephone-triage");
  assert.ok(context.compareDocumentPosition(record) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.ok(record.compareDocumentPosition(background) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
  const fields = [...body.querySelectorAll(":scope > details")].find((item) => item.querySelector("summary").textContent === "Original source fields");
  assert.equal(fields.open,false);
  assert.deepEqual(JSON.parse(fields.querySelector("pre").textContent),received.sourcePayload);
  assert.ok(background.compareDocumentPosition(fields) & r.window.Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(r.writes().length,0);
});

test("旧版本和停用身份在原文前直接可见，结构资料原字段仍可完整查看", (t) => {
  const received = source("old-source","Earlier appointment record");
  received.is_head = false; received.active = false;
  received.sourcePayload = {title:"Earlier appointment record",documentType:"Appointment",scheduledTime:"2026-02-11T10:00:00+02:00",location:"North clinic"};
  const r = runtime({sources:[received]}); t.after(r.close);
  r.$("sources-button").click(); r.$("drawer-body").querySelector(".source-entry").click();
  const status = r.$("drawer-body").querySelector(".source-reading-status");
  assert.match(status.textContent,/Earlier source version.*not the current revision.*marked inactive/);
  assert.equal(status.closest("details"),null,"不能把旧版本身份藏在背景中");
  assert.match(r.$("drawer-body").querySelector(".source-reading-document").textContent,/received as structured clinical data/);
  assert.deepEqual(JSON.parse(r.$("drawer-body").querySelector(".payload-tree pre").textContent),received.sourcePayload);
});

test("医护编辑提案及接收元数据统一到分钟，来源临床及作者时间不被改成UTC", t => {
  const raw="2026-02-04T10:04:07.123456";
  const before=activity("care","Earlier care","care-source"),after=activity("care","Updated care","care-source");
  for(const wordingOnly of [false,true]) {
    const current=view([before]),proposed=view([after]);proposed.last_update={received_at:raw};
    if(wordingOnly)proposed.wording_review={id:"system-time-check",remaining_fact_count:0};
    const received=source("care-source","Care source");
    received.clinicalTime=raw;received.authoredAt=raw;received.received_at=raw;
    const r=runtime({currentView:current,sources:[received],review:{current,proposal:{proposal_id:"system-time-proposal",created_at:raw,view:proposed},
      edits:[{activity_id:"care",editor:"reviewer",edited_at:raw}]}});t.after(r.close);
    assert.equal(r.window.document.querySelector(".review-revision").textContent,`${wordingOnly ? "Prepared" : "Received"} Wednesday 4 February 2026 at 12:04`);
    assert.match(r.window.document.querySelector(".review-edit-record").textContent,/Wednesday 4 February 2026 at 12:04$/);
    r.run("openSource('care-source')");
    const labels=Object.fromEntries([...r.$("drawer-body").querySelectorAll(".source-background dt")].map(label=>[label.textContent,label.nextElementSibling.textContent]));
    assert.equal(labels.Received,"Wednesday 4 February 2026 at 12:04");
    assert.equal(labels.Authored,"Wednesday 4 February 2026 at 10:04:07.123456");
    assert.equal(labels["Clinical time"],"Wednesday 4 February 2026 at 10:04:07.123456");
    assert.equal(received.received_at,raw);assert.equal(r.writes().length,0);
  }
});

function scopeReviewFixture({ failedSources = [] } = {}) {
  const original = activity("procedure-preparation", "Preparation for your procedure", "procedure-source", "Only before this procedure, follow the preparation instructions.");
  const current = view([original]);
  const proposed = clone(current);
  const evidence = "Preparation for this procedure: only before this procedure, follow the preparation instructions. After the procedure, the ward team takes over and these preparation instructions no longer apply.";
  proposed.scope_review = {id:"scope-review-1",version:"instruction-context-review-2",created_at:"2026-11-19T10:00:00Z",
    failed_sources:failedSources,review_changes:[{
      fact_id:original.facts[0].fact_id,source_key:"procedure-source",source_revision:"revision-procedure-source",
      source_identity:["demo-system","source-patient","procedure-record"],fact_type:"instruction",activity_name:original.title,text:original.patient_explanation,
      previous_scope:{kind:"condition",text:"Only before this procedure",condition:"Before the procedure"},
      current_scope:{kind:"event",text:"Only before this procedure",context_basis:"bounded",reference_id:"procedure-1",stage:"before procedure",
        starts_at:"2026-10-07",ends_at:"2026-10-08",end_condition:"The procedure has ended",evidence_quotes:[evidence],context_evidence:[evidence]},
      previous_transition:{kind:"responsibility_handover",scope_kind:"event",text:"The ward team takes over after the procedure.",
        reference_id:"procedure-1",stage:"after procedure",from_party:"patient",to_party:"care_team",
        evidence_quotes:["After the procedure, the ward team takes over and these preparation instructions no longer apply."]},
      current_transition:{kind:"responsibility_handover",scope_kind:"event",text:"The ward team takes over after the procedure.",
        reference_id:"procedure-1",stage:"after procedure",from_party:"patient",to_party:"care_team",
        evidence_quotes:["After the procedure, the ward team takes over and these preparation instructions no longer apply."]},
      context_evidence:[evidence],
    }]};
  const record=source("procedure-source","Procedure preparation note");
  record.identity={systemId:"demo-system",sourcePatientId:"source-patient",recordId:"procedure-record"};
  record.sourcePayload.content=evidence;
  return {current,proposed,record,evidence,
    review:{status:"pending",current,proposed,edits:[],proposal:{proposal_id:"scope-proposal",status:"pending",source_revision:8,created_at:"2026-11-19T10:00:00Z"}}};
}

function scopeEntry(r) { return [...r.window.document.querySelectorAll("button")].find((button)=>button.textContent==="Review instruction context"); }

test("背景重审入口只准备待审背景，不接收新病例或直接发布", async (t) => {
  const fixture=scopeReviewFixture({failedSources:[{source_key:"other-source",error_code:"unavailable"}]});
  const r=runtime({currentView:fixture.current,sources:[fixture.record],job:{job_id:"job-1",status:"completed",result:{patient_id:"demo-patient",status:"pending",scope_review:fixture.proposed.scope_review}},
    onPost:async(request,server)=>{
      assert.equal(request.endpoint,"/api/patients/demo-patient/scope-review");assert.deepEqual(request.body,{});
      server.review=fixture.review;server.demo=demo({status:"awaiting_review",review:{status:"pending",kind:"scope",proposal_id:"scope-proposal"}});
      return {job_id:"job-1"};
    }});t.after(r.close);
  assert.match(r.window.document.querySelector(".review-scope-option").textContent,/Changes need review before publication/);
  scopeEntry(r).click();await r.idle();
  assert.equal(r.writes().length,1);assert.equal(scopeEntry(r),undefined);
  assert.deepEqual(r.server.view,fixture.current);assert.equal(r.run("state.view.version"),fixture.current.version);
  assert.match(r.$("notice-text").textContent,/ready to review.*patient page has not changed.*previously approved context is retained/s);
  assert.match(r.$("demo-run-status").textContent,/No new record was received.*demo progress has not changed/s);
  assert.equal(r.$("delivery-count").textContent,"5 / 28");
  assert.match(r.content(),/Instruction context ready to review/);assert.doesNotMatch(r.content(),/\d+ records? received|new treatment decision was made|Received 19 November/);
});

test("背景前后比较包含全部范围与责任字段、完整原段落和准确来源版本", (t)=>{
  const fixture=scopeReviewFixture();
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});t.after(r.close);
  const block=r.window.document.querySelector(".review-scope-context");
  const before=block.querySelector(".review-comparison-value:first-child"),after=block.querySelector(".review-comparison-value:last-child");
  assert.match(before.textContent,/Currently shared context.*Only before this procedure.*Condition: Before the procedure.*Responsibility was handed over/s);
  assert.match(after.textContent,/Context after publication.*Applies within the linked part of care.*procedure-1.*before procedure.*7 October 2026.*8 October 2026.*The procedure has ended/s);
  assert.match(after.textContent,/Responsibility was handed over.*Applies to: A particular procedure or event.*after procedure.*Responsibility from: Patient.*Responsibility to: Care team/s);
  assert.equal(block.querySelector("blockquote").textContent,fixture.evidence);
  assert.equal(block.querySelector(".review-scope-transition-evidence"),null,"unchanged event history is not part of this review");
  assert.doesNotMatch(block.textContent,/No quoted source text supporting this stage or handover/);
  assert.match(block.textContent,/Original record: procedure-source · Version: revision-procedure-source/);
  assert.match(r.window.document.querySelector(".review-revision").textContent,/^Prepared /);
  assert.equal(r.window.document.querySelector(".review-added, .review-updated, .review-removed, .review-unchanged"),null);
  assert.match(r.content(),/does not mean your care team has just changed treatment/);
  block.querySelector(".source-chip").click();
  assert.equal(r.$("detail-dialog").open,true);assert.match(r.$("drawer-body").textContent,/After the procedure, the ward team takes over/);
  assert.equal(r.writes().length,0);
});

test("旧提案即使只改阶段也显示交接证据并阻止发布", (t)=>{
  const fixture=scopeReviewFixture();
  const change=fixture.proposed.scope_review.review_changes[0];
  change.previous_scope=null;change.current_scope=null;change.context_evidence=[];
  change.previous_transition=null;
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});t.after(r.close);
  const block=r.window.document.querySelector(".review-scope-context");
  assert.equal(block.querySelector(".review-scope-paragraphs"),null);
  assert.equal(block.querySelector(".review-scope-transition-evidence blockquote").textContent,
    "After the procedure, the ward team takes over and these preparation instructions no longer apply.");
  assert.doesNotMatch(block.textContent,/No complete paragraph supporting this instruction context|No quoted source text supporting this stage or handover/);
  assert.equal(r.window.document.querySelector(".button-confirm").disabled,true);
  assert.match(block.textContent,/Original record: procedure-source · Version: revision-procedure-source/);
  assert.equal(r.writes().length,0);
});

test("长背景审核有直接定位入口且完整原段落按需展开，批准按钮只有一份", (t)=>{
  const fixture=scopeReviewFixture();
  const change=fixture.proposed.scope_review.review_changes[0];
  change.context_evidence=["Original paragraph starts. "+"The complete original context remains available. ".repeat(2000)+"Original paragraph ends."];
  fixture.proposed.scope_review.review_changes=Array.from({length:35},(_,index)=>({...clone(change),fact_id:`comparison-${index}`}));
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});t.after(r.close);
  const summary=r.window.document.querySelector(".review-scope-summary");assert.match(summary.textContent,/35 proposed changes to compare/);
  assert.match(summary.textContent,/35 changes are instruction-context updates/);
  const links=[...summary.querySelectorAll("nav a")];
  assert.deepEqual(links.map(link=>link.textContent),["Compare instruction context","Preview My care","Review publication decision"]);
  for(const link of links) {
    const target=r.window.document.getElementById(link.hash.slice(1));assert.ok(target);assert.equal(target.tabIndex,-1);
    link.click();assert.equal(r.window.document.activeElement,target);
  }
  const paragraphs=[...r.window.document.querySelectorAll(".review-scope-paragraphs")];assert.equal(paragraphs.length,35);
  for(const details of paragraphs) {assert.equal(details.open,false);assert.equal(details.querySelector("blockquote").textContent,change.context_evidence[0]);}
  paragraphs[0].open=true;assert.match(paragraphs[0].textContent,/Original paragraph starts.*Original paragraph ends/s);
  assert.equal(r.window.document.querySelectorAll(".button-confirm").length,1);
  assert.equal(r.window.document.querySelectorAll(".button-reject").length,1);
  const url=new URL(r.window.document.querySelector(".review-preview-frame").src);
  assert.equal(url.pathname,"/patient/demo-patient/care");assert.equal(url.searchParams.get("preview_proposal"),"scope-proposal");
  assert.equal(url.searchParams.get("preview_edits"),"0");assert.match(r.window.document.querySelector(".review-preview").textContent,/preview opens My care/);
  assert.equal(r.writes().length,0);
});

test("混入预约变化时按真实类型计数并阻止把整份提案说成指令背景", (t)=>{
  const fixture=scopeReviewFixture();
  const change=fixture.proposed.scope_review.review_changes[0];
  fixture.proposed.scope_review.review_changes=[change,{...clone(change),fact_id:"appointment-change",fact_type:"appointment",activity_name:"MRI appointment"}];
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});t.after(r.close);
  const summary=r.window.document.querySelector(".review-scope-summary");
  assert.match(summary.textContent,/2 proposed changes to compare/);
  assert.match(summary.textContent,/1 change is an instruction-context update/);
  assert.match(summary.textContent,/1 change is outside instruction context \(1 appointment\).*cannot be published/s);
  assert.doesNotMatch(summary.textContent,/2 instruction-context changes/);
  assert.equal(r.window.document.querySelector(".button-confirm").disabled,true);
  assert.equal(r.writes().length,0);
});

test("部分未核查列准确来源版本，只有准确身份版本匹配才借用标题", (t)=>{
  const fixture=scopeReviewFixture();
  const matched=source("unchecked-known","Unreviewed ward note");
  matched.identity={systemId:"demo-system",sourcePatientId:"source-patient",recordId:"unchecked-record"};
  const wrong=source("unchecked-changed","Wrong later document title");wrong.revisionId="newer-revision";
  wrong.identity={systemId:"demo-system",sourcePatientId:"source-patient",recordId:"other-record"};
  fixture.proposed.scope_review.failed_sources=[
    {source_key:matched.key,source_revision:matched.revisionId,source_identity:["demo-system","source-patient","unchecked-record"],error_code:"ProviderTimeout"},
    {source_key:wrong.key,source_revision:"earlier-revision",source_identity:["demo-system","source-patient","other-record"],error_code:"ProviderTimeout"},
  ];
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record,matched,wrong]});t.after(r.close);
  assert.match(r.window.document.querySelector(".review-scope-summary").textContent,/2 source records were not checked.*information already shared from these records will stay unchanged/);
  const failed=r.window.document.querySelector(".review-scope-unchecked");assert.equal(failed.querySelectorAll("li").length,2);
  assert.match(failed.textContent,/Unreviewed ward note.*Original record: unchecked-known · Version: revision-unchecked-known/s);
  assert.match(failed.textContent,/Original record: unchecked-changed · Version: earlier-revision/);
  assert.doesNotMatch(failed.textContent,/Wrong later document title|ProviderTimeout/);
  assert.match(failed.textContent,/No new context was confirmed for these records.*information already shared from these records will stay unchanged/s);
  assert.equal(r.writes().length,0);
});

test("独立持续背景用普通语言显示依据，不说永久适用", (t)=>{
  const fixture=scopeReviewFixture();fixture.proposed.scope_review.review_changes[0].current_scope={kind:"ongoing",text:"Continue these home exercises.",context_basis:"standalone_ongoing"};
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});t.after(r.close);
  assert.match(r.window.document.querySelector(".review-scope-context").textContent,/Ongoing instructions — the original record explicitly says they continue/);
  assert.doesNotMatch(r.window.document.querySelector(".review-scope-context").textContent,/permanent|forever/);
});

test("缺准确版、缺身份或点击前版本变动均不打开另一份原文", (t)=>{
  for(const variant of ["revision","identity","missing-identity","changed-before-click"]) {
    const fixture=scopeReviewFixture();
    if(variant==="revision")fixture.record.revisionId="later-revision";
    if(variant==="identity")fixture.record.identity.recordId="different-record";
    if(variant==="missing-identity"){delete fixture.record.identity;delete fixture.proposed.scope_review.review_changes[0].source_identity;}
    const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});t.after(r.close);
    const block=r.window.document.querySelector(".review-scope-context");
    if(variant==="changed-before-click") {
      const button=block.querySelector(".source-chip");
      r.run("state.sources[0].revisionId='later-revision';state.sources[0].sourcePayload.content='Different later content'");
      button.click();assert.match(r.$("notice-text").textContent,/exact original record or this review has changed/);
    } else { assert.equal(block.querySelector(".source-chip"),null);assert.match(block.textContent,/exact original version is not available/); }
    assert.equal(r.$("detail-dialog").open,false);assert.equal(r.writes().length,0);
  }
});

test("同key不同版本或身份排前也打开准确原文，同exact身份冲突不猜正文", (t)=>{
  for(const variant of ["different-revision","different-identity","conflicting-exact-reference"]) {
    const fixture=scopeReviewFixture(),wrong=clone(fixture.record);
    wrong.sourcePayload.content="WRONG REVISION CONTENT";
    if(variant==="different-revision")wrong.revisionId="other-revision";
    if(variant==="different-identity")wrong.identity.recordId="another-record";
    const r=runtime({currentView:fixture.current,review:fixture.review,sources:[wrong,fixture.record]});t.after(r.close);
    const block=r.window.document.querySelector(".review-scope-context");
    if(variant==="conflicting-exact-reference") {
      assert.equal(block.querySelector(".source-chip"),null);assert.match(block.textContent,/exact original version is not available/);
      r.window.__exactRef=fixture.proposed.scope_review.review_changes[0];
      r.run("openSource('procedure-source',null,__exactRef)");
      assert.match(r.$("drawer-body").textContent,/could not be identified uniquely.*No other version has been opened/s);
      assert.doesNotMatch(r.$("drawer-body").textContent,/WRONG REVISION CONTENT|After the procedure, the ward team takes over/);
    } else {
      block.querySelector(".source-chip").click();
      assert.equal(r.$("detail-dialog").open,true);
      assert.match(r.$("drawer-body").textContent,/After the procedure, the ward team takes over/);
      assert.doesNotMatch(r.$("drawer-body").textContent,/WRONG REVISION CONTENT|other-revision|another-record/);
    }
    assert.equal(r.writes().length,0);
  }
});

test("背景重审失败、无变化或服务器拒绝不会改已发布页或假称收到记录", async(t)=>{
  for(const outcome of ["failed","unchanged","conflict","job-failed"]) {
    const fixture=scopeReviewFixture();
    const job=outcome==="job-failed"?{job_id:"job-1",status:"failed",error:"The published baseline changed. Refresh before trying again."}
      :{job_id:"job-1",status:"completed",result:{patient_id:"demo-patient",status:outcome,failed_sources:outcome==="failed"?[{source_key:"procedure-source"}]:[]}};
    const r=runtime({currentView:fixture.current,sources:[fixture.record],job,onPost:async(request)=>{
      assert.equal(request.endpoint,"/api/patients/demo-patient/scope-review");
      if(outcome==="conflict")return {__httpStatus:409,body:{detail:"A pending proposal must be reviewed first."}};return {job_id:"job-1"};
    }});t.after(r.close);
    scopeEntry(r).click();await r.idle();
    assert.equal(r.writes().length,1);assert.deepEqual(r.server.view,fixture.current);assert.equal(r.run("state.view.version"),fixture.current.version);
    assert.equal(r.run("reviewProposal()"),null);assert.doesNotMatch(r.$("notice-text").textContent,/New information has arrived|clinical record has been received/);
    if(outcome==="failed") {assert.match(r.$("notice-text").textContent,/could not be checked.*No changes were published/s);assert.equal(r.$("notice").getAttribute("role"),"alert");}
    else if(outcome==="unchanged")assert.match(r.$("notice-text").textContent,/No context changes were proposed/);
    else assert.match(r.$("notice-text").textContent,/pending proposal|published baseline changed/);
  }
});

test("背景审核不发布后沿用旧患者内容，发布仍要求患者预览就绪", async(t)=>{
  const fixture=scopeReviewFixture();
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record],onPost:async(request,server)=>{
    assert.equal(request.endpoint,"/api/patients/demo-patient/review/reject");assert.equal(request.body.proposal_id,"scope-proposal");
    server.review={status:"none",proposal:null};return {status:"rejected"};
  }});t.after(r.close);
  await r.run("decideReview('confirm')");assert.equal(r.writes().length,0);assert.match(r.$("notice-text").textContent,/Wait for the saved patient preview/);
  r.window.document.querySelector(".button-reject").click();await r.idle();
  assert.equal(r.writes().length,1);assert.deepEqual(r.server.view,fixture.current);
  assert.match(r.$("notice-text").textContent,/previously published care remains unchanged/);assert.ok(scopeEntry(r));
});

test("背景重审按钮忙时禁用，迟到结果不切回前一个患者", async(t)=>{
  const fixture=scopeReviewFixture();let release;
  const wait=new Promise((resolve)=>{release=resolve;});
  const r=runtime({currentView:fixture.current,sources:[fixture.record],job:{job_id:"job-1",status:"completed",result:{patient_id:"demo-patient",status:"unchanged"}},
    onPost:async()=>{await wait;return {job_id:"job-1"};}});t.after(r.close);
  scopeEntry(r).click();await r.tick();assert.equal(scopeEntry(r).disabled,true);
  const otherView={patient_id:"other-patient",version:3,status:"ready",tracks:[]};
  r.server.view=otherView;r.server.demo=demo({patient_id:"other-patient"});
  r.patch({patientId:"other-patient",view:otherView,review:null,sources:[]});
  release();await r.idle();
  assert.equal(r.run("state.patientId"),"other-patient");assert.equal(r.run("state.view.patient_id"),"other-patient");
  assert.match(r.$("notice-text").textContent,/selected patient changed/);assert.equal(r.writes().length,1);
});

test("旧版、非指令类型、阶段变化或缺证据的范围提案不能发布", async(t)=>{
  const mutations=[
    (review)=>{review.version="instruction-context-review-1";},
    (review)=>{review.review_changes[0].fact_type="appointment";},
    (review)=>{review.review_changes[0].current_transition={kind:"scope_ended",scope_kind:"event",text:"The event ended.",evidence_quotes:["The event ended."]};},
    (review)=>{review.review_changes[0].current_scope.context_evidence=[];},
  ];
  for(const mutate of mutations) {
    const fixture=scopeReviewFixture();mutate(fixture.proposed.scope_review);
    const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});
    previewReady(r,{proposalId:"scope-proposal"});
    const button=r.window.document.querySelector(".button-confirm");
    assert.equal(button.disabled,true);
    assert.match(r.content(),/This review cannot be published/);
    await r.run("decideReview('confirm')");
    assert.equal(r.writes().length,0);
    r.close();
  }
});

test("部分来源未核不阻止已核变化发布，但明确说明未核来源保持原样", (t)=>{
  const fixture=scopeReviewFixture({failedSources:[{source_key:"other-source",error_code:"unavailable"}]});
  const r=runtime({currentView:fixture.current,review:fixture.review,sources:[fixture.record]});t.after(r.close);
  previewReady(r,{proposalId:"scope-proposal"});
  assert.equal(r.window.document.querySelector(".button-confirm").disabled,false);
  assert.match(r.window.document.querySelector(".review-scope-summary").textContent,/information already shared from these records will stay unchanged/);
});
