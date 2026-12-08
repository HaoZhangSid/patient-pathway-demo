/* 通知身份、历史表达与已读失败的真实前端检查。
 * 使用Store内存库实际发布输出；不启动服务、不调用模型、不写真实数据库。
 * jsdom不证明手机布局、屏幕阅读器或实际整页导航通过。
 */
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { spawnSync } = require("node:child_process");
const { test } = require("node:test");
const { JSDOM, VirtualConsole } = require("jsdom");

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
const clone = (value) => JSON.parse(JSON.stringify(value));
const originalApp = read("app.js");
assert.match(originalApp, /\binitialize\(\);\s*$/);
const appSource = originalApp.replace(/\binitialize\(\);\s*$/, "");
// 仅为检查无目标时的准确目录，暴露原函数；不替换业务分支或DOM行为。
const uiSource = read("patient-ui.js").replace("return {render, openActivity,", "return {notificationTargetRoute, notificationTargetPage, render, openActivity,");

function report(id) {
  return { report_id:id, report_revision:`${id}-revision`, activity_id:"test-activity", activity_ids:["test-activity"],
    patient_title:`Result ${id}`, title:`Result ${id}`, patient_text:`RESULT ONLY FOR ${id}.`,
    result_lines:[`RESULT ONLY FOR ${id}.`], source_keys:["test-source"], report_source_keys:["test-source"],
    source_kind:"formal_report", source_label:"Laboratory report", report_time:"2026-02-04T12:00:00+02:00",
    status:"final", review_status:"awaiting_discussion", review_summary_text:`EXPLANATION ONLY FOR ${id}.`,
    care_context:{kind:"information",actions:[]}, related_messages:[] };
}
function makeView({ reports = [report("report-one")] } = {}) {
  const activity = (id, title, type, factType, text, extra = {}) => ({
    id, track_id:"general", title, activity_type:type, status:id === "call-activity" ? "completed" : "active",
    source_keys:[`${id}-source`], facts:[{fact_id:`${id}-fact`,fact_type:factType,source_key:`${id}-source`,text,...extra}],
    patient_display:{patient_title:title,patient_text:text,preparation:[],contact:{}},
  });
  return { patient_id:"notification-patient",patient_name:"Notification Patient",version:2,publication_id:"current-publication",status:"ready",
    as_of:"2026-02-10T10:22:00+02:00",summary:{presentation_version:"notification-check",knowledge_snapshot_id:"empty"},
    tracks:[{id:"general",title:"Current care",status:"active",activities:[
      activity("call-activity","Results call","contact","appointment","The results call has taken place.",{explicit_id:"call-booking",status:"completed"}),
      activity("test-activity","Recorded test","test","result","The test result is available."),
      activity("care-activity","Recorded care","care","instruction","Rest and drink fluids."),
    ]}], source_documents:{},report_history:[],
    patient_content:{events:[
      {event_id:"call-activity",event_revision:1,title:"WRONG PATIENT EVENT WITH THE SAME ID",claims:[{text:"This is not the activity."}]},
      {event_id:"typed-event",event_revision:0,title:"Exact patient event",claims:[{text:"EXACT EVENT REVISION ZERO."}]},
    ]},
    patient_summary:{overview:{kind:"care",headline:"Care at home",description:"Your current care.",actions:[],arrangements:[],next_arrangement:null},
      results:reports,activity_report_ids:{"test-activity":reports.map((entry) => entry.report_id)},sections:{},today:[],arrangements:[],recent_completed:[]},
  };
}

function storeNotifications() {
  const historical = makeView(); historical.version = 1;
  const call = historical.tracks[0].activities[0]; call.status="booked";
  call.patient_display.patient_text="The doctor will call between 12:00 and 14:00.";
  call.facts[0].text=call.patient_display.patient_text; call.facts[0].status="booked";
  const script = `import json,sys
from pathway_generator.store import Store
from pathway_generator.models import SourceEnvelope, BoundFact
from pathway_generator.projection import source_document_metadata
view=json.load(sys.stdin)
store=Store(':memory:')
store.bind_patients('notification-patient',[{'systemId':'clinic','sourcePatientId':'local','patientId':'notification-patient'}])
stamp='2026-02-04T12:00:00+02:00'
activities=[item for item in view['tracks'][0]['activities'] if item['id'] in {'call-activity','care-activity'}]
sources=[]
for activity in activities:
 original=activity['facts'][0]
 source=SourceEnvelope(key=original['source_key'],identity={'systemId':'clinic','sourcePatientId':'local','recordId':activity['id']},
  revisionId='v1',operation='create',organizationId='clinic',unitId='nursing',authorRole='nurse',authoredAt=stamp,clinicalTime=stamp,
  sourcePayload={'documentType':'Nurse telephone note' if activity['id']=='call-activity' else 'Nurse care note','content':original['text']})
 fact=BoundFact(fact_id=original['fact_id'],source_key=source.key,source_identity=source.identity.token(),source_revision=source.revisionId,
  organization_id=source.organizationId,author_role=source.authorRole,authored_at=stamp,clinical_time=stamp,received_at=stamp,
  fact_type=original['fact_type'],activity_type=activity['activity_type'],activity_name=activity['title'],care_track='general',phase='recovery',
  status=original.get('status','active'),text=original['text'],evidence_quotes=[original['text']],explicit_id=original.get('explicit_id'))
 activity['facts']=[fact.model_dump(mode='json')]
 store.ingest('notification-patient',source.key,stamp,[source],preserve_view=True)
 sources.append(source)
view['tracks'][0]['activities']=activities
view['source_documents']=source_document_metadata(sources,{source.key for source in sources})
view['as_of']=stamp
with store._transaction() as db:
 store._publish_notifications_db(db,'notification-patient','publication-1',1,None,view,'2026-02-04T10:04:00+00:00')
print(json.dumps(store.list_notifications('notification-patient')))
`;
  const result = spawnSync("python",["-c",script],{cwd:path.join(__dirname,".."),input:JSON.stringify(historical),encoding:"utf8"});
  assert.equal(result.status,0,result.stderr);
  const items = JSON.parse(result.stdout);
  // 真实信封、完整绑定事实和原文引文证明电话及护理的Store输出；报告另保留
  // 一份明确的旧契约样本，检查已有通知仍能使用，不再要求误报新结果。
  const ordinary = ["call-activity", "care-activity"].map((activityId) => {
    const item=items.find((candidate) => candidate.target_identity === activityId);assert.ok(item);return item;
  });
  ordinary.push({notification_id:"legacy-result-notice",patient_id:"notification-patient",kind:"result",priority:"routine",
    title:"New test result",body:"Your test result is available.",action_label:"View test result",event_id:"test-activity",
    publication_id:"publication-1",publication_version:1,target_route:"reports",target_identity:"test-activity",
    available_at:"2026-02-04T10:04:00+00:00",occurred_at:"2026-02-04T12:00:00+02:00",source_refs:[],read_at:null});
  assert.equal(ordinary.length,3);
  return ordinary;
}
const stored = storeNotifications();
const noticeFor = (activityId) => clone(stored.find((item) => item.target_identity === activityId || item.event_id === activityId));

async function runtime({ view=makeView(),items=stored,page="updates",path=null,readFailure=false,playback=false,status="ready",holdRead=false,unreadCount=null,wrongReadObject=false,readAllUnread=null,reportResponses={},holdReport=false,reportFailure=false,activityResponses={} } = {}) {
  const route=path || (playback ? "/patient/notification-patient/playback?step=3&mode=source&playback_id=notice-history&section=updates"
    : `/patient/notification-patient${page === "home" ? "" : `/${page}`}`);
  const virtualConsole = new VirtualConsole();
  const dom=new JSDOM(read("patient.html"),{url:`http://localhost${route}`,runScripts:"outside-only",pretendToBeVisual:true,virtualConsole});
  const historyBack = trackHistoryBack(dom.window);
  const {window}=dom,document=window.document,context=dom.getInternalVMContext(),errors=[],requests=[];
  let releaseRead;
  const readGate=new Promise((resolve) => {releaseRead=resolve;});
  let releaseReport;
  const reportGate=new Promise((resolve) => {releaseReport=resolve;});
  const serverItems=clone(items);
  window.matchMedia=()=>({matches:true,addEventListener(){}});
  window.setInterval=()=>1;window.clearInterval=()=>{};window.scrollTo=()=>{};
  window.HTMLElement.prototype.scrollIntoView=function(){};
  window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};
  window.HTMLDialogElement.prototype.close=function(){this.open=false;this.dispatchEvent(new window.Event("close"));};
  window.addEventListener("error",(event)=>errors.push(event.error || event.message));
  virtualConsole.on("jsdomError",(error)=>{if(!error.message.includes("Not implemented: navigation"))errors.push(error);});
  window.fetch=async(url,options={})=>{
    const endpoint=new URL(String(url),window.location.origin).pathname,method=options.method || "GET";
    requests.push({endpoint,method});let payload;
    if(method === "POST" && endpoint.includes("/notifications/")) {
      if(holdRead)await readGate;
      if(readFailure)return {ok:false,status:503,json:async()=>({detail:"Read status unavailable"})};
      if(endpoint.endsWith("/read-all")) {
        const updated=serverItems.filter(item=>!item.read_at).length;
        serverItems.forEach(item=>{item.read_at="2026-02-10T10:30:00+02:00";});
        payload={updated,unread_count:0};
      }
      else {
        const id=decodeURIComponent(endpoint.split("/").at(-2));
        const item=serverItems.find(entry=>entry.notification_id === id);assert.ok(item);
        item.read_at="2026-02-10T10:30:00+02:00";payload={notification:{...clone(item),...(wrongReadObject ? {notification_id:"wrong-notice"} : {})}};
      }
      // read-all deliberately uses the real API shape: no read_at is returned.
      payload={...payload,unread_count:serverItems.filter(item=>!item.read_at).length};
      if(endpoint.endsWith("/read-all") && readAllUnread !== null)payload.unread_count=readAllUnread;
    }else if(method !== "GET")throw Error(`Unspecified write: ${endpoint}`);
    else if(endpoint.includes("/notifications/") && endpoint.endsWith("/report")) {
      if(holdReport)await reportGate;
      if(reportFailure)return {ok:false,status:503,json:async()=>({detail:"Report unavailable"})};
      const id=decodeURIComponent(endpoint.split("/").at(-2));
      assert.ok(Object.hasOwn(reportResponses,id),`Unspecified notification report: ${id}`);payload=reportResponses[id];
    }
    else if(endpoint.includes("/notifications/") && endpoint.endsWith("/activity")) {
      const id=decodeURIComponent(endpoint.split("/").at(-2));
      payload=activityResponses[id] || {patient_id:view.patient_id,notification_id:id,status:"unchanged",current_activity_id:"care-activity"};
    }
    else if(endpoint.endsWith("/contacts"))payload={routes:[],requests:[],urgent_contacts:[]};
    else if(endpoint.includes("patient-explanations"))payload={entries:[],sources:[],snapshotId:"empty"};
    else if(endpoint.endsWith("/pathway"))payload=view;
    else if(endpoint.endsWith("/published-sources"))payload={sources:[]};
    else if(endpoint.endsWith("/notifications"))payload={patient_id:view.patient_id,status:"ready",notifications:serverItems,unread_count:serverItems.filter(item=>!item.read_at).length};
    else throw Error(`Unspecified read: ${endpoint}`);
    return {ok:true,status:200,json:async()=>clone(payload)};
  };
  vm.runInContext(read("ui/format.js"),context);
  vm.runInContext(uiSource,context);
  vm.runInContext(appSource,context);
  const run=(source)=>vm.runInContext(source,context);
  window.__fixture={view:clone(view),notifications:{patient_id:view.patient_id,status,items:clone(items),
    unread_count:unreadCount ?? items.filter(item=>!item.read_at).length},page,playback};
  run(`state.patientId=__fixture.view.patient_id;state.selectedCase={id:'notice-case',patient_id:state.patientId,name:'Notification Patient'};
    state.view=__fixture.view;state.sources=[];state.notifications=__fixture.notifications;state.patientPage=__fixture.page;
    if(__fixture.playback){state.playbackReadOnly=true;state.playbackMode=true;state.playbackStep=3;state.playbackKind='source';state.playbackManifest={playback_id:'notice-history'};}
    PatientUI.render();`);
  const settle=async()=>{await historyBack.wait();await new Promise(resolve=>setTimeout(resolve,20));assert.deepEqual(errors,[]);};await settle();
  return {window,document,run,requests,settle,releaseRead,releaseReport,close:()=>window.close(),
    card:(id)=>{
      let card=[...document.querySelectorAll(".patient-notification-card")].find(entry=>entry.dataset.notificationId === id);
      if(!card && run("state.patientPage") === "updates") {
        const summary=document.querySelector(".patient-notification-group-read > summary");
        if(summary && !summary.parentElement.open) summary.click();
        card=[...document.querySelectorAll(".patient-notification-card")].find(entry=>entry.dataset.notificationId === id);
      }
      return card;
    },
    body:()=>document.getElementById("detail-dialog").open ? document.getElementById("drawer-body")
      : document.querySelector(".patient-update-detail-content, .patient-generic-detail-content") || document.getElementById("drawer-body"),
    dialog:()=>document.getElementById("detail-dialog"),
    detailOpen:()=>document.getElementById("detail-dialog").open || Boolean(document.querySelector(".patient-update-detail-page")),
    closeDetail:async()=>{
      const dialog=document.getElementById("detail-dialog");
      if(dialog.open)dialog.close();else document.querySelector(".patient-update-detail-page .patient-step-back")?.click();
      await historyBack.wait();
    },
    writes:()=>requests.filter(entry=>entry.method !== "GET"),
    route:(item)=>{window.__item=clone(item);return JSON.parse(run("JSON.stringify(PatientUI.notificationTargetRoute(__item))"));},
    targetPage:(item)=>{window.__item=clone(item);return run("PatientUI.notificationTargetPage(__item)");},
  };
}
async function open(r,item) {
  const back=r.document.querySelector(".patient-update-detail-page .patient-step-back");
  if(back){back.click();await r.settle();}
  if(r.run("state.patientPage") !== "updates") {
    r.document.querySelector('.patient-page-nav a[data-patient-page="updates"]')?.click();
    await r.settle();
  }
  let card=r.card(item.notification_id);
  if(!card) {
    const readGroup=r.document.querySelector(".patient-notification-group-read > summary");
    if(readGroup){readGroup.click();await r.settle();card=r.card(item.notification_id);}
  }
  assert.ok(card);const action=card.querySelector(".patient-notification-action");action.focus();action.click();await r.settle();return action;
}

function typedReportNotice(id="exact-report-notice", revision="old-version") {
  return {...noticeFor("test-activity"),notification_id:id,publication_id:`publication-${id}`,
    target_identity:JSON.stringify({schema:"notification-target-1",type:"report",report_id:"report-one",report_revision:revision,
      source_identity:["demo","LaboratoryReport","exact-report"],source_keys:["shared-source"],change_kind:"new"})};
}
function sharedReportResponse(item, {relationship="newer",status="available",currentRevision="current-version",originals=true}={}) {
  const target=JSON.parse(item.target_identity);
  return {notification_id:item.notification_id,patient_id:item.patient_id,publication_id:item.publication_id,
    available_at:item.available_at,status,change_kind:"new",
    report:status === "available" ? {...report(target.report_id),report_revision:target.report_revision,
      patient_title:"The report shared then",patient_text:`SHARED RESULT ${target.report_revision}.`,result_lines:[`SHARED RESULT ${target.report_revision}.`,"SECOND SHARED RESULT."],
      patient_detail_lines:[`SHARED RESULT ${target.report_revision}.`,"SECOND SHARED RESULT."],
      care_context:{actions:[{patient_text:"NEVER SHOW OLD ACTION"}]},review_summary_text:"NEVER SHOW OLD CALL PROMISE"} : null,
    original_records:originals ? [{key:"shared-source",revisionId:target.report_revision,clinicalTime:"2026-02-04T12:00:00+02:00",
      identity:{recordId:"exact-report"},sourcePayload:{recordType:"LaboratoryReport",content:`ORIGINAL ${target.report_revision} ONLY.`}}] : [],
    current:{relationship,report_id:"report-one",report_revision:currentRevision,title:"The current report",
      publication_ref:{publication_id:"current-publication"}}};
}

test("Update详情使用独立页面，保留底部导航并可返回列表",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item]});t.after(r.close);
  await open(r,item);
  assert.equal(r.window.location.pathname,"/patient/notification-patient");
  assert.equal(new URL(r.window.location.href).searchParams.get("section"),"update-detail");
  assert.equal(new URL(r.window.location.href).searchParams.get("notification_id"),item.notification_id);
  assert.equal(r.dialog().open,false,"查看通知不再打开弹框");
  assert.ok(r.document.querySelector(".patient-page-nav"));
  assert.match(r.body().textContent,/Rest and drink fluids/);
  assert.doesNotMatch(r.document.body.textContent,/All times are local to Finland/);
  r.document.querySelector(".patient-update-detail-page .patient-step-back").click();await r.settle();
  assert.equal(r.window.location.pathname,"/patient/notification-patient/updates");
  assert.equal(r.run("state.patientPage"),"updates");
});

test("新报告通知固定当时版本，连续更正也不悄悄换成当前结果或旧任务",async(t)=>{
  const first=typedReportNotice("first-notice","v1"),second=typedReportNotice("second-notice","v2");
  const current=report("report-one");current.report_revision="current-version";
  const r=await runtime({view:makeView({reports:[current]}),items:[first,second],reportResponses:{
    [first.notification_id]:sharedReportResponse(first),[second.notification_id]:sharedReportResponse(second)}});t.after(r.close);
  assert.equal(r.route(first).type,"notification-report");
  await open(r,first);assert.match(r.body().textContent,/SHARED RESULT v1/);assert.doesNotMatch(r.body().textContent,/RESULT ONLY FOR report-one|NEVER SHOW|SHARED RESULT v2/);
  assert.match(r.body().textContent,/updated after this notice/);
  await r.closeDetail();await open(r,second);assert.match(r.body().textContent,/SHARED RESULT v2/);assert.doesNotMatch(r.body().textContent,/SHARED RESULT v1/);
  [...r.body().querySelectorAll("a")].find(b=>b.textContent === "Open current reports").click();await r.settle();
  assert.equal(r.run("state.patientPage"),"reports");
  assert.equal(r.dialog().open,false);
});

test("通知原文用准确旧Envelope，不借同key当前元数据；返回仍是当时版本",async(t)=>{
  const item=typedReportNotice(),r=await runtime({items:[item],reportResponses:{[item.notification_id]:sharedReportResponse(item)}});t.after(r.close);
  r.run("state.sources=[{key:'shared-source',revisionId:'wrong-current',sourcePayload:{content:'WRONG CURRENT ORIGINAL'}}];state.view.source_documents={'shared-source':{source_revision:'wrong-current'}};");
  await open(r,item);const originals=[...r.body().querySelectorAll("details")].find(d=>d.querySelector("summary")?.textContent === "Original report from this update");
  assert.ok(originals);originals.open=true;originals.querySelector("button").click();await r.settle();
  assert.equal(r.dialog().open,false,"通知中的原始报告也使用整页阅读");
  assert.match(r.body().textContent,/ORIGINAL old-version ONLY/);assert.doesNotMatch(r.body().textContent,/WRONG CURRENT ORIGINAL/);
  assert.match(r.body().textContent,/original report from this update/);
  r.document.querySelector(".patient-generic-detail-page .patient-step-back").click();await r.settle();
  assert.equal(new URL(r.window.location.href).searchParams.get("section"),"update-detail");
  assert.match(r.body().textContent,/SHARED RESULT old-version/);
  assert.equal(r.requests.filter(req=>req.endpoint.endsWith("/report")).length,1);
});

test("直接刷新通知原文整页时按通知快照恢复旧版本，不借用当前同key来源",async(t)=>{
  const item=typedReportNotice(),response=sharedReportResponse(item);
  const first=await runtime({items:[item],reportResponses:{[item.notification_id]:response}});t.after(first.close);
  await open(first,item);
  const originals=[...first.body().querySelectorAll("details")].find(d=>d.querySelector("summary")?.textContent === "Original report from this update");
  originals.open=true;originals.querySelector("button").click();await first.settle();
  const directPath=first.window.location.pathname+first.window.location.search;
  const refreshed=await runtime({items:[item],page:"detail",path:directPath,reportResponses:{[item.notification_id]:response}});t.after(refreshed.close);
  refreshed.run("state.sources=[{key:'shared-source',revisionId:'wrong-current',sourcePayload:{content:'WRONG CURRENT ORIGINAL'}}]");
  await refreshed.settle();
  assert.equal(refreshed.dialog().open,false);
  assert.match(refreshed.body().textContent,/ORIGINAL old-version ONLY/);
  assert.doesNotMatch(refreshed.body().textContent,/WRONG CURRENT ORIGINAL/);
  assert.ok(refreshed.document.querySelector(".patient-page-nav"));
  assert.equal(refreshed.requests.filter(req=>req.endpoint.endsWith("/report")).length,1);
});

test("完全撤回与只是当前不可用分开说明，View test result始终有明确内容",async(t)=>{
  for(const relationship of ["withdrawn","unavailable"]) {
    const item=typedReportNotice(),r=await runtime({view:makeView({reports:[]}),items:[item],reportResponses:{[item.notification_id]:sharedReportResponse(item,{relationship})}});t.after(r.close);
    await open(r,item);assert.equal(r.detailOpen(),true);assert.match(r.body().textContent,/SHARED RESULT old-version/);
    if(relationship === "withdrawn")assert.match(r.body().textContent,/care team withdrew this report/);
    else {assert.match(r.body().textContent,/not available in your current reports/);assert.doesNotMatch(r.body().textContent,/withdrew|withdrawn/);}
    assert.ok(r.body().querySelector('a[href="/patient/notification-patient/reports"]'));
    assert.ok(r.body().querySelector('a[href="/patient/notification-patient/reports"]'));
    assert.equal(r.dialog().open,false);
  }
});

test("撤回原文与旧报告原文分开，缺失旧版时不声称已在下方保留结果",async(t)=>{
  const item=typedReportNotice(),response=sharedReportResponse(item,{relationship:"withdrawn"});
  response.change_kind="withdrawn";
  response.control_records=[{key:"withdrawal-source",revisionId:"withdrawn-v3",sourcePayload:{recordType:"LaboratoryReport",content:"EXACT WITHDRAWAL RECORD."}}];
  const r=await runtime({view:makeView({reports:[]}),items:[item],reportResponses:{[item.notification_id]:response}});t.after(r.close);
  await open(r,item);assert.equal(r.document.querySelector(".patient-update-detail-page h1")?.textContent,"Report withdrawn");
  assert.ok([...r.body().querySelectorAll("h3")].some(heading=>heading.textContent === "Earlier result — kept as a record"));
  const group=[...r.body().querySelectorAll("details")].find(d=>d.querySelector("summary")?.textContent === "Withdrawal record");
  assert.ok(group);group.open=true;group.querySelector("button").click();await r.settle();
  assert.match(r.body().textContent,/EXACT WITHDRAWAL RECORD/);assert.match(r.body().textContent,/record withdrawing the report/);
  assert.doesNotMatch(r.body().textContent,/ORIGINAL old-version ONLY/);
  r.document.querySelector(".patient-generic-detail-page .patient-step-back").click();await r.settle();
  assert.equal(new URL(r.window.location.href).searchParams.get("section"),"update-detail");assert.match(r.body().textContent,/SHARED RESULT old-version/);
  const missing=sharedReportResponse(item,{relationship:"withdrawn",status:"unavailable",originals:false});
  missing.change_kind="withdrawn";
  const second=await runtime({items:[item],reportResponses:{[item.notification_id]:missing}});t.after(second.close);
  await open(second,item);assert.equal(second.document.querySelector(".patient-update-detail-page h1")?.textContent,"Report withdrawn");assert.match(second.body().textContent,/withdrew this report/);
  assert.doesNotMatch(second.body().textContent,/kept below|kept as a record|SHARED RESULT/);
});

test("当时报告缺失不替换同名报告，仍保留明确缺失说明和准确原文",async(t)=>{
  const item=typedReportNotice(),response=sharedReportResponse(item,{status:"unavailable",relationship:"unavailable"});
  const r=await runtime({items:[item],reportResponses:{[item.notification_id]:response}});t.after(r.close);
  await open(r,item);assert.match(r.body().textContent,/report shared with this update is not available here/);
  assert.doesNotMatch(r.body().textContent,/RESULT ONLY FOR report-one/);
  assert.ok([...r.body().querySelectorAll("summary")].some(s=>s.textContent === "Original report from this update"));
});

test("报告请求失败可重试同一通知；已读失败仍能读取准确旧版而不假清徽标",async(t)=>{
  const item=typedReportNotice(),r=await runtime({items:[item],readFailure:true,reportResponses:{[item.notification_id]:sharedReportResponse(item)}});t.after(r.close);
  const originalFetch=r.window.fetch;let fail=true;
  r.window.fetch=async(url,options)=>String(url).endsWith("/report") && fail
    ? {ok:false,status:503,json:async()=>({detail:"temporary"})} : originalFetch(url,options);
  await open(r,item);assert.match(r.body().textContent,/could not be loaded/);assert.match(r.body().textContent,/still unread/);
  fail=false;[...r.body().querySelectorAll("button")].find(b=>b.textContent === "Try loading this report again").click();await r.settle();
  assert.match(r.body().textContent,/SHARED RESULT old-version/);assert.match(r.body().textContent,/still unread/);
  assert.equal(r.run("state.notifications.unread_count"),1);assert.equal(r.writes().length,1);
});

test("通知详情提供当前报告目录入口，不再弹出当前报告",async(t)=>{
  const item=typedReportNotice(),r=await runtime({items:[item],reportResponses:{[item.notification_id]:sharedReportResponse(item)}});t.after(r.close);
  await open(r,item);
  const link=[...r.body().querySelectorAll("a")].find(b=>b.textContent === "Open current reports");assert.ok(link);
  link.click();await r.settle();
  assert.equal(r.run("state.patientPage"),"reports");
  assert.equal(r.dialog().open,false);
});

test("同报告差异没有明确版本链时用中性说明，不擅称后来更正或撤回",async(t)=>{
  const item=typedReportNotice(),current=report("report-one");current.report_revision="current-version";
  const r=await runtime({view:makeView({reports:[current]}),items:[item],reportResponses:{[item.notification_id]:sharedReportResponse(item,{relationship:"different"})}});t.after(r.close);
  await open(r,item);assert.match(r.body().textContent,/current reports differs from the one shared here/);
  assert.doesNotMatch(r.body().textContent,/updated after|withdrew|latest result/);
  const link=[...r.body().querySelectorAll("a")].find(b=>b.textContent === "Open current reports");assert.ok(link);link.click();await r.settle();
  assert.equal(r.run("state.patientPage"),"reports");assert.equal(r.dialog().open,false);
});

test("迟到报告回复不能跨患者、页面、发布、回看或关闭详情后抢回旧内容",async(t)=>{
  for(const change of ["state.patientId='other-patient';", "state.patientPage='care';", "state.view.publication_id='new-publication';", "state.playbackReadOnly=true;state.playbackStep=4;", "document.getElementById('detail-dialog').close();"]) {
    const item=typedReportNotice(),r=await runtime({items:[item],holdReport:true,reportResponses:{[item.notification_id]:sharedReportResponse(item)}});t.after(r.close);
    await open(r,item);assert.match(r.body().textContent,/Loading the report/);r.run(change);r.releaseReport();await r.settle();
    assert.doesNotMatch(r.body().textContent,/SHARED RESULT old-version/);
  }
});

test("读通知旧版时转去别层，迟到回复不抢走当前阅读和焦点",async(t)=>{
  const result=typedReportNotice(),care=noticeFor("care-activity"),r=await runtime({items:[result,care],holdReport:true,reportResponses:{[result.notification_id]:sharedReportResponse(result)}});t.after(r.close);
  await open(r,result);await r.closeDetail();await open(r,care);const before=r.body().textContent,focus=r.document.activeElement;
  r.releaseReport();await r.settle();assert.equal(r.body().textContent,before);assert.equal(r.document.activeElement,focus);
});

test("新契约未知type或错误身份绝不fallback当前报告",async(t)=>{
  for(const patch of [{target_identity:JSON.stringify({schema:"notification-target-1",type:"unknown",report_id:"report-one"})},{}]) {
    const item={...typedReportNotice(),...patch},response=sharedReportResponse(typedReportNotice());response.patient_id="different-patient";
    const r=await runtime({items:[item],reportResponses:{[item.notification_id]:response}});t.after(r.close);
    assert.equal(r.route(item).type,"notification-report");await open(r,item);
    assert.match(r.body().textContent,/could not be loaded/);assert.doesNotMatch(r.body().textContent,/RESULT ONLY FOR report-one|SHARED RESULT/);
  }
});

test("新通知报告ID、版本或发布身份不符时全部拒绝，不展示错版正文",async(t)=>{
  const item=typedReportNotice();
  for(const mutate of [data=>data.report.report_id="another-report",data=>data.report.report_revision="another-version",data=>data.publication_id="another-publication"]) {
    const response=sharedReportResponse(item);mutate(response);
    const r=await runtime({items:[item],reportResponses:{[item.notification_id]:response}});t.after(r.close);
    await open(r,item);assert.match(r.body().textContent,/could not be loaded/);
    assert.doesNotMatch(r.body().textContent,/SHARED RESULT|RESULT ONLY FOR report-one/);
  }
});

test("回看不请求真实当前通知报告或发已读写入，退出必须由用户点链接",async(t)=>{
  const item=typedReportNotice(),r=await runtime({items:[item],playback:true});t.after(r.close);
  await open(r,item);assert.match(r.body().textContent,/journey review stays read-only/);
  assert.equal(r.requests.filter(req=>req.endpoint.endsWith("/report")).length,0);assert.equal(r.writes().length,0);
  assert.equal(r.body().querySelector("a").getAttribute("href"),"/patient/notification-patient/updates");
});

test("Store实际输出的已完成旧电话保留发布原文，却不再冒充当前任务或PatientEvent",async(t)=>{
  const item=noticeFor("call-activity");
  assert.equal(item.target_identity,"call-activity");assert.match(item.event_id,/^source-update:/);assert.equal(item.priority,"routine");
  const r=await runtime({items:[item]});t.after(r.close);
  assert.match(r.card(item.notification_id).textContent,/The doctor will call between 12:00 and 14:00/);
  assert.match(r.card(item.notification_id).querySelector("time").textContent,/^Shared /);
  assert.ok(r.card(item.notification_id).querySelector(".patient-notification-date").compareDocumentPosition(r.card(item.notification_id).querySelector(".patient-notification-body")) & r.window.Node.DOCUMENT_POSITION_FOLLOWING,
    "先说明这是何时分享的旧信息，再让患者阅读原文");
  assert.doesNotMatch(r.document.querySelector(".patient-updates-page").textContent,/Needs your action|Action may be needed/);
  await open(r,item);assert.equal(r.detailOpen(),true);
  assert.match(r.body().textContent,/The results call has taken place/);
  assert.doesNotMatch(r.body().textContent,/WRONG PATIENT EVENT|This information has changed/);
});

test("所有优先级都按未读或已读展示，正文、数量和存储优先级不被重写",async(t)=>{
  const items=["action_needed","important","routine","unknown-priority",null].map((priority,index)=>({...noticeFor("care-activity"),notification_id:`notice-${index}`,priority,body:`Original body ${index}`,read_at:index === 4 ? "2026-02-10T10:30:00+02:00" : null}));
  const r=await runtime({items});t.after(r.close);
  assert.equal(r.document.querySelectorAll(".patient-notification-card").length,5);
  const groups=[...r.document.querySelectorAll(".patient-notification-group")];
  assert.deepEqual(groups.map(group=>group.querySelector(".patient-notification-group-title").textContent),["Unread updates","Read updates (1)"]);
  assert.equal(groups[0].querySelectorAll("article").length,4);assert.equal(groups[1].querySelectorAll("article").length,1);
  assert.equal(groups[1].open,false);
  assert.deepEqual(JSON.parse(r.run("JSON.stringify(state.notifications.items.map(item=>item.priority))")),items.map(item=>item.priority));
  items.forEach(item=>assert.match(r.card(item.notification_id).textContent,new RegExp(item.body)));
  assert.equal(r.writes().length,0);
});

test("首页不放未读更新入口（用户 2026-12-07），从页头铃铛进入，完整通知按分享时间排在 Updates",async(t)=>{
  const older={...noticeFor("call-activity"),available_at:"2026-02-03T10:00:00Z"};
  const newer={...noticeFor("care-activity"),available_at:"2026-02-04T10:00:00Z"};
  const r=await runtime({items:[older,newer],page:"home"});t.after(r.close);
  assert.equal(r.document.querySelector(".patient-notification-summary"),null);
  assert.equal(r.document.querySelector(".patient-updates"),null,"首页不放 What changed");
  r.document.querySelector('a.patient-updates-link[href="/patient/notification-patient/updates"]').click();await r.settle();
  assert.equal(r.document.querySelector(".patient-notification-card").dataset.notificationId,newer.notification_id);
  assert.ok(r.document.querySelector('.patient-updates-page a[href="/patient/notification-patient/learn-instructions"]'));
  assert.equal(r.writes().length,0);
});

test("从首页进入 Updates 可清掉未读提醒，已读列表仍保留并可展开",async(t)=>{
  const items=[noticeFor("care-activity"),noticeFor("call-activity"),
    {...noticeFor("test-activity"),read_at:"2026-02-09T10:00:00+02:00"}];
  const r=await runtime({items,page:"home"});t.after(r.close);
  r.document.querySelector('a.patient-updates-link').click();await r.settle();
  const clear=r.document.querySelector(".patient-updates-page .patient-notifications-mark-all");assert.ok(clear);
  clear.click();await r.settle();
  assert.equal(r.document.querySelector(".patient-notification-summary"),null);
  assert.equal(r.document.querySelector('[data-patient-page="updates"] .patient-nav-badge').hidden,true);
  assert.equal(r.run("state.notifications.items.length"),3);
  assert.equal(r.run("state.view.tracks[0].activities.length"),3);
  assert.ok(r.run("state.notifications.items.every(item=>item.read_at)"));
  assert.equal(r.writes().at(-1).endpoint,"/api/patients/notification-patient/notifications/read-all");
  r.run("state.patientPage='updates';PatientUI.render()");
  // 没有未读时已读组默认展开；患者主动收起后，重新渲染仍保持收起。
  let readGroup=r.document.querySelector(".patient-notification-group-read");assert.ok(readGroup);assert.equal(readGroup.open,true);
  assert.equal(readGroup.querySelectorAll(".patient-notification-card").length,3);
  readGroup.open=false;readGroup.dispatchEvent(new r.window.Event("toggle"));
  r.run("PatientUI.render()");
  readGroup=r.document.querySelector(".patient-notification-group-read");assert.equal(readGroup.open,false);
  readGroup.open=true;readGroup.dispatchEvent(new r.window.Event("toggle"));
  assert.equal(readGroup.open,true);
  // 2026-12-08 按设计稿消息卡：整张卡就是按钮，里面是标题、时间和一句说明。
  assert.equal(r.card(items[0].notification_id).querySelector(".patient-notification-action .patient-notification-title").textContent,items[0].title);
});

test("Updates 批量标读失败时提醒和未读数字保留，按钮允许重试",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],page:"home",readFailure:true});t.after(r.close);
  r.document.querySelector('a.patient-updates-link').click();await r.settle();
  const clear=r.document.querySelector(".patient-updates-page .patient-notifications-mark-all");assert.ok(clear);
  clear.click();await r.settle();
  assert.ok(r.document.querySelector(".patient-updates-page .patient-notification-card"));
  assert.equal(r.run("state.notifications.unread_count"),1);
  assert.equal(r.run("state.notifications.items[0].read_at"),null);
  assert.equal(r.document.querySelector('[data-patient-page="updates"] .patient-nav-badge').textContent,"1");
  assert.equal(r.document.querySelector(".patient-notifications-mark-all").disabled,false);
  assert.match(r.document.getElementById("live-status").textContent,/could not be marked as read/);
});

test("旧契约普通报告活动身份仅在唯一关联时直达准确报告",async(t)=>{
  const item=noticeFor("test-activity");assert.equal(item.target_identity,"test-activity");
  const r=await runtime({items:[item]});t.after(r.close);
  await open(r,item);assert.equal(r.detailOpen(),true);assert.match(r.body().textContent,/RESULT ONLY FOR report-one/);
});

test("plain target_identity准确report_id与明确target.report_id优先，不按同标题挑报告",async(t)=>{
  const reports=[report("report-one"),report("report-two")];reports[1].patient_title=reports[0].patient_title;
  for(const target of [{target_identity:"report-two"},{target:{report_id:"report-two"}}]) {
    const item={...noticeFor("test-activity"),...target};const r=await runtime({view:makeView({reports}),items:[item]});t.after(r.close);
    await open(r,item);assert.match(r.body().textContent,/RESULT ONLY FOR report-two/);assert.doesNotMatch(r.body().textContent,/RESULT ONLY FOR report-one/);
  }
});

test("同活动多报告或准确报告丢失时仍显示通知原文，并给出Reports入口",async(t)=>{
  const reports=[report("report-one"),report("report-two")];
  for(const extra of [{},{target:{report_id:"missing-report"}}]) {
    const item={...noticeFor("test-activity"),...extra};const r=await runtime({view:makeView({reports}),items:[item],readFailure:true});t.after(r.close);
    assert.equal(r.route(item),null);assert.equal(r.targetPage(item),"reports");
    await open(r,item);assert.equal(r.detailOpen(),true);
    assert.match(r.body().textContent,/Your test result is available/);
    assert.match(r.body().textContent,/still unread/);
    assert.equal(r.body().querySelector('a[href="/patient/notification-patient/reports"]') !== null,true);
  }
});

test("plain explicit_id能精确找活动，丢失对象和整组护理通知返回相应目录",async(t)=>{
  const item={...noticeFor("call-activity"),event_id:"gone-activity",target_identity:"call-booking"};const r=await runtime({items:[item]});t.after(r.close);
  assert.equal(r.route(item).activityId,"call-activity");
  const missing={...item,target_identity:"gone-booking"};assert.equal(r.route(missing),null);assert.equal(r.targetPage(missing),"appointments");
  const grouped={...noticeFor("care-activity"),event_id:"publication-care-1",target_route:"history",target_identity:"publication-care-1"};
  assert.equal(r.route(grouped),null);assert.equal(r.targetPage(grouped),"history");
});

test("Azure旧通知的顶层event_id是活动编号，View details打开对应事项而非同号患者事件",async(t)=>{
  const item={...noticeFor("call-activity"),kind:"correction",action_label:"View details",target_route:"history",
    target_identity:"call-activity",event_id:"call-activity",title:"Care information corrected: Results call",
    body:"The nurse confirmed that the results call took place."};
  const r=await runtime({items:[item]});t.after(r.close);
  assert.equal(r.route(item).activityId,"call-activity");
  await open(r,item);
  assert.match(r.body().textContent,/The results call has taken place/);
  assert.doesNotMatch(r.body().textContent,/WRONG PATIENT EVENT|This information has changed/);
});

test("旧通知目标已不存在时，View details仍显示通知原文和当前目录入口",async(t)=>{
  const item={...noticeFor("care-activity"),kind:"correction",action_label:"View details",target_route:"history",
    target_identity:"act-no-longer-in-pathway",event_id:"act-no-longer-in-pathway",
    title:"Care information corrected: Test report discussion",body:"The nurse discussed the final test report with you."};
  for(const readFailure of [false,true]) {
    const r=await runtime({items:[item],readFailure});t.after(r.close);
    assert.equal(r.route(item),null);await open(r,item);
    assert.equal(r.detailOpen(),true);
    assert.equal(r.document.querySelector(".patient-update-detail-page h1").textContent,item.title);
    assert.match(r.body().textContent,/The nurse discussed the final test report with you/);
    assert.ok(r.body().querySelector('a[href="/patient/notification-patient/history"]'));
    assert.doesNotMatch(r.body().textContent,/This information has changed/);
    if(readFailure) assert.match(r.body().textContent,/still unread/);
    await r.closeDetail();
    assert.equal(r.card(item.notification_id).classList.contains("is-unread"),readFailure);
  }
});

test("通知详情打开后目标被后续发布替换，仍保留患者刚查看的通知",async(t)=>{
  const item={...noticeFor("care-activity"),kind:"correction",action_label:"View details",target_route:"care",
    title:"Care information updated: Earlier rest advice",body:"The care team shared this advice before your pathway was updated."};
  const r=await runtime({items:[item]});t.after(r.close);
  await open(r,item);
  assert.match(r.body().textContent,/Rest and drink fluids/);
  r.run("state.view={...state.view,version:state.view.version+1,tracks:state.view.tracks.map(track=>({...track,activities:track.activities.filter(activity=>activity.id !== 'care-activity')}))};PatientUI.refreshDetails()");
  await r.settle();
  assert.equal(r.detailOpen(),true);
  assert.equal(r.document.querySelector(".patient-update-detail-page h1").textContent,item.title);
  assert.match(r.body().textContent,/The care team shared this advice before your pathway was updated/);
  assert.ok(r.body().querySelector('a[href="/patient/notification-patient/learn-instructions"]'));
  assert.doesNotMatch(r.body().textContent,/This information has changed|This step has changed/);
});

test("同一护理事项后来更新时，旧通知显示当时内容并可进入当前详情",async(t)=>{
  const item={...noticeFor("care-activity"),notification_id:"changed-care-notice",kind:"care",
    title:"Care information updated: Earlier rest advice",body:"Your care team shared an earlier care note."};
  const activityResponses={[item.notification_id]:{patient_id:item.patient_id,notification_id:item.notification_id,
    status:"changed",notification_publication_id:"publication-1",current_publication_id:"publication-2",
    historical_activity:{activity_id:"care-activity",title:"Earlier home care",explanation:"Rest before your review.",
      status_label:"Earlier plan",scheduled_start:"2026-02-09T10:00:00+02:00",location:"Earlier clinic",
      preparation:["Bring the old record"],facts:["Earlier advice: rest before your review."]},
    current_activity:{activity_id:"care-activity",title:"Current home care",explanation:"Rest and drink fluids.",
      scheduled_start:"2026-02-10T10:00:00+02:00",location:"Current clinic",preparation:["Bring your updated list"],
      facts:["Current advice: rest and drink fluids."]},current_activity_id:"care-activity"}};
  const r=await runtime({items:[item],activityResponses});t.after(r.close);
  await open(r,item);
  assert.equal(r.document.querySelector(".patient-update-detail-page h1").textContent,item.title);
  assert.match(r.body().textContent,/Your care team shared an earlier care note/);
  assert.match(r.body().textContent,/This care step was updated after this notice/);
  assert.match(r.body().textContent,/Earlier advice: rest before your review/);
  assert.match(r.body().textContent,/Earlier clinic/);
  assert.match(r.body().textContent,/Bring the old record/);
  assert.match(r.body().textContent,/Current details/);
  assert.match(r.body().textContent,/Rest and drink fluids/);
  assert.match(r.body().textContent,/Current clinic/);
  assert.match(r.body().textContent,/Bring your updated list/);
  assert.equal(r.requests.filter(request=>request.endpoint.endsWith("/activity")).length,1);
});

test("目标仍存在但历史快照无法核实时，只显示通知原文和当前目录",async(t)=>{
  const item={...noticeFor("care-activity"),notification_id:"unknown-care-notice",body:"Care note saved at the time."};
  const activityResponses={[item.notification_id]:{patient_id:item.patient_id,notification_id:item.notification_id,
    status:"unavailable",notification_publication_id:"missing-publication",current_publication_id:"current-publication",
    historical_activity:null,current_activity_id:null}};
  const r=await runtime({items:[item],activityResponses});t.after(r.close);
  await open(r,item);
  assert.match(r.body().textContent,/Care note saved at the time/);
  assert.match(r.body().textContent,/We could not check whether the details have since changed/);
  const currentCare = r.body().querySelector('a[href="/patient/notification-patient/learn-instructions"]');
  assert.ok(currentCare);
  assert.doesNotMatch(r.body().textContent,/Rest and drink fluids/);
  currentCare.click();await r.settle();
  assert.equal(r.dialog().open,false,"切到新目录后旧通知不应挡住页面");
  assert.equal(r.document.activeElement,r.document.getElementById("page-title"));
  assert.equal(r.document.activeElement.textContent,"Your care instructions");
  assert.equal(r.window.location.pathname,"/patient/notification-patient/learn-instructions");
});

test("通知详情重绘后仍保持当前页面，返回后通知在已读列表中",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item]});t.after(r.close);
  await open(r,item);
  assert.equal(r.detailOpen(),true);assert.equal(r.dialog().open,false);
  r.run("PatientUI.render()");
  assert.match(r.body().textContent,/Rest and drink fluids/);
  await r.closeDetail();
  const card=r.card(item.notification_id);
  assert.ok(card);assert.equal(card.classList.contains("is-unread"),false);
  // 返回后焦点回到刚才打开的那条通知，便于接着往下读。
  assert.ok(card.contains(r.document.activeElement));
});

test("普通护理详情失效时仍使用通用说明，不借用通知内容",async(t)=>{
  const item={...noticeFor("care-activity"),title:"Notice title that must stay separate",body:"Notice text that must stay separate."};
  const r=await runtime({items:[item]});t.after(r.close);
  r.run("PatientUI.openActivity(state.view.tracks[0].activities.find(activity=>activity.id==='care-activity'))");
  assert.match(r.body().textContent,/Rest and drink fluids/);
  r.run("state.view={...state.view,version:state.view.version+1,tracks:state.view.tracks.map(track=>({...track,activities:track.activities.filter(activity=>activity.id !== 'care-activity')}))};PatientUI.refreshDetails()");
  await r.settle();
  assert.equal(r.document.querySelector("#drawer-title").textContent,"This information has changed");
  assert.doesNotMatch(r.body().textContent,/Notice title that must stay separate|Notice text that must stay separate/);
});

test("只有显式typed患者事件可打开PatientEvent，JSON身份同样保留revision0",async(t)=>{
  for(const target of [{target:{event_id:"typed-event",event_revision:0}},{target_identity:JSON.stringify({event_id:"typed-event",event_revision:0})}]) {
    const item={...noticeFor("care-activity"),...target};const r=await runtime({items:[item]});t.after(r.close);
    assert.deepEqual(r.route(item),{type:"patient-event",eventId:"typed-event",eventRevision:0});
    await open(r,item);assert.match(r.body().textContent,/EXACT EVENT REVISION ZERO/);
  }
});

test("患者事件revision0不是通配；错误版本或缺失事件显示通知原文并给History入口",async(t)=>{
  const view=makeView();view.patient_content.events.find(event=>event.event_id === "typed-event").event_revision=1;
  for(const eventId of ["typed-event","missing-event"]) {
    const item={...noticeFor("care-activity"),target:{event_id:eventId,event_revision:0}};
    const r=await runtime({view,items:[item],readFailure:true});t.after(r.close);
    assert.equal(r.route(item),null);assert.equal(r.targetPage(item),"history");await open(r,item);
    assert.equal(r.detailOpen(),true);assert.match(r.body().textContent,/Rest and drink fluids/);
    assert.match(r.body().textContent,/still unread/);
    assert.equal(r.body().querySelector('a[href="/patient/notification-patient/history"]') !== null,true);
    assert.doesNotMatch(r.body().textContent,/WRONG PATIENT EVENT|This information has changed/);
  }
});

test("已读写入失败仍打开准确详情，未读及数字不变，提示在详情重绘后仍可见",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],readFailure:true});t.after(r.close);
  await open(r,item);assert.equal(r.detailOpen(),true);assert.match(r.body().textContent,/Rest and drink fluids/);
  assert.match(r.body().querySelector(".patient-notification-read-error").textContent,/still unread/);
  assert.match(r.document.getElementById("live-status").textContent,/still unread/);
  assert.equal(Boolean(r.run(`state.notifications.items.find(item=>item.notification_id===${JSON.stringify(item.notification_id)})?.read_at`)),false);
  assert.equal(r.document.querySelector('[data-patient-page="updates"] .patient-nav-badge').textContent,"1");
  r.run("PatientUI.refreshDetails()");assert.match(r.body().textContent,/still unread/);
});

test("单条已读成功同步徽标，返回更新列表后可再次打开且不重复写入",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item]});t.after(r.close);
  await open(r,item);
  assert.ok(r.run(`state.notifications.items.find(item=>item.notification_id===${JSON.stringify(item.notification_id)})?.read_at`));
  assert.equal(r.document.querySelector('[data-patient-page="updates"] .patient-nav-badge').hidden,true);
  await r.closeDetail();
  assert.ok(r.card(item.notification_id));
  await open(r,item);assert.equal(r.writes().length,1);assert.equal(r.run("state.notifications.unread_count"),0);
});

test("回看通知只读，查看详情和目录地址均保留当前回看定位且不发POST",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],playback:true});t.after(r.close);
  assert.equal(r.document.querySelector(".patient-notifications-mark-all"),null);
  await open(r,item);assert.equal(r.detailOpen(),true);assert.equal(r.writes().length,0);
  assert.equal(Boolean(r.run(`state.notifications.items.find(item=>item.notification_id===${JSON.stringify(item.notification_id)})?.read_at`)),false);
  assert.equal(r.document.querySelector(".patient-notifications-mark-all"),null);
  const back=r.document.querySelector(".patient-update-detail-page .patient-step-back");assert.ok(back);
  const url=new URL(back.href);assert.equal(url.searchParams.get("section"),"updates");
  assert.equal(url.searchParams.get("step"),"3");assert.equal(url.searchParams.get("playback_id"),"notice-history");
});

test("已读回复晚到不污染切换后的患者，也不会打开之前患者详情",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true});t.after(r.close);
  r.card(item.notification_id).querySelector("button").click();await r.settle();
  r.run("state.patientId='other-patient';state.notifications={patient_id:'other-patient',items:[],unread_count:0,status:'ready'};");
  r.releaseRead();await r.settle();assert.equal(r.dialog().open,false);assert.equal(r.run("state.notifications.unread_count"),0);
});

test("其他患者的通知不能写入本人已读状态",async(t)=>{
  const item={...noticeFor("care-activity"),patient_id:"other-patient"},r=await runtime({items:[item]});t.after(r.close);
  await open(r,item);assert.equal(r.writes().length,0);assert.equal(r.dialog().open,false);
  assert.match(r.document.getElementById("live-status").textContent,/another patient/);
});

test("首次通知读取失败不冒充没有更新；有旧列表时保留原文并说明未确认",async(t)=>{
  for(const items of [[],[noticeFor("care-activity")]]) {
    const r=await runtime({items,status:"unavailable"});t.after(r.close);
    assert.ok(r.document.querySelector(".patient-notification-load-error"));assert.doesNotMatch(r.document.querySelector(".patient-updates-page").textContent,/No new information/);
    assert.equal(r.document.querySelectorAll(".patient-notification-card").length,items.length);
    assert.match(r.document.querySelector('[data-patient-page="updates"]').getAttribute("aria-label"),/could not be checked/);
    assert.ok([...r.document.querySelectorAll("button")].some(button=>button.textContent === "Try loading updates again"));
  }
});

test("只有医疗发生时间时明确标Recorded，不冒充Shared",async(t)=>{
  const item={...noticeFor("care-activity"),available_at:null,published_at:null,occurred_at:"2026-02-01T09:00:00+02:00"};
  const r=await runtime({items:[item]});t.after(r.close);
  assert.equal(r.card(item.notification_id).querySelector("time").textContent,"Recorded Sunday 1 February 2026 at 9:00");
  assert.equal(r.card(item.notification_id).querySelector("time").dateTime,item.occurred_at);
});

test("经首页或直接打开 Updates 时，分享时间显示到分钟，微秒保留在 time 属性",async(t)=>{
  const raw="2026-02-04T10:04:07.123456+00:00";
  const item={...noticeFor("care-activity"),available_at:raw,occurred_at:"2025-01-01T09:00:00+02:00"};
  for(const page of ["home","updates"]) {
    const r=await runtime({items:[item],page});t.after(r.close);
    if(page === "home") {
      r.document.querySelector('a.patient-updates-link').click();await r.settle();
    }
    const time=r.card(item.notification_id).querySelector("time");
    assert.equal(time.textContent,"Shared Wednesday 4 February 2026 at 12:04");assert.equal(time.dateTime,raw);
    assert.doesNotMatch(time.textContent,/123456|:07|2025/);
    assert.equal(JSON.parse(r.run("JSON.stringify(state.notifications.items[0])")).available_at,raw);
    assert.equal(r.writes().length,0);
  }
});

test("分享时刻坏值不被其它分享时间或医疗发生时间掩盖，缺失才使用可用字段",async(t)=>{
  for(const [extra,text] of [
    [{available_at:"bad timestamp",published_at:"2026-02-04T10:04:00Z",occurred_at:"2025-01-01T09:00:00+02:00"},"Shared date and time need checking"],
    [{available_at:null,published_at:"2026-02-04T10:04:00Z"},"Shared Wednesday 4 February 2026 at 12:04"],
    [{available_at:"",published_at:null,occurred_at:null},"Shared time not recorded"],
    [{available_at:"2026-02-30",occurred_at:"2025-01-01T09:00:00+02:00"},"Shared date and time need checking"],
  ]) {
    const item={...noticeFor("care-activity"),...extra},r=await runtime({items:[item]});t.after(r.close);
    const time=r.card(item.notification_id).querySelector("time");assert.equal(time.textContent,text);
    if(/checking|not recorded/.test(text))assert.equal(time.hasAttribute("datetime"),false);
  }
});

test("分享时间保留日期精度，记录发生时间只显示到分钟并保留原值",async(t)=>{
  for(const [extra,text] of [
    [{available_at:"2026"},"Shared 2026 · exact date and time not recorded"],
    [{available_at:"2026-09"},"Shared September 2026 · exact date and time not recorded"],
    [{available_at:"2026-02-04"},"Shared 4 February 2026 · time not recorded"],
    [{available_at:null,published_at:null,occurred_at:"2026-02-04T10:04:07.123456"},"Recorded Wednesday 4 February 2026 at 10:04"],
  ]) {
    const item={...noticeFor("care-activity"),...extra},r=await runtime({items:[item]});t.after(r.close);
    const time=r.card(item.notification_id).querySelector("time");
    assert.equal(time.textContent,text);
    if(extra.occurred_at) {
      assert.equal(time.dateTime,extra.occurred_at,"通知仍保留完整原始时间供语义追溯");
      assert.equal(JSON.parse(r.run("JSON.stringify(state.notifications.items[0])")).occurred_at,extra.occurred_at);
    }
  }
});

test("旧通知准确活动id优先于可能重用的plain别名",async(t)=>{
  const view=makeView(),item={...noticeFor("call-activity"),event_id:"call-activity",target_identity:"call-booking"};
  view.tracks[0].activities[2].facts[0].explicit_id="call-booking";
  const r=await runtime({view,items:[item]});t.after(r.close);
  assert.equal(r.route(item).activityId,"call-activity");await open(r,item);
  assert.match(r.body().textContent,/The results call has taken place/);
});

test("等待已读时后台重绘保留同一通知入口，回复后照常开详情",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true});t.after(r.close);
  const old=r.card(item.notification_id).querySelector("button");old.focus();old.click();await r.settle();
  r.run("PatientUI.render()");const replacement=r.card(item.notification_id).querySelector("button");
  assert.notEqual(replacement,old);assert.equal(r.document.activeElement,replacement);
  r.releaseRead();await r.settle();assert.equal(r.detailOpen(),true);assert.match(r.body().textContent,/Rest and drink fluids/);
});

test("已读等待时用户移到别处，成功或失败都不抢焦点打开旧详情",async(t)=>{
  for(const readFailure of [false,true]) {
    const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true,readFailure});t.after(r.close);
    const action=r.card(item.notification_id).querySelector("button");action.focus();action.click();await r.settle();
    const careLink=r.document.querySelector('.patient-updates-page a[href$="/learn-instructions"]');careLink.focus();
    r.releaseRead();await r.settle();assert.equal(r.dialog().open,false);
    assert.equal(r.document.activeElement.getAttribute("href"),"/patient/notification-patient/learn-instructions");
    assert.equal(r.card(item.notification_id).classList.contains("is-unread"),readFailure);
  }
});

test("单条已读的错误对象回复不能标读当前通知",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],wrongReadObject:true});t.after(r.close);
  await open(r,item);assert.equal(r.detailOpen(),true);assert.match(r.body().textContent,/still unread/);
  assert.equal(Boolean(r.run(`state.notifications.items.find(item=>item.notification_id===${JSON.stringify(item.notification_id)})?.read_at`)),false);assert.equal(r.run("state.notifications.unread_count"),1);
});

test("单条读回复跨入回看或切页面后不改新上下文也不开详情",async(t)=>{
  for(const patch of ["state.playbackReadOnly=true;state.playbackMode=true;state.playbackStep=4;", "state.patientPage='care';"]) {
    const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true});t.after(r.close);
    const action=r.card(item.notification_id).querySelector("button");action.focus();action.click();await r.settle();
    r.run(patch);r.releaseRead();await r.settle();
    assert.equal(r.dialog().open,false);assert.equal(r.run("state.notifications.items[0].read_at"),null);
  }
});

test("read-all接受真实API确认并同步全部已读；请求期间新增条目不冒认已读",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true});t.after(r.close);
  r.document.querySelector(".patient-notifications-mark-all").click();await r.settle();
  r.run("state.notifications.items.push({...state.notifications.items[0],notification_id:'newly-arrived',read_at:null});state.notifications.unread_count=2;");
  r.releaseRead();await r.settle();
  assert.ok(r.run("state.notifications.items[0].read_at"));assert.equal(r.run("state.notifications.items[1].read_at"),null);
  assert.equal(r.run("state.notifications.unread_count"),1);assert.equal(r.card("newly-arrived").classList.contains("is-unread"),true);
});

test("read-all晚到回复不标读另一患者、回看或其它页面",async(t)=>{
  for(const patch of [
    "state.patientId='other-patient';state.notifications={patient_id:'other-patient',items:[{notification_id:'other-notice',read_at:null}],unread_count:1,status:'ready'};",
    "state.playbackReadOnly=true;state.playbackMode=true;state.playbackStep=4;",
    "state.patientPage='care';",
  ]) {
    const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true});t.after(r.close);
    r.document.querySelector(".patient-notifications-mark-all").click();await r.settle();
    r.run(patch);r.releaseRead();await r.settle();
    assert.equal(r.run("state.notifications.items[0].read_at"),null);assert.equal(r.run("state.notifications.unread_count"),1);
  }
});

test("同一通知等待期间重复点击只发一次已读请求",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true});t.after(r.close);
  const action=r.card(item.notification_id).querySelector("button");action.focus();action.click();action.click();await r.settle();
  assert.equal(r.writes().length,1);r.releaseRead();await r.settle();assert.equal(r.detailOpen(),true);
});

test("读回复晚于新通知列表，不能用旧全局数量清掉新通知徽标",async(t)=>{
  for(const keepOriginal of [false,true]) {
    const item=noticeFor("care-activity"),r=await runtime({items:[item],holdRead:true});t.after(r.close);
    const action=r.card(item.notification_id).querySelector("button");action.focus();action.click();await r.settle();
    r.run(`state.notifications={patient_id:state.patientId,status:'ready',unread_count:${keepOriginal ? 2 : 1},items:[${keepOriginal ? "state.notifications.items[0]," : ""}
      {...state.notifications.items[0],notification_id:'new-notice',read_at:null}]};PatientUI.render();`);
    r.releaseRead();await r.settle();
    assert.equal(r.run("state.notifications.unread_count"),1);
    assert.ok(r.run("state.notifications.items.find(item=>item.notification_id==='new-notice')"));
    assert.equal(r.document.querySelector('[data-patient-page="updates"] .patient-nav-badge').hidden,false);
    assert.equal(r.document.querySelector('[data-patient-page="updates"] .patient-nav-badge').textContent,"1");
    if(!keepOriginal)assert.equal(r.dialog().open,false);
  }
});

test("从首页进入 Updates 后打开最后一条通知，回首页时未读入口消失",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],page:"home"});t.after(r.close);
  r.document.querySelector('a.patient-updates-link').click();await r.settle();
  await open(r,item);assert.equal(r.detailOpen(),true);assert.match(r.body().textContent,/Rest and drink fluids/);
  await r.closeDetail();
  r.document.querySelector('.patient-page-nav a[data-patient-page="home"]').click();await r.settle();
  assert.equal(r.document.querySelector(".patient-notification-summary"),null);
});

test("首次未知未读数量不是确认0条，首页和消息页都说明没有查到状态",async(t)=>{
  for(const page of ["home","updates"]) {
    const r=await runtime({items:[],page,status:"unavailable"});t.after(r.close);
    r.run("state.notifications.unread_count=null;PatientUI.render()");
    const content=r.document.getElementById("pathway-content");
    assert.match(content.textContent,/does not mean there are no updates/);
    assert.doesNotMatch(content.textContent,/0 unread|No new information/);
  }
});

test("普通字符串身份即便像JSON数字或标量也不能被改成别种类型",async(t)=>{
  const view=makeView(),item=noticeFor("care-activity"),r=await runtime({view,items:[item]});t.after(r.close);
  for(const identity of ["123","true","null","[1]",'"quoted-id"']) {
    r.window.__identity=identity;
    r.run("state.view.tracks[0].activities[2].facts[0].explicit_id=__identity");
    assert.equal(r.route({...item,event_id:"old-id-no-longer-present",target_identity:identity}).activityId,"care-activity");
  }
});

test("read-all确认后服务器仍报告新未读时，不把尚未载入的新数量清成0",async(t)=>{
  const item=noticeFor("care-activity"),r=await runtime({items:[item],readAllUnread:1});t.after(r.close);
  r.document.querySelector(".patient-notifications-mark-all").click();await r.settle();
  assert.equal(r.card(item.notification_id).classList.contains("is-unread"),false);
  assert.equal(r.run("state.notifications.unread_count"),1);
  assert.equal(r.document.querySelector('[data-patient-page="updates"] .patient-nav-badge').hidden,false);
});

test("上一条标读失败后成功打开另一条，播报不残留旧错误或错指当前报告",async(t)=>{
  const call=noticeFor("call-activity"),result=noticeFor("test-activity"),r=await runtime({items:[call,result]});t.after(r.close);
  const fetch=r.window.fetch;let failOnce=true;
  r.window.fetch=async(url,options={})=>{
    if(failOnce && options.method === "POST" && String(url).includes("/notifications/")) {
      failOnce=false;return {ok:false,status:503,json:async()=>({detail:"Read status temporarily unavailable"})};
    }
    return fetch(url,options);
  };
  await open(r,call);assert.match(r.document.getElementById("live-status").textContent,/still unread/);
  assert.match(r.body().textContent,/still unread/);await r.closeDetail();
  await open(r,result);assert.match(r.body().textContent,/RESULT ONLY FOR report-one/);
  assert.equal(r.body().querySelector(".patient-notification-read-error"),null);
  assert.equal(r.document.getElementById("live-status").textContent,"Update opened.");
  assert.equal(Boolean(r.run(`state.notifications.items.find(item=>item.notification_id===${JSON.stringify(call.notification_id)})?.read_at`)),false);
  assert.ok(r.run(`state.notifications.items.find(item=>item.notification_id===${JSON.stringify(result.notification_id)})?.read_at`));
});
