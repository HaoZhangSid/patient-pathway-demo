/* 知识编辑器 DOM 行为检查：模拟接口与网络时序，不启动服务或浏览器。
 * NODE_PATH 指向系统临时目录中的 jsdom；不能替代真实后台与患者页面走查。
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { JSDOM } = require("jsdom");
const web = path.join(__dirname,"..","pathway_generator","web");
const clone = (value) => JSON.parse(JSON.stringify(value));
const source = {sourceId:"source-1",title:"General information source",publisherDisplay:"Publisher",url:"https://example.org/information",sourceLanguage:"en",jurisdiction:"FI"};
function entry(id="article-a") {return {explanationId:id,title:`Title ${id}`,body:"General short explanation.",status:"active",version:"1.0",audiences:["patient","caregiver"],sourceIds:[source.sourceId],evidence:[{sourceId:source.sourceId,quote:"Evidence",claimSupport:"General explanation"}],contentBlocks:[{blockId:`${id}-text`,type:"text",text:"For the patient.",audiences:["patient"],sourceIds:[source.sourceId]},{blockId:`${id}-video`,type:"video",title:"Caregiver video",url:"https://www.youtube.com/watch?v=abcdefghijk",summary:"Short video explanation.",transcript:"Full spoken transcript.",language:"en",audiences:["caregiver"],sourceIds:[source.sourceId]}],matching:{activityTypes:["care"],placement:"activity",priority:50,statuses:[]}};}
function deferred(){let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return{promise,resolve,reject};}
async function until(predicate){for(let n=0;n<100;n++){if(predicate())return;await new Promise((resolve)=>setImmediate(resolve));}assert.fail("The expected editor state was not reached.");}
function runtime({write=null,read=null,initialEntry=null,serverState=null,cache=null,storageMode=null,mobile=false}={}){
  const dom = new JSDOM(fs.readFileSync(path.join(web,"knowledge.html"),"utf8"),{url:"http://localhost/knowledge",runScripts:"outside-only",pretendToBeVisual:true});
  const {window}=dom, context=dom.getInternalVMContext(), requests=[], errors=[], timers=new Map();let nextTimer=1000;
  const server=serverState || {entries:{"article-a":initialEntry ? clone(initialEntry) : entry(),"article-b":entry("article-b")},published:{"article-a":initialEntry ? clone(initialEntry) : entry(),"article-b":entry("article-b")},revisions:{"article-a":0,"article-b":0}};
  if(cache !== null)window.sessionStorage.setItem("pathway-knowledge-edit-session-v1",cache);
  if(storageMode === "unavailable")Object.defineProperty(window,"sessionStorage",{get(){throw Error("Storage disabled");}});
  if(storageMode === "full"){const storage=window.sessionStorage;Object.defineProperty(window,"sessionStorage",{value:{getItem:key=>storage.getItem(key),removeItem:key=>storage.removeItem(key),setItem(){throw Error("Quota exceeded");}}});}
  window.matchMedia=(query)=>({matches:mobile && query.includes("max-width: 760px"),addEventListener(){},removeEventListener(){}});window.scrollTo=()=>{};window.HTMLElement.prototype.scrollIntoView=()=>{};
  const realTimeout=window.setTimeout.bind(window),realClear=window.clearTimeout.bind(window);
  window.setTimeout=(callback,delay,...args)=>{if(delay===1000){const id=++nextTimer;timers.set(id,callback);return id;}return realTimeout(callback,delay,...args);};
  window.clearTimeout=(id)=>{if(!timers.delete(id))realClear(id);};
  window.HTMLDialogElement.prototype.showModal=function(){this.open=true;};window.HTMLDialogElement.prototype.close=function(value){if(value!==undefined)this.returnValue=value;this.open=false;this.dispatchEvent(new window.Event("close"));};
  window.addEventListener("error",(event)=>errors.push(event.error || event.message));
  function detail(id){return{entry:clone(server.entries[id]),sources:clone(server.sources?.[id] || (server.published[id] === null ? [] : [source])),kind:server.entries[id].knowledgeId ? "link" : "explanation",revision:server.revisions[id],dirty:server.revisions[id]>0,base:clone(server.published[id]),published_entry:clone(server.published[id]),published_sources:clone(server.publishedSources?.[id] || (server.published[id] === null ? [] : [source])),published_version:"1.0",published_revision:server.publishedTokens?.[id] || `published-${id}`,base_published_revision:server.baseTokens?.[id] || `published-${id}`,status:"active"};}
  window.fetch=async(url,options={})=>{
    const request={url:String(url),method:options.method || "GET",body:typeof options.body === "string" ? JSON.parse(options.body) : options.body};requests.push(request);let payload;
    if(request.method!=="GET"){
      if(write) payload=await write(request,server,detail);
      if(payload===undefined && request.method==="PUT"){const id=request.url.split("/").pop();server.entries[id]=clone(request.body.entry);server.sources ||= {};server.sources[id]=clone(request.body.sources);server.revisions[id]++;payload=detail(id);}
      if(payload===undefined && request.url.endsWith("/preview")) payload={issues:[],matches:[{patient_name:"Demo",track_id:"care",activity_id:"step",track:"Care",step:"Nurse review"}],added_matches:[],removed_matches:[],changes:[]};
      if(payload===undefined)throw new Error(`Unexpected write ${request.url}`);
    } else if(read)payload=await read(request,server,detail);
    if(request.method === "GET" && payload === undefined){if(request.url.endsWith("/concepts"))payload={concepts:[]};
    else if(request.url.endsWith("/sources"))payload={sources:[source]};
    else if(request.url.endsWith("/entries"))payload={entries:Object.keys(server.entries).map((id)=>({id,title:server.entries[id].title,kind:"explanation",audiences:["patient"],status:server.revisions[id] ? "draft changes" : "active",dirty:server.revisions[id]>0}))};
    else payload=detail(decodeURIComponent(request.url.split("/").pop()));}
    if(payload?.__response)return{ok:payload.__response.status>=200 && payload.__response.status<300,status:payload.__response.status,json:async()=>{if(payload.__response.invalidJSON)throw Error("Invalid JSON");return clone(payload.__response.data);}};
    if(request.method !== "GET" && request.body?.operation_id && payload?.entry && !payload.save_receipt)payload={...payload,save_receipt:{operation_id:request.body.operation_id,replayed:false}};
    return{ok:true,status:200,json:async()=>clone(payload)};
  };
  ["ui/format.js","patient-ui.js","knowledge-admin.js"].forEach((file)=>vm.runInContext(fs.readFileSync(path.join(web,file),"utf8"),context,{filename:file}));
  const $=(selector)=>window.document.querySelector(selector);
  const input=(selector,value)=>{const field=$(selector);field.value=value;field.dispatchEvent(new window.Event("input",{bubbles:true}));return field;};
  return{window,server,requests,errors,$,input,ready:()=>until(() => $("#editor-title").textContent === "Title article-a" && $("#knowledge-form").getAttribute("aria-busy")==="false"),autoSave:async()=>{const callbacks=[...timers.values()];timers.clear();await Promise.all(callbacks.map((callback)=>callback()));},close:()=>window.close(),cache:()=>window.sessionStorage.getItem("pathway-knowledge-edit-session-v1")};
}

test("automatic save keeps focus, selection and edits made while saving",async()=>{
  const pending=deferred();let first=true;
  const r=runtime({write:async(request,server,detail)=>{if(request.method==="PUT" && first){first=false;await pending.promise;server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;return detail("article-a");}}});
  try{await r.ready();const field=r.input('[name="body"]',"First edit");field.focus();field.setSelectionRange(3,3);const saving=r.autoSave();await until(()=>r.requests.some((request)=>request.method==="PUT"));r.input('[name="body"]',"Newer edit while waiting");field.setSelectionRange(5,5);pending.resolve();await saving;
    assert.equal(r.$('[name="body"]'),field);assert.equal(r.window.document.activeElement,field);assert.equal(field.selectionStart,5);assert.equal(field.value,"Newer edit while waiting");assert.match(r.$("#save-state").textContent,/newer changes/i);
    await r.autoSave();assert.equal(r.server.entries["article-a"].body,"Newer edit while waiting");assert.equal(r.$("#save-entry").disabled,true);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("switching articles waits for the saving session without copying its content",async()=>{
  const pending=deferred();const r=runtime({write:async(request,server,detail)=>{if(request.method==="PUT"){await pending.promise;server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;return detail("article-a");}}});
  try{await r.ready();r.input('[name="body"]',"Saved only to article A");const saving=r.autoSave();await until(()=>r.requests.some((request)=>request.method==="PUT"));r.$('[data-entry-id="article-b"]').click();pending.resolve();await saving;await until(()=>r.$("#editor-title").textContent === "Title article-b");
    assert.equal(r.$('[name="body"]').value,"General short explanation.");assert.equal(r.server.entries["article-a"].body,"Saved only to article A");assert.equal(r.server.entries["article-b"].body,"General short explanation.");assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("media summary, transcript and audiences stay separate in real patient preview and saving",async()=>{
  const r=runtime();try{await r.ready();r.$('[data-section="content"]').click();const video='[data-block-id="article-a-video"]';
    assert.equal(r.$(`${video} [data-field="summary"]`).value,"Short video explanation.");assert.equal(r.$(`${video} [data-field="transcript"]`).value,"Full spoken transcript.");
    r.input(`${video} [data-field="summary"]`,"Updated short summary.");r.$("#preview-toggle").click();r.$("#preview-audience").value="caregiver";r.$("#preview-audience").dispatchEvent(new r.window.Event("change"));
    assert.match(r.$("#preview-knowledge").textContent,/Updated short summary/);assert.match(r.$("#preview-knowledge").textContent,/Full spoken transcript/);assert.doesNotMatch(r.$("#preview-knowledge").textContent,/For the patient/);
    r.$('[data-viewport="mobile"]').click();assert.equal(r.$("#patient-preview").classList.contains("preview-mobile"),true);assert.match(r.$("#preview-size-note").textContent,/actual 390 px/);
    r.$(`${video} [data-audience="caregiver"]`).click();assert.match(r.$("#preview-knowledge").textContent,/No content is available for this audience/);await r.autoSave();
    const block=r.server.entries["article-a"].contentBlocks.find((item)=>item.type==="video");assert.equal(block.summary,"Updated short summary.");assert.equal(block.transcript,"Full spoken transcript.");assert.deepEqual(block.audiences,[]);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("publishing locks editing until confirmation and cancel restores all controls",async()=>{
  const r=runtime();try{await r.ready();r.input('[name="body"]',"Reviewed draft explanation.");await r.autoSave();r.$("#publish-entry").click();await until(()=>r.$("#knowledge-decision").open);
    assert.match(r.$("#decision-copy").textContent,/1 currently published care steps/);assert.equal(r.$('[name="body"]').disabled,true);assert.equal(r.$("#save-entry").disabled,true);
    [...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent==="Keep as draft").click();await until(()=>!r.$('[name="body"]').disabled);
    assert.equal(r.$('[data-entry-id="article-b"]').disabled,false);assert.equal(r.$("#publish-entry").disabled,false);assert.equal(r.requests.filter((request)=>request.url.endsWith("/publish")).length,0);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("upload completion follows the stable block after moving it",async()=>{
  const pending=deferred();const r=runtime({write:async(request)=>{if(request.url.endsWith("/media"))return await pending.promise;}});
  try{await r.ready();r.$('[data-section="content"]').click();r.$("#block-type").value="image";r.$("#add-block").click();const image=r.$("#content-blocks details:last-child"),id=image.dataset.blockId,file=image.querySelector('[type="file"]');Object.defineProperty(file,"files",{value:[new r.window.File(["image"],"diagram.png",{type:"image/png"})]});file.dispatchEvent(new r.window.Event("change"));await until(()=>r.requests.some((request)=>request.url.endsWith("/media")));image.querySelector('[data-action="up"]').click();pending.resolve({url:"/knowledge-media/diagram.png",media_type:"image/png"});await until(()=>r.$(`[data-block-id="${id}"] [data-field="url"]`).value==="/knowledge-media/diagram.png");await r.autoSave();
    const blocks=r.server.entries["article-a"].contentBlocks;assert.equal(blocks.find((block)=>block.blockId===id).url,"/knowledge-media/diagram.png");assert.equal(blocks.find((block)=>block.type==="video").url,"https://www.youtube.com/watch?v=abcdefghijk");assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("a failed save keeps input and retries with the same revision and publication token",async()=>{
  let fail=true;const r=runtime({write:async(request)=>{if(request.method==="PUT" && fail){fail=false;throw new Error("Simulated network interruption");}}});
  try{await r.ready();const field=r.input('[name="body"]',"Keep this explanation after failure.");field.focus();await r.autoSave();assert.match(r.$("#form-error").textContent,/changes are preserved/);assert.equal(field.value,"Keep this explanation after failure.");assert.equal(r.$("#save-entry").disabled,false);
    r.$("#save-entry").click();await until(()=>r.$("#save-entry").disabled && r.$("#save-state").textContent.includes("saved"));const writes=r.requests.filter((request)=>request.method==="PUT");assert.equal(writes.length,2);assert.equal(writes[0].body.base_revision,writes[1].body.base_revision);assert.equal(writes[0].body.base_published_revision,"published-article-a");assert.equal(writes[1].body.entry.body,field.value);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("publication uses the confirmed revision, restores enabled controls and shows current published copy",async()=>{
  const r=runtime({write:async(request,server,detail)=>{if(request.url.endsWith("/publish")){assert.equal(request.body.base_revision,server.revisions["article-a"]);assert.equal(request.body.base_published_revision,"published-article-a");server.published["article-a"]=clone(server.entries["article-a"]);server.revisions["article-a"]=0;return{snapshot_id:"publication-2"};}}});
  try{await r.ready();r.input('[name="body"]',"The confirmed new explanation.");await r.autoSave();r.$("#publish-entry").click();await until(()=>r.$("#knowledge-decision").open);[...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent==="Publish for patients").click();await until(()=>r.$("#publication-badge").textContent==="Published" && !r.$('[name="body"]').disabled);
    assert.equal(r.$("#publish-entry").disabled,true);assert.equal(r.$("#save-entry").disabled,true);assert.equal(r.$('[data-entry-id="article-b"]').disabled,false);assert.equal(r.$("#retire-entry").disabled,false);r.$("#preview-toggle").click();r.$("#preview-content-version").value="published";r.$("#preview-content-version").dispatchEvent(new r.window.Event("change"));assert.match(r.$("#preview-version").textContent,/Published version/);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("late placement preview cannot overwrite another selected article",async()=>{
  const pending=deferred();const r=runtime({write:async(request)=>{if(request.url.endsWith("/preview"))return pending.promise;}});
  try{await r.ready();r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));r.$('[data-entry-id="article-b"]').click();await until(()=>r.$("#editor-title").textContent === "Title article-b");pending.resolve({issues:[],matches:[{patient_name:"Wrong late patient",step:"Old step"}],changes:[]});await new Promise((resolve)=>setImmediate(resolve));assert.doesNotMatch(r.$("#matching-results").textContent,/Wrong late patient/);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("a newly created draft keeps its assigned ID when typing continues during the first save",async()=>{
  const pending=deferred();const r=runtime({write:async(request,server,detail)=>{if(request.method==="POST" && request.url.endsWith("/entries")){await pending.promise;server.entries["new-article"]={...clone(request.body.entry),explanationId:"new-article"};server.published["new-article"]=null;server.revisions["new-article"]=1;return{...detail("new-article"),published_entry:null,status:"draft"};}if(request.method==="PUT" && request.url.endsWith("new-article")){assert.equal(request.body.entry.explanationId,"new-article");server.entries["new-article"]=clone(request.body.entry);server.revisions["new-article"]++;return{...detail("new-article"),published_entry:null,status:"draft"};}}});
  try{await r.ready();r.$("#new-entry").click();await until(()=>r.$("#editor-title").textContent==="New article");r.input('[name="title"]',"New article title");const saving=r.autoSave();await until(()=>r.requests.some((request)=>request.method==="POST" && request.url.endsWith("/entries")));r.input('[name="body"]',"Typed while first save was running.");pending.resolve();await saving;await r.autoSave();assert.equal(r.server.entries["new-article"].body,"Typed while first save was running.");assert.equal(r.server.entries["new-article"].explanationId,"new-article");assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("source-link preview reuses the patient component and does not invent article text",async()=>{
  const r=runtime();try{await r.ready();r.$("#new-link-entry").click();await until(()=>r.$("#editor-title").textContent==="New source link");r.input('[name="title"]',"Original publisher information");r.$('[data-section="sources"]').click();r.$("#source-library-select").value="source-1";r.$("#link-source").click();r.$("#preview-toggle").click();
    const link=r.$("#preview-knowledge .knowledge-link");assert.ok(link);assert.equal(link.href,"https://example.org/information");assert.match(link.textContent,/Original publisher information/);assert.match(link.textContent,/English · Opens in a new tab/);assert.equal(r.$('[name="body"]').closest("label").hidden,true);assert.equal(r.$('[aria-labelledby="audience-heading"]').hidden,true);assert.equal(r.$("#preview-audience").disabled,true);assert.equal(r.$("#preview-knowledge .patient-knowledge"),null);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});


test("an untouched published nose-sample article previews exact content without default-field changes",async()=>{
  const catalog=JSON.parse(fs.readFileSync(path.join(__dirname,"..","data","knowledge","patient-explanations-v1.json"),"utf8"));
  const original={...catalog.entries.find((item)=>item.explanationId === "explanation-nose-sample"),explanationId:"article-a",title:"Title article-a"};
  assert.equal(Object.hasOwn(original,"language"),false);assert.equal(Object.hasOwn(original,"displayLanguage"),false);assert.equal(Object.hasOwn(original.matching,"statuses"),false);
  const r=runtime({initialEntry:original});
  try{await r.ready();r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));
    const untouched=r.requests.find((request)=>request.url.endsWith("/preview")).body.entry;assert.deepEqual(untouched,original);assert.equal(r.$("#publish-entry").disabled,true);
    r.$('[data-section="overview"]').click();r.input('[name="title"]',"A genuinely edited nose-sample title");r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.filter((request)=>request.url.endsWith("/preview")).length===2);
    const changed=r.requests.filter((request)=>request.url.endsWith("/preview"))[1].body.entry;assert.deepEqual(changed,{...original,title:"A genuinely edited nose-sample title"});assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

test("unedited optional defaults, hidden rule values and nonsequential block order are preserved",async()=>{
  const original=entry();delete original.language;delete original.displayLanguage;delete original.audiences;delete original.matching.placement;delete original.matching.priority;
  original.matching.statuses=["confirmed"];original.matching.activityTypes=["encounter","care"];original.contentBlocks[0].displayOrder=10;original.contentBlocks[1].displayOrder=20;
  const r=runtime({initialEntry:original});try{await r.ready();r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));assert.deepEqual(r.requests.find((request)=>request.url.endsWith("/preview")).body.entry,original);
    const active=r.$('[name="statuses"][value="active"]');active.click();r.$("#run-match-preview").click();await until(()=>r.requests.filter((request)=>request.url.endsWith("/preview")).length===2);const changed=r.requests.filter((request)=>request.url.endsWith("/preview"))[1].body.entry;assert.deepEqual(changed.matching.statuses,["confirmed","active"]);assert.deepEqual(changed.matching.activityTypes,["encounter","care"]);assert.equal(changed.contentBlocks[0].displayOrder,10);assert.deepEqual(r.errors,[]);
  }finally{r.close();}
});

function http(status,data,{invalidJSON=false}={}){return{__response:{status,data,invalidJSON}};}
function dialogAction(r,label){const action=[...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent === label);assert.ok(action,`Missing dialog action: ${label}`);action.click();return action;}
function saveRequests(r){return r.requests.filter((request)=>request.method === "PUT" || (request.method === "POST" && /\/entries(?:\/[^/]+\/resolve-conflict)?$/.test(request.url)));}
function draftConflict(server,id="article-a"){return http(409,{detail:{code:"draft_revision_conflict",message:"Another editor saved a newer draft.",current_revision:server.revisions[id]}});}
function applyResolved(request,server,detail){const id=decodeURIComponent(request.url.split("/").at(-2));assert.equal(request.body.expected_draft_revision,server.revisions[id]);assert.equal(request.body.expected_published_revision,server.publishedTokens?.[id] || `published-${id}`);server.entries[id]=clone(request.body.entry);server.sources ||= {};server.sources[id]=clone(request.body.sources);server.revisions[id]++;server.baseTokens ||= {};server.baseTokens[id]=server.publishedTokens?.[id] || `published-${id}`;return detail(id);}

test("丢回应后重试原操作，较新的正文和未完成JSON不进入旧请求也不会被清掉",async(t)=>{
  let receipt=null,firstRequest=null;
  const r=runtime({write:async(request,server,detail)=>{
    if(request.method !== "PUT")return;
    if(!receipt){firstRequest=clone(request);server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;receipt={...detail("article-a"),save_receipt:{operation_id:request.body.operation_id,replayed:true}};throw Error("Reply lost after saving");}
    if(request.body.operation_id === firstRequest.body.operation_id){assert.deepEqual(request.body,firstRequest.body);return clone(receipt);}
  }});t.after(r.close);
  await r.ready();r.input('[name="body"]',"Version A already saved on the server.");await r.autoSave();
  assert.equal(r.$("#save-entry").textContent,"Retry save");
  r.input('[name="body"]',"Version B is still being edited.");r.input("#advanced-json",'{"unfinished":');
  r.$("#save-entry").click();await until(()=>/newer changes/.test(r.$("#save-state").textContent));
  assert.equal(r.$('[name="body"]').value,"Version B is still being edited.");assert.equal(r.$("#advanced-json").value,'{"unfinished":');
  assert.equal(r.$("#save-entry").disabled,false);assert.equal(saveRequests(r).length,2);assert.deepEqual(saveRequests(r)[0].body,saveRequests(r)[1].body);
  const cached=JSON.parse(r.cache());assert.equal(cached.inputs.advanced,'{"unfinished":');assert.ok(cached.inputs.fields.some((field)=>field.name === "body" && field.value === "Version B is still being edited."));
  assert.equal(r.server.entries["article-a"].body,"Version A already saved on the server.");assert.deepEqual(r.errors,[]);
});

test("保存A在途时输入无效JSON的B，A成功后B仍可从刷新恢复",async(t)=>{
  const pending=deferred();const original=entry();original.contentBlocks[0].editorNote={keep:"yes"};
  const r=runtime({initialEntry:original,write:async(request,server,detail)=>{if(request.method === "PUT"){await pending.promise;server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;return detail("article-a");}}});t.after(r.close);
  await r.ready();r.input('[name="body"]',"Submitted A.");const saving=r.autoSave();await until(()=>saveRequests(r).length===1);
  r.$('[data-section="content"]').click();r.input('[data-block-id="article-a-text"] [data-unknown-json]','{"half":');r.input("#advanced-json",'{"rules":');
  pending.resolve();await saving;
  assert.equal(r.$('[data-block-id="article-a-text"] [data-unknown-json]').value,'{"half":');assert.equal(r.$("#save-entry").disabled,false);
  const restored=runtime({serverState:r.server,cache:r.cache()});t.after(restored.close);await until(()=>!restored.$("#editor-recovery").hidden);
  assert.equal(restored.$("#knowledge-form").hidden,true,"恢复前不能先用服务器内容覆盖编辑会话");restored.$("#restore-edits").click();await until(()=>!restored.$("#knowledge-form").hidden);
  assert.equal(restored.$("#advanced-json").value,'{"rules":');assert.equal(restored.$('[data-block-id="article-a-text"] [data-unknown-json]').value,'{"half":');assert.deepEqual(restored.errors,[]);
});

test("新文章已保存但丢回应，刷新恢复后仍重试同一操作而不创建副本",async(t)=>{
  let receipt=null,created=0;
  const write=async(request,server,detail)=>{if(request.method === "POST" && request.url.endsWith("/entries")){
    if(receipt){assert.equal(request.body.operation_id,receipt.save_receipt.operation_id);return clone(receipt);}
    created++;server.entries["new-article"]={...clone(request.body.entry),explanationId:"new-article"};server.published["new-article"]=null;server.revisions["new-article"]=1;
    receipt={...detail("new-article"),save_receipt:{operation_id:request.body.operation_id,replayed:true}};throw Error("Created but response lost");
  }};
  const r=runtime({write});t.after(r.close);await r.ready();r.$("#new-entry").click();await until(()=>r.$("#editor-title").textContent === "New article");r.input('[name="title"]',"Recover my new article");r.input('[name="body"]',"The unsaved browser copy is retained.");await r.autoSave();
  const original=saveRequests(r)[0];const restored=runtime({write,serverState:r.server,cache:r.cache()});t.after(restored.close);
  await until(()=>!restored.$("#editor-recovery").hidden);assert.equal(restored.requests.some((request)=>request.url.endsWith("/article-a")),false);
  restored.$("#restore-edits").click();await until(()=>restored.$("#save-entry").textContent === "Retry save");restored.$("#save-entry").click();await until(()=>/Draft saved/.test(restored.$("#save-state").textContent));
  assert.equal(created,1);assert.deepEqual(saveRequests(restored)[0].body,original.body);assert.match(restored.$("#editor-meta").textContent,/new-article/);assert.equal(restored.$("#save-entry").disabled,true);assert.equal(restored.cache(),null);assert.deepEqual(restored.errors,[]);
});

test("空标题的新文章也保留输入，并在选择恢复前不自动打开服务器文章",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();r.$("#new-entry").click();await until(()=>r.$("#editor-title").textContent === "New article");r.input('[name="body"]',"Draft before I have chosen a title.");
  const restored=runtime({serverState:r.server,cache:r.cache()});t.after(restored.close);await until(()=>!restored.$("#editor-recovery").hidden);
  restored.$("#restore-edits").click();await until(()=>!restored.$("#knowledge-form").hidden);assert.equal(restored.$('[name="title"]').value,"");assert.equal(restored.$('[name="body"]').value,"Draft before I have chosen a title.");assert.equal(saveRequests(restored).length,0);assert.deepEqual(restored.errors,[]);
});

for(const storageMode of ["unavailable","full"]){
  test(`恢复缓存${storageMode === "full" ? "已满" : "不可用"}时保留页面输入并如实说明`,async(t)=>{
    const r=runtime({storageMode});t.after(r.close);await r.ready();r.input('[name="body"]',"Keep the page open until saving succeeds.");
    assert.equal(r.$("#storage-warning").hidden,false);assert.match(r.$("#storage-warning").textContent,/cannot keep a recovery copy|keep this tab open/i);assert.equal(r.$('[name="body"]').value,"Keep the page open until saving succeeds.");
    await r.autoSave();assert.equal(r.server.entries["article-a"].body,"Keep the page open until saving succeeds.");assert.deepEqual(r.errors,[]);
  });
}

test("损坏的恢复副本不覆盖资料，明确丢弃后才能打开文章",async(t)=>{
  const r=runtime({cache:'{"broken"'});t.after(r.close);await until(()=>!r.$("#editor-recovery").hidden);
  assert.equal(r.$("#restore-edits").disabled,true);assert.equal(r.$("#knowledge-form").hidden,true);r.$("#discard-saved-edits").click();await until(()=>r.$("#knowledge-decision").open);dialogAction(r,"Discard saved edits");await r.ready();assert.equal(r.cache(),null);assert.equal(saveRequests(r).length,0);assert.deepEqual(r.errors,[]);
});

test("409暂停自动保存，独立字段可比较后保留双方修改及未知字段，只保存草稿",async(t)=>{
  const r=runtime({write:async(request,server,detail)=>{if(request.url.endsWith("/resolve-conflict"))return applyResolved(request,server,detail);if(request.method === "PUT")return draftConflict(server);}});t.after(r.close);
  await r.ready();r.input('[name="body"]',"My clearer explanation.");r.server.entries["article-a"].title="Title from another editor";r.server.entries["article-a"].serverOnlyField={keep:"untouched"};r.server.revisions["article-a"]=1;await r.autoSave();
  assert.equal(r.$("#compare-latest").hidden,false);assert.equal(r.$("#save-entry").disabled,true);r.input('[name="body"]',"My final clearer explanation.");await r.autoSave();assert.equal(saveRequests(r).length,1);
  r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);assert.match(r.$("#decision-diff").textContent,/When opened|My edits|Latest saved draft/);
  const resolve=[...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent === "Resolve and save draft");assert.equal(resolve.disabled,false,"不同字段的独立改动可提出合并供确认");resolve.click();await until(()=>/Draft saved/.test(r.$("#save-state").textContent));
  assert.equal(r.server.entries["article-a"].title,"Title from another editor");assert.equal(r.server.entries["article-a"].body,"My final clearer explanation.");assert.deepEqual(r.server.entries["article-a"].serverOnlyField,{keep:"untouched"});assert.equal(r.$('[name="title"]').value,"Title from another editor");assert.equal(r.requests.some((request)=>request.url.endsWith("/publish")),false);assert.match(r.$("#matching-results").textContent,/Check display rules again/);assert.deepEqual(r.errors,[]);
});

test("同一字段冲突必须选择，取消不换保存基线且不会恢复自动保存",async(t)=>{
  const r=runtime({write:async(request,server)=>{if(request.method === "PUT")return draftConflict(server);}});t.after(r.close);
  await r.ready();r.input('[name="body"]',"My explanation.");r.server.entries["article-a"].body="Another editor’s explanation.";r.server.revisions["article-a"]=1;await r.autoSave();
  const before=JSON.parse(r.cache()).baseline;r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);
  const resolve=[...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent === "Resolve and save draft");assert.equal(resolve.disabled,true);
  r.$('[data-conflict-group="summary"] input[value="mine"]').click();assert.equal(resolve.disabled,false);dialogAction(r,"Keep editing");await until(()=>!r.$('[name="body"]').disabled);
  assert.equal(r.$('[name="body"]').value,"My explanation.");assert.deepEqual(JSON.parse(r.cache()).baseline,before);r.input('[name="body"]',"Still editing my explanation.");await r.autoSave();assert.equal(saveRequests(r).length,1);assert.equal(r.$("#compare-latest").hidden,false);assert.deepEqual(r.errors,[]);
});

test("正式版已变时显示真实正式内容，差异字段必须明确选用后才能解决",async(t)=>{
  const r=runtime({write:async(request,server,detail)=>{if(request.url.endsWith("/resolve-conflict"))return applyResolved(request,server,detail);if(request.method === "PUT")return http(409,{detail:{code:"published_revision_conflict",message:"The published article changed.",current_published_revision:"published-v2"}});}});t.after(r.close);
  await r.ready();r.input('[name="body"]',"My local explanation.");r.server.entries["article-a"].body="The newer saved draft.";r.server.published["article-a"].body="The current published explanation.";r.server.revisions["article-a"]=1;r.server.publishedTokens={"article-a":"published-v2"};await r.autoSave();
  r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);assert.match(r.$("#decision-diff").textContent,/Current published version/);assert.match(r.$("#decision-diff").textContent,/The current published explanation/);
  const resolve=[...r.window.document.querySelectorAll("#decision-actions button")].find((button)=>button.textContent === "Resolve and save draft");assert.equal(resolve.disabled,true);r.$('[data-conflict-group="summary"] input[value="published"]').click();assert.equal(resolve.disabled,false);resolve.click();await until(()=>/Draft saved/.test(r.$("#save-state").textContent));
  assert.equal(r.server.entries["article-a"].body,"The current published explanation.");assert.equal(r.server.baseTokens["article-a"],"published-v2");assert.equal(r.requests.some((request)=>request.url.endsWith("/publish")),false);assert.deepEqual(r.errors,[]);
});

test("来源、引用、受众和内容块成组比较，不自动拼成从未存在过的组合",async(t)=>{
  const r=runtime({write:async(request,server,detail)=>{if(request.url.endsWith("/resolve-conflict"))return applyResolved(request,server,detail);if(request.method === "PUT")return draftConflict(server);}});t.after(r.close);await r.ready();r.$('[data-section="content"]').click();r.input('[data-block-id="article-a-text"] [data-field="text"]',"My block linked to the original source.");
  r.server.entries["article-a"].sourceIds=["new-source"];r.server.entries["article-a"].evidence=[{sourceId:"new-source",quote:"New quote"}];r.server.entries["article-a"].audiences=["patient"];r.server.sources={"article-a":[{sourceId:"new-source",title:"New linked source",url:"https://example.org/new"}]};r.server.revisions["article-a"]=1;await r.autoSave();
  r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);assert.equal(r.window.document.querySelectorAll('[data-conflict-group="content"]').length,1);r.$('[data-conflict-group="content"] input[value="mine"]').click();dialogAction(r,"Resolve and save draft");await until(()=>/Draft saved/.test(r.$("#save-state").textContent));
  assert.deepEqual(r.server.entries["article-a"].sourceIds,["source-1"]);assert.equal(r.server.entries["article-a"].evidence[0].sourceId,"source-1");assert.deepEqual(r.server.entries["article-a"].audiences,["patient","caregiver"]);assert.equal(r.server.sources["article-a"][0].sourceId,"source-1");assert.equal(r.server.entries["article-a"].contentBlocks[0].text,"My block linked to the original source.");assert.deepEqual(r.errors,[]);
});

test("比较后再次发生冲突仍保留本地选择，不能用新版本号强行覆盖",async(t)=>{
  let resolveAttempts=0;
  const r=runtime({write:async(request,server)=>{if(request.url.endsWith("/resolve-conflict")){resolveAttempts++;server.entries["article-a"].body="A newer change during comparison.";server.revisions["article-a"]++;return draftConflict(server);}if(request.method === "PUT")return draftConflict(server);}});t.after(r.close);await r.ready();r.input('[name="body"]',"My deliberate choice.");r.server.entries["article-a"].body="Another editor’s choice.";r.server.revisions["article-a"]=1;await r.autoSave();
  r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);r.$('[data-conflict-group="summary"] input[value="mine"]').click();dialogAction(r,"Resolve and save draft");await until(()=>!r.$("#compare-latest").hidden && !r.$("#compare-latest").disabled);
  assert.equal(resolveAttempts,1);assert.equal(r.$('[name="body"]').value,"My deliberate choice.");assert.equal(r.server.entries["article-a"].body,"A newer change during comparison.");r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);assert.equal(r.$('[data-conflict-group="summary"] input[value="mine"]').checked,true);assert.match(r.$("#decision-diff").textContent,/A newer change during comparison/);dialogAction(r,"Keep editing");assert.deepEqual(r.errors,[]);
});

for(const responseKind of ["empty","missing-version","invalid-json"]){
  test(`200回应${responseKind}不能冒称保存成功，保留原操作重试`,async(t)=>{
    let attempts=0;const r=runtime({write:async(request,server,detail)=>{if(request.method === "PUT" && attempts++ === 0)return responseKind === "empty" ? http(200,{}) : responseKind === "invalid-json" ? http(200,null,{invalidJSON:true}) : http(200,{entry:request.body.entry,sources:[source]});}});t.after(r.close);await r.ready();r.input('[name="body"]',"Keep the pending save.");await r.autoSave();assert.equal(r.$("#save-entry").textContent,"Retry save");assert.match(r.$("#save-state").textContent,/not confirmed/i);assert.ok(JSON.parse(r.cache()).pendingOperation);
    r.$("#save-entry").click();await until(()=>/Draft saved/.test(r.$("#save-state").textContent));assert.deepEqual(saveRequests(r)[0].body,saveRequests(r)[1].body);assert.equal(r.$('[name="body"]').value,"Keep the pending save.");assert.deepEqual(r.errors,[]);
  });
}

test("旧保存收据晚于另一位编辑者的新修改到达时，保留我方内容并进入比较",async(t)=>{
  let receipt;
  const r=runtime({write:async(request,server,detail)=>{if(request.method !== "PUT")return;if(receipt)return clone(receipt);server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;receipt={...detail("article-a"),save_receipt:{operation_id:request.body.operation_id,replayed:true}};throw Error("Reply lost");}});t.after(r.close);
  await r.ready();r.input('[name="body"]',"My earlier saved wording.");await r.autoSave();r.server.entries["article-a"].body="Another editor’s newer wording.";r.server.revisions["article-a"]=2;r.$("#save-entry").click();await until(()=>!r.$("#compare-latest").hidden);
  assert.equal(r.$('[name="body"]').value,"My earlier saved wording.");assert.equal(r.$("#save-entry").disabled,true);assert.match(r.$("#form-error").textContent,/succeeded earlier.*newer version/i);assert.equal(JSON.parse(r.cache()).baseline.revision,1);assert.equal(r.server.entries["article-a"].body,"Another editor’s newer wording.");assert.deepEqual(r.errors,[]);
});

test("新文章收据已取回但GET最新版本断网时，保留已知文章身份和原创建操作",async(t)=>{
  let receipt,failLatest=true;
  const r=runtime({write:async(request,server,detail)=>{if(request.method !== "POST" || !request.url.endsWith("/entries"))return;if(receipt)return clone(receipt);server.entries["new-article"]={...clone(request.body.entry),explanationId:"new-article"};server.published["new-article"]=null;server.revisions["new-article"]=1;receipt={...detail("new-article"),save_receipt:{operation_id:request.body.operation_id,replayed:true}};throw Error("Reply lost");},
    read:async(request)=>{if(request.url.endsWith("/new-article") && failLatest)throw Error("Latest version temporarily unavailable");}});t.after(r.close);
  await r.ready();r.$("#new-entry").click();await until(()=>r.$("#editor-title").textContent === "New article");r.input('[name="title"]',"Saved new article");await r.autoSave();r.$("#save-entry").click();await until(()=>r.$("#form-error").textContent.includes("Latest version temporarily unavailable"));
  const cached=JSON.parse(r.cache());assert.equal(cached.id,"new-article");assert.equal(cached.isNew,false);assert.equal(cached.pendingOperation.method,"POST");assert.equal(cached.pendingOperation.operationId,saveRequests(r)[0].body.operation_id);assert.match(r.$("#editor-meta").textContent,/new-article/);
  failLatest=false;r.$("#save-entry").click();await until(()=>/Draft saved/.test(r.$("#save-state").textContent));assert.equal(Object.keys(r.server.entries).filter((id)=>id === "new-article").length,1);assert.equal(new Set(saveRequests(r).map((request)=>request.body.operation_id)).size,1);assert.equal(r.$("#save-entry").disabled,true);assert.deepEqual(r.errors,[]);
});

test("新建丢回应后草稿被他人删除，重放收据只能进入显式比较重建，不能再次创建新ID",async(t)=>{
  let receipt,removed=false,createCount=0;
  const r=runtime({write:async(request,server,detail)=>{
    if(request.method === "POST" && request.url.endsWith("/entries")){
      if(receipt)return clone(receipt);createCount++;server.entries["new-article"]={...clone(request.body.entry),explanationId:"new-article"};server.published["new-article"]=null;server.revisions["new-article"]=1;
      receipt={...detail("new-article"),save_receipt:{operation_id:request.body.operation_id,replayed:true}};throw Error("Reply lost");
    }
    if(request.url.endsWith("/resolve-conflict")){assert.equal(request.body.expected_draft_revision,2);assert.equal(request.body.expected_published_revision,null);assert.equal(request.body.entry.explanationId,"new-article");server.entries["new-article"]=clone(request.body.entry);server.revisions["new-article"]=3;removed=false;return detail("new-article");}
  },read:async(request)=>{if(request.url.endsWith("/new-article") && removed)return http(404,{detail:{code:"draft_revision_conflict",draft_missing:true,current_revision:2,current_published_revision:null,message:"The unpublished draft was removed."}});}});t.after(r.close);
  await r.ready();r.$("#new-entry").click();await until(()=>r.$("#editor-title").textContent === "New article");r.input('[name="title"]',"My new article to keep");r.input('[name="body"]',"Keep my recoverable text.");await r.autoSave();delete r.server.entries["new-article"];r.server.revisions["new-article"]=2;removed=true;
  r.$("#save-entry").click();await until(()=>!r.$("#compare-latest").hidden);assert.equal(JSON.parse(r.cache()).id,"new-article");assert.equal(JSON.parse(r.cache()).pendingOperation,null);assert.equal(createCount,1);
  r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);assert.match(r.$("#decision-diff").textContent,/draft was removed|draft was removed|draft was removed/i);assert.match(r.$("#decision-diff").textContent,/recreate an unpublished draft/i);
  for(const input of r.window.document.querySelectorAll('[data-conflict-group] input[value="mine"]'))input.click();dialogAction(r,"Resolve and save draft");await until(()=>/Draft saved/.test(r.$("#save-state").textContent));assert.equal(createCount,1);assert.equal(r.server.entries["new-article"].body,"Keep my recoverable text.");assert.equal(r.requests.some((request)=>request.url.endsWith("/publish")),false);assert.deepEqual(r.errors,[]);
});

test("损坏缓存中的空内容块在恢复前被拒绝，不抛异常也不隐藏恢复提示",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();r.input('[name="body"]',"Do not lose this edit.");const saved=JSON.parse(r.cache());saved.inputs.blocks=[null];
  const broken=runtime({cache:JSON.stringify(saved),serverState:r.server});t.after(broken.close);await until(()=>!broken.$("#editor-recovery").hidden);assert.equal(broken.$("#restore-edits").disabled,true);assert.equal(broken.$("#knowledge-form").hidden,true);assert.ok(broken.cache());assert.equal(saveRequests(broken).length,0);assert.deepEqual(broken.errors,[]);
});

test("损坏缓存把待发正文换成另一版本时拒绝恢复，不向服务器发送错误内容",async(t)=>{
  const r=runtime({write:async(request)=>{if(request.method === "PUT")throw Error("Offline");}});t.after(r.close);await r.ready();r.input('[name="body"]',"My version A.");await r.autoSave();const saved=JSON.parse(r.cache()),payload=JSON.parse(saved.pendingOperation.body);payload.entry.body="Wrong version C.";saved.pendingOperation.body=JSON.stringify(payload);
  const broken=runtime({cache:JSON.stringify(saved),serverState:r.server});t.after(broken.close);await until(()=>!broken.$("#editor-recovery").hidden);assert.equal(broken.$("#restore-edits").disabled,true);assert.equal(saveRequests(broken).length,0);assert.ok(broken.cache());assert.deepEqual(broken.errors,[]);
});

test("合法操作编号却带回另一份正文的收据也不能清稿或宣称保存成功",async(t)=>{
  const r=runtime({write:async(request,server,detail)=>{if(request.method === "PUT")return{...detail("article-a"),revision:1,entry:{...clone(request.body.entry),body:"A different returned body."},save_receipt:{operation_id:request.body.operation_id,replayed:false}};}});t.after(r.close);await r.ready();r.input('[name="body"]',"The actual submitted body.");await r.autoSave();assert.match(r.$("#form-error").textContent,/does not match this request/i);assert.equal(r.$("#save-entry").textContent,"Retry save");assert.equal(r.$('[name="body"]').value,"The actual submitted body.");assert.ok(JSON.parse(r.cache()).pendingOperation);assert.deepEqual(r.errors,[]);
});

test("比较来源时能看到摘录、访问日期和未知字段的完整差异，而非相同的短来源名",async(t)=>{
  let firstRead=true;const localSource={...source,sourceId:"draft-source",retrievedAt:"2026-11-01",evidenceExcerpts:["ORIGINAL SOURCE EVIDENCE"],customSourceNote:"Original preserved source note"};
  const r=runtime({read:async(request,server,detail)=>{if(request.url.endsWith("/article-a") && firstRead){firstRead=false;server.entries["article-a"].sourceIds=["draft-source"];server.entries["article-a"].evidence[0].sourceId="draft-source";server.sources={"article-a":[clone(localSource)]};return detail("article-a");}},write:async(request,server)=>{if(request.method === "PUT")return draftConflict(server);}});t.after(r.close);
  await r.ready();r.$('[data-section="sources"]').click();r.input('[data-source-id="draft-source"] [data-source="evidenceExcerpts"]',"MY NEW SOURCE EVIDENCE");r.server.sources["article-a"][0].evidenceExcerpts=["SERVER NEW SOURCE EVIDENCE"];r.server.sources["article-a"][0].retrievedAt="2026-11-19";r.server.sources["article-a"][0].customSourceNote="SERVER PRESERVED SOURCE NOTE";r.server.revisions["article-a"]=1;await r.autoSave();r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);
  const group=r.$('[data-conflict-group="content"]');assert.ok(group);assert.match(group.textContent,/MY NEW SOURCE EVIDENCE/);assert.match(group.textContent,/SERVER NEW SOURCE EVIDENCE/);assert.match(group.textContent,/2026-11-01/);assert.match(group.textContent,/2026-11-19/);assert.match(group.textContent,/SERVER PRESERVED SOURCE NOTE/);assert.match(group.textContent,/Content block ID/);dialogAction(r,"Keep editing");assert.deepEqual(r.errors,[]);
});

for(const malformed of ["blocks","evidence","published"]){
  test(`GET最新内容的${malformed}损坏时不安装到编辑器，也不污染可恢复的本地稿`,async(t)=>{
    const r=runtime({write:async(request,server)=>{if(request.method === "PUT")return draftConflict(server);}});t.after(r.close);await r.ready();r.input('[name="body"]',"A valid local explanation to keep.");
    if(malformed === "blocks")r.server.entries["article-a"].contentBlocks=[null];
    else if(malformed === "evidence")r.server.entries["article-a"].evidence=[null];
    else r.server.published["article-a"].contentBlocks=[null];
    r.server.revisions["article-a"]=1;await r.autoSave();const before=JSON.parse(r.cache()).inputs;
    r.$("#compare-latest").click();await until(()=>r.$("#form-error").textContent.includes("comparison did not complete"));assert.equal(r.$("#knowledge-decision").open,false);
    assert.equal(r.$('[name="body"]').value,"A valid local explanation to keep.");assert.deepEqual(JSON.parse(r.cache()).inputs,before);assert.equal(r.requests.some((request)=>request.url.endsWith("/resolve-conflict")),false);
    const restored=runtime({serverState:r.server,cache:r.cache()});t.after(restored.close);await until(()=>!restored.$("#editor-recovery").hidden);assert.equal(restored.$("#restore-edits").disabled,false);assert.deepEqual(r.errors,[]);
  });
}

test("手机刷新有恢复副本时直接显示恢复区域，丢弃后回到资料目录",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();r.input('[name="body"]',"Saved browser recovery for mobile.");
  const restored=runtime({serverState:r.server,cache:r.cache(),mobile:true});t.after(restored.close);await until(()=>!restored.$("#editor-recovery").hidden);assert.equal(restored.window.document.body.classList.contains("editor-focused"),true);
  restored.$("#discard-saved-edits").click();await until(()=>restored.$("#knowledge-decision").open);dialogAction(restored,"Discard saved edits");await until(()=>restored.$("#editor-recovery").hidden);assert.equal(restored.window.document.body.classList.contains("editor-focused"),false);assert.equal(restored.cache(),null);assert.equal(restored.window.document.activeElement,restored.$("#entry-search"));assert.deepEqual(restored.errors,[]);
});

test("手机的损坏恢复副本也能看到丢弃入口",async(t)=>{
  const r=runtime({cache:'{"broken"',mobile:true});t.after(r.close);await until(()=>!r.$("#editor-recovery").hidden && r.$("#entry-list").getAttribute("aria-busy") === "false");assert.equal(r.window.document.body.classList.contains("editor-focused"),true);assert.equal(r.$("#restore-edits").disabled,true);assert.equal(r.$("#discard-saved-edits").disabled,false);assert.deepEqual(r.errors,[]);
});

test("外观是同编辑区阅读视图，立即聚焦并返回原分区、草稿、滚动及按钮",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();r.$('[data-section="content"]').click();
  const block=r.$('[data-block-id="article-a-video"]'),field=r.$('[data-block-id="article-a-video"] [data-field="summary"]');block.open=true;
  r.input('[data-block-id="article-a-video"] [data-field="summary"]',"My retained draft.");
  const scrolling=[];r.window.scrollTo=(value)=>scrolling.push(value);Object.defineProperty(r.window,"scrollY",{value:640,configurable:true});
  const button=r.$("#preview-toggle");button.focus();const before=r.requests.length;button.click();
  assert.equal(r.window.document.activeElement,r.$("#preview-heading"));assert.equal(r.$("#preview-panel").hidden,false);assert.equal(r.$(".form-column").hidden,true);assert.equal(r.$(".editor-sections").hidden,true);assert.equal(r.$("#knowledge-form").hidden,false);
  assert.equal(r.$('[data-editor-section="publication"]').hidden,true);assert.equal(r.$("#preview-toggle").hidden,true);assert.equal(r.$("#mobile-hide-preview").closest("[hidden]"),null);
  assert.equal(r.$("#preview-event-title"),null);assert.equal(r.$(".preview-brand"),null);assert.equal(r.requests.length,before);
  r.$("#mobile-hide-preview").click();assert.equal(r.$(".form-column").hidden,false);assert.equal(r.$('[data-section="content"]').getAttribute("aria-pressed"),"true");assert.equal(r.window.document.activeElement,button);assert.equal(scrolling.at(-1).top,640);
  assert.equal(r.$('[data-block-id="article-a-video"]'),block);assert.equal(field.value,"My retained draft.");assert.equal(block.open,true);assert.equal(saveRequests(r).length,0);assert.deepEqual(r.errors,[]);
});

test("切外观不新增保存，既有自动保存继续且只更新身份不重建媒体",async(t)=>{
  const pending=deferred(),original=entry();original.contentBlocks[1].embedUrl="https://www.youtube-nocookie.com/embed/abcdefghijk";
  const r=runtime({initialEntry:original,write:async(request,server,detail)=>{if(request.method === "PUT"){await pending.promise;server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;return detail("article-a");}}});t.after(r.close);await r.ready();
  r.input('[data-block-id="article-a-video"] [data-field="summary"]',"New caregiver summary.");r.$("#preview-toggle").click();r.$("#preview-audience").value="caregiver";r.$("#preview-audience").dispatchEvent(new r.window.Event("change"));
  assert.equal(saveRequests(r).length,0);const frame=r.$("#preview-knowledge iframe"),link=r.$("#preview-knowledge a");assert.ok(frame);assert.ok(link);link.focus();const card=r.$("#preview-knowledge .patient-knowledge");
  const saving=r.autoSave();await until(()=>saveRequests(r).length===1);assert.match(r.$("#preview-version").textContent,/Saving/);assert.equal(r.$("#preview-panel").hidden,false);pending.resolve();await saving;
  assert.match(r.$("#preview-version").textContent,/Saved draft · Not published/);assert.equal(r.$("#preview-knowledge .patient-knowledge"),card);assert.equal(r.$("#preview-knowledge iframe"),frame);assert.equal(r.window.document.activeElement,link);assert.equal(r.$("#preview-panel").hidden,false);assert.deepEqual(r.errors,[]);
});

test("新建未命名草稿可预览，不为外观创建服务器条目",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();r.$("#new-entry").click();await until(()=>r.$("#editor-title").textContent==="New article" && !r.$("#knowledge-form").inert);
  r.$("#preview-toggle").click();assert.equal(r.$("#preview-panel").hidden,false);assert.match(r.$("#preview-version").textContent,/New article · Not saved/);assert.equal(r.$('#preview-content-version [value="published"]').disabled,true);await r.autoSave();assert.equal(saveRequests(r).length,0);
  r.$("#mobile-hide-preview").click();assert.equal(r.$('[name="title"]').value,"");assert.equal(r.$("#save-entry").disabled,false);assert.deepEqual(r.errors,[]);
});

test("正式版、受众和尺寸仅影响外观，不改草稿或dirty",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();r.$("#preview-toggle").click();
  for(const version of ["published","draft"]){r.$("#preview-content-version").value=version;r.$("#preview-content-version").dispatchEvent(new r.window.Event("change"));}
  r.$("#preview-audience").value="professional";r.$("#preview-audience").dispatchEvent(new r.window.Event("change"));assert.match(r.$("#preview-knowledge").textContent,/not shown to care professionals/);
  r.$('[data-viewport="mobile"]').click();assert.match(r.$("#preview-size-note").textContent,/actual 390 px/);r.$('[data-viewport="desktop"]').click();
  assert.equal(r.$("#save-entry").disabled,true);assert.equal(r.cache(),null);assert.equal(saveRequests(r).length,0);assert.deepEqual(r.errors,[]);
});

for(const invalid of ["rules","block metadata"]){
  test(`无效${invalid}不以旧正文冒充当前稿，修正入口显出正确字段`,async(t)=>{
    const original=entry();if(invalid === "block metadata")original.contentBlocks[0].editorNote={keep:"yes"};
    const r=runtime({initialEntry:original});t.after(r.close);await r.ready();r.input('[name="title"]',"The current title must not revert.");
    const selector=invalid === "rules" ? "#advanced-json" : '[data-block-id="article-a-text"] [data-unknown-json]';
    r.input(selector,'{"unfinished":');r.$("#preview-toggle").click();assert.match(r.$("#preview-knowledge").textContent,/cannot be previewed/);assert.doesNotMatch(r.$("#preview-knowledge").textContent,/Title article-a|For the patient/);
    const fix=[...r.$("#preview-knowledge").querySelectorAll("button")].find((button)=>button.textContent==="Back to fix draft");assert.ok(fix);fix.click();
    assert.equal(r.$("#preview-panel").hidden,true);assert.equal(r.window.document.activeElement,r.$(selector));assert.equal(r.$(selector).closest("[hidden]"),null);assert.equal(r.$(selector).value,'{"unfinished":');assert.equal(r.$('[name="title"]').value,"The current title must not revert.");assert.deepEqual(r.errors,[]);
  });
}

test("切文章成功退出旧预览，载入失败保留原稿且给出可见错误",async(t)=>{
  let fail=true;const r=runtime({read:async(request)=>{if(request.url.endsWith("/article-b") && fail)return http(503,{detail:"Unavailable"});}});t.after(r.close);await r.ready();r.$('[data-section="sources"]').click();r.$("#preview-toggle").focus();r.$("#preview-toggle").click();
  r.$('[data-entry-id="article-b"]').click();await until(()=>r.$("#form-error").textContent.includes("article did not open"));
  assert.equal(r.$('[name="title"]').value,"Title article-a");assert.equal(r.$("#form-error").closest("[hidden]"),null);assert.equal(r.$("#save-entry").disabled,true);assert.equal(r.$("#preview-panel").hidden,false);
  r.$("#mobile-hide-preview").click();assert.equal(r.window.document.activeElement,r.$("#preview-toggle"));assert.equal(r.$('[data-section="sources"]').getAttribute("aria-pressed"),"true");
  r.$("#preview-toggle").click();fail=false;r.$('[data-entry-id="article-b"]').click();await until(()=>r.$("#editor-title").textContent==="Title article-b");assert.equal(r.$("#preview-panel").hidden,true);assert.equal(r.$(".form-column").hidden,false);assert.equal(r.$('[data-section="overview"]').getAttribute("aria-pressed"),"true");assert.deepEqual(r.errors,[]);
});

test("未确认保存及冲突准确更新预览身份，返回仍保留编辑",async(t)=>{
  for(const conflict of [false,true]){
    const r=runtime({write:async(request,server)=>{if(request.method === "PUT"){if(conflict)return draftConflict(server);throw Error("Response lost");}}});t.after(r.close);await r.ready();r.input('[name="body"]',"Keep this exact editing copy.");r.$("#preview-toggle").click();const card=r.$("#preview-knowledge .patient-knowledge");await r.autoSave();
    assert.match(r.$("#preview-version").textContent,conflict ? /Compare before saving/ : /Save not confirmed/);assert.equal(r.$("#preview-knowledge .patient-knowledge"),card);assert.equal(r.$("#save-recovery").hidden,false);assert.equal(r.$("#preview-panel").hidden,false);
    r.$("#mobile-hide-preview").click();assert.equal(r.$('[name="body"]').value,"Keep this exact editing copy.");assert.ok(r.cache());assert.deepEqual(r.errors,[]);
  }
});

for(const outcome of ["success","failure"]){
  test(`旧匹配${outcome}回应不改变新稿外观、错误提示或焦点`,async(t)=>{
    const pending=deferred(),original=entry();original.contentBlocks[0].editorNote={keep:"yes"};
    const r=runtime({initialEntry:original,write:async(request)=>{if(request.url.endsWith("/preview"))return pending.promise;}});t.after(r.close);await r.ready();
    r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));
    if(outcome === "success")r.input('[data-block-id="article-a-text"] [data-unknown-json]','{"unfinished":');
    else r.input('[name="title"]',"The new editing title.");
    r.$("#preview-toggle").click();const card=r.$("#preview-knowledge").firstChild,copy=r.$("#preview-match").textContent,formError=r.$("#form-error").textContent;
    if(outcome === "success")pending.resolve({issues:[],matches:[{patient_name:"Outdated check",step:"Old care step"}],changes:[]});else pending.reject(Error("Old preview failed"));
    await new Promise((resolve)=>setImmediate(resolve));assert.equal(r.$("#preview-panel").hidden,false);assert.equal(r.window.document.activeElement,r.$("#preview-heading"));assert.equal(r.$("#preview-knowledge").firstChild,card);assert.equal(r.$("#preview-match").textContent,copy);assert.equal(r.$("#form-error").textContent,formError);assert.doesNotMatch(r.$("#matching-results").textContent,/Outdated check|Old preview failed/);assert.deepEqual(r.errors,[]);
  });
}

test("正常匹配晚到只更新显示规则，不把结果状态塞进外观底注",async(t)=>{
  const pending=deferred();const r=runtime({write:async(request)=>{if(request.url.endsWith("/preview"))return pending.promise;}});t.after(r.close);await r.ready();r.$('[data-section="rules"]').click();r.$("#run-match-preview").click();await until(()=>r.requests.some((request)=>request.url.endsWith("/preview")));
  r.$("#preview-toggle").click();const copy=r.$("#preview-match").textContent;pending.resolve({issues:[],matches:[{patient_name:"Current patient",activity_id:"current-step",step:"Current care step"}],changes:[]});await until(()=>r.$("#matching-results").textContent.includes("Current patient"));
  assert.equal(r.$("#preview-match").textContent,copy);assert.equal(r.$("#preview-panel").hidden,false);assert.equal(r.window.document.activeElement,r.$("#preview-heading"));assert.match(r.$("#matching-results").textContent,/matches 1 published care steps/);assert.deepEqual(r.errors,[]);
});

test("旧自动保存计时器遇到无效JSON只说明未保存，不退出外观或抢焦点",async(t)=>{
  const original=entry();original.contentBlocks[0].editorNote={keep:"yes"};const r=runtime({initialEntry:original});t.after(r.close);await r.ready();
  r.input('[name="title"]',"New title starts the normal autosave timer.");r.input('[data-block-id="article-a-text"] [data-unknown-json]','{"unfinished":');r.$("#preview-toggle").click();const card=r.$("#preview-knowledge").firstChild;
  await r.autoSave();assert.equal(saveRequests(r).length,0);assert.equal(r.$("#preview-panel").hidden,false);assert.equal(r.window.document.activeElement,r.$("#preview-heading"));assert.equal(r.$("#preview-knowledge").firstChild,card);assert.match(r.$("#preview-knowledge").textContent,/cannot be previewed/);assert.match(r.$("#save-state").textContent,/Correct the content/);assert.match(r.$("#preview-version").textContent,/Correct before saving/);assert.match(r.$("#form-error").textContent,/Draft not saved/);assert.equal(r.$('[data-block-id="article-a-text"] [data-unknown-json]').value,'{"unfinished":');assert.ok(r.cache());assert.deepEqual(r.errors,[]);
});

async function unlink(r,id="source-1") {
  r.$('[data-section="sources"]').click();r.$(`[data-unlink="${id}"]`).click();await until(()=>r.$("#knowledge-decision").open);
  dialogAction(r,"Unlink from draft");await until(()=>Boolean(r.$(`[data-undo-unlink="${id}"]`)));
}
function change(r,field,value){field.value=value;field.dispatchEvent(new r.window.Event("change",{bubbles:true}));}

test("解除来源先说明真实影响，取消及关闭对话框不删内容且继续原自动保存",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();r.input('[name="body"]',"Keep this draft and its sources.");r.$('[data-section="sources"]').click();
  for(const close of [false,true]){
    const trigger=r.$('[data-unlink="source-1"]');trigger.focus();trigger.click();await until(()=>r.$("#knowledge-decision").open);
    assert.match(r.$("#decision-copy").textContent,/General information source/);assert.match(r.$("#decision-copy").textContent,/1 source excerpt/);assert.match(r.$("#decision-copy").textContent,/1\. Text; 2\. Caregiver video/);assert.match(r.$("#decision-copy").textContent,/published version stays unchanged/);
    await r.autoSave();assert.equal(saveRequests(r).length,close ? 1 : 0);
    if(close)r.$("#knowledge-decision").close("cancel");else dialogAction(r,"Keep linked");
    await until(()=>!r.$("#knowledge-decision").open);await new Promise((resolve)=>setImmediate(resolve));
    assert.equal(r.$('[data-undo-unlink]'),null);assert.equal(r.window.document.activeElement,trigger);assert.equal(r.$('[data-evidence="quote"]').value,"Evidence");
    if(!close)await r.autoSave();
  }
  assert.deepEqual(r.server.entries["article-a"].sourceIds,["source-1"]);assert.equal(r.server.entries["article-a"].body,"Keep this draft and its sources.");assert.deepEqual(r.errors,[]);
});

test("解除只断目标文章来源关联，多摘录多块和来源未知字段完整保存且外观不冒称关联",async(t)=>{
  const original=entry(),second={...source,sourceId:"source-2",title:"Second source",url:"https://example.org/second",extra:{keep:"source metadata"}};
  original.sourceIds.push("source-2");original.evidence.push({sourceId:"source-2",quote:"Second evidence",claimSupport:"Another claim"});original.contentBlocks[0].sourceIds.push("source-2");
  const r=runtime({initialEntry:original,read:async(request)=>request.url.endsWith("/sources") ? {sources:[source,second]} : undefined});t.after(r.close);await r.ready();
  // 增加第二来源描述的正常Link不改原关联内容。
  r.$("#source-library-select").value="source-2";r.$("#link-source").click();await unlink(r);
  assert.equal(r.window.document.activeElement,r.$('[data-undo-unlink="source-1"]'));assert.equal(r.$('[data-undo-unlink="source-1"]').getAttribute("aria-label"),"Undo unlink: General information source");
  assert.equal(r.$('[data-evidence="sourceId"]').value,"source-1");assert.match(r.$('[data-evidence="sourceId"]').selectedOptions[0].textContent,/Not linked to this article/);
  assert.equal(r.window.document.querySelectorAll(".evidence-row").length,2);assert.equal(r.$('[data-block-id="article-a-text"] [data-block-sources]').selectedOptions.length,2);
  r.$("#preview-toggle").click();assert.match(r.$("#preview-knowledge").textContent,/Source references need updating/);assert.match(r.$("#preview-knowledge").textContent,/For the patient/);assert.equal(r.$('#preview-knowledge a[href="https://example.org/information"]'),null);
  r.$("#preview-content-version").value="published";r.$("#preview-content-version").dispatchEvent(new r.window.Event("change"));assert.equal(r.$("#preview-knowledge .source-reference-warning"),null);assert.ok(r.$('#preview-knowledge a[href="https://example.org/information"]'));
  await r.autoSave();const saved=r.server.entries["article-a"];assert.deepEqual(saved.sourceIds,["source-2"]);assert.deepEqual(saved.evidence,original.evidence);assert.deepEqual(saved.contentBlocks,original.contentBlocks);assert.ok(r.server.sources["article-a"].some((row)=>row.sourceId==="source-1"));assert.deepEqual(r.server.published["article-a"],original);assert.deepEqual(r.errors,[]);
});

test("局部Undo不盖后来的标题摘录、新来源、块删除或未完成的额外字段",async(t)=>{
  const original=entry();original.contentBlocks[0].editorNote={keep:"value"};const r=runtime({initialEntry:original});t.after(r.close);await r.ready();
  const metadata=r.input('[data-block-id="article-a-text"] [data-unknown-json]','{"stillEditing":');await unlink(r);
  assert.equal(r.$('[data-block-id="article-a-text"] [data-unknown-json]'),metadata);assert.equal(metadata.value,'{"stillEditing":');
  r.input('[name="title"]',"My later title");r.input('[data-evidence="quote"]',"My later excerpt");
  r.$("#add-source").click();const newSource=r.$("#source-record-editor .source-edit-card:last-child").dataset.sourceId;r.input(`[data-source-id="${newSource}"] [data-source="title"]`,"My new source");
  r.$('[data-section="content"]').click();r.$('[data-block-id="article-a-video"] [data-action="remove"]').click();await until(()=>r.$("#knowledge-decision").open);dialogAction(r,"Remove from draft");await until(()=>!r.$('[data-block-id="article-a-video"]'));
  const laterMetadata=r.input('[data-block-id="article-a-text"] [data-unknown-json]','{"laterEdit":');
  r.$('[data-section="sources"]').click();r.$('[data-undo-unlink="source-1"]').click();assert.equal(r.$('[data-undo-unlink="source-1"]'),null);assert.equal(r.window.document.activeElement,r.$('[data-unlink="source-1"]'));assert.equal(r.$('[data-block-id="article-a-text"] [data-unknown-json]'),laterMetadata);assert.equal(laterMetadata.value,'{"laterEdit":');
  assert.equal(r.$('[name="title"]').value,"My later title");assert.equal(r.$('[data-evidence="quote"]').value,"My later excerpt");assert.ok(r.$(`[data-unlink="${newSource}"]`));
  // 移除块本身会重建该区域；解除及Undo不会再次重建或清掉尚在编辑的原始输入。
  const currentMetadata=r.input('[data-block-id="article-a-text"] [data-unknown-json]','{"afterUndo":');r.$("#preview-toggle").click();assert.match(r.$("#preview-knowledge").textContent,/cannot be previewed/);assert.equal(currentMetadata.value,'{"afterUndo":');assert.deepEqual(r.errors,[]);
});

test("显式空文章来源不从旧单数复活，继承引用保留而显式空块不补来源",async(t)=>{
  const original=entry();original.sourceId="source-1";delete original.contentBlocks[0].sourceIds;original.contentBlocks[1].sourceIds=[];
  const r=runtime({initialEntry:original});t.after(r.close);await r.ready();await unlink(r);await r.autoSave();
  const saved=r.server.entries["article-a"];assert.deepEqual(saved.sourceIds,[]);assert.equal(saved.sourceId,"source-1");assert.deepEqual(saved.contentBlocks[0].sourceIds,["source-1"]);assert.deepEqual(saved.contentBlocks[1].sourceIds,[]);assert.equal(r.$('[data-unlink="source-1"]'),null);assert.match(r.$("#source-evidence").textContent,/No sources linked/);
  const restored=runtime({initialEntry:saved});t.after(restored.close);await restored.ready();assert.equal(restored.$('[data-unlink="source-1"]'),null);assert.equal(restored.$('[data-evidence="sourceId"]').value,"source-1");restored.$("#source-library-select").value="source-1";restored.$("#link-source").click();await restored.autoSave();assert.deepEqual(restored.server.entries["article-a"].sourceIds,["source-1"]);assert.deepEqual(restored.errors,[]);
});

test("旧单数来源可关联恢复，重新Link移除局部Undo而不丢未完成块输入",async(t)=>{
  const original=entry();delete original.sourceIds;original.sourceId="source-1";original.contentBlocks[0].editorNote={keep:true};const r=runtime({initialEntry:original});t.after(r.close);await r.ready();
  assert.ok(r.$('[data-unlink="source-1"]'));await unlink(r);const metadata=r.input('[data-block-id="article-a-text"] [data-unknown-json]','{"unfinished":');r.$("#source-library-select").value="source-1";r.$("#link-source").click();
  assert.equal(r.$('[data-undo-unlink="source-1"]'),null);assert.ok(r.$('[data-unlink="source-1"]'));assert.equal(r.$('[data-block-id="article-a-text"] [data-unknown-json]'),metadata);assert.equal(metadata.value,'{"unfinished":');assert.equal(r.$('[data-evidence="quote"]').value,"Evidence");assert.deepEqual(r.errors,[]);
});

test("来源Undo在正常保存后仍在，成功换文章才清除且不串稿",async(t)=>{
  const r=runtime();t.after(r.close);await r.ready();await unlink(r);await r.autoSave();assert.ok(r.$('[data-undo-unlink="source-1"]'));
  r.$('[data-entry-id="article-b"]').click();await until(()=>r.$("#editor-title").textContent==="Title article-b");assert.equal(r.$('[data-undo-unlink]'),null);assert.ok(r.$('[data-unlink="source-1"]'));
  r.$('[data-entry-id="article-a"]').click();await until(()=>r.$("#editor-title").textContent==="Title article-a");assert.equal(r.$('[data-undo-unlink]'),null);assert.equal(r.$('[data-evidence="quote"]').value,"Evidence");assert.equal(r.$('[data-evidence="sourceId"]').value,"source-1");assert.deepEqual(r.errors,[]);
});

test("换文章失败保留已保存解除的Undo，仍可只恢复原来源",async(t)=>{
  const r=runtime({read:async(request)=>request.url.endsWith("/article-b") ? http(503,{detail:"Unavailable"}) : undefined});t.after(r.close);await r.ready();await unlink(r);await r.autoSave();r.$('[data-entry-id="article-b"]').click();await until(()=>r.$("#form-error").textContent.includes("did not open"));
  assert.ok(r.$('[data-undo-unlink="source-1"]'));r.$('[data-undo-unlink="source-1"]').click();await r.autoSave();assert.deepEqual(r.server.entries["article-a"].sourceIds,["source-1"]);assert.deepEqual(r.server.entries["article-b"],entry("article-b"));assert.deepEqual(r.errors,[]);
});

test("刷新恢复解除后的原摘录和块引用，可重新Link而不伪造持久Undo",async(t)=>{
  const first=runtime();await first.ready();await unlink(first);first.input('[data-evidence="quote"]',"Exact edited excerpt after unlink");const cache=first.cache();first.close();
  const r=runtime({cache});t.after(r.close);await until(()=>!r.$("#editor-recovery").hidden);r.$("#restore-edits").click();await until(()=>!r.$("#knowledge-form").hidden);assert.equal(r.$('[data-undo-unlink]'),null);assert.equal(r.$('[data-evidence="quote"]').value,"Exact edited excerpt after unlink");assert.equal(r.$('[data-evidence="sourceId"]').value,"source-1");assert.equal(r.$('[data-block-id="article-a-text"] [data-block-sources]').value,"source-1");
  r.$("#source-library-select").value="source-1";r.$("#link-source").click();r.$("#save-entry").click();await until(()=>saveRequests(r).length===1 && /Draft saved/.test(r.$("#save-state").textContent));assert.deepEqual(r.server.entries["article-a"].sourceIds,["source-1"]);assert.equal(r.server.entries["article-a"].evidence[0].quote,"Exact edited excerpt after unlink");assert.deepEqual(r.errors,[]);
});

test("在途旧保存回执不能复活已解除来源，确认打开时也不自动再保存",async(t)=>{
  const pending=deferred();let held=true;const r=runtime({write:async(request,server,detail)=>{if(request.method==="PUT" && held){held=false;await pending.promise;server.entries["article-a"]=clone(request.body.entry);server.revisions["article-a"]++;return detail("article-a");}}});t.after(r.close);await r.ready();r.input('[name="body"]',"Saved body while changing source");const saving=r.autoSave();await until(()=>saveRequests(r).length===1);
  r.$('[data-unlink="source-1"]').click();await until(()=>r.$("#knowledge-decision").open);r.input('[name="title"]',"Later title kept during confirmation");pending.resolve();await saving;await r.autoSave();assert.equal(saveRequests(r).length,1);
  dialogAction(r,"Unlink from draft");await until(()=>Boolean(r.$('[data-undo-unlink="source-1"]')));await r.autoSave();assert.deepEqual(r.server.entries["article-a"].sourceIds,[]);assert.equal(r.server.entries["article-a"].title,"Later title kept during confirmation");assert.equal(r.server.entries["article-a"].evidence[0].quote,"Evidence");assert.deepEqual(r.errors,[]);
});

test("解除后保存未确认，Undo仍仅本地编辑且重试原请求后再存恢复关联",async(t)=>{
  let fail=true;const r=runtime({write:async(request)=>{if(request.method==="PUT" && fail){fail=false;throw Error("Response lost");}}});t.after(r.close);await r.ready();await unlink(r);await r.autoSave();assert.equal(r.$("#save-entry").textContent,"Retry save");const old=clone(saveRequests(r)[0].body);
  r.input('[data-evidence="quote"]',"Later quote after lost response");r.$('[data-undo-unlink="source-1"]').click();await r.autoSave();assert.equal(saveRequests(r).length,1);assert.equal(r.$("#save-entry").textContent,"Retry save");r.$("#save-entry").click();await until(()=>saveRequests(r).length===2 && /newer changes/.test(r.$("#save-state").textContent));assert.deepEqual(saveRequests(r)[1].body,old);
  await r.autoSave();assert.deepEqual(r.server.entries["article-a"].sourceIds,["source-1"]);assert.equal(r.server.entries["article-a"].evidence[0].quote,"Later quote after lost response");assert.deepEqual(r.errors,[]);
});

test("409后Undo不绕过比较，成功解决比较才清除旧局部操作",async(t)=>{
  let conflict=true;const r=runtime({write:async(request,server,detail)=>{if(request.url.endsWith("/resolve-conflict")){conflict=false;return applyResolved(request,server,detail);}if(request.method==="PUT" && conflict)return draftConflict(server);}});t.after(r.close);await r.ready();await unlink(r);r.server.entries["article-a"].body="Another editor body";r.server.revisions["article-a"]=1;await r.autoSave();assert.equal(r.$("#compare-latest").hidden,false);
  r.input('[data-evidence="quote"]',"My retained excerpt");r.$('[data-undo-unlink="source-1"]').click();await r.autoSave();assert.equal(saveRequests(r).length,1);assert.equal(r.$("#save-entry").disabled,true);r.$("#compare-latest").click();await until(()=>r.$("#knowledge-decision").open);for(const input of r.window.document.querySelectorAll('[data-conflict-group] input[value="mine"]'))input.click();dialogAction(r,"Resolve and save draft");await until(()=>/Draft saved/.test(r.$("#save-state").textContent));assert.equal(r.$('[data-undo-unlink]'),null);assert.deepEqual(r.server.entries["article-a"].sourceIds,["source-1"]);assert.equal(r.server.entries["article-a"].evidence[0].quote,"My retained excerpt");assert.deepEqual(r.errors,[]);
});

test("外链解除不借旧URL生成可点来源，换来源及Undo均须明确确认",async(t)=>{
  const original={knowledgeId:"article-a",displayTitle:"Title article-a",sourceId:"source-1",url:"https://example.org/legacy",source:{url:"https://example.org/embedded-old"},matching:{activityTypes:["care"]}};
  const second={...source,sourceId:"source-2",title:"Second source",url:"https://example.org/second"};const r=runtime({initialEntry:original,read:async(request)=>request.url.endsWith("/sources") ? {sources:[source,second]} : undefined});t.after(r.close);await r.ready();await unlink(r);
  r.$("#preview-toggle").click();assert.equal(r.$("#preview-knowledge a"),null);assert.match(r.$("#preview-knowledge").textContent,/Source references need updating/);r.$("#mobile-hide-preview").click();r.$("#source-library-select").value="source-2";r.$("#link-source").click();assert.ok(r.$('[data-unlink="source-2"]'));r.$('[data-undo-unlink="source-1"]').click();await until(()=>r.$("#knowledge-decision").open);assert.match(r.$("#decision-copy").textContent,/Second source/);assert.match(r.$("#decision-copy").textContent,/General information source/);dialogAction(r,"Keep current source");await new Promise((resolve)=>setImmediate(resolve));assert.ok(r.$('[data-unlink="source-2"]'));assert.ok(r.$('[data-undo-unlink="source-1"]'));
  r.$('[data-undo-unlink="source-1"]').click();await until(()=>r.$("#knowledge-decision").open);dialogAction(r,"Replace source");await until(()=>Boolean(r.$('[data-unlink="source-1"]')));assert.equal(r.$('[data-undo-unlink="source-1"]'),null);r.$("#preview-toggle").click();assert.equal(r.$("#preview-knowledge a").href,source.url);await r.autoSave();assert.equal(r.server.entries["article-a"].sourceId,"source-1");assert.equal(r.server.entries["article-a"].url,original.url);assert.deepEqual(r.errors,[]);
});
