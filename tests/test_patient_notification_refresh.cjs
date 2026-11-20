/* 通知与正文读取的发布竞态检查；真实app.js配内存DOM及可控制时序的GET。
 * 不加载生成器、不请求维护库，不替代患者页面实际阅读验收。
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");
const web = path.join(__dirname, "..", "pathway_generator", "web");
const read = file => fs.readFileSync(path.join(web, file), "utf8");
const originalApp = read("app.js");
assert.match(originalApp, /\binitialize\(\);\s*$/);
const app = originalApp.replace(/\binitialize\(\);\s*$/, "");
const clone = value => JSON.parse(JSON.stringify(value));
const deferred = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; };
const ref = version => ({ publication_id:`publication-${version}`, source_revision:version, view_digest:version.toString(16).padStart(64, "a") });
function view(patient = "p", version = 1) {
  return { patient_id:patient,patient_name:patient,version,publication_id:`publication-${version}`,publication_ref:ref(version),
    status:"ready",tracks:[],summary:{presentation_version:"notification-refresh"},patient_summary:{},
    as_of:"2026-02-04T12:04:00+02:00" };
}
function notifications(patient = "p", version = 1) {
  return {patient_id:patient,publication_ref:ref(version),unread_count:1,notifications:[{
    patient_id:patient,notification_id:`notice-${patient}-${version}`,publication_version:version,
    title:`Information ${version}`,target_route:"care",target_identity:`care-${version}`,
  }]};
}
function runtime(handler = null) {
  const dom = new JSDOM(read("patient.html"), {url:"http://localhost/patient/p",runScripts:"outside-only",pretendToBeVisual:true});
  const {window} = dom,context = dom.getInternalVMContext(),requests = [],renders = [],errors = [],counts = {};
  const server = {view:view(),notifications:notifications()};
  const run = source => vm.runInContext(source, context);
  window.PatientUI = {
    render() {
      const snapshot = JSON.parse(run("JSON.stringify({view:state.view,sources:state.sources,notifications:state.notifications})"));
      renders.push(snapshot);
      window.document.getElementById("pathway-content").textContent = `Readable care ${snapshot.view?.patient_id} ${snapshot.view?.version}`;
      window.document.getElementById("pathway-content").setAttribute("aria-busy", "false");
    }, refreshDetails() {},
  };
  window.addEventListener("error", event => errors.push(event.error || event.message));
  window.fetch = async (url, options = {}) => {
    const endpoint = new URL(String(url), window.location.origin).pathname;
    assert.equal(options.method || "GET", "GET", "读取不得产生写入请求");
    const kind = endpoint.split("/").at(-1),patient = decodeURIComponent(endpoint.split("/")[3]);
    const request = {endpoint,patient,kind,n:counts[kind] = (counts[kind] || 0) + 1}; requests.push(request);
    let payload = handler ? await handler(request, server) : undefined;
    if (payload === undefined) {
      if (kind === "pathway") payload = server.view;
      else if (kind === "published-sources") payload = {sources:[{key:`${patient}-source-${server.view.version}`} ]};
      else if (kind === "notifications") payload = server.notifications;
      else throw Error(`Unexpected GET ${endpoint}`);
    }
    return {ok:true,status:200,json:async () => clone(payload)};
  };
  vm.runInContext(read("ui/format.js"), context);
  vm.runInContext(app, context);
  run('state.selectedCase={id:"p",patient_id:"p",name:"p"};');
  return {window,server,requests,renders,errors,run,counts,
    state:() => JSON.parse(run("JSON.stringify({view:state.view,sources:state.sources,notifications:state.notifications,renderSignature:state.renderSignature})")),
    refresh:() => run("refreshPatient({quiet:true,automatic:true})"),
    switchTo(patient) { window.__nextPatient = patient; run('state.patientId=__nextPatient;state.selectedCase={id:__nextPatient,patient_id:__nextPatient,name:__nextPatient};state.view=null;'); },
    close:() => window.close(),
  };
}

test("通知和正文同版时接纳正式发布身份，不额外读取", async t => {
  const r = runtime(); t.after(r.close);
  assert.equal(await r.refresh(), true);
  const current = r.state();
  assert.equal(current.notifications.status, "ready"); assert.equal(current.notifications.patient_id, "p");
  assert.equal(current.notifications.error, null);
  assert.deepEqual(current.notifications.publication_ref, current.view.publication_ref);
  assert.deepEqual(r.counts, {pathway:1,"published-sources":1,notifications:1});
  assert.deepEqual(r.errors, []);
});

test("首次通知GET失败为未知，已载入的护理正文仍可读", async t => {
  const r = runtime(request => { if (request.kind === "notifications") throw Error("Offline"); }); t.after(r.close);
  assert.equal(await r.refresh(), true);
  const current = r.state();
  assert.equal(current.view.version, 1); assert.equal(current.notifications.status, "unavailable");
  assert.equal(current.notifications.unread_count, null); assert.deepEqual(current.notifications.items, []);
  assert.match(current.notifications.error, /could not be loaded/);
  assert.match(r.window.document.getElementById("pathway-content").textContent, /Readable care p 1/);
  assert.equal(r.counts.notifications, 1);
});

test("同患者GET失败保留旧列表，状态变化会重绘；恢复后清除错误", async t => {
  let failure = false;
  const r = runtime(request => { if (request.kind === "notifications" && failure) throw Error("Offline"); }); t.after(r.close);
  await r.refresh(); const before = r.state().notifications; const firstRenders = r.renders.length;
  failure = true; await r.refresh();
  assert.equal(r.state().notifications.status, "unavailable");
  assert.deepEqual(r.state().notifications.items, before.items);
  assert.equal(r.state().notifications.unread_count, 1);
  assert.equal(r.renders.length, firstRenders + 1, "相同正文的失败状态也必须实际更新");
  failure = false; await r.refresh();
  assert.equal(r.state().notifications.status, "ready"); assert.equal(r.state().notifications.error, null);
  assert.equal(r.renders.length, firstRenders + 2);
});

test("路径读取后发生发布，只将路径、来源、通知整体重读一次再一起呈现", async t => {
  const r = runtime((request, server) => {
    if (request.kind === "notifications" && request.n === 1) {
      server.view = view("p", 2); server.notifications = notifications("p", 2);
    }
  }); t.after(r.close);
  await r.refresh();
  const current = r.state();
  assert.equal(current.view.version, 2); assert.equal(current.notifications.status, "ready");
  assert.equal(current.notifications.items[0].publication_version, 2);
  assert.equal(current.sources[0].key, "p-source-2");
  assert.deepEqual(r.counts, {pathway:2,"published-sources":2,notifications:2});
  assert.equal(r.renders.length, 1, "中间的不一致数据不能短暂呈现");
});

test("持续发布失配最多整体重读一次，保留旧通知并显示最新取得的正文", async t => {
  let racing = false;
  const r = runtime((request, server) => {
    if (racing && request.kind === "notifications") {
      server.view = view("p", server.view.version + 1); server.notifications = notifications("p", server.view.version);
    }
  }); t.after(r.close);
  await r.refresh(); const before = r.state().notifications;
  racing = true; const countsBefore = clone(r.counts); await r.refresh();
  const current = r.state();
  assert.equal(current.view.version, 2); assert.equal(current.sources[0].key, "p-source-2");
  assert.equal(current.notifications.status, "unavailable");
  assert.deepEqual(current.notifications.items, before.items);
  assert.deepEqual(current.notifications.publication_ref, before.publication_ref);
  for (const kind of ["pathway", "published-sources", "notifications"]) assert.equal(r.counts[kind] - countsBefore[kind], 2);
  assert.match(current.notifications.error, /could not be confirmed/);
});

test("发布对齐重读的路径失败时仍保留首轮正文，不能接纳后来通知", async t => {
  const r = runtime((request, server) => {
    if (request.kind === "pathway" && request.n === 2) throw Error("Offline");
    if (request.kind === "notifications" && request.n === 1) { server.view=view("p",2);server.notifications=notifications("p",2); }
  }); t.after(r.close);
  assert.equal(await r.refresh(), true);
  assert.equal(r.state().view.version, 1); assert.equal(r.state().notifications.status, "unavailable");
  assert.deepEqual(r.state().notifications.items, []); assert.equal(r.counts.pathway, 2);
});

test("切患者后清掉旧列表；旧患者迟到的GET不能覆盖新患者", async t => {
  const pending = deferred(); let reached = false;
  const r = runtime(async request => {
    if (request.patient === "p" && request.kind === "notifications") { reached=true;await pending.promise;return notifications("p"); }
    if (request.patient === "other" && request.kind === "pathway") return view("other", 2);
    if (request.patient === "other" && request.kind === "notifications") return notifications("other", 2);
  }); t.after(r.close);
  const old = r.refresh();
  for (let n=0;n<30 && !reached;n++) await new Promise(resolve => setImmediate(resolve));
  assert.equal(reached, true);
  r.switchTo("other"); const next = r.refresh();
  assert.equal(r.state().notifications.patient_id, "other"); assert.deepEqual(r.state().notifications.items, []);
  await next; pending.resolve(); await old;
  assert.equal(r.state().view.patient_id, "other"); assert.equal(r.state().notifications.patient_id, "other");
  assert.equal(r.state().notifications.items[0].patient_id, "other");
  assert.equal(r.renders.some(snapshot => snapshot.view?.patient_id === "p"), false);
});

test("切患者的首次通知失败也不能保留另一个患者的列表", async t => {
  const r = runtime(request => { if(request.patient === "other" && request.kind === "notifications") throw Error("Offline"); }); t.after(r.close);
  await r.refresh(); r.switchTo("other"); r.server.view=view("other", 1); await r.refresh();
  assert.equal(r.state().notifications.patient_id,"other"); assert.deepEqual(r.state().notifications.items,[]);
  assert.equal(r.state().notifications.unread_count,null); assert.equal(r.state().notifications.status,"unavailable");
});

test("空路径的null发布身份可对齐；不能和有发布身份的通知混配", async t => {
  const r = runtime();t.after(r.close);
  r.server.view={patient_id:"p",version:null,publication_ref:null,status:"empty",tracks:[]};
  r.server.notifications={patient_id:"p",publication_ref:null,notifications:[],unread_count:0};
  await r.refresh(); assert.equal(r.state().notifications.status,"ready");
  r.server.notifications=notifications();await r.refresh();
  assert.equal(r.state().notifications.status,"unavailable");assert.deepEqual(r.state().notifications.items,[]);
});

test("新版接口缺失/伪造身份、同版本不同digest和坏列表都拒绝，旧双缺省单列兼容", async t => {
  for (const change of [
    item => {delete item.publication_ref;},
    item => {item.publication_ref.view_digest="b".repeat(64);},
    item => {item.publication_ref.source_revision=2;},
    item => {item.publication_ref.publication_id="other-publication";},
    item => {item.patient_id="other";},
    item => {item.notifications=[null];},
    item => {item.unread_count="1";},
  ]) {
    const r=runtime();try {change(r.server.notifications);await r.refresh();assert.equal(r.state().notifications.status,"unavailable");assert.equal(r.counts.pathway,2);assert.deepEqual(r.state().notifications.items,[]);}finally{r.close();}
  }
  const legacy=runtime();t.after(legacy.close);delete legacy.server.view.publication_ref;delete legacy.server.notifications.publication_ref;
  await legacy.refresh();assert.equal(legacy.state().notifications.status,"ready");assert.equal(legacy.counts.pathway,1);
});
